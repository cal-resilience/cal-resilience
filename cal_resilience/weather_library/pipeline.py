"""End-to-end orchestration for cal-resilience EPW generation.

The pipeline ties four things together:

1. The 65 Title 24 city descriptors from
   :data:`cal_resilience.weather_library.T24_ZONES_V0_1` (16 zones x
   reference + secondary, plus the Sacramento extension entry).
2. :class:`TMYGenerator` — primary path; pulls WRF SSP3-7.0 hourly
   data from Cal-Adapt via ``climakitae`` and produces a per-city
   aggregated TMY DataFrame.
3. :class:`BridgeTMYGenerator` — bridge path; uses climakitae's
   ``warming_level`` parameterisation to produce SSP2-4.5 and
   SSP5-8.5 bridge EPWs (proposal 0003 v2 Decision 8).
4. :class:`EPWWriter` — serialises each TMY DataFrame to a
   syntactically valid EPW file with cal-resilience-specific T24
   framing in LOCATION and full provenance in COMMENTS 2.

The v0.1.x deliverable is **207 EPW files**: 195 primary (65 cities
x 3 horizons under SSP3-7.0) + 12 bridges (Slate C 6 cities x 2
bridge scenarios x mid-century). The directory layout produced by
:meth:`WeatherLibraryPipeline.run`::

    {output_root}/
    ├── baseline/                        65 baseline EPWs
    ├── ssp370/                          130 future-primary EPWs
    ├── ssp245/                          6 SSP2-4.5 bridge EPWs
    ├── ssp585/                          6 SSP5-8.5 bridge EPWs
    ├── comparison_metadata.csv          per-EPW provenance
    └── summary_statistics.csv           per-EPW annual stats

Both CSVs are produced after the EPW files; failure to generate
one EPW does not abort the run, but the failure is recorded in
:attr:`PipelineRunReport.failures` and surfaced through the
``cal-resilience weather generate`` CLI exit code.
"""

from __future__ import annotations

import contextlib
import csv
import logging
import signal
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from cal_resilience.weather_library._types import (
    EPWGenerationRequest,
    EPWGenerationResult,
)
from cal_resilience.weather_library.bridge_tmy import (
    BRIDGE_SCENARIOS,
    BridgeTMYGenerator,
)
from cal_resilience.weather_library.climate_zones import (
    T24ClimateZone,
    get_city_by_slug,
    iter_all_cities,
    reference_city,
)
from cal_resilience.weather_library.epw import EPWWriter
from cal_resilience.weather_library.tmy import TMYGenerator

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)

# Cal-Adapt WRF historical coverage starts at 1980 (per
# climakitae's `historical_climate_range_wrf = (1980, 2015)`),
# so an EPW baseline of 1961-1990 is silently truncated by
# climakitae's TMY workflow and then crashes when its candidate-
# month picker selects an out-of-coverage year. Capability A's
# LOCA2-driven hazard library is unaffected (LOCA2 historical
# coverage is 1950-2015), so the hazard baseline stays 1961-1990;
# only the WRF-driven EPW baseline shifts to 1985-2014. See
# docs/methods/tmy_methodology.md ("Why the EPW baseline differs
# from the hazard baseline") for the rationale.
_WRF_HISTORICAL_START_YEAR = 1980
_WRF_HISTORICAL_END_YEAR = 2015
_WRF_SSP_START_YEAR = 2015
_WRF_SSP_END_YEAR = 2100

# v0.1 horizons. (label, period_start, period_end, scenario).
# Scenario is None for the baseline (Historical Climate run); for
# future horizons it is the cal-resilience framework's default
# planning scenario, ssp3-7.0 — which is also the only SSP
# Cal-Adapt's WRF catalog publishes.
_V0_1_HORIZONS: tuple[tuple[str, int, int, str | None], ...] = (
    ("baseline", 1985, 2014, None),
    ("mid_century", 2031, 2060, "ssp3-7.0"),
    ("end_century", 2070, 2099, "ssp3-7.0"),
)

# Bridge-scenario horizons per proposal 0003 v2 Decision 5. Bridges
# demonstrate cross-scenario methodology coverage for Slate C cities
# at the mid-century horizon only — 6 cities x 2 scenarios = 12 EPWs.
# Cal-Adapt's WRF catalog only carries SSP3-7.0; SSP2-4.5 and SSP5-8.5
# bridges land via the LOCA2-Hybrid statistical-downscaling path
# (climakitae's TMY can be parameterised for either). The bridge TMY
# generator itself is deferred to step 7b / step 8; this commit
# lands the request structure, subdir layout, and pre-flight
# validation so the manifest and CSV provenance are stable.
_BRIDGE_HORIZONS: tuple[tuple[str, int, int, str], ...] = (
    ("mid_century", 2031, 2060, "ssp2-4.5"),
    ("mid_century", 2031, 2060, "ssp5-8.5"),
)

# Slate C: the 6 cities that get bridge-scenario demonstrations per
# Decision 5. SF (marine), Eureka (far-north coast), Sacramento
# (state-facility coverage / Central Valley), LA Civic Center
# (SoCal urban), Bishop (mountain), Brawley (low desert) — the four
# California macro-climate regions plus the LEED-relevant SF / LAX-
# adjacent stakeholder anchors. Each carries +2 bridge requests.
# Keyed by (zone_id, city_name) so this maps unambiguously into the
# T24_ZONES_V0_1 list-valued registry.
_SLATE_C_BRIDGE_CITIES: tuple[tuple[int, str], ...] = (
    (1, "Eureka"),
    (3, "San Francisco"),
    (9, "LA Civic Center"),
    (12, "Sacramento"),
    (15, "Brawley"),
    (16, "Bishop"),
)


def _subdir_for_scenario(scenario: str | None) -> str:
    """Output subdirectory for a given scenario.

    Per the methodology doc's directory convention:
      - baseline (scenario None)    -> 'baseline/'
      - primary  (ssp3-7.0)         -> 'ssp370/'
      - bridges  (ssp2-4.5/ssp5-8.5)-> 'ssp245/' / 'ssp585/'
    """
    if scenario is None:
        return "baseline"
    # 'ssp3-7.0' -> 'ssp370'; 'ssp2-4.5' -> 'ssp245'; 'ssp5-8.5' -> 'ssp585'.
    return scenario.replace(".", "").replace("-", "")


# Scenarios the WRF-anchored TMYGenerator (year-range path) handles.
# Bridge scenarios (SSP2-4.5, SSP5-8.5) are routed through the
# BridgeTMYGenerator (warming_level path) per proposal 0003 v2
# Decision 8. Anything outside these two sets still raises so the
# pipeline never silently picks the wrong generator.
_WRF_SUPPORTED_SCENARIOS: frozenset[str | None] = frozenset({None, "ssp3-7.0"})
_SUPPORTED_SCENARIOS: frozenset[str | None] = _WRF_SUPPORTED_SCENARIOS | BRIDGE_SCENARIOS


def _validate_request_scenario_supported(request: EPWGenerationRequest) -> None:
    """Reject scenarios outside the union of primary + bridge sets.

    Primary scenarios (None, ssp3-7.0) route to the WRF-anchored
    year-range :class:`TMYGenerator`. Bridge scenarios (ssp2-4.5,
    ssp5-8.5) route to the warming_level-anchored
    :class:`BridgeTMYGenerator` per proposal 0003 v2 Decision 8.
    Anything else raises ``NotImplementedError`` so an unknown
    scenario never silently degrades to the wrong path.
    """
    if request.scenario in _SUPPORTED_SCENARIOS:
        return
    raise NotImplementedError(
        f"scenario {request.scenario!r} is neither a primary "
        f"({sorted(s for s in _WRF_SUPPORTED_SCENARIOS if s is not None)}) "
        f"nor a bridge ({sorted(BRIDGE_SCENARIOS)}) scenario. Extend "
        f"_SUPPORTED_SCENARIOS and add the appropriate generator "
        f"routing before producing EPWs for it."
    )


def _validate_request_period(request: EPWGenerationRequest) -> None:
    """Pre-flight check: fail in seconds, not after 30+ min in climakitae.

    Climakitae's WRF catalog publishes Historical Climate from 1980
    through 2015 and SSP runs from 2015 through 2100. Requests outside
    those windows would be silently truncated by climakitae's intake
    layer and then crash with an obscure KeyError inside the TMY
    weighted-month algorithm 30+ min later. We catch that case here
    so the user sees a clear, immediate error.

    Bridge scenarios (SSP2-4.5, SSP5-8.5) skip this check because the
    BridgeTMYGenerator uses climakitae's warming_level parameterisation
    rather than (start_year, end_year); the period fields on bridge
    requests are informational (carried through into COMMENTS 2 / file
    slugs) but not consumed by climakitae.
    """
    if request.scenario in BRIDGE_SCENARIOS:
        return
    if request.scenario is None:
        # Historical / baseline.
        if (
            request.period_start < _WRF_HISTORICAL_START_YEAR
            or request.period_end > _WRF_HISTORICAL_END_YEAR
        ):
            raise ValueError(
                f"baseline period {request.period_start}-{request.period_end} "
                f"is outside Cal-Adapt WRF Historical Climate coverage "
                f"({_WRF_HISTORICAL_START_YEAR}-{_WRF_HISTORICAL_END_YEAR}); "
                f"the TMY weighted-month algorithm would silently truncate "
                f"the fetch and then crash inside climakitae."
            )
    else:
        if request.period_start < _WRF_SSP_START_YEAR or request.period_end > _WRF_SSP_END_YEAR:
            raise ValueError(
                f"future-horizon period {request.period_start}-{request.period_end} "
                f"with scenario {request.scenario!r} is outside Cal-Adapt WRF SSP "
                f"coverage ({_WRF_SSP_START_YEAR}-{_WRF_SSP_END_YEAR})."
            )


@dataclass(frozen=True)
class PipelineFailure:
    """A single (zone, horizon, scenario) request that failed to produce an EPW."""

    request: EPWGenerationRequest
    error_type: str
    error_message: str


@dataclass
class PipelineRunReport:
    """Aggregate report from one :meth:`WeatherLibraryPipeline.run` invocation."""

    results: list[EPWGenerationResult] = field(default_factory=list)
    failures: list[PipelineFailure] = field(default_factory=list)
    metadata_csv_path: Path | None = None
    summary_csv_path: Path | None = None

    @property
    def is_complete(self) -> bool:
        """True when every requested EPW was successfully written."""
        return not self.failures


def default_v0_1_requests(output_root: Path) -> list[EPWGenerationRequest]:
    """Build the default v0.1.x generation requests.

    Post-step-7 the manifest is 207 EPWs in total:

    * **Primary library** -- 65 registered cities x 3 horizons under
      SSP3-7.0 = 195 EPWs. Baselines land under
      ``{output_root}/baseline/``; future horizons land under
      ``{output_root}/ssp370/``.
    * **Bridge demonstrations** -- the 6 Slate C cities x 2 bridge
      scenarios (SSP2-4.5, SSP5-8.5) x the mid-century horizon
      only = 12 EPWs. Bridges land under ``{output_root}/ssp245/``
      and ``{output_root}/ssp585/`` respectively, per the
      ``_subdir_for_scenario`` helper.

    Bridge EPWs require the LOCA2-Hybrid statistical-downscaling
    methodology (proposal 0003 v2 line 87) rather than Cal-Adapt's
    WRF dynamical downscaling -- the bridge TMY generator itself is
    deferred to a follow-up commit, but the request manifest /
    CSV-provenance shape is stable here so the downstream
    deliverable can plan around the 207-EPW set.
    """
    output_root = Path(output_root)
    requests: list[EPWGenerationRequest] = []
    # Primary: every registered city across the 3 v0.1 horizons under SSP3-7.0.
    for zone in iter_all_cities():
        for horizon_label, period_start, period_end, scenario in _V0_1_HORIZONS:
            subdir = _subdir_for_scenario(scenario)
            filename = f"{zone.file_slug}_{horizon_label}.epw"
            requests.append(
                EPWGenerationRequest(
                    zone_id=zone.zone_id,
                    city_slug=zone.file_slug,
                    horizon_label=horizon_label,
                    period_start=period_start,
                    period_end=period_end,
                    scenario=scenario,
                    output_path=output_root / subdir / filename,
                )
            )
    # Bridges: Slate C cities x {SSP2-4.5, SSP5-8.5} x mid-century only.
    slate_c_lookup = dict(_SLATE_C_BRIDGE_CITIES)
    for zone in iter_all_cities():
        if slate_c_lookup.get(zone.zone_id) != zone.city_name:
            continue
        for horizon_label, period_start, period_end, scenario in _BRIDGE_HORIZONS:
            subdir = _subdir_for_scenario(scenario)
            filename = f"{zone.file_slug}_{horizon_label}.epw"
            requests.append(
                EPWGenerationRequest(
                    zone_id=zone.zone_id,
                    city_slug=zone.file_slug,
                    horizon_label=horizon_label,
                    period_start=period_start,
                    period_end=period_end,
                    scenario=scenario,
                    output_path=output_root / subdir / filename,
                )
            )
    return requests


def requests_pending(
    requests: list[EPWGenerationRequest],
    *,
    min_size_bytes: int = 1024,
) -> list[EPWGenerationRequest]:
    """Filter to requests whose ``output_path`` does not already exist.

    A request is treated as already-complete if its target file exists
    and is at least ``min_size_bytes`` (default 1 KB, well below any
    real EPW which lands around 1.7 MB; protects against zero-byte
    placeholder files left by a crashed prior run).

    Use this when resuming a partial step 8 run: drop the already-
    written EPWs from the manifest, then call
    :meth:`WeatherLibraryPipeline.run` on the remaining set. The
    pipeline's request shape is unchanged.
    """
    pending: list[EPWGenerationRequest] = []
    for request in requests:
        path = Path(request.output_path)
        if path.exists() and path.is_file() and path.stat().st_size >= min_size_bytes:
            continue
        pending.append(request)
    return pending


class WeatherLibraryPipeline:
    """Generate the v0.1 EPW deliverable end-to-end.

    Parameters
    ----------
    output_root
        Directory where the pipeline writes EPWs and the two
        provenance CSVs. Subdirectories ``baseline/`` and
        ``ssp370/`` are created on demand.
    cal_resilience_version, climakitae_version
        Recorded in COMMENTS 2 for every EPW and in the metadata
        CSV. The pipeline reads these explicitly so unit tests can
        pin a version string for byte-stable output.
    tmy_generator
        Injected to allow tests to substitute a deterministic
        synthetic TMY producer. Defaults to a real
        :class:`TMYGenerator`.
    epw_writer
        Same injection pattern. The default writer is constructed
        from ``cal_resilience_version`` / ``climakitae_version``.
    """

    def __init__(
        self,
        output_root: Path,
        cal_resilience_version: str,
        climakitae_version: str,
        tmy_generator: TMYGenerator | None = None,
        bridge_tmy_generator: BridgeTMYGenerator | None = None,
        epw_writer: EPWWriter | None = None,
        per_slot_timeout_seconds: int | None = None,
    ) -> None:
        self.output_root = Path(output_root)
        self.cal_resilience_version = cal_resilience_version
        self.climakitae_version = climakitae_version
        self.tmy_generator = tmy_generator or TMYGenerator()
        # Bridge generator is constructed lazily by default so the
        # primary-only path doesn't pay the climakitae import cost; it
        # can still be injected for tests.
        self.bridge_tmy_generator = bridge_tmy_generator or BridgeTMYGenerator()
        self.epw_writer = epw_writer or EPWWriter(
            cal_resilience_version=cal_resilience_version,
            climakitae_version=climakitae_version,
        )
        # Per-slot wall-clock timeout: 0 / None disables the watchdog.
        # Default sized at ~150 min: a normal slot takes ~50 min cold-
        # cache and the existing single TMY retry can bring it to
        # ~100 min; 150 min covers the longest legitimate runs (the
        # 2026-06-12 Step 8 run's slot 3 took 130 min including
        # retries) while still firing within hours on a wedged socket.
        # The hang we are guarding against (2026-06-12 slot 4 sat for
        # 22 hours in an asyncio kevent waiting on Cal-Adapt S3 events
        # that never arrived) is unbounded; even a coarse cap is far
        # better than no cap.
        self._per_slot_timeout_seconds = (
            per_slot_timeout_seconds
            if per_slot_timeout_seconds is not None
            else self._PER_SLOT_TIMEOUT_SECONDS
        )

    # ------------------------------------------------------------------
    # Top-level orchestration
    # ------------------------------------------------------------------
    def run(
        self,
        requests: list[EPWGenerationRequest] | None = None,
        write_summary_csvs: bool = True,
        resume: bool = False,
    ) -> PipelineRunReport:
        """Generate every requested EPW; record successes and failures.

        Parameters
        ----------
        requests
            Generation requests. Defaults to the 207 v0.1.x requests
            built by :func:`default_v0_1_requests` (195 primary +
            12 Slate C bridges).
        write_summary_csvs
            When True (default) the run finishes by writing
            ``comparison_metadata.csv`` and ``summary_statistics.csv``
            under ``output_root``. Tests can disable this to keep
            the temp tree minimal. On a resume the rows for files this
            run did not write are kept from the existing CSVs.
        resume
            When True, requests whose ``output_path`` already exists
            and is at least 1 KB are skipped. Use this for step 8
            partial-run resumes: the per-EPW wall clock is dominated
            by climakitae's WRF reads (30 to 60 minutes), so re-doing
            already-written EPWs is expensive. Default False keeps
            the historical behavior.

        Returns
        -------
        PipelineRunReport
            Carries successful results, failures, and the paths of
            the two CSVs (if written).
        """
        if requests is None:
            requests = default_v0_1_requests(self.output_root)

        if resume:
            total = len(requests)
            requests = requests_pending(requests)
            log.info(
                "resume: skipped %d already-written EPWs, %d pending",
                total - len(requests),
                len(requests),
            )

        report = PipelineRunReport()
        log.info("EPW pipeline starting: %d requests, root=%s", len(requests), self.output_root)
        wall_clock_start = time.monotonic()

        for index, request in enumerate(requests, start=1):
            zone = self._resolve_zone_for_request(request)
            log.info(
                "[%d/%d] %s %s %d-%d",
                index,
                len(requests),
                zone.file_slug,
                request.horizon_label,
                request.period_start,
                request.period_end,
            )
            try:
                _validate_request_period(request)
                _validate_request_scenario_supported(request)
                with self._alarm_timeout(self._per_slot_timeout_seconds):
                    result = self._run_one(zone=zone, request=request)
                report.results.append(result)
                # Per-request ETA based on the wall-clock average so far.
                # We log this AFTER the successful result so failed
                # requests don't poison the average.
                if index < len(requests):
                    elapsed = time.monotonic() - wall_clock_start
                    avg_seconds = elapsed / index
                    remaining_seconds = avg_seconds * (len(requests) - index)
                    log.info(
                        "    ok in %.1fs; avg %.1fs/EPW; ~%.1fh remaining "
                        "(estimated finish at request %d)",
                        result.wall_clock_seconds,
                        avg_seconds,
                        remaining_seconds / 3600.0,
                        len(requests),
                    )
            except Exception as exc:
                log.exception(
                    "EPW generation failed for %s %s",
                    zone.file_slug,
                    request.horizon_label,
                )
                report.failures.append(
                    PipelineFailure(
                        request=request,
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                    )
                )

        if write_summary_csvs and report.results:
            report.metadata_csv_path = self._write_metadata_csv(report.results, merge=resume)
            report.summary_csv_path = self._write_summary_csv(report.results, merge=resume)

        log.info(
            "EPW pipeline done: %d ok, %d failed",
            len(report.results),
            len(report.failures),
        )
        return report

    # ------------------------------------------------------------------
    # Per-request execution
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_zone_for_request(request: EPWGenerationRequest) -> T24ClimateZone:
        """Pick the specific city (its coordinates + headers) for ``request``.

        Behavior:

        * ``request.city_slug`` set -- look up the matching city in
          ``cities_for_zone(request.zone_id)``. This is the path
          ``default_v0_1_requests`` exercises: 65 distinct cities, each
          producing its own EPW with its own lat/lon and LOCATION header.
        * ``request.city_slug`` ``None`` -- fall back to
          ``reference_city(request.zone_id)``. Preserves the v0.1
          pre-expansion behavior so callers building requests by hand
          don't have to populate the new field.

        Pre-2026-06-12 builds always used ``reference_city`` regardless of
        the request, which silently produced reference-city TMY data
        under secondary-city filenames -- a latent data bug that this
        helper closes.
        """
        if request.city_slug is None:
            return reference_city(request.zone_id)
        return get_city_by_slug(request.zone_id, request.city_slug)

    # Number of retry attempts for the TMY generation step. Each EPW
    # request costs 30-90 minutes of wall clock, so retries are
    # expensive -- but transient Zstd decompression errors against
    # Cal-Adapt's WRF S3 store are common enough that retries pay off.
    # History:
    # * 2026-06-11: observed ~30% transient failure rate on cold cache;
    #   1 retry pays off on average.
    # * 2026-06-26 (Step 8 v0.1.x complete): 32 of 48 residual failures
    #   were Zstd errors that exhausted the 1-retry budget. Under the
    #   independence assumption a ~45% single-attempt Zstd rate (which
    #   matches the observed 20% double-attempt failure rate) collapses
    #   to ~9% with 3 attempts and ~2% with 5. The realistic per-slot
    #   wall-clock math -- successful attempt ~90 min, failed Zstd
    #   attempt ~45 min -- fits 2 failed retries + 1 successful under
    #   the 200-min per-slot cap below. Retry count and timeout were
    #   bumped in tandem; bumping the retry budget without also
    #   bumping the timeout would trade Zstd failures for TimeoutError
    #   failures.
    _TMY_RETRIES_ON_ZSTD: ClassVar[int] = 2
    # Per-slot wall-clock cap. Bumped from 9000s (150 min) to 12000s
    # (200 min) on 2026-07-05 in tandem with the retry-budget bump
    # above -- the extra headroom lets the 3rd attempt succeed against
    # a realistic 90 min successful-run cost after two 45-min Zstd
    # failures.
    _PER_SLOT_TIMEOUT_SECONDS: ClassVar[int] = 12000

    @staticmethod
    @contextlib.contextmanager
    def _alarm_timeout(seconds: int):
        """Wall-clock timeout via SIGALRM.

        Yields immediately if seconds <= 0 (watchdog disabled) or if
        called from a non-main thread (signal handlers can only be
        installed from the main thread, and Step 8 always runs there).

        On expiry, raises ``TimeoutError``. The signal handler is
        cleanly restored on exit so adjacent code (tests, supervisor
        scripts) keeps its previous SIGALRM behaviour.

        Designed for the 2026-06-12 Step 8 hang: an asyncio thread
        wedged in kevent waiting for Cal-Adapt S3 events that never
        arrive. The main thread sits in ``lock.acquire(timeout=...)``
        waiting for the event-loop thread to signal it; SIGALRM
        interrupts the ``_pthread_cond_wait`` that backs that
        acquire, raises TimeoutError on the main thread, and the
        per-slot try/except in ``run`` records it as a failure and
        moves on.
        """
        if seconds <= 0 or threading.current_thread() is not threading.main_thread():
            yield
            return

        def _handler(signum, frame):
            raise TimeoutError(f"per-slot wall-clock timeout after {seconds}s")

        old_handler = signal.signal(signal.SIGALRM, _handler)
        signal.alarm(seconds)
        try:
            yield
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)

    @staticmethod
    def _is_transient_zarr_error(exc: BaseException) -> bool:
        """Heuristic: did this exception look like a transient Cal-Adapt
        S3 issue that's worth retrying?

        The five signatures we have observed in practice:

        * ``RuntimeError: Zstd decompression error: invalid input data``
        * ``RuntimeError: Could not set determine zstd frame size: ...``
        * ``FileNotFoundError: https://cadcat.s3.amazonaws.com/cae-collection.json``
        * ``aiobotocore.response.AioReadTimeoutError: Read timeout on
          endpoint URL: "https://cadcat.s3.amazonaws.com/..."``
        * ``botocore.exceptions.EndpointConnectionError`` /
          ``aiohttp.client_exceptions.ClientConnectorDNSError`` against
          ``cadcat.s3.amazonaws.com`` (DNS resolution failure, common on
          flaky home / mobile-hotspot networks during the 2026-06-12
          Step 8 brownout).

        The Zstd signatures surface from ``numcodecs.zstd.decompress``
        deep inside the Zarr v3 codec pipeline -- transient S3 chunk
        corruption. The FileNotFoundError surfaces when climakitae
        cannot bootstrap its intake-esm catalog (cae-collection.json);
        observed during the 2026-06-12 Step 8 restart as a brief
        Cal-Adapt outage that recovered within minutes. The
        AioReadTimeoutError surfaces from aiobotocore when a single
        chunk fetch sits on the wire too long; observed on 2026-06-12
        as one of the first-attempt failure modes. The
        EndpointConnectionError / ClientConnectorDNSError pair surfaces
        when local DNS resolution intermittently fails (laptop
        suspended-and-resumed, hotspot reconnecting); observed on
        2026-06-12 slot 2 as a no-retry failure that should have
        retried. All five modes are network-state issues, not code
        bugs or persistently-bad upstream chunks; failures do not
        reproduce when the same request is retried in isolation.
        """
        msg = str(exc).lower()
        if isinstance(exc, RuntimeError):
            return (
                "zstd decompression" in msg
                or "zstd frame size" in msg
                or "invalid input data" in msg
            )
        if isinstance(exc, FileNotFoundError):
            # Cal-Adapt's bucket; the catalog manifest is the load-bearing
            # bootstrap file. A 404 here usually means a brief outage.
            return "cadcat.s3.amazonaws.com" in msg or "cae-collection.json" in msg
        # Class-name matching for exceptions whose imports we don't want
        # to take as a hard dep (aiobotocore, aiohttp, botocore aren't
        # guaranteed in lightweight test envs). For each, we additionally
        # require Cal-Adapt's host in the message so an unrelated network
        # error against a different endpoint doesn't get the same
        # generous treatment.
        cls_name = type(exc).__name__
        host_match = "cadcat.s3.amazonaws.com" in msg
        if "ReadTimeout" in cls_name or "TimeoutError" in cls_name:
            return host_match
        if (
            "EndpointConnectionError" in cls_name
            or "ClientConnectorDNSError" in cls_name
            or "ClientConnectorError" in cls_name
        ):
            return host_match
        return False

    def _generate_tmy_with_retry(self, zone: T24ClimateZone, request: EPWGenerationRequest):
        """Call the TMY generator with one retry on transient Zarr/Zstd errors."""
        attempts = self._TMY_RETRIES_ON_ZSTD + 1  # 1 retry -> 2 attempts total
        last_exc: BaseException | None = None
        for attempt_index in range(attempts):
            try:
                # Sample the WRF grid at the true town/site coordinate
                # (wrf_sample_*), decoupled from the TMY3 bias-anchor station
                # in zone.latitude/longitude (issue #48). For sites without a
                # sample_* override these resolve back to the station, so
                # behaviour is unchanged there.
                if request.scenario in BRIDGE_SCENARIOS:
                    return self.bridge_tmy_generator.generate(
                        latitude=zone.wrf_sample_latitude,
                        longitude=zone.wrf_sample_longitude,
                        scenario=request.scenario,
                        horizon_label=request.horizon_label,
                        ensemble_aggregation=request.ensemble_aggregation,
                    )
                return self.tmy_generator.generate(
                    latitude=zone.wrf_sample_latitude,
                    longitude=zone.wrf_sample_longitude,
                    period_start=request.period_start,
                    period_end=request.period_end,
                    ensemble_aggregation=request.ensemble_aggregation,
                )
            except Exception as exc:
                # Broad catch so the heuristic can decide; non-transient
                # exceptions are re-raised immediately on the next line.
                last_exc = exc
                if not self._is_transient_zarr_error(exc):
                    raise
                remaining = attempts - attempt_index - 1
                if remaining == 0:
                    log.warning(
                        "TMY generation failed with transient Cal-Adapt error "
                        "on attempt %d/%d; no retries left: %s",
                        attempt_index + 1,
                        attempts,
                        exc,
                    )
                    raise
                log.warning(
                    "TMY generation failed with transient Cal-Adapt error "
                    "on attempt %d/%d; retrying (%d left): %s",
                    attempt_index + 1,
                    attempts,
                    remaining,
                    exc,
                )
        # Unreachable: the loop either returns or re-raises.
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("retry loop exited without success or exception")

    def _run_one(
        self,
        zone: T24ClimateZone,
        request: EPWGenerationRequest,
    ) -> EPWGenerationResult:
        start = time.monotonic()
        tmy_result = self._generate_tmy_with_retry(zone, request)
        generated_at = datetime.now(tz=UTC)
        self.epw_writer.write(
            tmy_df=tmy_result.aggregated,
            zone=zone,
            request=request,
            simulations_used=tmy_result.simulations_used,
            ensemble_aggregation=tmy_result.aggregation_method,
            output_path=request.output_path,
            generated_at=generated_at,
        )

        per_model_paths: tuple[Path, ...] = ()
        per_model_simulations: tuple[str, ...] = ()
        if request.publish_per_model:
            per_model_paths, per_model_simulations = self._write_per_model_epws(
                zone=zone,
                request=request,
                tmy_result=tmy_result,
                generated_at=generated_at,
            )

        bracket_paths: tuple[Path, ...] = ()
        bracket_percentiles: tuple[int, ...] = ()
        if request.publish_percentile_bracket:
            bracket_paths, bracket_percentiles = self._write_bracket_epws(
                zone=zone,
                request=request,
                tmy_result=tmy_result,
                generated_at=generated_at,
                percentiles_to_write=self._PRIMARY_BRACKET_PERCENTILES,
            )

        overlay_paths: tuple[Path, ...] = ()
        overlay_percentiles: tuple[int, ...] = ()
        if request.publish_overlay_bracket:
            overlay_paths, overlay_percentiles = self._write_bracket_epws(
                zone=zone,
                request=request,
                tmy_result=tmy_result,
                generated_at=generated_at,
                percentiles_to_write=self._OVERLAY_BRACKET_PERCENTILES,
            )

        wall_clock = time.monotonic() - start
        return EPWGenerationResult(
            request=request,
            output_path=request.output_path,
            simulations_used=tmy_result.simulations_used,
            ensemble_aggregation=tmy_result.aggregation_method,
            climakitae_version=self.climakitae_version,
            cal_resilience_version=self.cal_resilience_version,
            generated_at=generated_at.replace(microsecond=0).isoformat(),
            wall_clock_seconds=round(wall_clock, 3),
            file_size_bytes=request.output_path.stat().st_size,
            per_model_paths=per_model_paths,
            per_model_simulations=per_model_simulations,
            bracket_paths=bracket_paths,
            bracket_percentiles=bracket_percentiles,
            overlay_paths=overlay_paths,
            overlay_percentiles=overlay_percentiles,
            # Best-effort record of the WRF cell climakitae selected (issue
            # #48). None until live capture is wired; the metadata CSV carries
            # the columns regardless so a regenerated run records them.
            wrf_cell_latitude=tmy_result.cell_latitude,
            wrf_cell_longitude=tmy_result.cell_longitude,
            wrf_cell_elevation_m=tmy_result.cell_elevation_m,
        )

    def _write_per_model_epws(
        self,
        zone: T24ClimateZone,
        request: EPWGenerationRequest,
        tmy_result,  # TMYResult; avoid circular type import
        generated_at: datetime,
    ) -> tuple[tuple[Path, ...], tuple[str, ...]]:
        """Write one EPW per WRF simulation under ``per_model/`` alongside
        the aggregated headline EPW.

        File names follow the headline EPW's pattern with a per-model
        slug appended: ``cz03_oakland_baseline.epw`` ->
        ``per_model/cz03_oakland_baseline_ec_earth3.epw``. Each per-model
        EPW carries ``simulations_used=(single_id,)`` and
        ``ensemble_aggregation="per_model"`` in COMMENTS 2 so a reviewer
        inspecting the file knows it's a single-model TMY, not an
        ensemble aggregate.

        See ``docs/methods/tmy_methodology.md`` §"What v0.2 may revisit"
        for the methodology context.
        """
        from cal_resilience.weather_library.tmy import simulation_slug

        per_model_dir = request.output_path.parent / "per_model"
        per_model_dir.mkdir(parents=True, exist_ok=True)
        base_stem = request.output_path.stem  # e.g. "cz03_oakland_baseline"

        paths: list[Path] = []
        sims: list[str] = []
        for sim_id, sim_df in tmy_result.per_simulation.items():
            slug = simulation_slug(sim_id)
            path = per_model_dir / f"{base_stem}_{slug}.epw"
            self.epw_writer.write(
                tmy_df=sim_df,
                zone=zone,
                request=request,
                simulations_used=(sim_id,),
                ensemble_aggregation="per_model",
                output_path=path,
                generated_at=generated_at,
            )
            paths.append(path)
            sims.append(sim_id)
        return tuple(paths), tuple(sims)

    # The framework's primary ensemble bracket per
    # docs/methods/ensemble_handling.md decision 1. The median (p50)
    # already lives at the headline output_path, so the bracket
    # sidecars are just the low and high ends.
    _PRIMARY_BRACKET_PERCENTILES: ClassVar[tuple[int, ...]] = (17, 83)
    # The framework's overlay bracket (IPCC AR6 'very likely range') per
    # the same decision. Wider tail; same machinery as the primary
    # bracket, different percentile pair.
    _OVERLAY_BRACKET_PERCENTILES: ClassVar[tuple[int, ...]] = (5, 95)

    def _write_bracket_epws(
        self,
        zone: T24ClimateZone,
        request: EPWGenerationRequest,
        tmy_result,  # TMYResult; avoid circular type import
        generated_at: datetime,
        percentiles_to_write: tuple[int, ...],
    ) -> tuple[tuple[Path, ...], tuple[int, ...]]:
        """Write percentile-bracket EPWs under ``percentiles/`` alongside
        the median headline.

        Used for both the primary 17/83 bracket and the 5/95 overlay --
        the only difference is the ``percentiles_to_write`` tuple. Each
        bracket EPW is computed by aggregating the same per-simulation
        TMYs the median uses, but at the requested percentile instead of
        the median. File names follow the headline pattern with a
        ``_p<NN>`` suffix; each sidecar carries
        ``ensemble_aggregation='p<NN>'`` in COMMENTS 2.

        See ``docs/methods/ensemble_handling.md`` decision 1 for both
        the primary and the overlay percentile conventions.
        """
        from cal_resilience.weather_library.tmy import TMYGenerator

        percentile_dir = request.output_path.parent / "percentiles"
        percentile_dir.mkdir(parents=True, exist_ok=True)
        base_stem = request.output_path.stem

        paths: list[Path] = []
        written_percentiles: list[int] = []
        for percentile in percentiles_to_write:
            method = f"p{percentile}"
            agg_df = TMYGenerator._aggregate(tmy_result.per_simulation, method)
            path = percentile_dir / f"{base_stem}_{method}.epw"
            self.epw_writer.write(
                tmy_df=agg_df,
                zone=zone,
                request=request,
                simulations_used=tmy_result.simulations_used,
                ensemble_aggregation=method,
                output_path=path,
                generated_at=generated_at,
            )
            paths.append(path)
            written_percentiles.append(percentile)
        return tuple(paths), tuple(written_percentiles)

    # ------------------------------------------------------------------
    # Metadata / summary CSVs
    # ------------------------------------------------------------------
    def _write_metadata_csv(
        self,
        results: list[EPWGenerationResult],
        merge: bool = False,
    ) -> Path:
        path = self.output_root / "comparison_metadata.csv"
        self.output_root.mkdir(parents=True, exist_ok=True)
        # Columns split into a per-site location prefix (issue #48: each row
        # documents its ACTUAL site — the WRF *sampling* location plus the
        # separate TMY3 bias-anchor station — resolved per request rather than
        # stamped with the zone reference city) and a per-EPW tail.
        site_header = [
            "zone_id",
            "zone_label",
            "city_slug",
            "city_name",
            # WRF sampling location (where the grid was actually sampled).
            "sample_latitude",
            "sample_longitude",
            "sample_elevation_m",
            # TMY3 bias-anchor station (LOCATION header + HDD/CDD reference).
            "station_name",
            "station_iata",
            "station_latitude",
            "station_longitude",
            "station_elevation_m",
            # WRF grid cell climakitae selected, when captured.
            "wrf_cell_latitude",
            "wrf_cell_longitude",
            "wrf_cell_elevation_m",
        ]
        tail_header = [
            "horizon_label",
            "period_start",
            "period_end",
            "scenario",
            "output_filename",
            "simulations_used",
            "ensemble_aggregation",
            "cal_resilience_version",
            "climakitae_version",
            "generated_at",
            "wall_clock_seconds",
            "file_size_bytes",
        ]

        def _num(value: float | None, prec: int) -> str:
            return f"{value:.{prec}f}" if value is not None else ""

        def _site_prefix(zone: T24ClimateZone, result: EPWGenerationResult) -> list:
            return [
                zone.zone_id,
                zone.zone_label,
                zone.file_slug,
                zone.city_name,
                f"{zone.wrf_sample_latitude:.4f}",
                f"{zone.wrf_sample_longitude:.4f}",
                f"{zone.wrf_sample_elevation_m:.1f}",
                zone.station_name,
                zone.station_iata or "",
                f"{zone.latitude:.4f}",
                f"{zone.longitude:.4f}",
                f"{zone.elevation_m:.1f}",
                _num(result.wrf_cell_latitude, 4),
                _num(result.wrf_cell_longitude, 4),
                _num(result.wrf_cell_elevation_m, 1),
            ]

        rows: list[list] = []
        for result in results:
            request = result.request
            zone = self._resolve_zone_for_request(request)
            prefix = _site_prefix(zone, result)
            rows.append(
                [
                    *prefix,
                    request.horizon_label,
                    request.period_start,
                    request.period_end,
                    request.scenario or "",
                    result.output_path.name,
                    ";".join(result.simulations_used),
                    result.ensemble_aggregation,
                    result.cal_resilience_version,
                    result.climakitae_version,
                    result.generated_at,
                    result.wall_clock_seconds,
                    result.file_size_bytes,
                ]
            )
            # One row per per-model EPW alongside the headline row.
            # Per-model rows reuse the headline's zone / request /
            # version / timestamp metadata; the per-row deltas are
            # the single contributing simulation id, the
            # ``per_model`` aggregation tag, and the per-file size.
            for per_model_path, sim_id in zip(
                result.per_model_paths,
                result.per_model_simulations,
                strict=True,
            ):
                try:
                    per_model_size = per_model_path.stat().st_size
                except FileNotFoundError:
                    per_model_size = 0
                rows.append(
                    [
                        *prefix,
                        request.horizon_label,
                        request.period_start,
                        request.period_end,
                        request.scenario or "",
                        per_model_path.name,
                        sim_id,
                        "per_model",
                        result.cal_resilience_version,
                        result.climakitae_version,
                        result.generated_at,
                        "",  # wall_clock is captured at the aggregate level only
                        per_model_size,
                    ]
                )
            # One row per percentile-bracket EPW. The simulations_used
            # column carries the full contributing ensemble (the
            # bracket aggregation reduced the same per-sim TMYs as
            # the median); the aggregation tag distinguishes the
            # percentile (e.g. "p17", "p83" for the primary bracket
            # or "p5", "p95" for the overlay). Primary and overlay
            # rows share the same shape; iterating both lets the
            # CSV stay flat with one row per percentile EPW.
            bracket_rows = list(
                zip(
                    result.bracket_paths,
                    result.bracket_percentiles,
                    strict=True,
                )
            ) + list(
                zip(
                    result.overlay_paths,
                    result.overlay_percentiles,
                    strict=True,
                )
            )
            for bracket_path, percentile in bracket_rows:
                try:
                    bracket_size = bracket_path.stat().st_size
                except FileNotFoundError:
                    bracket_size = 0
                rows.append(
                    [
                        *prefix,
                        request.horizon_label,
                        request.period_start,
                        request.period_end,
                        request.scenario or "",
                        bracket_path.name,
                        ";".join(result.simulations_used),
                        f"p{percentile}",
                        result.cal_resilience_version,
                        result.climakitae_version,
                        result.generated_at,
                        "",
                        bracket_size,
                    ]
                )
        header = site_header + tail_header
        key_columns = (header.index("scenario"), header.index("output_filename"))
        kept = _write_csv_rows(path, header, rows, key_columns, merge)
        n_per_model = sum(len(r.per_model_paths) for r in results)
        n_bracket = sum(len(r.bracket_paths) + len(r.overlay_paths) for r in results)
        log.info(
            "wrote %s (%d headline + %d per-model + %d bracket rows, %d kept from before)",
            path,
            len(results),
            n_per_model,
            n_bracket,
            kept,
        )
        return path

    def _write_summary_csv(
        self,
        results: list[EPWGenerationResult],
        merge: bool = False,
    ) -> Path:
        """Annual TMY summary stats for QA. Reads each EPW back and aggregates."""
        path = self.output_root / "summary_statistics.csv"
        self.output_root.mkdir(parents=True, exist_ok=True)
        header = [
            "zone_label",
            "city_name",
            "horizon_label",
            "scenario",
            "annual_mean_temp_C",
            "annual_min_temp_C",
            "annual_max_temp_C",
            "annual_mean_rh_pct",
            "annual_mean_wind_speed_ms",
            "annual_total_ghi_Whm2",
        ]
        rows: list[list] = []
        for result in results:
            stats = _epw_annual_stats(result.output_path)
            request = result.request
            zone = self._resolve_zone_for_request(request)
            rows.append(
                [
                    zone.zone_label,
                    zone.city_name,
                    request.horizon_label,
                    request.scenario or "Historical Climate",
                    f"{stats['mean_temp']:.2f}",
                    f"{stats['min_temp']:.2f}",
                    f"{stats['max_temp']:.2f}",
                    f"{stats['mean_rh']:.1f}",
                    f"{stats['mean_wind']:.2f}",
                    f"{stats['total_ghi']:.0f}",
                ]
            )
        _write_csv_rows(path, header, rows, (0, 1, 2, 3), merge)
        log.info("wrote %s (%d rows)", path, len(results))
        return path


def _write_csv_rows(
    path: Path,
    header: list[str],
    rows: list[list],
    key_columns: tuple[int, ...],
    merge: bool,
) -> int:
    """Write ``header`` and ``rows`` to ``path``; return the rows kept from before.

    With ``merge`` (a resume), rows already in ``path`` stay unless this run
    wrote a row with the same key, so a resume that regenerates a few files
    does not drop the rows for the rest. The file is replaced atomically.
    """
    kept: list[list[str]] = []
    if merge and path.exists():
        with path.open(encoding="utf-8", newline="") as f:
            existing = list(csv.reader(f))
        if existing and existing[0] == header:
            new_keys = {tuple(str(row[i]) for i in key_columns) for row in rows}
            kept = [
                row for row in existing[1:] if tuple(row[i] for i in key_columns) not in new_keys
            ]
        else:
            log.warning("%s has a different header; rewriting it with this run's rows only", path)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(kept)
        writer.writerows(rows)
    tmp.replace(path)
    return len(kept)


def _epw_annual_stats(epw_path: Path) -> dict[str, float]:
    """Read an EPW and compute the small fixed set of annual stats.

    Pure-Python; doesn't require pandas. EPW data fields:

    * Field 6  : dry-bulb temperature (°C)
    * Field 8  : relative humidity (%)
    * Field 13 : global horizontal radiation (Wh/m²)
    * Field 21 : wind speed (m/s)
    """
    temps: list[float] = []
    rhs: list[float] = []
    winds: list[float] = []
    ghis: list[float] = []
    with epw_path.open("r", encoding="ascii") as f:
        for _ in range(8):  # skip 8 header lines
            f.readline()
        for line in f:
            parts = line.rstrip("\n").split(",")
            if len(parts) < 22:  # malformed; skip
                continue
            try:
                temps.append(float(parts[6]))
                rhs.append(float(parts[8]))
                ghis.append(float(parts[13]))
                winds.append(float(parts[21]))
            except ValueError:
                continue
    return {
        "mean_temp": _mean(temps),
        "min_temp": min(temps) if temps else float("nan"),
        "max_temp": max(temps) if temps else float("nan"),
        "mean_rh": _mean(rhs),
        "mean_wind": _mean(winds),
        "total_ghi": sum(ghis),
    }


def _mean(xs: list[float]) -> float:
    if not xs:
        return float("nan")
    return sum(xs) / len(xs)
