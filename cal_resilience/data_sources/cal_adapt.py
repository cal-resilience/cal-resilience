"""Cal-Adapt Analytics Engine adapter.

Thin wrapper around :func:`climakitae.core.data_interface.get_data` that
presents CMIP6-style short variable names and our internal scenario ids to
the rest of the framework. Everything climakitae-specific (display-name
lookup, resolution default, bounding-box construction) lives here so hazard
modules never import climakitae directly.

Why this indirection:

* **Provider portability.** When Cal-Adapt publishes the California 6th
  Assessment (or when we run a regression test against the 4th Assessment
  legacy tiles), only this module changes.
* **Caching.** Each point-extraction is memoised to
  ``data/interim/cal_adapt_cache/`` via :func:`disk_cached`, so notebooks
  and regression tests become instant after the first run.
* **Reproducibility.** :meth:`describe` emits the source metadata the
  output workbook stamps on every derived cell.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar, Literal

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

#: Suffix for in-progress cache writes. Kept beside the destination so the final
#: rename stays within one filesystem, and PID-tagged so concurrent workers
#: writing the same cell cannot collide.
CACHE_TMP_SUFFIX = ".partial"


def _save_cached_dataarray(obj: Any, path: Path) -> None:
    """Atomically write an xarray DataArray *or* Dataset to NetCDF.

    DataArrays are wrapped with a sentinel attr so the load path can
    return a DataArray rather than a Dataset (matching the behavior of
    the legacy disk_cached helper). Datasets are saved as-is.

    **Written to a temp file and renamed** (#185). Writing straight to the
    destination left a truncated NetCDF whenever a fetch was interrupted, and
    because ``fetch_point_cached`` gates on ``cache_path.exists()`` the corpse
    then read as a valid cache hit forever -- that spec permanently broken
    until someone deleted the file by hand. Not hypothetical here: the prefetch
    kills mid-fetch by design (the wall-clock watchdog), workers get OOM-killed,
    and the statewide plan runs on spot. ``os.replace`` is atomic within a
    filesystem, so a reader sees the old file or the complete new one.
    """
    import xarray as xr

    tmp = path.with_name(f"{path.name}{CACHE_TMP_SUFFIX}.{os.getpid()}")
    try:
        if isinstance(obj, xr.DataArray):
            ds = obj.to_dataset(name="cached_dataarray")
            ds.attrs["_cached_as_dataarray"] = "1"
            ds.attrs["_cached_dataarray_name"] = "" if obj.name is None else str(obj.name)
            ds.to_netcdf(tmp)
        else:
            obj.to_netcdf(tmp)
        os.replace(tmp, path)
    except BaseException:
        # Covers the TimeoutError the SIGALRM watchdog raises and the
        # KeyboardInterrupt/SystemExit a kill delivers -- the cases that
        # created the corpses in the first place.
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def _load_cached_dataarray(path: Path) -> Any:
    """Inverse of :func:`_save_cached_dataarray`."""
    import xarray as xr

    ds = xr.open_dataset(path)
    if ds.attrs.get("_cached_as_dataarray") == "1":
        da = ds["cached_dataarray"]
        name = ds.attrs.get("_cached_dataarray_name", "")
        da.name = name or None
        return da
    return ds


def discard_unreadable_cache(path: Path) -> bool:
    """Delete ``path`` if it exists but cannot be opened. True if removed.

    Makes the cache self-healing for files corrupted *before* the atomic write
    landed -- of which there is at least one on the current EC2 volume. Without
    it an operator must find and delete the corpse by hand, guided only by an
    ``OSError(-101, 'NetCDF: HDF error')`` that names no remedy.
    """
    import xarray as xr

    try:
        with xr.open_dataset(path):
            return False
    except Exception as exc:
        log.warning("discarding unreadable cache file %s (%r); will re-fetch", path, exc)
        with contextlib.suppress(OSError):
            path.unlink()
        return True


log = logging.getLogger(__name__)

# ------------------------------------------------------------------------- #
# CMIP6 short-name → climakitae display_name map.
#
# climakitae's ``get_data(variable=...)`` accepts the ``display_name`` column
# of ``variable_descriptions.csv``. The rest of our codebase prefers
# CMIP6-standard short names because they survive across providers and
# datasets. This map is the single source of translation truth.
# ------------------------------------------------------------------------- #
VARIABLE_DISPLAY_NAMES: dict[str, str] = {
    "tasmax": "Maximum air temperature at 2m",
    "tasmin": "Minimum air temperature at 2m",
    "pr": "Precipitation (total)",
    "wspeed": "Wind speed at 10m",
    "hursmax": "Maximum relative humidity",
    "hursmin": "Minimum relative humidity",
    "huss": "Specific humidity at 2m",
    "rsds": "Shortwave flux at the surface",
    "uas": "West-East component of Wind at 10m",
    "vas": "North-South component of Wind at 10m",
}


# ------------------------------------------------------------------------- #
# Internal scenario id  → climakitae scenario string
#
# Our ``config/scenarios.yaml`` uses both the pretty id ("ssp3-7.0") and the
# short code ("ssp370") interchangeably. Either maps to the climakitae UI
# label "SSP 3-7.0". "historical" maps to "Historical Climate".
# ------------------------------------------------------------------------- #
SCENARIO_LABELS: dict[str, str] = {
    "historical": "Historical Climate",
    "ssp2-4.5": "SSP 2-4.5",
    "ssp245": "SSP 2-4.5",
    "ssp3-7.0": "SSP 3-7.0",
    "ssp370": "SSP 3-7.0",
    "ssp5-8.5": "SSP 5-8.5",
    "ssp585": "SSP 5-8.5",
}

#: Where per-cell NetCDF caches live. Overridable via ``CAL_ADAPT_CACHE_DIR``
#: so a cold-cache measurement can be pointed at a scratch directory instead of
#: deleting the warm one. That distinction matters: the warm statewide cache is
#: ~114 GB and the CDCR slice alone cost 28h55m to build, so "measure cold"
#: must never mean "destroy the thing that took a day and a half".
#: LOCA2-Hybrid grid spacing, in degrees and approximate km.
LOCA2_CELL_DEG: float = 1.0 / 32.0
LOCA2_CELL_KM: float = 3.475  # 1/32 degree of latitude

#: How far to search for a land cell when a facility's own cell is masked
#: (#199). One ring is the 8 surrounding cells -- a displacement smaller than
#: the grid spacing itself. Raising this turns a resolution artefact into a
#: substitution, so it is capped low on purpose.
DEFAULT_LAND_SEARCH_RINGS: int = 1

DEFAULT_CACHE_DIR = Path(os.environ.get("CAL_ADAPT_CACHE_DIR", "data/interim/cal_adapt_cache"))

# Wall-clock watchdog for a single Cal-Adapt fetch. Live S3 reads can HANG
# indefinitely at 0% CPU (the reads never complete — the same failure the
# weather_library Step-8 SIGALRM guard addresses). A cache HIT never fetches, so
# this only bounds cold-cell live reads: on expiry the fetch raises TimeoutError,
# and the pipeline's per-hazard try/except records it as a failure and moves on
# instead of wedging the whole run. 0 disables the watchdog; override via the
# CAL_ADAPT_FETCH_TIMEOUT env var (seconds).
#
# The budget MUST exceed a healthy cold fetch or the watchdog fails everything
# it is meant to protect. This has now been set too low twice:
#
#   120 s  — against a 365 s measured home-network fetch. Every cold cell timed
#            out; a prefetch ran for hours recording nothing but TimeoutErrors
#            while the cache stayed empty (#158).
#   900 s  — against in-region fetches on a small instance. An EC2 DSH run
#            showed three separate points each advancing at EXACTLY 900 s
#            intervals, to the second: the watchdog, not the fetch. Because the
#            prefetch worker logged nothing on a failed spec, this read as
#            "slow fetches" for two full runs.
#
# The watchdog exists to catch an unbounded HANG, not slowness. Erring long
# costs a stalled run some extra minutes; erring short silently destroys the
# whole prefetch. 1800 s.
#
# INVARIANT: the prefetch's --stall-timeout must EXCEED this value. A single
# in-flight fetch legitimately writes no cache file until it returns, so a
# stall window shorter than one fetch budget makes the two guards fight and the
# cache-growth detector fire on a healthy run.
DEFAULT_FETCH_TIMEOUT_S = int(os.environ.get("CAL_ADAPT_FETCH_TIMEOUT", "1800"))


@contextlib.contextmanager
def _fetch_alarm(seconds: int):
    """Raise ``TimeoutError`` if the wrapped fetch runs longer than ``seconds``.

    No-ops when ``seconds <= 0`` or when called off the main thread (SIGALRM
    handlers install only on the main thread). Restores the prior handler on
    exit. Mirrors ``weather_library.pipeline._alarm_timeout`` — SIGALRM
    interrupts the ``_pthread_cond_wait`` backing a hung S3 socket read."""
    if seconds <= 0 or threading.current_thread() is not threading.main_thread():
        yield
        return

    def _handler(signum, frame):
        raise TimeoutError(f"cal_adapt fetch exceeded {seconds}s wall-clock (hung S3 read)")

    old = signal.signal(signal.SIGALRM, _handler)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def translate_scenario(scenario: str) -> str:
    """Translate our internal scenario id into the climakitae label.

    Parameters
    ----------
    scenario
        Either the pretty id (``"ssp3-7.0"``), the short code (``"ssp370"``),
        or the climakitae label itself (``"SSP 3-7.0"``). Case-insensitive.

    Raises
    ------
    KeyError
        If ``scenario`` cannot be recognised.
    """
    key = scenario.strip().lower()
    if key in SCENARIO_LABELS:
        return SCENARIO_LABELS[key]
    # Allow pass-through of already-translated labels.
    for label in set(SCENARIO_LABELS.values()):
        if scenario.strip().lower() == label.lower():
            return label
    raise KeyError(
        f"unknown Cal-Adapt scenario {scenario!r}. " f"Known: {sorted(set(SCENARIO_LABELS))}"
    )


def translate_variable(variable: str) -> str:
    """Translate a CMIP6 short name into the climakitae display name."""
    if variable in VARIABLE_DISPLAY_NAMES:
        return VARIABLE_DISPLAY_NAMES[variable]
    # Allow pass-through of already-translated display names.
    if variable in VARIABLE_DISPLAY_NAMES.values():
        return variable
    raise KeyError(
        f"unknown Cal-Adapt variable {variable!r}. " f"Known: {sorted(VARIABLE_DISPLAY_NAMES)}"
    )


def _point_bounds(lat: float, lon: float, *, eps: float = 0.03) -> dict[str, tuple]:
    """Return (latitude, longitude) tuples spanning a small box around the point.

    climakitae's ``get_data`` expects a bounding box rather than an exact
    point; we give it a box slightly larger than a 3 km LOCA2 grid cell
    (~0.03°) so the nearest cell is always captured. Downstream code is
    responsible for reducing the spatial dimension if a single timeseries
    is desired.
    """
    return {
        "latitude": (float(lat) - eps, float(lat) + eps),
        "longitude": (float(lon) - eps, float(lon) + eps),
    }


# LOCA2-Hybrid is published on a 1/32° lat-lon grid (≈ 3 km at California
# latitudes). The recon notebook (notebooks/01_cal_adapt_recon.ipynb)
# captured the spacing empirically — adjacent grid cell centres are
# 0.03125° apart in both lat and lon. Cell *boundaries* fall on multiples
# of 1/32° (cell centres are at the half-integer offsets), so flooring
# ``lat * 32`` and ``lon * 32`` produces a cell index whose edges align
# exactly with climakitae's cell edges. Two facilities that lie inside
# the same climakitae 3 km cell are guaranteed to snap to the same
# (cell_i, cell_j) pair, which is the property the cell-level cache
# depends on.
LOCA2_GRID_DIVISIONS_PER_DEGREE: int = 32


def snap_to_loca2_cell(lat: float, lon: float) -> tuple[int, int]:
    """Snap a coordinate to its enclosing LOCA2-Hybrid 1/32° grid cell.

    Returns a ``(cell_i, cell_j)`` integer pair. The mapping is a stable
    floor-divide against the 1/32° grid:

    * ``cell_i = floor(lat * 32)``
    * ``cell_j = floor(lon * 32)``

    Two coordinates within the same physical 3 km cell collapse to the
    same pair. This is the cache-collapsing property: a portfolio with
    multiple facilities downtown in the same city only triggers one
    Cal-Adapt fetch per (variable, scenario, horizon, cell).
    """
    import math

    return (
        math.floor(float(lat) * LOCA2_GRID_DIVISIONS_PER_DEGREE),
        math.floor(float(lon) * LOCA2_GRID_DIVISIONS_PER_DEGREE),
    )


def loca2_cell_center(lat: float, lon: float) -> tuple[float, float]:
    """The ``(lat, lon)`` centre of the LOCA2 cell enclosing a coordinate.

    A cell-sampled quantity that also needs a latitude (Hargreaves PET's
    extraterrestrial radiation) must take it from the cell, not the facility:
    otherwise two buildings in one cell compute different values, and the
    per-cell memo hands whichever was assessed first to the rest (#383).
    """
    cell_i, cell_j = snap_to_loca2_cell(lat, lon)
    n = LOCA2_GRID_DIVISIONS_PER_DEGREE
    return ((cell_i + 0.5) / n, (cell_j + 0.5) / n)


def _scenario_path_token(scenario: str) -> str:
    """Filesystem-safe scenario id for use as a cache directory name."""
    return scenario.strip().lower().replace(" ", "_")


FetchBackend = Literal["climakitae", "direct_s3"]
ALLOWED_FETCH_BACKENDS: frozenset[str] = frozenset({"climakitae", "direct_s3"})


@register("cal_adapt")
class CalAdaptSource(DataSource):
    """DataSource for the Cal-Adapt Analytics Engine (California's 5th
    Climate Change Assessment, LOCA2-Hybrid default).

    Parameters
    ----------
    cache_dir
        Directory under which point-extraction responses are cached. Set
        to None to disable caching (useful for tests that shouldn't write
        to disk).
    resolution
        climakitae resolution string. LOCA2-Hybrid is published at
        3 km; WRF is available at 3/9/45 km.
    fetch_backend
        Which fetch implementation to use:

        * ``"direct_s3"`` (default since 2026-04-30) - opens the
          matching Zarr stores from ``s3://cadcat/`` directly via
          :func:`xarray.open_zarr`, bypassing climakitae's intake-esm
          wrapper. Removes the ``cae-collection.json`` catalog-
          endpoint dependency and the worker-stall pathology. The
          recon notebook
          ``notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb``
          measured 76-125 s for a 1-cell x 30-year fetch (vs the
          climakitae path's 5-15 min typical with multi-hour stalls
          in the tail). Parity-validated 2026-04-30 against the
          existing on-disk cell cache: per-GCM ACCESS-CM2 1990 mean
          agreed to 0.086 K (climakitae 297.139 K vs direct_s3
          297.054 K) - the small residual is the climakitae 2x2
          bounding-box average vs direct_s3 single-nearest-cell.
          Output is numerically equivalent for downstream hazard
          computation.
        * ``"climakitae"`` - the historical path through
          ``climakitae.core.data_interface.get_data``. Kept as a
          fallback for hourly / monthly / WRF cases the
          ``direct_s3`` backend doesn't yet cover, and for any
          regression where direct_s3 output diverges. Per the
          runbook, throughput on this path is ~7 files/hour at
          warm cache and exposes the framework to catalog-endpoint
          outages.
    zarr_catalog_url
        Override for the Cal-Adapt Zarr catalog
        (``cae-zarr.csv``). ``None`` (default) uses the live URL.
        Used in tests to point at a fixture file.
    """

    source_metadata_key: ClassVar[str] = "cal_adapt_analytics_engine"

    def __init__(
        self,
        cache_dir: str | Path | None = DEFAULT_CACHE_DIR,
        resolution: str = "3 km",
        *,
        fetch_backend: FetchBackend = "direct_s3",
        zarr_catalog_url: str | None = None,
        fetch_timeout_s: int = DEFAULT_FETCH_TIMEOUT_S,
    ) -> None:
        if fetch_backend not in ALLOWED_FETCH_BACKENDS:
            raise ValueError(
                f"fetch_backend must be one of {sorted(ALLOWED_FETCH_BACKENDS)}, "
                f"got {fetch_backend!r}"
            )
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._resolution = resolution
        self._fetch_backend: FetchBackend = fetch_backend
        self._zarr_catalog_url = zarr_catalog_url
        # Per-fetch wall-clock watchdog (seconds; 0 disables). Bounds a hung cold
        # S3 read so it fails fast and the pipeline records it, rather than wedging.
        self._fetch_timeout_s = fetch_timeout_s
        # Lazy: the catalog is loaded on first direct_s3 fetch so the
        # climakitae backend never pays the ~one-time cae-zarr.csv read.
        self._zarr_catalog: object | None = None
        # Per-cell off-grid verdicts (#199). Cheap, and asked once per cell
        # rather than once per hazard per facility.
        self._grid_data_memo: dict[tuple, bool] = {}

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        """Return True iff the active fetch backend is importable.

        For the ``climakitae`` backend, we check that ``climakitae`` is
        importable; for ``direct_s3``, we check ``xarray`` and ``s3fs``.
        We do not pre-flight the catalog endpoint because authentication
        is anonymous and the first call handles errors explicitly.
        Calling :meth:`fetch_point` is the definitive availability check.
        """
        if self._fetch_backend == "climakitae":
            try:
                import climakitae  # noqa: F401
            except ImportError:
                return False
            return True
        # direct_s3 backend
        try:
            import s3fs  # noqa: F401
            import xarray  # noqa: F401
        except ImportError:
            return False
        return True

    def describe(self) -> dict:
        """Return metadata for output provenance cells."""
        client = "climakitae" if self._fetch_backend == "climakitae" else "xarray.open_zarr"
        return {
            "source_metadata_key": self.source_metadata_key,
            "resolution": self._resolution,
            "assessment": "California 5th Climate Change Assessment",
            "client": client,
            "fetch_backend": self._fetch_backend,
            "variable_naming": "CMIP6 short names",
        }

    # ------------------------------------------------------------------ #
    # Backend dispatch
    # ------------------------------------------------------------------ #
    def fetch_point(
        self,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        *,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> Any:
        """Fetch a single point timeseries from Cal-Adapt.

        Dispatches to the configured backend (``self._fetch_backend``):

        * ``"climakitae"`` -> :meth:`_fetch_via_climakitae`
        * ``"direct_s3"`` -> :meth:`_fetch_via_zarr`

        Both backends return an :class:`xarray.DataArray` matching the
        same ``(time, simulation)`` shape so downstream code is
        backend-agnostic.

        Parameters
        ----------
        variable
            CMIP6 short name (see :data:`VARIABLE_DISPLAY_NAMES`).
        lat, lon
            WGS-84 coordinates.
        scenario
            Internal scenario id (``"ssp3-7.0"``, ``"historical"``, ...).
        start_year, end_year
            Inclusive time-slice bounds.
        timescale
            ``"daily"`` (default) or, for the climakitae backend,
            ``"hourly"`` / ``"monthly"`` where available. The direct_s3
            backend currently supports daily only and raises on
            non-daily requests.
        downscaling_method
            ``"Statistical"`` (LOCA2-Hybrid, default) or ``"Dynamical"`` (WRF).
            The direct_s3 backend currently supports LOCA2-Hybrid only.

        Returns
        -------
        xarray.DataArray
            Same shape regardless of backend.

        Raises
        ------
        KeyError
            If the variable or scenario cannot be translated.
        RuntimeError
            If the climakitae call returns None / an unrecognisable
            payload.
        NotImplementedError
            If the direct_s3 backend is asked for a timescale or
            downscaling_method it does not yet support.
        """
        # Bound the live read with a wall-clock watchdog: a cold-cell S3 read can
        # hang indefinitely, so on timeout raise (the caller records a failure and
        # moves on) rather than wedge the run. Cache hits never reach fetch_point.
        with _fetch_alarm(self._fetch_timeout_s):
            if self._fetch_backend == "direct_s3":
                return self._fetch_via_zarr(
                    variable=variable,
                    lat=lat,
                    lon=lon,
                    scenario=scenario,
                    start_year=start_year,
                    end_year=end_year,
                    timescale=timescale,
                    downscaling_method=downscaling_method,
                )
            return self._fetch_via_climakitae(
                variable=variable,
                lat=lat,
                lon=lon,
                scenario=scenario,
                start_year=start_year,
                end_year=end_year,
                timescale=timescale,
                downscaling_method=downscaling_method,
            )

    def _fetch_via_climakitae(
        self,
        *,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        timescale: str,
        downscaling_method: str,
    ) -> Any:
        """Historical fetch path via ``climakitae.core.data_interface.get_data``.

        Goes through the ``cae-collection.json`` intake-esm catalog;
        slow and outage-prone per the runbook. Kept as the default
        backend until the direct_s3 path is parity-validated.
        """
        from climakitae.core.data_interface import get_data

        display_name = translate_variable(variable)
        scenario_label = translate_scenario(scenario)
        bounds = _point_bounds(lat, lon)

        log.info(
            "Cal-Adapt fetch (climakitae): variable=%s (%s), scenario=%s, "
            "years=%d-%d, point=(%.4f, %.4f)",
            variable,
            display_name,
            scenario_label,
            start_year,
            end_year,
            lat,
            lon,
        )

        result = get_data(
            variable=display_name,
            resolution=self._resolution,
            timescale=timescale,
            downscaling_method=downscaling_method,
            scenario=scenario_label,
            time_slice=(start_year, end_year),
            **bounds,
        )

        if result is None:
            raise RuntimeError(
                f"Cal-Adapt returned None for variable={variable!r} "
                f"scenario={scenario!r} years=({start_year}, {end_year})"
            )
        return result

    def _fetch_via_zarr(
        self,
        *,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        timescale: str,
        downscaling_method: str,
    ) -> Any:
        """Direct-S3 fetch via ``xr.open_zarr`` against ``cadcat`` Zarr stores.

        Bypasses climakitae's intake-esm wrapper. Currently supports
        LOCA2-Hybrid daily only; raises ``NotImplementedError`` for
        timescale / downscaling combinations the cae-zarr.csv catalog
        slice does not yet cover under this path.
        """
        if timescale != "daily":
            raise NotImplementedError(
                f"direct_s3 backend supports timescale='daily' only "
                f"(got {timescale!r}). Use the climakitae backend for "
                f"hourly or monthly Cal-Adapt data."
            )
        if downscaling_method != "Statistical":
            raise NotImplementedError(
                f"direct_s3 backend supports downscaling_method='Statistical' "
                f"(LOCA2-Hybrid) only (got {downscaling_method!r}). The WRF "
                f"dynamical-downscaling Zarr stores are out of scope for the "
                f"v0.1 direct_s3 path; use the climakitae backend for WRF."
            )

        from cal_resilience.data_sources._cal_adapt_zarr import (
            fetch_point_via_zarr,
        )

        log.info(
            "Cal-Adapt fetch (direct_s3): variable=%s scenario=%s "
            "years=%d-%d point=(%.4f, %.4f)",
            variable,
            scenario,
            start_year,
            end_year,
            lat,
            lon,
        )

        catalog = self._get_zarr_catalog()
        return fetch_point_via_zarr(
            catalog,
            variable=variable,
            lat=lat,
            lon=lon,
            scenario=scenario,
            start_year=start_year,
            end_year=end_year,
        )

    def _get_zarr_catalog(self) -> object:
        """Lazily load and cache the cae-zarr.csv catalog."""
        if self._zarr_catalog is None:
            from cal_resilience.data_sources._cal_adapt_zarr import ZarrCatalog

            self._zarr_catalog = ZarrCatalog(self._zarr_catalog_url)
        return self._zarr_catalog

    def cell_cache_path(
        self,
        variable: str,
        scenario: str,
        start_year: int,
        end_year: int,
        cell_i: int,
        cell_j: int,
        *,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> Path:
        """Return the on-disk cache path for a (variable, scenario, horizon, cell) tuple.

        Layout:

            {cache_dir}/{variable}/{downscaling}_{timescale}/{scenario}/
                cell_{cell_i:+06d}_{cell_j:+06d}/{start}_{end}.nc

        Two facilities in the same LOCA2 3 km cell produce the same path
        and therefore share a single fetch. ``downscaling_method`` and
        ``timescale`` are part of the path because Cal-Adapt publishes
        the same variable under different downscaling methods (LOCA2
        statistical vs WRF dynamical) and at different time resolutions
        (daily vs hourly vs monthly), and they must not collide.
        """
        if self._cache_dir is None:
            raise RuntimeError("cell_cache_path called on a cache-disabled source")
        return (
            self._cache_dir
            / variable
            / f"{downscaling_method.lower()}_{timescale.lower()}"
            / _scenario_path_token(scenario)
            / f"cell_{cell_i:+06d}_{cell_j:+06d}"
            / f"{start_year}_{end_year}.nc"
        )

    def fetch_point_cached(
        self,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        *,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> Any:
        """Memoised :meth:`fetch_point`, keyed on the LOCA2 cell.

        The cache key is the snapped LOCA2 grid cell, **not** the raw
        ``(lat, lon)`` pair. Two facilities inside the same 3 km cell
        therefore collapse to a single fetch - empirically a 30-50%
        reduction in cold-cache wall-clock for clustered urban
        portfolios.

        First call fetches from Cal-Adapt and writes a NetCDF cache
        file. Subsequent calls with arguments that snap to the same
        cell return the cached DataArray instantly. Delete the cache
        file to force a refresh.
        """
        cache_dir = self._cache_dir
        if cache_dir is None:
            return self.fetch_point(
                variable,
                lat,
                lon,
                scenario,
                start_year,
                end_year,
                timescale=timescale,
                downscaling_method=downscaling_method,
            )

        cell_i, cell_j = snap_to_loca2_cell(lat, lon)
        cache_path = self.cell_cache_path(
            variable,
            scenario,
            start_year,
            end_year,
            cell_i,
            cell_j,
            timescale=timescale,
            downscaling_method=downscaling_method,
        )
        if cache_path.exists():
            # An unreadable file is a MISS, not a failure (#185). Existence
            # alone used to be the whole test, so a truncated NetCDF left by an
            # interrupted write served as a permanent cache hit and the spec
            # could never recover without manual deletion.
            try:
                result = _load_cached_dataarray(cache_path)
            except Exception:
                if discard_unreadable_cache(cache_path):
                    pass  # fall through to a live fetch below
                else:
                    raise
            else:
                log.debug("cell-cache hit: %s", cache_path)
                return result

        log.debug(
            "cell-cache miss: cell=(%d, %d) variable=%s scenario=%s years=%d-%d",
            cell_i,
            cell_j,
            variable,
            scenario,
            start_year,
            end_year,
        )
        result = self.fetch_point(
            variable,
            lat,
            lon,
            scenario,
            start_year,
            end_year,
            timescale=timescale,
            downscaling_method=downscaling_method,
        )
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        _save_cached_dataarray(result, cache_path)
        return result

    def has_grid_data(
        self,
        lat: float,
        lon: float,
        *,
        scenario: str,
        start_year: int,
        end_year: int,
        variable: str = "tasmax",
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> bool:
        """Does this facility's LOCA2 cell carry any data at all? (#199)

        LOCA2 is masked to land. A coordinate over water -- a pier, a ferry
        terminal, a bridge approach, or simply a geocode that landed offshore --
        snaps to a cell whose every value is NaN, across every day and every
        ensemble member. Two CDCR facilities at (37.9400, -122.4876), in San
        Francisco Bay, returned ``shape=(365, 70) finite=0.0%``.

        That is not a dry record or a sparse one. There is nothing there. Every
        Pattern-A hazard nonetheless produced a score from it, and they did not
        agree: high_wind said NA, extreme_cold said low off a frost count taken
        over an all-NaN array, and drought said HIGH off a failed SPEI fit. The
        answer has to be decided once, here, rather than improvised per hazard.

        Memoised per cell, and routed through the ordinary cell cache, so after
        a prefetch this is a local file read rather than a fetch.

        Returns True when the cell has at least one finite value, and True on
        any error -- an unreadable cell is a separate failure with its own
        reporting, and must not be silently reclassified as off-grid.
        """
        import numpy as np

        cell = snap_to_loca2_cell(lat, lon)
        key = (cell, variable, scenario, start_year, end_year)
        cached = self._grid_data_memo.get(key)
        if cached is not None:
            return cached

        try:
            da = self.fetch_point_cached(
                variable,
                lat,
                lon,
                scenario,
                start_year,
                end_year,
                timescale=timescale,
                downscaling_method=downscaling_method,
            )
            has = bool(np.isfinite(np.asarray(da.values, dtype=float)).any())
        except Exception as exc:
            # silent-ok: an unreadable cell is not an off-grid cell. Claiming
            # otherwise would convert a transient fetch failure into a
            # permanent "this building has no climate" verdict.
            log.debug("off-grid probe failed for cell %s: %r", cell, exc)
            return True

        if not has:
            log.warning(
                "LOCA2 cell %s has NO finite data for %s %s %d-%d -- the "
                "coordinate (%.4f, %.4f) is outside the land mask. Treating the "
                "facility as off-grid; every Pattern-A hazard would otherwise "
                "score it from nothing (#199).",
                cell,
                variable,
                scenario,
                start_year,
                end_year,
                lat,
                lon,
            )
        self._grid_data_memo[key] = has
        return has

    def nearest_land_cell(
        self,
        lat: float,
        lon: float,
        *,
        scenario: str,
        start_year: int,
        end_year: int,
        max_rings: int = DEFAULT_LAND_SEARCH_RINGS,
    ) -> tuple[float, float, float] | None:
        """Nearest coordinate whose LOCA2 cell has data, or None (#199).

        Returns ``(lat, lon, displacement_km)`` for the closest cell centre with
        finite data, searching outward ring by ring and stopping at the first
        hit. Returns None when nothing within ``max_rings`` has data.

        **The cap is the whole point.** A waterfront building's climate is
        genuinely well represented by the adjacent land cell -- the displacement
        is smaller than the 3 km grid spacing, so it is inside the method's own
        resolution and is not a substitution in any meaningful sense. A building
        on Catalina is ~30 km from the mainland; scoring it off Los Angeles
        would be a substitution, and the cap is what makes the framework refuse
        rather than quietly do it.

        Every probe is a live fetch for a cell the prefetch did not warm, so
        this is deliberately bounded and only ever reached for the ~1% of
        facilities that are off-grid at all.

        **Within a ring, every candidate is evaluated** -- the search does not
        stop at the first cell with data -- and the smallest distance wins. At
        California latitudes that ordering is fixed by geometry rather than by
        chance, because 1/32 degree of longitude is shorter on the ground than
        1/32 degree of latitude::

            E / W        2.74 - 2.92 km     (cos(lat) = 0.79 - 0.84)
            N / S        3.48 km            (one full LOCA2_CELL_KM)
            diagonals    4.43 - 4.54 km

        So an east or west neighbour always beats a north or south one, which
        always beats a diagonal. The early return once a ring yields a hit is
        sound for the same reason: ring 2's closest candidate is 5.48 km,
        beyond ring 1's farthest at 4.54 km. That rests on the grid's aspect
        ratio, not on ring geometry alone -- at a latitude where cos(lat)
        collapses, a two-step longitudinal move could undercut a one-step
        latitudinal one. Not a concern for a California framework, but the
        invariant is narrower than it looks.

        **Ties resolve by iteration order, and the ties are not rare.** East
        and west are ALWAYS exactly equidistant -- same |dj|, same latitude --
        as are north and south. The comparison below is strict (``<``), so the
        first candidate visited wins, and ``di`` runs south-to-north outside
        ``dj`` running west-to-east::

            SW, S, SE, W, E, NW, N, NE

        Therefore **west wins over east, and south over north**, whenever both
        carry data. That is arbitrary: it follows from loop order, not from any
        claim that the western cell is the better representative. It is kept
        because it is deterministic and reproducible, and because changing it
        would silently move every substituted facility already published.

        In practice a tie is usually broken honestly before it is reached -- a
        facility is off-grid because it is coastal, and a coastal cell normally
        has ocean on one side. A site on a narrow spit or beside an inland
        water body can hit a real tie, and the census records only the chosen
        cell, not that a tie existed.
        """
        import math

        best: tuple[float, float, float] | None = None
        for ring in range(1, max_rings + 1):
            for di in range(-ring, ring + 1):
                for dj in range(-ring, ring + 1):
                    # Only the new perimeter; inner rings were tried already.
                    if max(abs(di), abs(dj)) != ring:
                        continue
                    cand_lat = lat + di * LOCA2_CELL_DEG
                    cand_lon = lon + dj * LOCA2_CELL_DEG
                    if not self.has_grid_data(
                        cand_lat,
                        cand_lon,
                        scenario=scenario,
                        start_year=start_year,
                        end_year=end_year,
                    ):
                        continue
                    dlat = (cand_lat - lat) * 111.32
                    dlon = (cand_lon - lon) * 111.32 * math.cos(math.radians(lat))
                    km = math.hypot(dlat, dlon)
                    if best is None or km < best[2]:
                        best = (cand_lat, cand_lon, km)
            if best is not None:
                # Nearest within this ring wins; a farther ring cannot beat it.
                log.info(
                    "off-grid (%.4f, %.4f): using nearest land cell (%.4f, %.4f), "
                    "%.2f km away -- inside the %.1f km grid spacing, so within "
                    "the method's own resolution (#199)",
                    lat,
                    lon,
                    best[0],
                    best[1],
                    best[2],
                    LOCA2_CELL_KM,
                )
                return best
        return None

    def fetch_points_cached(
        self,
        variable: str,
        points: Sequence[tuple[float, float]],
        scenario: str,
        start_year: int,
        end_year: int,
        *,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
        batch: int | None = None,
    ) -> list[Any]:
        """Many-point :meth:`fetch_point_cached`, one store-open per store (#189).

        Semantically a loop over :meth:`fetch_point_cached` -- same cache paths,
        same files, same returned arrays, in input order. The difference is
        purely how the misses are fetched: the single-point path reopens every
        per-GCM Zarr store for each cell, and this one opens each store once and
        selects every missing cell from it.

        That is the whole of #189. Statewide, cell-major does 1,514 cells x 21
        specs x ~65 stores = 2.07M opens against ~1,365 distinct stores; the
        payload is one grid point per open, so the cost is opens, not transfer.

        **The cache contract is unchanged and must stay that way.** Every hit is
        served from the same per-cell file, every miss writes the same per-cell
        file through the same atomic path, and no reader anywhere needs to know
        which route produced it.

        Points in the same LOCA2 cell collapse to one fetch and one file, so
        passing a clustered portfolio directly is fine -- CDCR's 3,739
        facilities are 38 cells.
        """
        cache_dir = self._cache_dir
        if cache_dir is None:
            # No cache means no per-cell dedup and nothing to write, but the
            # store-open saving is the point and survives regardless.
            return self.fetch_points(
                variable,
                points,
                scenario,
                start_year,
                end_year,
                timescale=timescale,
                downscaling_method=downscaling_method,
                batch=batch,
            )

        # Collapse to distinct cells first. Order is preserved so the fetch is
        # coordinate-coherent, which keeps neighbouring cells in the same chunk.
        cell_of: list[tuple[int, int]] = []
        order: list[tuple[int, int]] = []
        seen: set[tuple[int, int]] = set()
        for lat, lon in points:
            cell = snap_to_loca2_cell(lat, lon)
            cell_of.append(cell)
            if cell not in seen:
                seen.add(cell)
                order.append(cell)

        paths = {
            cell: self.cell_cache_path(
                variable,
                scenario,
                start_year,
                end_year,
                cell[0],
                cell[1],
                timescale=timescale,
                downscaling_method=downscaling_method,
            )
            for cell in order
        }

        # Representative point per cell -- any point in the cell snaps to the
        # same centre, so the first one is as good as any.
        rep: dict[tuple[int, int], tuple[float, float]] = {}
        for (lat, lon), cell in zip(points, cell_of, strict=True):
            rep.setdefault(cell, (lat, lon))

        by_cell: dict[tuple[int, int], Any] = {}
        misses: list[tuple[int, int]] = []
        for cell in order:
            path = paths[cell]
            if not path.exists():
                misses.append(cell)
                continue
            # Unreadable is a MISS, not a failure (#185) -- exactly as in
            # fetch_point_cached. A truncated NetCDF from an interrupted write
            # must not become a permanent hit.
            try:
                by_cell[cell] = _load_cached_dataarray(path)
            except Exception:
                if discard_unreadable_cache(path):
                    misses.append(cell)
                else:
                    raise

        if misses:
            log.info(
                "cell-cache: %d hit / %d miss for %s %s %d-%d",
                len(order) - len(misses),
                len(misses),
                variable,
                scenario,
                start_year,
                end_year,
            )
            fetched = self.fetch_points(
                variable,
                [rep[cell] for cell in misses],
                scenario,
                start_year,
                end_year,
                timescale=timescale,
                downscaling_method=downscaling_method,
                batch=batch,
            )
            for cell, result in zip(misses, fetched, strict=True):
                path = paths[cell]
                path.parent.mkdir(parents=True, exist_ok=True)
                _save_cached_dataarray(result, path)
                by_cell[cell] = result

        return [by_cell[cell] for cell in cell_of]

    def fetch_points(
        self,
        variable: str,
        points: Sequence[tuple[float, float]],
        scenario: str,
        start_year: int,
        end_year: int,
        *,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
        batch: int | None = None,
    ) -> list[Any]:
        """Uncached many-point fetch. See :meth:`fetch_points_cached`.

        Only the ``direct_s3`` backend can do this; climakitae has no
        multi-point entry point, so that backend falls back to a plain loop and
        simply does not get the speedup.
        """
        if not points:
            return []
        if self._fetch_backend != "direct_s3":
            return [
                self.fetch_point(
                    variable,
                    lat,
                    lon,
                    scenario,
                    start_year,
                    end_year,
                    timescale=timescale,
                    downscaling_method=downscaling_method,
                )
                for lat, lon in points
            ]

        if timescale != "daily" or downscaling_method != "Statistical":
            # Let the single-point path raise the specific NotImplementedError,
            # so the message a caller sees does not depend on which entry point
            # they happened to use.
            lat, lon = points[0]
            self._fetch_via_zarr(
                variable=variable,
                lat=lat,
                lon=lon,
                scenario=scenario,
                start_year=start_year,
                end_year=end_year,
                timescale=timescale,
                downscaling_method=downscaling_method,
            )

        from cal_resilience.data_sources._cal_adapt_zarr import (
            DEFAULT_CELL_BATCH,
            fetch_points_via_zarr,
        )

        log.info(
            "Cal-Adapt fetch (direct_s3, store-major): variable=%s scenario=%s "
            "years=%d-%d points=%d",
            variable,
            scenario,
            start_year,
            end_year,
            len(points),
        )
        return fetch_points_via_zarr(
            self._get_zarr_catalog(),
            variable=variable,
            points=list(points),
            scenario=scenario,
            start_year=start_year,
            end_year=end_year,
            batch=DEFAULT_CELL_BATCH if batch is None else batch,
        )
