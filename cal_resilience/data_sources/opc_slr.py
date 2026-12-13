"""California Ocean Protection Council Sea-Level Rise adapter.

Combines two inputs:

1. **OPC 2024 SLR projections** (``config/opc_slr_projections.yaml``) — a
   table of projected sea-level rise in feet above year-2000 mean sea
   level, by decade and scenario.
2. **A digital elevation model** (USGS 3DEP 1-arcsec / NED or user-supplied
   GeoTIFF) — ground elevation at the facility point, in feet.

``is_exposed(lat, lon, year, scenario)`` returns True iff the facility's
ground elevation is below the projected MSL for that year and scenario.
This is a deliberate simplification: real flood exposure depends on storm
surge, wave runup, tidal range, and topographic connectivity to the
ocean. For a portfolio-scale screening (Arup Class 1) the elevation
comparison is the appropriate first-order check; site-specific Class 2/3
studies go further.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal

import numpy as np
import yaml

from cal_resilience.config import DEFAULT_CONFIG_DIR
from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

ScenarioName = Literal["low", "intermediate_low", "intermediate", "intermediate_high", "high"]

DEFAULT_PROJECTIONS_PATH = DEFAULT_CONFIG_DIR / "opc_slr_projections.yaml"
# Not where scripts/build_portfolio_dem.py writes (portfolio_dem.vrt): the
# builder prints the CAL_RESILIENCE_DEM_PATH line to export. The default is left
# as is so existing runs keep reading the same file; describe() records the
# source actually used either way (#83).
DEFAULT_DEM_PATH = Path("data/interim/dem/portfolio_dem.tif")
DEFAULT_EPQS_CACHE_PATH = Path("data/interim/elevations/epqs_cache.json")

# Sentinel so ``dem_path=None`` (explicitly disable the DEM) is distinguishable
# from ``dem_path`` not being passed (use the env override, then the default).
_DEM_PATH_UNSET: object = object()


def _resolve_dem_path(dem_path: object) -> Path | None:
    """Resolve the DEM path: an explicit argument wins (including ``None`` to
    force the EPQS fallback); otherwise the ``CAL_RESILIENCE_DEM_PATH`` env var;
    otherwise :data:`DEFAULT_DEM_PATH`. Mirrors ``CAL_RESILIENCE_DETAILS_DIR``."""
    if dem_path is not _DEM_PATH_UNSET:
        return Path(dem_path) if dem_path is not None else None  # type: ignore[arg-type]
    env = os.environ.get("CAL_RESILIENCE_DEM_PATH")
    return Path(env) if env else DEFAULT_DEM_PATH


EPQS_URL_TEMPLATE = "https://epqs.nationalmap.gov/v1/json?x={lon}&y={lat}&units=Feet&wkid=4326"

# EPQS returns a large-magnitude negative sentinel (e.g. -1,000,000) for
# points outside DEM coverage (right at the coastline / on a pier / offshore).
# Any real elevation is far above this floor (Death Valley is ~-282 ft), so a
# value at/below it is a no-data marker, not "far below sea level".
EPQS_NODATA_FLOOR_FT = -100_000.0

#: EPQS is a live federal service and its per-request failures are dominated by
#: transient timeouts, not by bad points: a 420-facility run lost 29 lookups
#: (~7%), and every one of those points succeeded on a later attempt. A single
#: attempt therefore under-reports coverage rather than reporting a real gap —
#: at statewide scale ~1,800 facilities would silently lose sea_level_rise. The
#: retry is what makes a reported failure mean "this point cannot be resolved".
EPQS_MAX_ATTEMPTS = 4
EPQS_BACKOFF_SECONDS = 2.0
EPQS_TIMEOUT_SECONDS = 30


def epqs_cache_key(lat: float, lon: float) -> str:
    """The EPQS cache key for a point: ~1 m precision, well below any
    portfolio-screening relevance.

    Exposed so the prefetch and the assessment cannot disagree about what is
    already cached. Two independent spellings of this format would produce a
    cache that looks warm and misses on every read.
    """
    return f"{float(lat):.5f},{float(lon):.5f}"


@dataclass
class ElevationWarmReport:
    """Outcome of a :meth:`OpcSlrSource.warm_elevation_cache` pass.

    ``requested`` counts points offered; ``distinct`` counts them after
    deduplication on the cache key. The two differ whenever facilities share a
    coordinate — common in this data, where a campus is many buildings at one
    address — and conflating the difference with ``already_cached`` would
    report cache hits against a cache file that does not exist yet.

    ``failures`` maps cache key to the last error, so an unresolved point is
    *named* rather than inferred from a count mismatch.
    """

    requested: int
    distinct: int
    already_cached: int
    fetched: int
    failures: dict[str, str] = field(default_factory=dict)

    @property
    def duplicates(self) -> int:
        """Offered points that shared a cache key with another."""
        return self.requested - self.distinct

    @property
    def coverage(self) -> float:
        """Fraction of distinct points now resolvable from cache."""
        if self.distinct == 0:
            return 1.0
        return (self.already_cached + self.fetched) / self.distinct


def load_projections(path: Path | str = DEFAULT_PROJECTIONS_PATH) -> dict:
    """Load the OPC 2024 projection table from YAML."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _scenario_alias(scenario: str) -> ScenarioName:
    """Normalise user-supplied scenario names to the YAML keys."""
    key = scenario.strip().lower().replace("-", "_").replace(" ", "_")
    if key in {"low", "intermediate_low", "intermediate", "intermediate_high", "high"}:
        return key  # type: ignore[return-value]
    aliases: dict[str, ScenarioName] = {
        "int_low": "intermediate_low",
        "intlow": "intermediate_low",
        "intermediatelow": "intermediate_low",
        "int_high": "intermediate_high",
        "inthigh": "intermediate_high",
        "intermediatehigh": "intermediate_high",
        "int": "intermediate",
        "median": "intermediate",
    }
    if key in aliases:
        return aliases[key]
    raise KeyError(
        f"unknown OPC SLR scenario {scenario!r}. "
        f"Known: low, intermediate_low, intermediate, intermediate_high, high"
    )


def interpolate_projection(projections: dict, year: int, scenario: ScenarioName) -> float:
    """Return the projected SLR in feet at ``year`` under ``scenario``.

    Linearly interpolates between the two bracketing decades. Extrapolation
    beyond the table bounds raises ValueError — the OPC guidance does not
    publish projections for years outside 2030-2100, and quietly
    extrapolating is dangerous.
    """
    table = projections["projections"]
    years = sorted(int(y) for y in table)

    if year < years[0] or year > years[-1]:
        raise ValueError(
            f"year {year} is outside the OPC projection range " f"[{years[0]}, {years[-1]}]"
        )

    if year in table:
        return float(table[year][scenario])

    # Find the bracket [lo, hi]
    for i in range(len(years) - 1):
        lo, hi = years[i], years[i + 1]
        if lo <= year <= hi:
            v_lo = float(table[lo][scenario])
            v_hi = float(table[hi][scenario])
            return v_lo + (v_hi - v_lo) * (year - lo) / (hi - lo)

    # Unreachable given the range check above.
    raise RuntimeError(f"failed to bracket year {year}")  # pragma: no cover


@register("opc_slr")
class OpcSlrSource(DataSource):
    """OPC 2024 SLR projections + DEM point-elevation adapter."""

    source_metadata_key: ClassVar[str] = "opc_slr_guidance"

    def __init__(
        self,
        projections_path: str | Path = DEFAULT_PROJECTIONS_PATH,
        dem_path: str | Path | None = _DEM_PATH_UNSET,  # type: ignore[assignment]
        epqs_cache_path: str | Path | None = DEFAULT_EPQS_CACHE_PATH,
    ) -> None:
        self._projections_path = Path(projections_path)
        # DEM path: explicit arg wins; else CAL_RESILIENCE_DEM_PATH; else default.
        self._dem_path = _resolve_dem_path(dem_path)
        self._epqs_cache_path = Path(epqs_cache_path) if epqs_cache_path is not None else None
        self._projections: dict | None = None
        self._dem = None  # Lazily opened rioxarray DataArray
        self._epqs_cache: dict[str, float] | None = None  # Lazy-loaded JSON cache

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        return self._projections_path.exists()

    def _uses_dem(self) -> bool:
        """True when elevations come from the local DEM, False for EPQS.

        The single test both ``elevation_feet`` and ``describe`` use, so the
        provenance names the source that actually supplied the elevation (#83).
        """
        return self._dem_path is not None and self._dem_path.exists()

    def describe(self) -> dict:
        uses_dem = self._uses_dem()
        return {
            "source_metadata_key": self.source_metadata_key,
            "projections_path": str(self._projections_path),
            # Only a DEM that was read is named; a configured-but-missing path
            # falls through to EPQS and must not appear as the source (#83).
            "dem_path": str(self._dem_path) if uses_dem else None,
            "elevation_source": "dem" if uses_dem else "usgs_epqs",
            "vintage": "OPC 2024",
        }

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def projections(self) -> dict:
        if self._projections is None:
            self._projections = load_projections(self._projections_path)
        return self._projections

    def slr_feet(self, year: int, scenario: str = "intermediate_high") -> float:
        """Return projected SLR in feet at ``year`` under ``scenario``."""
        s = _scenario_alias(scenario)
        return interpolate_projection(self.projections(), year, s)

    def max_projection_feet(self, scenario: str = "intermediate_high") -> float:
        """Highest SLR the table can produce for ``scenario``, in feet.

        Taken over the **whole** table rather than the horizons being assessed,
        because the point of this number is to be an unconditional ceiling: a
        facility above it cannot be exposed at any year the framework is willing
        to project. The table is monotonic in year, so this is the 2100 value —
        but reading the max rather than hardcoding the year keeps it correct if
        the table is ever extended.
        """
        s = _scenario_alias(scenario)
        return max(float(row[s]) for row in self.projections()["projections"].values())

    def elevation_feet(self, lat: float, lon: float) -> float:
        """Return the ground elevation at the point, in feet.

        Resolution order:

        1. **DEM** — if ``dem_path`` is set to a readable GeoTIFF, sample
           the nearest pixel. This is the preferred path for portfolio-
           scale work because it avoids per-facility network calls.
        2. **EPQS** — fall back to USGS Elevation Point Query Service
           (https://epqs.nationalmap.gov/v1/json), one HTTPS GET per
           lat/lon. Results are JSON-cached to ``epqs_cache_path`` so
           subsequent runs are local. Suitable for small portfolios
           (<500 facilities) where the one-time per-facility fetch is
           acceptable; for larger portfolios prefer downloading a
           bounding-box DEM via USGS 3DEP and pointing ``dem_path`` at
           it.
        """
        if not self._uses_dem():
            return self._elevation_via_epqs(lat, lon)
        import rioxarray  # noqa: F401  (registers .rio accessor)
        import xarray as xr

        if self._dem is None:
            log.info("opening DEM at %s", self._dem_path)
            dem = xr.open_dataarray(self._dem_path, engine="rasterio")
            # rasterio reader adds a ``band`` dimension even for single-band
            # GeoTIFFs; collapse it so pixel lookups return a scalar.
            if "band" in dem.dims and dem.sizes["band"] == 1:
                dem = dem.squeeze("band", drop=True)
            self._dem = dem

        # rioxarray lets us sample the nearest pixel by (x=lon, y=lat)
        # without worrying about the underlying CRS as long as it's WGS-84.
        # If the DEM is in a projected CRS, reproject the point first.
        dem = self._dem
        if dem.rio.crs is not None and dem.rio.crs.to_epsg() != 4326:
            from pyproj import Transformer

            transformer = Transformer.from_crs("EPSG:4326", dem.rio.crs, always_xy=True)
            x, y = transformer.transform(lon, lat)
        else:
            x, y = lon, lat

        pixel = dem.sel(x=x, y=y, method="nearest")
        elevation = float(np.asarray(pixel.values).squeeze())

        # If the DEM units metadata says feet, return as-is; otherwise
        # assume meters (USGS 3DEP default) and convert.
        units = str(getattr(pixel, "units", "") or dem.attrs.get("units", "")).lower()
        if units in {"ft", "feet"}:
            return elevation
        return elevation * 3.28084

    # ------------------------------------------------------------------ #
    # EPQS fallback (per-point elevation via USGS Elevation Point Query)
    # ------------------------------------------------------------------ #
    def _epqs_cache_load(self) -> dict[str, float]:
        if self._epqs_cache is not None:
            return self._epqs_cache
        if self._epqs_cache_path and self._epqs_cache_path.exists():
            import json as _json

            with self._epqs_cache_path.open("r", encoding="utf-8") as fh:
                self._epqs_cache = _json.load(fh)
        else:
            self._epqs_cache = {}
        return self._epqs_cache

    def _epqs_cache_save(self) -> None:
        if not self._epqs_cache_path or self._epqs_cache is None:
            return
        import json as _json

        self._epqs_cache_path.parent.mkdir(parents=True, exist_ok=True)
        # Snapshot before serialising: warm_elevation_cache checkpoints from the
        # collecting thread while worker threads are still inserting, and
        # json.dump over a live dict raises "changed size during iteration".
        snapshot = dict(self._epqs_cache)
        # Write-then-rename so a kill mid-write cannot leave a truncated JSON
        # document behind — that would make the whole warm unreadable on resume.
        tmp = self._epqs_cache_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            _json.dump(snapshot, fh, indent=2, sort_keys=True)
        tmp.replace(self._epqs_cache_path)

    def _elevation_via_epqs(self, lat: float, lon: float, *, save: bool = True) -> float:
        """Fetch ground elevation via USGS EPQS, with a JSON cache.

        EPQS returns elevation at a single point from the seamless
        national DEM. One HTTPS GET per cache miss; subsequent calls
        with the same (lat, lon) hit the cache. The cache is keyed on
        ``f"{lat:.5f},{lon:.5f}"`` (about 1 m precision, well below
        any portfolio-screening relevance).
        """
        import json as _json
        import time
        import urllib.error
        import urllib.request

        cache = self._epqs_cache_load()
        key = epqs_cache_key(lat, lon)
        if key in cache:
            return float(cache[key])

        url = EPQS_URL_TEMPLATE.format(lat=float(lat), lon=float(lon))
        log.debug("EPQS fetch: %s", url)
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience-slr/0.3"})
        payload = None
        last_exc: Exception | None = None
        for attempt in range(1, EPQS_MAX_ATTEMPTS + 1):
            try:
                with urllib.request.urlopen(req, timeout=EPQS_TIMEOUT_SECONDS) as resp:
                    payload = _json.loads(resp.read().decode("utf-8"))
                break
            except (urllib.error.URLError, TimeoutError, _json.JSONDecodeError) as exc:
                last_exc = exc
                if attempt < EPQS_MAX_ATTEMPTS:
                    # Linear backoff: the observed failures are service-side
                    # timeouts under load, so backing off at all is what helps;
                    # an aggressive exponential schedule would only stretch a
                    # 26,207-point prefetch without improving the hit rate.
                    time.sleep(EPQS_BACKOFF_SECONDS * attempt)
        if payload is None:
            raise RuntimeError(
                f"EPQS lookup failed for lat={lat}, lon={lon} after "
                f"{EPQS_MAX_ATTEMPTS} attempts: {last_exc}. Run "
                f"scripts/prefetch_epqs.py to warm the cache before the "
                f"assessment, or set OpcSlrSource(dem_path=...) to a local "
                f"GeoTIFF to bypass the per-point fetch."
            ) from last_exc

        elevation_value = payload.get("value")
        if elevation_value is None:
            raise RuntimeError(
                f"EPQS returned no elevation for lat={lat}, lon={lon}; " f"payload={payload!r}"
            )
        elevation = float(elevation_value)
        # Reject the DEM-coverage no-data sentinel the same way None is
        # rejected — otherwise a coastal-edge gap reads as far-below-sea-level
        # and the facility is silently flagged SLR-exposed.
        if elevation <= EPQS_NODATA_FLOOR_FT:
            raise RuntimeError(
                f"EPQS returned a no-data sentinel elevation ({elevation} ft) for "
                f"lat={lat}, lon={lon}; the point is likely outside DEM coverage "
                f"(coastline / pier / offshore). Provide OpcSlrSource(dem_path=...) "
                f"with local coverage or a manual elevation for this facility."
            )
        cache[key] = elevation
        if save:
            self._epqs_cache_save()
        return elevation

    def warm_elevation_cache(
        self,
        points: Iterable[tuple[float, float]],
        *,
        concurrency: int = 8,
        save_every: int = 200,
        progress: Callable[[int, int, int], None] | None = None,
    ) -> ElevationWarmReport:
        """Fill the EPQS cache for ``points`` ahead of an assessment.

        Two things make this different from looping over
        :meth:`elevation_feet`, and both matter only at portfolio scale.

        **The save is batched.** ``_epqs_cache_save`` rewrites the whole JSON
        document, so saving per point is quadratic in the cache size. Statewide
        that is 26,207 rewrites of a file growing to 26,207 entries. Here the
        write happens every ``save_every`` points and once at the end, so a
        killed run still resumes from its last checkpoint.

        **A failure is collected, not raised.** One unresolvable point must not
        abort the warm for the other 26,206 — the caller gets the failures back
        and decides. Points already cached are never re-fetched, so re-running
        this is cheap and is the intended way to chip away at a partial warm.
        """
        from concurrent.futures import ThreadPoolExecutor

        cache = self._epqs_cache_load()
        # Deduplicate on the cache key rather than the raw float pair: two
        # facilities at the same address differ in the 12th decimal and would
        # otherwise be fetched twice for one cache entry.
        pending: dict[str, tuple[float, float]] = {}
        distinct: set[str] = set()
        n_total = 0
        for lat, lon in points:
            n_total += 1
            key = epqs_cache_key(lat, lon)
            distinct.add(key)
            if key not in cache:
                pending.setdefault(key, (float(lat), float(lon)))

        report = ElevationWarmReport(
            requested=n_total,
            distinct=len(distinct),
            already_cached=len(distinct) - len(pending),
            fetched=0,
            failures={},
        )
        if not pending:
            return report

        def _one(item: tuple[str, tuple[float, float]]) -> tuple[str, float | str]:
            key, (lat, lon) = item
            try:
                return key, self._elevation_via_epqs(lat, lon, save=False)
            except RuntimeError as exc:
                return key, str(exc)

        done = 0
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            for key, outcome in pool.map(_one, list(pending.items())):
                done += 1
                if isinstance(outcome, str):
                    report.failures[key] = outcome
                else:
                    # Store the value we were handed rather than trusting the
                    # fetch to have inserted it. It does, but a warm that
                    # depends on that side effect silently persists nothing the
                    # moment the fetch stops writing its own cache.
                    cache[key] = outcome
                    report.fetched += 1
                if done % save_every == 0:
                    self._epqs_cache_save()
                    if progress is not None:
                        progress(done, len(pending), len(report.failures))
        self._epqs_cache_save()
        if progress is not None:
            progress(done, len(pending), len(report.failures))
        return report

    def is_exposed(
        self,
        lat: float,
        lon: float,
        year: int,
        scenario: str = "intermediate_high",
    ) -> bool:
        """Return True iff the facility's ground elevation is below the
        projected MSL for the year and scenario.

        A facility is treated as "exposed" when its elevation is at or
        below the projected SLR. The comparison is strict — exactly at
        the projected MSL counts as exposed.
        """
        projected_slr = self.slr_feet(year, scenario)
        ground_elev = self.elevation_feet(lat, lon)
        return ground_elev <= projected_slr
