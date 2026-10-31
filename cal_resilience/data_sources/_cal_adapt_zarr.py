"""Cal-Adapt Zarr-store URL resolver.

The cae-zarr.csv catalog at
``https://cadcat.s3.amazonaws.com/cae-zarr.csv`` enumerates every
Zarr store in the public ``cadcat`` S3 bucket. Each row describes one
(activity, source, experiment, member, table, variable, grid)
combination and points at the corresponding ``s3://...`` path.

This module provides a small, in-memory index over that catalog so
``CalAdaptSource`` can resolve a single Zarr URL for a given fetch
request without going through climakitae's intake-esm wrapper. It is
the foundation of the Architecture D direct-S3-access path documented
in ``notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb``;
the recon found that a 1-cell x 30-year fetch via lazy
``xr.open_zarr`` takes 76-125 s (vs 300-600 s typical for the
climakitae path) and removes the ``cae-collection.json`` catalog-
endpoint dependency.

The module is read-only: catalog rows in, S3 URLs out. No I/O happens
until ``ZarrCatalog`` is constructed; once constructed, ``resolve()``
and ``list_simulations()`` are pure lookups. The catalog can be
constructed either from the live URL or from a local CSV path (the
tests use a small fixture).

Public surface:

* :class:`ZarrSpec` - frozen tuple describing one Zarr store.
* :class:`ZarrCatalog` - in-memory index over cae-zarr.csv.
* :data:`EXPERIMENT_ID_MAP` - internal scenario id -> cae-zarr experiment_id.
* :data:`DEFAULT_CAE_ZARR_CSV_URL` - the canonical catalog URL.
"""

from __future__ import annotations

import contextlib
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

import xarray as xr

if TYPE_CHECKING:
    from collections.abc import Sequence

log = logging.getLogger(__name__)


# The canonical Cal-Adapt Zarr catalog. Cal-Adapt publishes this CSV
# alongside the data in the same bucket so any client can resolve
# Zarr URLs without the intake-esm catalog endpoint.
DEFAULT_CAE_ZARR_CSV_URL = "https://cadcat.s3.amazonaws.com/cae-zarr.csv"


# Internal scenario id (as the framework uses it in config + CLI) ->
# cae-zarr.csv ``experiment_id`` value. The catalog's ids match the
# CMIP6 SSP short codes; the framework's pretty ids include the dash.
# Both pretty ("ssp3-7.0") and short ("ssp370") forms map to the same
# catalog id ("ssp370") so callers can use either.
EXPERIMENT_ID_MAP: dict[str, str] = {
    "historical": "historical",
    "ssp2-4.5": "ssp245",
    "ssp245": "ssp245",
    "ssp3-7.0": "ssp370",
    "ssp370": "ssp370",
    "ssp5-8.5": "ssp585",
    "ssp585": "ssp585",
}


# Default values for the structural axes of cal-resilience's hazard
# library: LOCA2-Hybrid statistical downscaling, daily timescale,
# California-hybrid grid label.
DEFAULT_LOCA2_ACTIVITY_ID = "LOCA2"
DEFAULT_LOCA2_TABLE_ID = "day"
DEFAULT_LOCA2_GRID_LABEL = "d03"

# An ensemble fetch reads one Zarr store PER GCM member (~62-70 of them). Each
# store open+point-read is independent I/O that spends almost all its wall-clock
# waiting on S3, so overlapping them helps -- but far less than the thread count
# suggests, because zarr routes every read through ONE global asyncio loop per
# process (``zarr.core.sync``) whose own pool sits behind
# ``async.concurrency`` (default 10). Extra caller threads queue on that loop
# rather than adding parallelism.
#
# Measured, one 62-store ensemble fetch, single process (#158):
#
#   concurrency   elapsed   speedup   peak threads
#   ----------------------------------------------
#             1    613.8s     1.00x             14
#             4    373.9s     1.64x             39
#            12    354.0s     1.73x            103
#
# 12 buys 5% over 4 while nearly tripling the thread count, and each thread
# carries memory: at ``--parallelism 3`` the prefetch held 17.4 GB and made no
# progress in 5h44m. The knee is at 4, so that is the default. Override via
# CAL_ADAPT_ZARR_CONCURRENCY. A warm (cache-hit) fetch never reaches this path.
ZARR_FETCH_CONCURRENCY = max(1, int(os.environ.get("CAL_ADAPT_ZARR_CONCURRENCY", "4")))

# Bound zarr's own global ThreadPoolExecutor. Left unset it is created with
# ``max_workers=None``, i.e. ``min(32, cpu_count + 4)`` threads PER PROCESS, on
# top of the caller threads above -- the source of the 45 idle ``zarr_pool``
# threads seen in a wedged worker. Sizing it to the caller concurrency keeps
# total threads proportional to the work actually in flight.
ZARR_POOL_MAX_WORKERS = max(
    1, int(os.environ.get("CAL_ADAPT_ZARR_POOL_WORKERS", str(ZARR_FETCH_CONCURRENCY)))
)


@dataclass(frozen=True)
class ZarrSpec:
    """A single Zarr-store descriptor.

    Mirrors the columns of ``cae-zarr.csv``. Frozen so it can be a
    cache key. ``path`` is the resolved ``s3://...`` URL when this
    spec was loaded from the catalog; constructing a spec by hand
    leaves ``path`` empty and the URL is resolved through
    :meth:`ZarrCatalog.resolve`.
    """

    activity_id: str
    source_id: str
    experiment_id: str
    member_id: str
    table_id: str
    variable_id: str
    grid_label: str
    path: str = ""


def translate_experiment_id(scenario: str) -> str:
    """Map an internal scenario id to a cae-zarr ``experiment_id`` value.

    Accepts either the framework's pretty id (``"ssp3-7.0"``) or the
    short code (``"ssp370"``); the climakitae UI label
    (``"SSP 3-7.0"``) is also tolerated for round-tripping with
    :func:`cal_resilience.data_sources.cal_adapt.translate_scenario`.

    Raises
    ------
    KeyError
        If ``scenario`` cannot be recognised.
    """
    key = scenario.strip().lower()
    if key in EXPERIMENT_ID_MAP:
        return EXPERIMENT_ID_MAP[key]
    # Tolerate the climakitae UI labels: "SSP 3-7.0", "Historical Climate"
    if key in {"historical climate"}:
        return "historical"
    if key.startswith("ssp ") and "-" in key:
        # e.g. "ssp 3-7.0" -> "ssp370"
        digits = key.replace("ssp ", "").replace("-", "").replace(".", "")
        catalog_id = f"ssp{digits}"
        if catalog_id in EXPERIMENT_ID_MAP.values():
            return catalog_id
    raise KeyError(f"unknown scenario {scenario!r}; recognised: {sorted(set(EXPERIMENT_ID_MAP))}")


class ZarrCatalog:
    """In-memory index over ``cae-zarr.csv``.

    Construction reads the CSV (URL or local path) into an indexed
    structure. Lookup methods are pure dict operations after that.

    Parameters
    ----------
    csv_path_or_url
        Either an HTTP/HTTPS URL or a local filesystem path. ``None``
        (the default) reads from :data:`DEFAULT_CAE_ZARR_CSV_URL`.

    Examples
    --------
    >>> from cal_resilience.data_sources._cal_adapt_zarr import ZarrCatalog
    >>> cat = ZarrCatalog()  # reads the live URL
    >>> # Resolve one specific Zarr store
    >>> cat.resolve(
    ...     activity_id="LOCA2",
    ...     source_id="ACCESS-CM2",
    ...     experiment_id="ssp370",
    ...     member_id="r1i1p1f1",
    ...     table_id="day",
    ...     variable_id="tasmax",
    ...     grid_label="d03",
    ... )
    's3://cadcat/loca2/ucsd/access-cm2/ssp370/r1i1p1f1/day/tasmax/d03/'

    >>> # List every (source, member) combination publishing a given
    >>> # (variable, experiment) - used by the LOCA2-Hybrid 15-GCM
    >>> # ensemble fetch.
    >>> sims = cat.list_simulations(
    ...     activity_id="LOCA2", experiment_id="ssp370",
    ...     table_id="day", variable_id="tasmax", grid_label="d03",
    ... )
    >>> sorted({s.source_id for s in sims})
    ['ACCESS-CM2', 'CESM2-LENS', 'CNRM-ESM2-1', ...]
    """

    def __init__(self, csv_path_or_url: str | None = None) -> None:
        import pandas as pd

        source = csv_path_or_url or DEFAULT_CAE_ZARR_CSV_URL
        log.info("loading Cal-Adapt Zarr catalog from %s", source)
        df = pd.read_csv(source)
        required_cols = {
            "activity_id",
            "source_id",
            "experiment_id",
            "member_id",
            "table_id",
            "variable_id",
            "grid_label",
            "path",
        }
        missing = required_cols - set(df.columns)
        if missing:
            raise ValueError(f"cae-zarr.csv missing required columns: {sorted(missing)}")

        # Build the by-tuple index (1:1 keyed lookup).
        self._df = df
        self._by_key: dict[tuple, ZarrSpec] = {}
        for record in df.to_dict(orient="records"):
            key = (
                record["activity_id"],
                record["source_id"],
                record["experiment_id"],
                record["member_id"],
                record["table_id"],
                record["variable_id"],
                record["grid_label"],
            )
            spec = ZarrSpec(
                activity_id=record["activity_id"],
                source_id=record["source_id"],
                experiment_id=record["experiment_id"],
                member_id=record["member_id"],
                table_id=record["table_id"],
                variable_id=record["variable_id"],
                grid_label=record["grid_label"],
                path=record["path"],
            )
            self._by_key[key] = spec
        log.info(
            "Zarr catalog loaded: %d total stores; activities=%s",
            len(self._by_key),
            sorted(df["activity_id"].unique()),
        )

    @property
    def size(self) -> int:
        """Total number of Zarr stores in the catalog."""
        return len(self._by_key)

    def resolve(
        self,
        *,
        activity_id: str,
        source_id: str,
        experiment_id: str,
        member_id: str,
        table_id: str,
        variable_id: str,
        grid_label: str,
    ) -> str:
        """Return the ``s3://`` URL for a single Zarr store.

        Raises
        ------
        KeyError
            If no row in the catalog matches the requested tuple.
        """
        key = (
            activity_id,
            source_id,
            experiment_id,
            member_id,
            table_id,
            variable_id,
            grid_label,
        )
        try:
            return self._by_key[key].path
        except KeyError as exc:
            raise KeyError(
                f"no Zarr store for spec {key}; check that the cae-zarr.csv "
                f"catalog entries you expect are present"
            ) from exc

    def list_simulations(
        self,
        *,
        activity_id: str,
        experiment_id: str,
        table_id: str,
        variable_id: str,
        grid_label: str,
    ) -> list[ZarrSpec]:
        """Return every (source_id, member_id) combination matching the axes.

        For a single (variable, experiment) under LOCA2-Hybrid daily,
        this yields the per-GCM Zarr stores that the framework's
        ensemble fetch needs to concat along the ``simulation`` dim.

        The result is ordered by ``(source_id, member_id)`` for
        deterministic output across runs.
        """
        out = [
            spec
            for spec in self._by_key.values()
            if spec.activity_id == activity_id
            and spec.experiment_id == experiment_id
            and spec.table_id == table_id
            and spec.variable_id == variable_id
            and spec.grid_label == grid_label
        ]
        out.sort(key=lambda s: (s.source_id, s.member_id))
        return out

    def list_sources(
        self,
        *,
        activity_id: str,
        experiment_id: str,
        table_id: str,
        variable_id: str,
        grid_label: str,
    ) -> list[str]:
        """Return the distinct ``source_id`` values for these axes.

        Convenience wrapper over :meth:`list_simulations`.
        """
        sims = self.list_simulations(
            activity_id=activity_id,
            experiment_id=experiment_id,
            table_id=table_id,
            variable_id=variable_id,
            grid_label=grid_label,
        )
        return sorted({spec.source_id for spec in sims})

    def __repr__(self) -> str:
        return f"ZarrCatalog(stores={self.size})"


def loca2_hybrid_simulation_label(spec: ZarrSpec) -> str:
    """Construct the climakitae-compatible ``simulation`` dim label for a spec.

    The framework's hazard library expects ``simulation`` coords like
    ``LOCA2_ACCESS-CM2_r1i1p1f1`` matching what climakitae returns.
    Direct-S3 fetches need to label per-store concatenation results
    with the same convention so downstream code is unchanged.
    """
    return f"{spec.activity_id}_{spec.source_id}_{spec.member_id}"


def filter_specs(
    specs: Sequence[ZarrSpec],
    *,
    sources: Sequence[str] | None = None,
) -> list[ZarrSpec]:
    """Return ``specs`` filtered to the requested ``source_id`` set.

    If ``sources`` is ``None``, returns the input unchanged. When
    provided, preserves the input order. Used by callers that want
    to constrain the LOCA2 ensemble to a subset (e.g. a 4-GCM
    sensitivity test).
    """
    if sources is None:
        return list(specs)
    wanted = set(sources)
    return [spec for spec in specs if spec.source_id in wanted]


# ----------------------------------------------------------------------
# Direct-S3 fetch
# ----------------------------------------------------------------------


# Default anonymous access for the public cadcat bucket. Callers can
# pass ``storage_options={'anon': True, ...}`` (or AWS-credentialed
# options) to override.
DEFAULT_STORAGE_OPTIONS = {"anon": True}


def _bound_zarr_thread_pool() -> None:
    """Cap zarr's process-global thread pool at :data:`ZARR_POOL_MAX_WORKERS`.

    ``zarr.core.sync`` lazily builds one ``ThreadPoolExecutor`` per process from
    ``config['threading.max_workers']``, which defaults to ``None`` — i.e.
    ``min(32, cpu_count + 4)``. Those threads are *additional* to the caller
    threads in :func:`fetch_point_via_zarr`, and they are what showed up as ~45
    idle ``zarr_pool`` threads in a wedged prefetch worker (#158).

    Must run before the first zarr read, because the pool is built once and
    cached for the process lifetime. Best-effort: zarr's config layout is not a
    public API, so a version that does not expose this key leaves the default
    in place rather than failing the fetch.
    """
    try:
        import zarr

        if zarr.config.get("threading.max_workers", None) is None:
            zarr.config.set({"threading.max_workers": ZARR_POOL_MAX_WORKERS})
            log.debug("bounded zarr global thread pool to %d", ZARR_POOL_MAX_WORKERS)
    except Exception as exc:  # pragma: no cover - depends on zarr internals
        log.debug("could not bound zarr thread pool: %r", exc)


def _open_store_for(path: str, storage: dict) -> xr.Dataset:
    """Open a cadcat Zarr store, preferring its consolidated metadata.

    Every cadcat LOCA2 store publishes ``.zmetadata`` (verified against the
    bucket), which collapses the per-array metadata GETs of an unconsolidated
    open into a single request. Measured ~1.3x faster warm and ~3x cold
    (2.21 s -> 0.73 s per store), and the metadata path is the part that
    multiplies across ~65 stores.

    Falls back to an unconsolidated open if a store ever lacks it, so a catalog
    addition without ``.zmetadata`` degrades in speed rather than failing.

    Module-level so the single-point and multi-point paths share one
    implementation -- they must open stores identically or their results could
    diverge for reasons unrelated to the selection.
    """
    # Storage options apply to a URL (``s3://``); zarr refuses them for a local
    # path, which the gather tests and any local mirror use.
    opts = storage if "://" in str(path) else None
    try:
        return xr.open_zarr(path, storage_options=opts, consolidated=True)
    except (KeyError, ValueError, FileNotFoundError) as exc:
        log.debug("no consolidated metadata for %s (%r); opening unconsolidated", path, exc)
        return xr.open_zarr(path, storage_options=opts, consolidated=False)


#: Cells read per vectorised pass. The read cost is near-flat in point count --
#: measured 7.2 s for 5 points and 8.9 s for 200 against one cadcat store, i.e.
#: 1.44 s/point falling to 0.045 s/point -- because scattered points pull whole
#: chunks either way. Batching therefore costs almost nothing per extra cell and
#: exists only to bound peak memory: one extended-range spec (2015-2099 daily)
#: is ~1.3 MB per cell, so 200 cells is ~250 MB per store in flight.
DEFAULT_CELL_BATCH = 200


def normalise_daily_time(da: xr.DataArray) -> xr.DataArray:
    """Put one store's daily window on the shared time axis, and load it.

    Every reader of a LOCA2-Hybrid store does the same three steps, in this
    order (the single-point and batch fetches here, and the gridded gather of
    proposal 0012):

    1. ``convert_calendar("proleptic_gregorian")``, so a concat across GCMs
       aligns. It interpolates leap-day NaNs for noleap stores. Older xarray
       builds without it pass through.
    2. ``compute()``.
    3. **Floor each timestamp to the day.** Per-GCM stores hold daily values at
       sim-specific times of day (some 00:00, some 12:00, some noleap offsets
       that ``convert_calendar`` maps to non-canonical times). Without
       flooring, the cross-sim concat outer-joins those distinct timestamps
       into two or more rows per real day, half or more of them NaN. At
       Catalina-style edge-of-domain cells, where no two sims share a
       timestamp, the result is 100% NaN and indicators silently read zero.
    """
    with contextlib.suppress(AttributeError, TypeError):
        da = da.convert_calendar("proleptic_gregorian", missing=float("nan"))
    loaded = da.compute()
    return loaded.assign_coords(time=loaded["time"].dt.floor("D"))


def fetch_points_via_zarr(
    catalog: ZarrCatalog,
    *,
    variable: str,
    points: Sequence[tuple[float, float]],
    scenario: str,
    start_year: int,
    end_year: int,
    activity_id: str = DEFAULT_LOCA2_ACTIVITY_ID,
    table_id: str = DEFAULT_LOCA2_TABLE_ID,
    grid_label: str = DEFAULT_LOCA2_GRID_LABEL,
    sources: Sequence[str] | None = None,
    storage_options: dict | None = None,
    batch: int = DEFAULT_CELL_BATCH,
) -> list[xr.DataArray]:
    """Fetch MANY ``(lat, lon)`` series in one pass per store (#189).

    Returns one DataArray per input point, in input order, each shaped exactly
    like :func:`fetch_point_via_zarr`'s result -- so a caller can write the same
    per-cell cache files and nothing downstream can tell the difference.

    **Why this exists.** The single-point path opens every per-GCM store to read
    one grid cell. Statewide that is 1,514 cells x 21 specs x ~65 stores = 2.07
    million opens against only ~1,365 distinct stores, each therefore opened
    ~1,500 times. Measured cold on EC2, that is 2,305 worker-hours -- 6.4 days
    even at 15 workers. The payload is a single point per store, so the runtime
    is open overhead, not transfer.

    Opening each store once and selecting all points from it collapses the opens
    to ~1,365. xarray's array indexers make the multi-point select a single
    operation, and the result is bit-identical to N separate selects.

    The single-point function is kept, not replaced: the assessment does genuine
    one-off reads and should not pay batching complexity for them.
    """
    if not points:
        return []

    experiment_id = translate_experiment_id(scenario)
    specs = catalog.list_simulations(
        activity_id=activity_id,
        experiment_id=experiment_id,
        table_id=table_id,
        variable_id=variable,
        grid_label=grid_label,
    )
    specs = filter_specs(specs, sources=sources)
    if not specs:
        raise ValueError(
            f"no Zarr stores match activity={activity_id!r} "
            f"experiment={experiment_id!r} table={table_id!r} "
            f"variable={variable!r} grid={grid_label!r} sources={sources!r}"
        )

    storage = storage_options if storage_options is not None else DEFAULT_STORAGE_OPTIONS
    time_slice = slice(f"{start_year}-01-01", f"{end_year}-12-31")
    _bound_zarr_thread_pool()

    log.info(
        "Cal-Adapt direct-S3 multi-point fetch: variable=%s scenario=%s -> %s "
        "experiment %s, %d simulations x %d points",
        variable,
        scenario,
        activity_id,
        experiment_id,
        len(specs),
        len(points),
    )

    lats = [float(la) for la, _ in points]
    lons = [float(lo) for _, lo in points]

    def _load_one(spec: ZarrSpec) -> list[xr.DataArray]:
        """All requested points from ONE store. Mirrors the single-point
        loader's normalisation exactly so the two produce identical output."""
        ds = _open_store_for(spec.path, storage)
        var_name = variable if variable in ds.data_vars else next(iter(ds.data_vars))
        label = loca2_hybrid_simulation_label(spec)
        out: list[xr.DataArray] = []
        for start in range(0, len(points), batch):
            la = xr.DataArray(lats[start : start + batch], dims="cell")
            lo = xr.DataArray(lons[start : start + batch], dims="cell")
            sub = ds[var_name].sel(lat=la, lon=lo, method="nearest").sel(time=time_slice)
            sub = normalise_daily_time(sub)
            for i in range(sub.sizes["cell"]):
                one = sub.isel(cell=i, drop=True)
                out.append(one.expand_dims(simulation=[label]).reset_coords(drop=True))
        return out

    if len(specs) > 1 and ZARR_FETCH_CONCURRENCY > 1:
        pool = ThreadPoolExecutor(max_workers=min(ZARR_FETCH_CONCURRENCY, len(specs)))
        try:
            per_spec = list(pool.map(_load_one, specs))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    else:
        per_spec = [_load_one(spec) for spec in specs]

    # Transpose (spec-major -> point-major) and concat each point's members.
    results: list[xr.DataArray] = []
    for i in range(len(points)):
        members = [per_spec[j][i] for j in range(len(per_spec))]
        r = xr.concat(members, dim="simulation", join="exact")
        if "time" in r.dims and "simulation" in r.dims:
            r = r.transpose("time", "simulation")
        results.append(r)
    return results


def fetch_point_via_zarr(
    catalog: ZarrCatalog,
    *,
    variable: str,
    lat: float,
    lon: float,
    scenario: str,
    start_year: int,
    end_year: int,
    activity_id: str = DEFAULT_LOCA2_ACTIVITY_ID,
    table_id: str = DEFAULT_LOCA2_TABLE_ID,
    grid_label: str = DEFAULT_LOCA2_GRID_LABEL,
    sources: Sequence[str] | None = None,
    storage_options: dict | None = None,
) -> xr.DataArray:
    """Fetch a single (lat, lon) time series across the LOCA2-Hybrid ensemble.

    Opens one Zarr store per (source_id, member_id) combination, selects
    the nearest grid cell, restricts to the requested year window, and
    concatenates per-simulation arrays along a ``simulation`` dim. The
    return shape ``(time, simulation)`` matches what climakitae's
    ``CalAdaptSource.fetch_point`` produces, so downstream hazard
    modules consume direct-S3 output unchanged.

    Calendar normalisation: per-GCM stores can use ``noleap`` /
    ``standard`` / ``360_day`` calendars. Each per-simulation array is
    converted to ``proleptic_gregorian`` via
    :meth:`xarray.DataArray.convert_calendar` (``missing=NaN``) before
    the concat so the time axis aligns cleanly. Downstream callers
    that compute annual / monthly statistics get NaN-tolerant grouped
    aggregations for free.

    Parameters
    ----------
    catalog
        Pre-loaded :class:`ZarrCatalog`. The caller pays the
        ~one-time cost of reading ``cae-zarr.csv`` exactly once and
        reuses the catalog for every fetch.
    variable
        CMIP6 short name (``"tasmax"``, ``"tasmin"``, ``"pr"``,
        ``"wspeed"`` for the LOCA2-Hybrid hazard library). Must be a
        ``variable_id`` value present in the catalog under the
        requested axes.
    lat, lon
        Point coordinates. The function uses
        ``.sel(method='nearest')`` so any (lat, lon) within the
        California domain works.
    scenario
        Internal scenario id (``"historical"``, ``"ssp3-7.0"``,
        ``"ssp370"``, ``"ssp245"``, ``"ssp585"``). Translated to the
        catalog's ``experiment_id`` via :func:`translate_experiment_id`.
    start_year, end_year
        Inclusive year window. The function uses
        ``slice(f'{start_year}-01-01', f'{end_year}-12-31')`` after
        opening each store.
    activity_id, table_id, grid_label
        Catalog axes. Defaults match the LOCA2-Hybrid daily-d03 axes
        the framework's Pattern A hazards use.
    sources
        Optional subset of ``source_id`` values; ``None`` (default)
        uses every GCM the catalog publishes for these axes (~15 for
        LOCA2-Hybrid). Useful for narrowing the ensemble to a few
        GCMs for testing.
    storage_options
        Passed verbatim to :func:`xarray.open_zarr`. Defaults to
        anonymous S3 access.

    Returns
    -------
    xarray.DataArray
        Dims ``(time, simulation)`` with simulation labels
        ``LOCA2_<source_id>_<member_id>`` (per
        :func:`loca2_hybrid_simulation_label`). Time axis is the
        union of per-GCM date ranges in proleptic_gregorian calendar.

    Raises
    ------
    ValueError
        If the catalog yields zero specs for the requested axes (e.g.
        an unknown ``variable`` or no GCM publishes the requested
        ``experiment_id``).
    """
    experiment_id = translate_experiment_id(scenario)
    specs = catalog.list_simulations(
        activity_id=activity_id,
        experiment_id=experiment_id,
        table_id=table_id,
        variable_id=variable,
        grid_label=grid_label,
    )
    if sources is not None:
        specs = filter_specs(specs, sources=sources)
    if not specs:
        raise ValueError(
            f"no Zarr stores match activity={activity_id!r} "
            f"experiment={experiment_id!r} table={table_id!r} "
            f"variable={variable!r} grid={grid_label!r} "
            f"sources={sources!r}"
        )

    storage = storage_options if storage_options is not None else DEFAULT_STORAGE_OPTIONS
    time_slice = slice(f"{start_year}-01-01", f"{end_year}-12-31")
    _bound_zarr_thread_pool()

    log.info(
        "Cal-Adapt direct-S3 fetch: variable=%s scenario=%s -> %s experiment %s, %d simulations",
        variable,
        scenario,
        activity_id,
        experiment_id,
        len(specs),
    )

    def _load_one(spec: ZarrSpec) -> xr.DataArray:
        """Open one per-GCM store and extract the single-cell time window. Pure
        per-spec work (no shared state), so it is safe to run concurrently."""
        ds = _open_store_for(spec.path, storage)
        var_name = variable if variable in ds.data_vars else next(iter(ds.data_vars))
        cell = ds[var_name].sel(lat=lat, lon=lon, method="nearest")
        windowed = cell.sel(time=time_slice)
        loaded = normalise_daily_time(windowed)
        loaded = loaded.expand_dims(simulation=[loca2_hybrid_simulation_label(spec)])
        # Drop the single-cell lat/lon scalar coords so downstream code
        # doesn't have to be defensive about extra dims.
        return loaded.reset_coords(drop=True)

    # Fetch the per-GCM stores concurrently — each is independent S3 I/O, so
    # overlapping them turns a ~14 min sequential cold fetch into ~1-2 min.
    # ThreadPoolExecutor.map preserves spec order, so the concat below is
    # deterministic and identical to the previous sequential result.
    if len(specs) > 1 and ZARR_FETCH_CONCURRENCY > 1:
        # NOT `with ThreadPoolExecutor(...)`. Its __exit__ calls
        # shutdown(wait=True), which joins the worker threads -- so if the
        # caller's SIGALRM watchdog fires mid-fetch (CAL_ADAPT_FETCH_TIMEOUT),
        # the TimeoutError unwinds straight into a join on threads still
        # blocked in S3 reads and the process parks forever. That turns a
        # bounded timeout into an unbounded hang, which is how a prefetch ended
        # up holding three cores for 5h44m (#158).
        #
        # Shutting down with wait=False lets the exception propagate
        # immediately. The orphaned threads are daemon-free but harmless: they
        # finish their read and exit, and the prefetch worker is a short-lived
        # process in any case.
        pool = ThreadPoolExecutor(max_workers=min(ZARR_FETCH_CONCURRENCY, len(specs)))
        try:
            per_sim = list(pool.map(_load_one, specs))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    else:
        per_sim = [_load_one(spec) for spec in specs]

    # join="exact" requires every sim to share the same time index; the
    # floor("D") step above guarantees that. If some future climakitae
    # version produces sims with truly different day coverage, the
    # exact-join will raise rather than silently producing NaN-padded
    # garbage as the outer-join did before.
    result = xr.concat(per_sim, dim="simulation", join="exact")
    # Match climakitae's ``(time, simulation)`` dim order so downstream
    # hazard modules see the same shape regardless of backend.
    if "time" in result.dims and "simulation" in result.dims:
        result = result.transpose("time", "simulation")
    return result
