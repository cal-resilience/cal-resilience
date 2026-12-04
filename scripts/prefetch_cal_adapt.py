#!/usr/bin/env python3
"""Prefetch Cal-Adapt caches for a chosen set of facilities and hazards.

Each worker process handles one facility at a time and fetches all the
required (variable, scenario, year-range) tuples sequentially, so
climakitae's serialised per-simulation S3 reads parallelise at the
process level instead of contending inside one Python interpreter.
After every facility the status file is updated, so a killed run can
be resumed without re-downloading anything that already landed on
disk.

Round 4 extends the prefetch from tasmax-only to the four Pattern A
hazards' full variable set:

* ``extreme_heat`` — tasmax, tasmin (the daily mean for cooling degree days)
* ``extreme_cold`` — tasmin, tasmax
* ``high_wind``    — wspeed
* ``drought``      — pr, tasmin, tasmax (with extended 1961-{end_year}
                     time range for SPEI calibration)

(``wildfire_smoke`` is deferred to v0.2 — see
``docs/methods/wildfire_smoke_data.md``.)

Usage examples::

    # SPI agency banner — primary v0.1 path. Loads the DGS State Property
    # Inventory for the named banner (resolved via agency_groups.yaml)
    # and prefetches every facility in it.
    python scripts/prefetch_cal_adapt.py --portfolio spi --agency CDCR \\
        --hazards all --parallelism 5

    # SPI legal agency string (not a banner — case-insensitive substring
    # match against the raw SPI Agency field).
    python scripts/prefetch_cal_adapt.py --portfolio spi \\
        --agency "Department of Forestry" --hazards all

    # Prototype scope: the five facilities picked in prototype run 001.
    python scripts/prefetch_cal_adapt.py --scope prototype

    # A region (matched against Facility.region).
    python scripts/prefetch_cal_adapt.py --scope region --region "Region 4"

    # The full geocoded portfolio at the default path
    # (data/interim/portfolio_geocoded.parquet), all 4 Pattern A hazards.
    python scripts/prefetch_cal_adapt.py --scope all --hazards all \\
        --parallelism 5 --resume

    # A specific hazard set (here just extreme_heat + drought).
    python scripts/prefetch_cal_adapt.py --scope all --hazards extreme_heat,drought

    # Override the variable list directly (advanced).
    python scripts/prefetch_cal_adapt.py --scope all --variables tasmax,wspeed

    # Legacy: a single bldg_id (kept for backwards compat with prototype 001).
    python scripts/prefetch_cal_adapt.py SITE-07
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import logging
import os
import pathlib
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, as_completed, wait
from typing import Any

import yaml

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("prefetch")

# Default stall window. MUST exceed cal_adapt.DEFAULT_FETCH_TIMEOUT_S -- see
# the invariant note there. Named so the test can assert the relationship
# rather than restate the number.
DEFAULT_STALL_TIMEOUT_S = 3600
STATUS_PATH = pathlib.Path("data/interim/prefetch_status.json")


def _cal_adapt_default_cache_dir() -> pathlib.Path:
    """The cache root the CalAdaptSource will actually write to."""
    from cal_resilience.data_sources.cal_adapt import DEFAULT_CACHE_DIR

    return pathlib.Path(DEFAULT_CACHE_DIR)


@functools.lru_cache(maxsize=1)
def _cache_path_source():
    """A cache-only CalAdaptSource, used purely to resolve paths.

    Constructing it does no network work; it is the single authority on where
    a cell lands on disk.
    """
    from cal_resilience.data_sources.cal_adapt import CalAdaptSource

    return CalAdaptSource(cache_dir=CACHE_DIR)


#: Imported rather than re-declared. This used to be a second copy of the
#: literal, which meant CAL_ADAPT_CACHE_DIR would move the writes but not the
#: stall detector or the --resume check -- the run would look stalled while
#: working, and resume would re-fetch everything. See _cache_path_for_spec.
CACHE_DIR = _cal_adapt_default_cache_dir()
#: The scenario the framework scores against. Everything but --scenario uses it.
DEFAULT_SCENARIO = "ssp3-7.0"

#: Scenarios LOCA2 publishes daily. The weather library ships ssp2-4.5 and
#: ssp5-8.5 as warming-level BRIDGES because Cal-Adapt's WRF only has ssp370 --
#: that limit is WRF's, not LOCA2's, and does not apply here.
AVAILABLE_SCENARIOS = ("ssp2-4.5", "ssp3-7.0", "ssp5-8.5")

HORIZON_SPECS: tuple[tuple[str, str, int, int], ...] = (
    ("baseline", "historical", 1961, 1990),
    ("mid_century", DEFAULT_SCENARIO, 2031, 2060),
    ("end_century", DEFAULT_SCENARIO, 2070, 2099),
)
#: Where the off-grid census lands (#199). Written by the prefetch, read by the
#: assessment, so both agree on which cell a coastal facility is sampled from.
SUBSTITUTES_PATH = pathlib.Path("data/interim/off_grid_substitutes.yaml")

#: The spec probed to decide whether a cell has data at all. Must be one of the
#: specs the run fetches anyway, or the probe is a live fetch per cell.
PROBE_SPEC: tuple[str, str, int, int] = ("tasmax", "historical", 1961, 1990)

# Worker memory model for spec-major dispatch (#17). One unit holds one spec
# for one batch of cells as float64: days x simulations x 8 bytes per cell.
# 51 is the LOCA2-Hybrid simulation count the statewide specs fetch. The 4x
# overhead covers xarray concat, decompression buffers and NetCDF
# serialisation; it reproduces what a 64 GB box did: parallelism 10 on the
# 54/85-year SPEI specs was OOM-killed, parallelism 4 completed.
SIMULATIONS_UPPER_BOUND = 51
WORKER_MEMORY_OVERHEAD = 4.0
DEFAULT_MEMORY_FRACTION = 0.75

SELECTION_PATH = pathlib.Path("data/interim/prototype_facility_selection.json")
GEOCODED_PORTFOLIO_PATH = pathlib.Path("data/interim/portfolio_geocoded.parquet")

# Hazard → required Cal-Adapt variables. Used to build the fetch spec
# from a --hazards flag.
#: Hazard -> the Cal-Adapt variables it reads. MUST cover every variable the
#: hazard actually fetches: anything missing here is not prefetched, so the
#: assessment fetches it LIVE, once per facility, inside the run.
#:
#: wildfire and water_supply_drought were both absent. wildfire pulls `hurs` for
#: vapour-pressure deficit and a validation run made 420 live fetches for it --
#: invisible except as an assessment that is mysteriously slow, and 26,207 of
#: them statewide.
#:
#: tests/test_prefetch_cal_adapt.py asserts this map against what the hazard
#: modules actually reference, so a new variable cannot be added to a hazard
#: without being added here.
HAZARD_VARIABLES: dict[str, tuple[str, ...]] = {
    # tasmin for the daily mean that cooling degree days are counted on.
    "extreme_heat": ("tasmax", "tasmin"),
    "extreme_cold": ("tasmin", "tasmax"),
    "high_wind": ("wspeed",),
    # pr/tasmin/tasmax feed the SPEI pipeline and the SPI companion. The other
    # four are the ASCE Penman-Monteith inputs, added so
    # scripts/diagnose_pm_vs_hargreaves.py can be run at all (#248).
    #
    # WHY THIS MATTERS ENOUGH TO GROW THE CACHE. The framework computes PET by
    # Hargreaves-Samani, which sees only temperature. The statewide run returned
    # drought `high` for all 26,205 scored facilities, and the SPI diagnostic
    # showed the driver is the PET term. Temperature-only PET treats warming as
    # pure evaporative demand; Sheffield/Wood/Roderick (2012) and Milly & Dunne
    # (2016) both found that overstates drying badly against Penman-Monteith,
    # which accounts for humidity rising alongside temperature and for radiation
    # bounding the available energy.
    #
    # LOCA2 publishes every PM input -- rsds, hursmax, hursmin, wspeed -- so this
    # is a fair comparison on identical data, not a change of source. Cost is
    # roughly +40% cache: four more variables on what was a five-variable union.
    # wspeed is already fetched for high_wind, so the true marginal cost is
    # rsds + hursmax.
    "drought": ("pr", "tasmin", "tasmax", "rsds", "hursmin", "hursmax", "wspeed"),
    # Compound fire-weather triggering: temperature, wind, and antecedent
    # precipitation.
    #
    # `hurs` is deliberately NOT here. #224 added it on the belief that wildfire
    # was fetching it live 26,207 times statewide. It is not fetchable at all:
    # the cadcat catalog has ZERO rows for hurs. LOCA2 daily publishes hursmax
    # and hursmin, never a mean. So the VPD path has never worked, and
    # prefetching hurs would spend the run on specs that cannot resolve.
    #
    # hursmin, not hurs: the catalog has ZERO rows for a mean-RH product, and
    # minimum RH is the right fire-weather variable anyway -- VPD peaks when
    # humidity bottoms out. #224 declared `hurs` on a false premise; #227 fixed
    # the hazard and this follows it.
    "wildfire": ("tasmax", "hursmin", "wspeed", "pr"),
    # The future-recharge proxy samples LOCA2 precipitation at the utility's
    # SABL service-area centroid.
    "water_supply_drought": ("pr",),
}
PATTERN_A_HAZARDS: tuple[str, ...] = tuple(HAZARD_VARIABLES.keys())


# --------------------------------------------------------------------------- #
# Worker memory sizing
# --------------------------------------------------------------------------- #
def _spec_cell_bytes(spec: tuple[str, str, str, int, int]) -> float:
    """Projected peak bytes one cell of ``spec`` costs a worker, overhead included."""
    years = spec[4] - spec[3] + 1
    return years * 365.25 * SIMULATIONS_UPPER_BOUND * 8 * WORKER_MEMORY_OVERHEAD


def _physical_memory_bytes() -> int | None:
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        return None


def _spec_batch_sizes(
    specs: list[tuple[str, str, str, int, int]],
    cell_batch: int,
    parallelism: int,
    budget_bytes: float | None,
) -> dict[tuple[str, str, str, int, int], int]:
    """Cells per unit for each spec: ``cell_batch``, lowered so that
    ``parallelism`` workers each holding one unit fit in ``budget_bytes``.

    Raises ValueError, naming the spec, when even one cell per worker does not
    fit -- at startup, rather than hours in when the OOM killer arrives.
    """
    sizes = {}
    for spec in specs:
        size = cell_batch
        if budget_bytes is not None:
            per_cell = _spec_cell_bytes(spec) * parallelism
            size = min(cell_batch, int(budget_bytes // per_cell))
            if size < 1:
                raise ValueError(
                    f"spec {_spec_status_key(*spec)} needs "
                    f"{per_cell / 1e9:.1f} GB for one cell on each of {parallelism} "
                    f"worker(s), over the {budget_bytes / 1e9:.1f} GB memory budget. "
                    "Lower --parallelism or raise --memory-budget-gb."
                )
        sizes[spec] = size
    return sizes


# --------------------------------------------------------------------------- #
# Fetch-spec construction
# --------------------------------------------------------------------------- #
def _build_fetch_specs(
    variables: tuple[str, ...],
    include_drought: bool,
    scenario: str = DEFAULT_SCENARIO,
) -> list[tuple[str, str, str, int, int]]:
    """Return the deduped list of (label, variable, scenario, start_year, end_year).

    The label is a stable identifier used in the status file and in
    progress logs. Standard horizons use the existing labels
    (``baseline``, ``mid_century``, ``end_century``); drought's
    extended ranges use ``drought_hist_1961_2014``,
    ``drought_future_2015_2060``, ``drought_future_2015_2099``.
    """
    specs: list[tuple[str, str, str, int, int]] = []
    seen: set[tuple[str, str, int, int]] = set()

    def _add(label: str, variable: str, scenario: str, start: int, end: int) -> None:
        key = (variable, scenario, start, end)
        if key in seen:
            return
        seen.add(key)
        specs.append((label, variable, scenario, start, end))

    # The historical baseline is scenario-independent; only the projection
    # horizons take the requested scenario. The status key and the cache path
    # both already include the scenario, so two scenarios coexist in one cache
    # without colliding and --resume stays correct across them.
    for variable in variables:
        for label, horizon_scenario, start, end in HORIZON_SPECS:
            _add(
                label,
                variable,
                horizon_scenario if horizon_scenario == "historical" else scenario,
                start,
                end,
            )

    # Drought's SPEI calibration needs an extended historical record
    # (1961 through 2014) for projection horizons, plus a continuous
    # future range starting at 2015. Add those if drought is in scope.
    if include_drought:
        # DERIVED from the drought variable set, not a hardcoded triple. It was
        # ("pr", "tasmin", "tasmax"), which silently stopped covering the set
        # the moment the ASCE Penman-Monteith inputs were added (#248): rsds and
        # hursmax would have been fetched for the three 30-year horizons only,
        # while SPEI needs a CONTINUOUS record -- 1961-2014 and 2015-2099 -- to
        # calibrate against. The PM diagnostic would then have refused to run on
        # a cache that had just cost hours to build.
        # Intersected with the caller's variables, not simply the drought set:
        # the extended ranges must follow what was actually asked for, or
        # _build_fetch_specs(("pr",), include_drought=True) would silently
        # return specs for six variables the caller never mentioned.
        for variable in (v for v in variables if v in set(HAZARD_VARIABLES["drought"])):
            _add("drought_hist_1961_2014", variable, "historical", 1961, 2014)
            _add("drought_future_2015_2060", variable, scenario, 2015, 2060)
            _add("drought_future_2015_2099", variable, scenario, 2015, 2099)

    return specs


# --------------------------------------------------------------------------- #
# Candidate selection
# --------------------------------------------------------------------------- #
def _portfolio_to_rows(portfolio: Any) -> list[dict[str, Any]]:
    """Convert a Portfolio iterable to the row-dict shape the prefetch
    worker pool consumes. Skips ungeocoded facilities so the worker
    never has to defend against None coords."""
    rows: list[dict[str, Any]] = []
    for f in portfolio:
        if not f.has_coordinates:
            continue
        rows.append(
            {
                "bldg_id": f.bldg_id,
                "bldg_name": f.bldg_name,
                "county": f.county,
                # region is populated only by workbook-loaded portfolios;
                # SPI facilities leave it None. Carried through so the
                # --scope region path keeps working where it is set.
                "region": getattr(f, "region", None),
                "latitude": float(f.latitude),  # type: ignore[arg-type]
                "longitude": float(f.longitude),  # type: ignore[arg-type]
            }
        )
    return rows


def _load_geocoded_portfolio(path: pathlib.Path | None = None) -> list[dict[str, Any]]:
    """Load a portfolio from a filesystem path via the shared resolver.

    Default path is the geocoded portfolio cache. An explicit path may
    be a geocoded Parquet OR a user locations file (.csv / .geojson /
    .xlsx) -- the resolver dispatches by extension, so prefetch gains
    user-file support for free alongside the CLI."""
    from cal_resilience.portfolio.resolve import resolve_portfolio

    portfolio = resolve_portfolio(str(path or GEOCODED_PORTFOLIO_PATH))
    return _portfolio_to_rows(portfolio)


def _load_spi_candidates(agency: str) -> list[dict[str, Any]]:
    """Load the DGS State Property Inventory for the named agency
    banner (resolved via config/agency_groups.yaml) or literal SPI
    Agency string, through the shared portfolio resolver. SPI
    structures are pre-geocoded by DGS with confidence=1.0, so no
    geocoding pass is required between SPI load and prefetch."""
    from cal_resilience.portfolio.resolve import resolve_portfolio

    portfolio = resolve_portfolio("spi", agency=agency)
    rows = _portfolio_to_rows(portfolio)
    log.info(
        "loaded %d SPI structures for agency=%r (pre-geocoded)",
        len(rows),
        agency,
    )
    return rows


def _select_candidates(
    scope: str,
    region: str | None,
    portfolio: str | None = None,
    agency: str | None = None,
) -> list[dict[str, Any]]:
    """Resolve the candidate facility list from the CLI args.

    Selection precedence:
    - ``--portfolio spi --agency NAME`` -> SPI live load (primary v0.1
      path). ``--scope`` and ``--region`` are ignored in this mode.
    - ``--portfolio PATH.parquet`` -> load that parquet, then apply
      ``--scope`` (prototype/region/all) for legacy compatibility.
    - No ``--portfolio`` -> default GEOCODED_PORTFOLIO_PATH + scope.
    """
    if portfolio == "spi":
        if not agency:
            raise ValueError("--portfolio spi requires --agency NAME")
        return _load_spi_candidates(agency)

    # Resolve the portfolio path: explicit --portfolio path, or the
    # default geocoded-portfolio cache.
    portfolio_path: pathlib.Path | None = None
    if portfolio:
        portfolio_path = pathlib.Path(portfolio)
        if not portfolio_path.exists():
            raise FileNotFoundError(
                f"--portfolio={portfolio_path} not found; pass 'spi' for the SPI "
                f"live-load path or a real filesystem path to a geocoded parquet."
            )

    if scope == "prototype":
        if not SELECTION_PATH.exists():
            raise FileNotFoundError(
                f"{SELECTION_PATH} not found; run scripts/select_prototype_facilities.py first"
            )
        selection = json.loads(SELECTION_PATH.read_text())
        return list(selection["selections"])
    if scope == "region":
        if not region:
            raise ValueError("--scope region requires --region REGION_NAME")
        rows = _load_geocoded_portfolio(portfolio_path)
        needle = region.strip().lower()
        return [r for r in rows if (r.get("region") or "").strip().lower() == needle]
    if scope == "all":
        return _load_geocoded_portfolio(portfolio_path)
    raise ValueError(f"unknown scope {scope!r}; use prototype, region, or all")


# --------------------------------------------------------------------------- #
# Status tracking
# --------------------------------------------------------------------------- #
def _load_status(path: pathlib.Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("facilities", {})


def _save_status(path: pathlib.Path, facilities: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "facilities": facilities,
            },
            indent=2,
        )
    )


def _spec_status_key(label: str, variable: str, scenario: str, start: int, end: int) -> str:
    """Stable status-file key for a (label, variable, scenario, year-range) spec."""
    return f"{label}|{variable}|{scenario}|{start}_{end}"


def _cache_path_for_spec(
    variable: str,
    scenario: str,
    start: int,
    end: int,
    cell_i: int,
    cell_j: int,
) -> pathlib.Path:
    """The cache path for one (spec, cell), from the source itself.

    This used to re-implement CalAdaptSource.cell_cache_path's layout with a
    "mirror the layout" comment. Two copies of a path convention is a silent
    divergence hazard of the worst kind here: if they ever disagreed,
    --resume would find no file for a cell that is fully cached and re-fetch
    the entire portfolio, presenting as nothing worse than a slow run.
    """
    return _cache_path_source().cell_cache_path(
        variable,
        scenario,
        start,
        end,
        cell_i,
        cell_j,
        timescale="daily",
        downscaling_method="Statistical",
    )


def _already_complete(
    status_entry: dict[str, Any] | None,
    specs: list[tuple[str, str, str, int, int]],
    *,
    lat: float | None = None,
    lon: float | None = None,
) -> bool:
    # Why both checks: the 2026-05-05 wipe_pre_d_cells.py run deleted
    # cache files without clearing prefetch_status.json, so the status
    # file claimed 280 facilities complete that had no .nc on disk.
    # Trusting status alone caused a multi-day cache-miss cascade during
    # run 007b's assessment phase. Verify both.
    if not status_entry:
        return False
    fetched = set(status_entry.get("fetched") or [])
    legacy_horizons = status_entry.get("horizons") or {}
    expected = {_spec_status_key(*spec) for spec in specs}
    in_status = expected.issubset(fetched) or all(
        spec[1] == "tasmax" and (spec[0] in legacy_horizons) for spec in specs
    )
    if not in_status:
        return False
    if lat is None or lon is None:
        return True
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    cell_i, cell_j = snap_to_loca2_cell(lat, lon)
    for _label, variable, scenario, start, end in specs:
        if not _cache_path_for_spec(variable, scenario, start, end, cell_i, cell_j).exists():
            return False
    return True


# --------------------------------------------------------------------------- #
# Stall detection (#158)
# --------------------------------------------------------------------------- #
class PrefetchStalled(RuntimeError):
    """No facility completed within the stall window."""


def _cache_file_count(cache_dir: pathlib.Path = CACHE_DIR) -> int:
    """How many cell-cache files exist. The stall detector's progress signal."""
    try:
        return sum(1 for _ in cache_dir.rglob("*.nc"))
    except OSError:  # pragma: no cover - cache dir may not exist yet
        return 0


def _as_completed_or_stall(
    future_to_meta: dict[Any, dict[str, Any]],
    stall_timeout: int,
    executor: ProcessPoolExecutor,
    progress: Callable[[], int] = _cache_file_count,
) -> Any:
    """Yield futures as they finish, but abort if the run stops making progress.

    **Progress is measured by cache growth, not by unit completion.** That
    distinction is the whole design, and getting it wrong made this detector
    fire on healthy runs twice:

    * A unit of work is one LOCA2 cell = 21 specs, and a single extended-range
      spec (1961-2014 or 2015-2099 across ~70 GCM stores) measured **15 minutes**
      in-region. So a cell legitimately takes hours, and any timeout short
      enough to catch a real wedge is far too short to wait for a cell.
    * The failure actually worth catching looks quite different: three cores
      pinned at 100% for 5h44m with **not one cache file written** (#158). The
      cache either grows or it does not, and that is what to watch.

    So the window resets whenever a new ``.nc`` lands, and only fires when
    nothing has been written for the whole ``stall_timeout`` -- which is also
    what makes the default meaningful, since it now has to exceed one *spec*
    (~15 min worst case) rather than one *cell* (hours).

    ``as_completed(fs, timeout=T)`` cannot express any of this: its timeout runs
    from the moment it is called and covers the whole iteration, so it fires on
    a slow run as readily as a stuck one.

    A wedged worker cannot be cancelled -- ``ProcessPoolExecutor`` has no way to
    interrupt running work -- so recovery means killing the children and letting
    a supervisor restart with ``--resume``, which skips everything already on
    disk. A silent hang becomes a loud, resumable failure.

    ``stall_timeout <= 0`` disables the check.
    """
    if stall_timeout <= 0:
        yield from as_completed(future_to_meta)
        return

    pending = set(future_to_meta)
    last_progress = progress()
    # Poll well inside the window so a cache write is noticed promptly rather
    # than only at the boundary.
    poll = max(1, min(60, stall_timeout // 4))
    idle = 0.0
    while pending:
        done, pending = wait(pending, timeout=poll, return_when=FIRST_COMPLETED)
        current = progress()
        if done or current > last_progress:
            last_progress = current
            idle = 0.0
            yield from done
            continue
        idle += poll
        if idle < stall_timeout:
            continue
        in_flight = [future_to_meta[f]["bldg_id"] for f in pending]
        log.error(
            "STALLED: no cache file written in %ds (%d files on disk, unchanged). "
            "%d unit(s) still in flight: %s",
            stall_timeout,
            current,
            len(in_flight),
            ", ".join(in_flight[:10]) + ("..." if len(in_flight) > 10 else ""),
        )
        _kill_pool(executor)
        raise PrefetchStalled(
            f"no cache file written in {stall_timeout}s; killed {len(in_flight)} "
            f"in-flight unit(s). Re-run with --resume to continue from the cache."
        )


def _kill_pool(executor: ProcessPoolExecutor) -> None:
    """Tear down a pool whose workers are unresponsive.

    ``shutdown(wait=False, cancel_futures=True)`` drops queued work but leaves
    running children alive -- and a wedged worker will not exit on its own, so
    without the explicit kill the interpreter would hang at exit waiting to join
    them. ``_processes`` is private, but there is no public way to reach the
    children, and leaking saturated processes is the worse trade.
    """
    # Snapshot the children BEFORE shutting down: shutdown() sets _processes to
    # None, so reading it afterwards raised
    #   AttributeError: 'NoneType' object has no attribute 'values'
    # (getattr's default never fired -- the attribute existed and held None).
    # That exception escaped _kill_pool, so the kill never happened and the
    # enclosing `with ProcessPoolExecutor(...)` fell through to its own
    # shutdown(wait=True), which then blocked on the very workers the stall
    # detector had just given up on. A 30-minute abort became a 3-hour hang.
    procs = list((getattr(executor, "_processes", None) or {}).values())
    executor.shutdown(wait=False, cancel_futures=True)
    for proc in procs:
        with contextlib.suppress(Exception):
            proc.kill()


# --------------------------------------------------------------------------- #
# Worker diagnostics (#158)
# --------------------------------------------------------------------------- #
def _worker_diagnostics_init(dump_after_s: int, dump_dir: str) -> None:
    """Arm a wedged worker to reveal where it is parked.

    Workers on a cold fetch can stop making progress at 0% CPU with S3
    connections open, and a process parked on a lock cannot be interrogated
    after the fact — the stack has to be captured from inside. Two hooks:

    * ``faulthandler.dump_traceback_later(..., repeat=True)`` dumps **every**
      thread's stack on a timer. That is what distinguishes the candidate
      explanations: a main thread inside ``ThreadPoolExecutor.__exit__`` ->
      ``shutdown`` -> ``join`` means the fan-out in ``_cal_adapt_zarr`` is
      holding the process open waiting on threads that never return, whereas a
      main thread inside fsspec's ``sync()`` means the async-S3 event loop
      never signalled. The fixes differ, so the repro has to say which it is.
    * ``faulthandler.register(SIGUSR1)`` allows dumping a specific worker on
      demand: ``kill -USR1 <pid>``.

    ``exit=False`` throughout — this observes, it never kills the worker.
    Each worker writes its own file so concurrent dumps do not interleave.
    """
    import faulthandler
    import os
    import signal

    path = pathlib.Path(dump_dir) / f"worker_{os.getpid()}.stacks"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Held open for the worker's lifetime: faulthandler writes from a signal
    # handler and cannot reopen the file itself.
    handle = path.open("w", buffering=1)
    _DIAG_FILES.append(handle)
    faulthandler.enable(file=handle, all_threads=True)
    with contextlib.suppress(AttributeError):  # SIGUSR1 is POSIX-only
        faulthandler.register(signal.SIGUSR1, file=handle, all_threads=True, chain=True)
    if dump_after_s > 0:
        faulthandler.dump_traceback_later(dump_after_s, repeat=True, file=handle, exit=False)
    log.info("worker %d diagnostics armed -> %s (dump every %ds)", os.getpid(), path, dump_after_s)


# Keeps the diagnostic file objects alive for the process lifetime; faulthandler
# writes to the raw fd from a signal handler, so a garbage-collected handle
# would leave it writing to a closed descriptor.
_DIAG_FILES: list[Any] = []


# --------------------------------------------------------------------------- #
# Per-facility work (runs inside a worker process)
# --------------------------------------------------------------------------- #
def _prefetch_one(
    bldg_id: str,
    bldg_name: str,
    lat: float,
    lon: float,
    specs: list[tuple[str, str, str, int, int]],
) -> dict[str, Any]:
    # Imports happen inside the worker so each process pays the climakitae
    # startup cost once, independently.
    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.registry import get_source

    load_builtin_data_sources()
    source = get_source("cal_adapt")

    fetches: dict[str, dict[str, Any]] = {}
    overall_t0 = time.perf_counter()
    errors: list[dict[str, Any]] = []
    for label, variable, scenario, start, end in specs:
        t0 = time.perf_counter()
        try:
            da = source.fetch_point_cached(
                variable=variable,
                lat=lat,
                lon=lon,
                scenario=scenario,
                start_year=start,
                end_year=end,
                timescale="daily",
                downscaling_method="Statistical",
            )
            _ = da.values  # force compute so the NetCDF on disk actually holds the data
        except Exception as exc:  # one-spec failure shouldn't abort the whole facility
            # LOG it as well as recording it. This handler used to be silent --
            # the error went into the status JSON and nothing reached the run
            # log -- so a prefetch could spend hours timing out on every spec
            # while the log showed only cheerful "fetch started" lines. It made
            # a whole timing analysis wrong: gaps between fetch starts were read
            # as fetch durations when they were the watchdog firing, and a
            # "max 14.9 min" figure was really the 900 s ceiling.
            log.warning(
                "spec FAILED after %.0fs for %s: %s %s %s %d-%d: %r",
                time.perf_counter() - t0,
                bldg_id,
                label,
                variable,
                scenario,
                start,
                end,
                exc,
            )
            errors.append(
                {
                    "spec": _spec_status_key(label, variable, scenario, start, end),
                    "error": repr(exc),
                }
            )
            continue
        fetches[_spec_status_key(label, variable, scenario, start, end)] = {
            "label": label,
            "variable": variable,
            "scenario": scenario,
            "years": [start, end],
            "elapsed_s": time.perf_counter() - t0,
            "sizes": {k: int(v) for k, v in dict(da.sizes).items()},
        }
    return {
        "bldg_id": bldg_id,
        "bldg_name": bldg_name,
        "latitude": lat,
        "longitude": lon,
        "fetched": sorted(fetches.keys()),
        "fetch_details": fetches,
        "errors": errors,
        "total_elapsed_s": time.perf_counter() - overall_t0,
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


# --------------------------------------------------------------------------- #
# Off-grid substitute resolution (#199)
# --------------------------------------------------------------------------- #
def _resolve_substitutes(
    cell_groups: dict[tuple[int, int], list[dict[str, Any]]],
    out_path: pathlib.Path,
) -> dict[str, tuple[float, float]]:
    """Find off-grid cells, resolve substitutes, and write the census.

    Returns ``{bldg_id: (lat, lon)}`` for facilities that got one.

    **Why this runs in the prefetch and not the assessment.** Both need to agree
    on which cell a coastal facility is sampled from, or the assessment
    cache-misses every spec for a cell nobody warmed and silently falls back to
    live fetches -- the failure mode this project has hit three times (#158,
    #178, #181). Resolving here, writing the answer down, and having the
    assessment read it means the two cannot diverge.

    Call this only AFTER the probe spec is cached, or every probe is a live
    fetch.

    The file is the full census, not just the resolved half: a facility with no
    land cell in range is written with ``substitute: null`` and a reason, so the
    off-grid population is countable rather than inferred from an absence.
    """
    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.registry import get_source

    load_builtin_data_sources()
    source = get_source("cal_adapt")
    variable, scenario, start, end = PROBE_SPEC

    entries: dict[str, dict[str, Any]] = {}
    resolved: dict[str, tuple[float, float]] = {}
    n_off = 0

    for cell, group in cell_groups.items():
        lat = float(group[0]["latitude"])
        lon = float(group[0]["longitude"])
        if source.has_grid_data(
            lat, lon, variable=variable, scenario=scenario, start_year=start, end_year=end
        ):
            continue

        n_off += 1
        near = source.nearest_land_cell(lat, lon, scenario=scenario, start_year=start, end_year=end)
        for fac in group:
            entry: dict[str, Any] = {
                "original_lat": float(fac["latitude"]),
                "original_lon": float(fac["longitude"]),
                "cell": list(cell),
                "bldg_name": fac.get("bldg_name"),
            }
            if near is None:
                entry["substitute"] = None
                entry["reason"] = (
                    "no land cell within the search cap -- the coordinate may be "
                    "wrong (add an override to data/raw/manual_coordinates.yaml) "
                    "or the building may be genuinely offshore"
                )
            else:
                entry["substitute"] = {"lat": near[0], "lon": near[1]}
                entry["displacement_km"] = round(near[2], 3)
                # Explicit, machine-readable provenance. A human editing this
                # file to override a choice should set source: declared, which
                # is what tells a reader the distance needs no justification.
                entry["source"] = "nearest_land_cell"
                entry["reason"] = "nearest land cell within the search cap"
                resolved[str(fac["bldg_id"])] = (near[0], near[1])
            entries[str(fac["bldg_id"])] = entry

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "probe_spec": {
            "variable": variable,
            "scenario": scenario,
            "years": [start, end],
        },
        "facilities": entries,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".partial")
    with tmp.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(payload, fh, sort_keys=True)
    os.replace(tmp, out_path)

    if n_off:
        log.warning(
            "off-grid: %d cell(s) carry no data, covering %d facility/facilities. "
            "%d resolved to a nearby land cell, %d left unresolved. Census: %s",
            n_off,
            len(entries),
            len(resolved),
            len(entries) - len(resolved),
            out_path,
        )
    else:
        log.info("off-grid: none -- every cell in this portfolio carries data")
    return resolved


def _regroup_with_substitutes(
    pending: list[dict[str, Any]], substitutes: dict[str, tuple[float, float]]
) -> dict[tuple[int, int], list[dict[str, Any]]]:
    """Rebuild cell groups with substituted coordinates.

    Two consequences, both wanted: the empty cell is no longer prefetched, and
    the substitute cell is.
    """
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    groups: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for c in pending:
        sub = substitutes.get(str(c["bldg_id"]))
        lat, lon = sub if sub is not None else (float(c["latitude"]), float(c["longitude"]))
        row = dict(c)
        if sub is not None:
            row["latitude"], row["longitude"] = lat, lon
        groups.setdefault(snap_to_loca2_cell(lat, lon), []).append(row)
    return groups


# --------------------------------------------------------------------------- #
# Store-major dispatch (#189)
# --------------------------------------------------------------------------- #
def _prefetch_spec_batch(
    label: str,
    variable: str,
    scenario: str,
    start: int,
    end: int,
    points: list[tuple[float, float]],
) -> dict[str, Any]:
    """Fetch ONE spec for MANY cells, opening each Zarr store once.

    The inverse of :func:`_prefetch_one`, which fetches one cell across all
    specs and therefore reopens every per-GCM store for every cell. See #189:
    statewide that is 2.07M opens against ~1,365 distinct stores, and since the
    payload is a single grid point the runtime is opens, not transfer.

    Writes exactly the same per-cell cache files -- ``fetch_points_cached`` is a
    loop over ``fetch_point_cached`` in everything but how the misses are
    fetched -- so resume, the assessment, and every reader are unaffected.
    """
    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.registry import get_source

    load_builtin_data_sources()
    source = get_source("cal_adapt")

    key = _spec_status_key(label, variable, scenario, start, end)
    t0 = time.perf_counter()
    try:
        source.fetch_points_cached(
            variable=variable,
            points=points,
            scenario=scenario,
            start_year=start,
            end_year=end,
            timescale="daily",
            downscaling_method="Statistical",
        )
    except Exception as exc:
        # Loud, at the point of occurrence. A silent handler here once let a
        # run spend hours timing out on every spec while the log showed only
        # cheerful start lines.
        log.warning(
            "spec batch FAILED after %.0fs: %s over %d cell(s): %r",
            time.perf_counter() - t0,
            key,
            len(points),
            exc,
        )
        return {
            "spec": key,
            "label": label,
            "variable": variable,
            "scenario": scenario,
            "years": [start, end],
            "n_cells": len(points),
            "ok": False,
            "error": repr(exc),
            "elapsed_s": time.perf_counter() - t0,
        }
    return {
        "spec": key,
        "label": label,
        "variable": variable,
        "scenario": scenario,
        "years": [start, end],
        "n_cells": len(points),
        "ok": True,
        "elapsed_s": time.perf_counter() - t0,
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def _run_spec_major(
    *,
    specs: list[tuple[str, str, str, int, int]],
    cell_groups: dict[tuple[int, int], list[dict[str, Any]]],
    status: dict[str, dict[str, Any]],
    status_path: pathlib.Path,
    pool_kwargs: dict[str, Any],
    stall_timeout: int,
    cell_batch: int,
    memory_budget_bytes: float | None = None,
) -> tuple[int, int]:
    """Dispatch one unit of work per (spec, cell-batch). Returns (ok, failed).

    Cell-major asks "for this cell, fetch every spec", which reopens all ~65
    per-GCM stores once per cell. Spec-major asks "for this spec, fetch every
    cell", which opens each store once and selects the whole batch from it.
    Same cache files either way; only the loop order differs.

    Batching bounds peak memory: a worker holds one batch of one spec, about
    ``years x 365.25 x 51 simulations x 8 bytes`` per cell before overhead
    (~2.5 GB bare for 200 cells of an 85-year spec). With a
    ``memory_budget_bytes``, each spec's batch is lowered from ``cell_batch``
    so that every worker holding one unit fits the budget (#17).
    """
    cells = list(cell_groups)
    reps = {
        cell: (float(group[0]["latitude"]), float(group[0]["longitude"]))
        for cell, group in cell_groups.items()
    }
    parallelism = int(pool_kwargs.get("max_workers") or 1)
    sizes = _spec_batch_sizes(specs, cell_batch, parallelism, memory_budget_bytes)
    units = [
        (spec, cells[i : i + sizes[spec]])
        for spec in specs
        for i in range(0, len(cells), sizes[spec])
    ]
    for spec in specs:
        if sizes[spec] < cell_batch:
            log.info(
                "memory budget: %s batched at %d cell(s), not %d (%.1f GB/worker projected)",
                _spec_status_key(*spec),
                sizes[spec],
                cell_batch,
                _spec_cell_bytes(spec) * sizes[spec] / 1e9,
            )

    # Per-cell record of which specs are on disk. The status file is derived
    # from this rather than tracked directly, because in spec-major order a
    # cell becomes complete gradually -- one spec at a time, across units.
    done: dict[tuple[int, int], set[str]] = {cell: set() for cell in cells}
    n_specs = len(specs)

    def _flush() -> None:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        for cell, keys in done.items():
            if not keys:
                continue
            for fac in cell_groups[cell]:
                status[fac["bldg_id"]] = {
                    "bldg_id": fac["bldg_id"],
                    "bldg_name": fac["bldg_name"],
                    "latitude": fac["latitude"],
                    "longitude": fac["longitude"],
                    "fetched": sorted(keys),
                    "dispatch": "spec-major",
                    "completed_at": stamp,
                }
        _save_status(status_path, status)

    log.info(
        "store-major dispatch: %d spec(s) in cell-batches of <=%d = %d units "
        "over %d cells (cell-major would be %d units)",
        n_specs,
        cell_batch,
        len(units),
        len(cells),
        len(cells),
    )

    ok = 0
    failed = 0
    t_start = time.perf_counter()
    with ProcessPoolExecutor(**pool_kwargs) as ex:
        future_to_unit = {
            ex.submit(
                _prefetch_spec_batch,
                spec[0],
                spec[1],
                spec[2],
                spec[3],
                spec[4],
                [reps[cell] for cell in batch],
            ): (spec, batch)
            for spec, batch in units
        }
        for fut in _as_completed_or_stall(future_to_unit, stall_timeout, ex):
            spec, batch = future_to_unit[fut]
            key = _spec_status_key(*spec)
            try:
                result = fut.result()
            except Exception as exc:  # one unit failing must not sink the pool
                log.error(
                    "prefetch unit failed: %s over %d cell(s): %r "
                    "(those cells stay pending for the next --resume)",
                    key,
                    len(batch),
                    exc,
                )
                failed += 1
                continue
            if not result.get("ok"):
                failed += 1
                continue

            for cell in batch:
                done[cell].add(key)
            _flush()
            ok += 1
            elapsed = time.perf_counter() - t_start
            remaining = (elapsed / ok) * (len(units) - ok)
            complete_cells = sum(1 for keys in done.values() if len(keys) >= n_specs)
            log.info(
                "unit %d/%d complete: %s over %d cells in %s "
                "(%d/%d cells now fully cached) — elapsed %s, est remaining %s",
                ok,
                len(units),
                key,
                len(batch),
                _fmt_duration(result["elapsed_s"]),
                complete_cells,
                len(cells),
                _fmt_duration(elapsed),
                _fmt_duration(remaining),
            )

    _flush()
    return ok, failed


# --------------------------------------------------------------------------- #
# Progress formatting
# --------------------------------------------------------------------------- #
def _fmt_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


# --------------------------------------------------------------------------- #
# Main orchestration
# --------------------------------------------------------------------------- #
def _legacy_single(bldg_id: str, specs: list[tuple[str, str, str, int, int]]) -> None:
    """Legacy single-facility mode (prototype-001 compatibility)."""
    selection = json.loads(SELECTION_PATH.read_text())
    facility = next(s for s in selection["selections"] if s["bldg_id"] == bldg_id)
    lat = float(facility["latitude"])
    lon = float(facility["longitude"])
    log.info(
        "prefetching for %s (%s) @ (%.4f, %.4f); %d specs",
        facility["bldg_id"],
        facility["bldg_name"],
        lat,
        lon,
        len(specs),
    )
    result = _prefetch_one(facility["bldg_id"], facility["bldg_name"], lat, lon, specs)
    for spec_key, info in result["fetch_details"].items():
        log.info(
            "fetched %s in %.1fs, sizes=%s",
            spec_key,
            info["elapsed_s"],
            info["sizes"],
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "bldg_id",
        nargs="?",
        help="Single facility bldg_id (legacy shorthand; prefer --scope).",
    )
    parser.add_argument(
        "--portfolio",
        help=(
            "Portfolio source. 'spi' loads the DGS State Property Inventory "
            "for the agency named by --agency (primary path; pre-geocoded). "
            "A filesystem path loads that geocoded parquet directly and applies "
            "--scope/--region to it. Omitted: default at "
            f"{GEOCODED_PORTFOLIO_PATH}."
        ),
    )
    parser.add_argument(
        "--agency",
        help=(
            "SPI agency banner name (CDCR, DSH, CSU, UC, Caltrans, Parks, "
            "Forestry, ...) or literal SPI Agency string. Required when "
            "--portfolio spi. Banner names resolve via config/agency_groups.yaml."
        ),
    )
    parser.add_argument(
        "--scope",
        choices=("prototype", "region", "all"),
        help=(
            "Candidate selection for the file-path portfolio. 'prototype' uses "
            "the five facilities in data/interim/prototype_facility_selection.json. "
            "'region' filters by region (--region NAME). 'all' takes every "
            "geocoded facility. Ignored when --portfolio spi --agency NAME is "
            "supplied; SPI mode loads every facility in the agency."
        ),
    )
    parser.add_argument("--region", help="Region name, required when --scope region.")
    parser.add_argument(
        "--hazards",
        help=(
            "Comma-separated hazard ids whose Cal-Adapt variables should be "
            "prefetched, or 'all' for every Pattern A hazard "
            f"({', '.join(PATTERN_A_HAZARDS)}). Default: not set (prefetch only "
            "tasmax — the legacy single-variable behaviour for prototype runs)."
        ),
    )
    parser.add_argument(
        "--variables",
        help=(
            "Comma-separated Cal-Adapt variable ids to fetch directly "
            "(advanced; bypasses --hazards mapping). Default: tasmax. "
            "Recognised: tasmax, tasmin, pr, wspeed."
        ),
    )
    parser.add_argument(
        "--parallelism",
        "-j",
        type=int,
        default=5,
        help="Max number of worker processes. Default 5 — higher values "
        "slow each individual fetch because climakitae serialises S3 reads.",
    )
    parser.add_argument(
        "--substitutes-path",
        type=pathlib.Path,
        default=SUBSTITUTES_PATH,
        help=f"Where the off-grid census is written (default {SUBSTITUTES_PATH}). "
        "The assessment reads this so both agree which cell a coastal facility is "
        "sampled from; without it the assessment re-searches live and cache-misses "
        "every spec for the substitute (#199).",
    )
    parser.add_argument(
        "--resolve-substitutes-only",
        action="store_true",
        help="Rebuild the off-grid census and exit, fetching nothing. Use after "
        "editing the census by hand, changing the search cap, or upgrading a "
        "version that changed how substitutes are recorded. Without this the "
        "census can only be refreshed by a cold prefetch, because the normal "
        "run returns early when every candidate is already cached and phase 0 "
        "never executes. Probes read the cell cache, so this is a local pass "
        "over distinct cells rather than a fetch -- seconds to minutes.",
    )
    parser.add_argument(
        "--no-substitutes",
        action="store_true",
        help="Skip off-grid detection entirely. The prefetch then warms the "
        "facility's own (empty) cell and not its substitute, so the assessment "
        "will live-fetch. Present for reproducing a pre-#199 run.",
    )
    parser.add_argument(
        "--dispatch",
        choices=("spec", "cell"),
        default="spec",
        help="Loop order (#189). 'spec' (default) fetches one spec for many "
        "cells at a time, opening each Zarr store once; 'cell' is the legacy "
        "order, one cell across all specs, which reopens every per-GCM store "
        "for every cell. Statewide that was 2.07M opens against ~1,365 distinct "
        "stores. Both write identical per-cell cache files. Use 'cell' only to "
        "reproduce a legacy run or with the climakitae backend, which has no "
        "multi-point entry point and gains nothing from 'spec'.",
    )
    parser.add_argument(
        "--cell-batch",
        type=int,
        default=200,
        metavar="N",
        help="Maximum cells per unit of work under --dispatch spec (default 200). "
        "Each spec's batch is lowered automatically to fit --memory-budget-gb: "
        "a cell costs years x 365.25 x 51 simulations x 8 bytes before overhead "
        "(~12.7 MB bare for an 85-year spec). Read time is near-flat in N.",
    )
    parser.add_argument(
        "--memory-budget-gb",
        type=float,
        default=None,
        metavar="GB",
        help="Memory the prefetch workers may use together under --dispatch spec. "
        f"Default: {DEFAULT_MEMORY_FRACTION * 100:.0f}%% of physical RAM. Batches shrink to fit; "
        "the run refuses to start if one cell per worker does not fit.",
    )
    parser.add_argument(
        "--stall-timeout",
        type=int,
        default=DEFAULT_STALL_TIMEOUT_S,
        metavar="SECONDS",
        help="Abort if no cache file is written within SECONDS (default 3600). "
        "A wedged worker cannot be cancelled, so the pool is killed and the run "
        "exits non-zero -- re-run with --resume to continue from the cache. Must "
        "EXCEED CAL_ADAPT_FETCH_TIMEOUT: one in-flight fetch legitimately writes "
        "nothing until it returns, so a shorter window fires on a healthy run. "
        "0 disables the check (#158).",
    )
    parser.add_argument(
        "--diagnose-wedge",
        type=int,
        default=0,
        metavar="SECONDS",
        help="Diagnostic for #158. Arm each worker with faulthandler so it dumps "
        "all thread stacks every SECONDS, plus a SIGUSR1 handler for on-demand "
        "dumps (kill -USR1 <worker-pid>). Dumps land in --diagnose-dir, one file "
        "per worker. 0 (default) disables. Observation only — never kills a worker.",
    )
    parser.add_argument(
        "--diagnose-dir",
        type=pathlib.Path,
        default=pathlib.Path("reports/wedge_diagnostics"),
        help="Where --diagnose-wedge writes per-worker stack dumps.",
    )
    parser.add_argument(
        "--status-path",
        type=pathlib.Path,
        default=STATUS_PATH,
        help=f"Status-file path (default {STATUS_PATH}). Supports resume: "
        "facilities already marked complete are skipped.",
    )
    parser.add_argument(
        "--scenario",
        choices=AVAILABLE_SCENARIOS,
        default=DEFAULT_SCENARIO,
        help=f"SSP for the PROJECTION horizons (default {DEFAULT_SCENARIO}). The "
        "historical baseline is scenario-independent and is fetched regardless. "
        "Cache paths and status keys both include the scenario, so scenarios "
        "coexist in one cache and --resume stays correct across them. Needed for "
        "the projected-ETo library (#257), which ships all three as real runs "
        "rather than the weather library's warming-level bridges.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore the status file and re-process every candidate. The "
        "cache still prevents re-downloads of horizons already on disk.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Synonym for the default behaviour (resume from the status "
        "file). Present so the runbook's documented form works literally.",
    )
    args = parser.parse_args()

    # --resume is the default and a no-op alias; --force overrides it.
    if args.bldg_id and args.scope:
        parser.error("provide either a positional bldg_id or --scope, not both")
    if args.bldg_id and args.portfolio:
        parser.error("--portfolio is incompatible with the positional bldg_id shorthand")
    if args.portfolio == "spi" and not args.agency:
        parser.error("--portfolio spi requires --agency NAME")
    if args.agency and args.portfolio is None:
        # Auto-promote to SPI when only --agency is given, matching the
        # `cal-resilience assess` CLI default per proposal 0005 v2.
        args.portfolio = "spi"
    elif args.agency and args.portfolio != "spi":
        parser.error("--agency is only valid with --portfolio spi")

    # Resolve the variable set from --hazards / --variables.
    if args.hazards and args.variables:
        parser.error("provide either --hazards or --variables, not both")
    include_drought = False
    if args.hazards:
        if args.hazards.strip().lower() == "all":
            haz_list = list(PATTERN_A_HAZARDS)
        else:
            haz_list = [h.strip() for h in args.hazards.split(",") if h.strip()]
            unknown = [h for h in haz_list if h not in HAZARD_VARIABLES]
            if unknown:
                parser.error(
                    f"unknown hazard(s) {unknown!r}; recognised: {sorted(HAZARD_VARIABLES)}"
                )
        var_set: list[str] = []
        for h in haz_list:
            for v in HAZARD_VARIABLES[h]:
                if v not in var_set:
                    var_set.append(v)
        include_drought = "drought" in haz_list
        variables = tuple(var_set)
    elif args.variables:
        variables = tuple(v.strip() for v in args.variables.split(",") if v.strip())
    else:
        variables = ("tasmax",)

    specs = _build_fetch_specs(
        variables, include_drought=include_drought, scenario=args.scenario
    )
    log.info(
        "fetch plan: %d specs across %d variable(s) %s%s",
        len(specs),
        len(variables),
        variables,
        " (+ drought extended SPEI calibration ranges)" if include_drought else "",
    )

    if args.bldg_id:
        _legacy_single(args.bldg_id, specs)
        return

    # SPI mode short-circuits the scope-required check: --portfolio spi
    # --agency NAME is sufficient on its own.
    if args.portfolio == "spi":
        candidates = _select_candidates(
            scope="all",  # ignored by SPI branch; placeholder satisfies signature
            region=None,
            portfolio="spi",
            agency=args.agency,
        )
        if not candidates:
            log.warning("no SPI candidates matched agency=%r", args.agency)
            return
    else:
        if not args.scope:
            parser.error("one of --scope, bldg_id, or '--portfolio spi --agency NAME' is required")
        candidates = _select_candidates(
            scope=args.scope,
            region=args.region,
            portfolio=args.portfolio,
            agency=None,
        )
        if not candidates:
            log.warning(
                "no candidates matched scope=%s region=%r portfolio=%r",
                args.scope,
                args.region,
                args.portfolio,
            )
            return

    status = {} if args.force else _load_status(args.status_path)
    pending = [
        c
        for c in candidates
        if not _already_complete(
            status.get(c["bldg_id"]),
            specs,
            lat=float(c["latitude"]),
            lon=float(c["longitude"]),
        )
    ]
    skipped = len(candidates) - len(pending)
    # Cache key collapsing: many facilities share a LOCA2 cell
    # (downtown LA, downtown SF, downtown Sacramento). Two facilities in
    # the same cell trigger only one Cal-Adapt fetch — the cell-level
    # cache is the v2 layout introduced in scripts/migrate_cache_v2.py.
    # Surface that reduction in the progress log so a portfolio operator
    # can predict the prefetch wall-clock without diving into the code.
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    # Dispatch ONE unit of work per cell, not per facility. The cache is keyed
    # on the cell, so every facility in a cell fetches byte-identical data --
    # but the cache is only written once a fetch COMPLETES, so concurrent
    # workers holding different facilities in the same cell all miss, all fetch,
    # and all write the same bytes. Observed on a DSH validation run: 680
    # candidates over 6 cells at parallelism 3 spent 4 h and finished 2 of 18
    # points, having issued 137 fetches for ~42 points-worth of work.
    #
    # This block used to compute the collapse ratio purely to LOG it (99% for
    # that run) while still submitting all 680 futures. Now the collapse is
    # real: one representative facility per cell is fetched, and every other
    # facility in that cell is marked complete from the same result.
    cell_groups: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for c in pending:
        key = snap_to_loca2_cell(float(c["latitude"]), float(c["longitude"]))
        cell_groups.setdefault(key, []).append(c)
    representatives = [group[0] for group in cell_groups.values()]
    n_unique_cells = len(cell_groups)
    n_collapsed = len(pending) - n_unique_cells
    pct = (n_collapsed / len(pending) * 100.0) if pending else 0.0
    # Compact scope summary that works for both modes.
    if args.portfolio == "spi":
        scope_label = f"spi[{args.agency}]"
    else:
        scope_label = args.scope or "(none)"
    log.info(
        "scope=%s candidates=%d resuming=%d skipped_complete=%d "
        "unique_loca2_cells=%d collapsed=%d (%.0f%%) parallelism=%d",
        scope_label,
        len(candidates),
        len(pending),
        skipped,
        n_unique_cells,
        n_collapsed,
        pct,
        args.parallelism,
    )
    if args.resolve_substitutes_only:
        # Deliberately over ALL candidates, not `pending`. A warm cache leaves
        # nothing pending, which is precisely when someone needs to rebuild the
        # census -- grouping by `pending` here would probe an empty set and
        # write an empty file, which is worse than not running at all.
        from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell as _snap

        all_groups: dict[tuple[int, int], list[dict[str, Any]]] = {}
        for c in candidates:
            all_groups.setdefault(_snap(float(c["latitude"]), float(c["longitude"])), []).append(c)
        log.info(
            "resolve-substitutes-only: probing %d distinct cell(s) across %d "
            "candidate(s); nothing will be fetched",
            len(all_groups),
            len(candidates),
        )
        subs = _resolve_substitutes(all_groups, args.substitutes_path)
        log.info("wrote %s (%d substitute(s) resolved)", args.substitutes_path, len(subs))
        return

    if not pending:
        log.info("nothing to do; every candidate already has a complete cache entry")
        return

    completed = 0
    failed = 0
    total = len(representatives)
    t_start = time.perf_counter()

    # The two guards must not fight. A single in-flight fetch writes no cache
    # file until it returns, so a stall window shorter than one fetch budget
    # fires on a perfectly healthy run -- which is exactly what happened when
    # the fetch budget was 900 s and the stall window 1800 s and fetches were
    # silently hitting the ceiling.
    from cal_resilience.data_sources.cal_adapt import DEFAULT_FETCH_TIMEOUT_S

    if 0 < args.stall_timeout <= DEFAULT_FETCH_TIMEOUT_S:
        log.warning(
            "--stall-timeout %ds is not greater than the per-fetch budget %ds "
            "(CAL_ADAPT_FETCH_TIMEOUT). A single slow fetch will trip the stall "
            "detector on a healthy run. Raising the stall window to %ds.",
            args.stall_timeout,
            DEFAULT_FETCH_TIMEOUT_S,
            DEFAULT_FETCH_TIMEOUT_S * 2,
        )
        args.stall_timeout = DEFAULT_FETCH_TIMEOUT_S * 2

    pool_kwargs: dict[str, Any] = {"max_workers": args.parallelism}
    memory_budget = (
        args.memory_budget_gb * 1e9
        if args.memory_budget_gb is not None
        else (
            None
            if (ram := _physical_memory_bytes()) is None
            else ram * DEFAULT_MEMORY_FRACTION
        )
    )
    if args.dispatch == "spec":
        if memory_budget is None:
            log.warning("physical RAM unknown and no --memory-budget-gb: batches are not sized")
        try:
            _spec_batch_sizes(specs, max(1, args.cell_batch), args.parallelism, memory_budget)
        except ValueError as exc:
            log.error("refusing to start: %s", exc)
            raise SystemExit(2) from exc
    if args.diagnose_wedge > 0:
        pool_kwargs["initializer"] = _worker_diagnostics_init
        pool_kwargs["initargs"] = (args.diagnose_wedge, str(args.diagnose_dir))
        log.info(
            "wedge diagnostics ON: each worker dumps all thread stacks every %ds to %s",
            args.diagnose_wedge,
            args.diagnose_dir,
        )

    if args.dispatch == "spec":
        # Phase 0: cache the probe spec, then resolve off-grid substitutes, then
        # regroup so the substitute cells are what the full run warms (#199).
        #
        # The ordering is the sharp edge. Probing before the spec is cached
        # makes every probe a live fetch -- unbounded on a cold statewide run,
        # and invisible until the wall-clock comes out wrong.
        probe = [sp for sp in specs if (sp[1], sp[2], sp[3], sp[4]) == PROBE_SPEC]
        if probe and not args.no_substitutes:
            log.info(
                "phase 0: caching the probe spec (%s %s %d-%d) over %d cell(s) "
                "so off-grid detection reads the cache rather than the network",
                *PROBE_SPEC,
                n_unique_cells,
            )
            _run_spec_major(
                specs=probe,
                cell_groups=cell_groups,
                status=status,
                status_path=args.status_path,
                pool_kwargs=pool_kwargs,
                stall_timeout=args.stall_timeout,
                cell_batch=max(1, args.cell_batch),
                memory_budget_bytes=memory_budget,
            )
            subs = _resolve_substitutes(cell_groups, args.substitutes_path)
            if subs:
                cell_groups = _regroup_with_substitutes(pending, subs)
                log.info(
                    "regrouped after substitution: %d -> %d unique cell(s)",
                    n_unique_cells,
                    len(cell_groups),
                )
                n_unique_cells = len(cell_groups)
        elif not probe:
            log.warning(
                "probe spec %s is not in this run's fetch plan, so off-grid "
                "detection is skipped. The assessment will fall back to a live "
                "search for any off-grid facility (#199).",
                PROBE_SPEC,
            )

        # The full pass. Cells already warmed in phase 0 are cache hits.
        ok, failed = _run_spec_major(
            specs=specs,
            cell_groups=cell_groups,
            status=status,
            status_path=args.status_path,
            pool_kwargs=pool_kwargs,
            stall_timeout=args.stall_timeout,
            cell_batch=max(1, args.cell_batch),
            memory_budget_bytes=memory_budget,
        )
        elapsed_total = _fmt_duration(time.perf_counter() - t_start)
        if failed:
            log.error(
                "prefetch run done: %d units cached, %d FAILED, in %s. "
                "Re-run with --resume to retry the failures.",
                ok,
                failed,
                elapsed_total,
            )
        else:
            log.info(
                "prefetch run done: %d units over %d cells cached in %s",
                ok,
                n_unique_cells,
                elapsed_total,
            )
        if failed and ok == 0:
            raise PrefetchStalled(
                f"all {failed} unit(s) failed; nothing was cached. See the errors "
                f"above. Re-run with --resume once the cause is addressed."
            )
        return

    with ProcessPoolExecutor(**pool_kwargs) as ex:
        future_to_meta = {
            ex.submit(
                _prefetch_one,
                c["bldg_id"],
                c["bldg_name"],
                float(c["latitude"]),
                float(c["longitude"]),
                specs,
            ): c
            for c in representatives
        }
        for fut in _as_completed_or_stall(future_to_meta, args.stall_timeout, ex):
            meta = future_to_meta[fut]
            try:
                result = fut.result()
            except Exception as exc:  # one worker failing must not sink the pool
                log.error(
                    "prefetch failed for cell rep %s: %r (siblings in that cell "
                    "stay pending for the next --resume)",
                    meta["bldg_id"],
                    exc,
                )
                status[meta["bldg_id"]] = {
                    "bldg_id": meta["bldg_id"],
                    "bldg_name": meta["bldg_name"],
                    "error": repr(exc),
                }
                _save_status(args.status_path, status)
                failed += 1
                continue

            status[result["bldg_id"]] = result
            # The cache is cell-keyed, so this result covers every other
            # facility in the same cell. Mark them complete from it rather than
            # re-fetching identical bytes -- that redundancy is what made a
            # 6-cell run take hours.
            cell_key = snap_to_loca2_cell(float(meta["latitude"]), float(meta["longitude"]))
            shared = 0
            for sibling in cell_groups.get(cell_key, []):
                if sibling["bldg_id"] == result["bldg_id"]:
                    continue
                status[sibling["bldg_id"]] = {
                    **result,
                    "bldg_id": sibling["bldg_id"],
                    "bldg_name": sibling["bldg_name"],
                    "shared_cell_with": result["bldg_id"],
                }
                shared += 1
            _save_status(args.status_path, status)
            completed += 1
            elapsed = time.perf_counter() - t_start
            per_cell = elapsed / completed
            remaining = per_cell * (total - completed)
            log.info(
                "cell %d/%d complete: %s (%s)%s — elapsed %s, est remaining %s",
                completed,
                total,
                result["bldg_id"],
                result["bldg_name"],
                f", +{shared} facilities in the same cell" if shared else "",
                _fmt_duration(elapsed),
                _fmt_duration(remaining),
            )

    # Report failures as failures. This counter used to be incremented in the
    # error branch too, so a run where every cell died of BrokenProcessPool
    # still signed off with "4/4 completed" -- and the assessment then silently
    # re-fetched everything live, turning a 30-minute step into 5.5 hours.
    elapsed_total = _fmt_duration(time.perf_counter() - t_start)
    if failed:
        log.error(
            "prefetch run done: %d/%d cells cached, %d FAILED, in %s. "
            "Re-run with --resume to retry the failures.",
            completed,
            total,
            failed,
            elapsed_total,
        )
    else:
        log.info("prefetch run done: %d/%d cells cached in %s", completed, total, elapsed_total)

    if failed and completed == 0:
        # Nothing landed. Downstream will re-fetch live and look merely slow,
        # so make it a hard failure here instead.
        raise PrefetchStalled(
            f"all {failed} cell(s) failed; nothing was cached. See the errors "
            f"above. Re-run with --resume once the cause is addressed."
        )


if __name__ == "__main__":
    try:
        main()
    except PrefetchStalled as exc:
        # Exit non-zero so a supervisor (run_chained_prefetch.sh, the EC2
        # runner, systemd) restarts with --resume rather than treating a wedged
        # run as a successful one.
        log.error("%s", exc)
        raise SystemExit(2) from exc
