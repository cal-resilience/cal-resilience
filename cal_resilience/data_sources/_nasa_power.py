"""NASA POWER — an independent gridded cross-check, NOT a scoring input.

POWER (Prediction of Worldwide Energy Resources, NASA Langley) publishes
meteorology from MERRA-2 reanalysis and solar from CERES SYN1deg / GEWEX SRB /
FLASHFlux, as Analysis-Ready Cloud-Optimized Zarr on anonymous S3.

**Why this exists**

Not to score anything. The framework is building-scale on LOCA2-Hybrid at
1/32 degree -- about 3 km -- and POWER is:

    meteorology   0.5 deg lat x 0.625 deg lon   ~55 km    ~300x coarser by area
    solar         1.0 deg x 1.0 deg             ~100 km   ~1000x coarser by area

A single POWER solar cell spans the width of the Central Valley. Sampling it
per building would be a category error, and `cal_adapt_data_acquisition.md`
commits the framework to single-nearest-cell at LOCA2's native resolution.

What POWER offers instead is **independence**. It is a different lineage --
reanalysis plus satellite, not downscaled CMIP6 -- estimating the same fields.
Three specific uses motivated this adapter:

1. **#247**, open: the ETo validation to date tests the *implementation*
   against CIMIS station inputs, and as `projected_eto_dataset.md` states, "is
   NOT a validation of the LOCA2 inputs the framework actually runs on, and
   cannot be." POWER can cross-check those inputs at regional aggregate scale,
   which point stations cannot.

2. **Wind height.** LOCA2 publishes 10 m wind only, and
   `hazards/_penman_monteith.py` adjusts it to 2 m with FAO-56 eq. 47 -- an
   adjustment the memo flags as "least reliable over complex terrain -- much of
   California". POWER carries BOTH ``WS2M`` and ``WS10M``, so the adjustment's
   error can be measured rather than assumed. This is the most concrete thing
   POWER offers this project.

3. **EVPTRNS**, an independent evapotranspiration estimate.

**Two limitations that are not worked around here**

POWER's daily meteorology has ``RH2M`` (mean) but no ``RH2M_MIN``/``RH2M_MAX``
-- verified against the store's consolidated metadata, 77 arrays, neither
present. ASCE Penman-Monteith needs both bounds. They are derivable FAO-56
style from ``T2MDEW`` with ``T2M_MIN``/``T2M_MAX``, but a derived RHmin is not
an observation and this adapter will not present one as such. ``T2MDEW`` is
exposed; the derivation belongs to whoever takes responsibility for it.

Peer-reviewed ETo comparisons report POWER's temperature, solar and humidity
usable but its **wind speed unsuitable** for ETo. Use (2) above is therefore
about measuring our own adjustment, never about adopting POWER wind.

**The pipeline does not go through POWER's MCP server, deliberately.** One does
exist and is first-party -- https://power.larc.nasa.gov/ai/mcp, v1.0.0-beta --
and it is worth attaching for interactive exploration. But a hazard assessment
must be cache-first, offline-reproducible and re-runnable years later against
identical bytes, and a live call at query time is none of those. The Zarr store
gives the same data in bulk without the round trip. See
docs/methods/nasa_power_assessment.md.
"""

from __future__ import annotations

import logging
import os
import pathlib
from typing import ClassVar

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

#: Zarr stores, keyed by collection. HTTPS rather than ``s3://`` because that is
#: the form POWER's own tutorial uses and it needs no credential chain at all --
#: ``fsspec`` treats it as a plain HTTP mapper.
POWER_STORES: dict[str, str] = {
    "merra2": (
        "https://nasa-power.s3.us-west-2.amazonaws.com"
        "/merra2/temporal/power_merra2_daily_temporal_lst.zarr"
    ),
    "syn1deg": (
        "https://nasa-power.s3.us-west-2.amazonaws.com"
        "/syn1deg/temporal/power_syn1deg_daily_temporal_lst.zarr"
    ),
    # GEWEX SRB, frozen at 2000-12-31. The POWER *API* presents solar as one
    # 1984-present series by stitching SRB to CERES SYN1deg; the Zarr does not
    # -- they are separate stores with a sensor-lineage seam at 2001-01-01.
    # Kept reachable, never auto-spliced: a discontinuity in the middle of a
    # trend comparison is how a validation produces a confident wrong answer.
    "srb": (
        "https://nasa-power.s3.us-west-2.amazonaws.com"
        "/srb/temporal/power_srb_daily_temporal_lst.zarr"
    ),
}

#: Bucket-root manifest of the last date each collection actually carries.
#: Load-bearing -- see PowerCoverageError.
COVERAGE_MANIFEST_URL = "https://nasa-power.s3.us-west-2.amazonaws.com/last_available.json"

#: First real year each collection carries. The manifest gives only the *last*
#: date; the start is a fixed property of each store. A request that reaches
#: before this returns a silently-shortened series (xarray slices from the axis
#: start), so it is bounded like the NaN tail rather than left to truncate
#: quietly. merra2 1981; syn1deg 2001 (the CERES era -- SRB covers 1984-2000);
#: srb 1984.
COVERAGE_START: dict[str, int] = {"merra2": 1981, "syn1deg": 2001, "srb": 1984}

#: Grid resolution in degrees (lat, lon) per collection. Travels with every
#: result so a caller cannot silently treat the 1-degree solar grid as if it
#: were the half-degree meteorology grid, let alone as if it were LOCA2.
POWER_RESOLUTION_DEG: dict[str, tuple[float, float]] = {
    "merra2": (0.5, 0.625),
    "syn1deg": (1.0, 1.0),
    "srb": (1.0, 1.0),
}

#: For contrast in provenance: the grid the framework actually scores on.
LOCA2_RESOLUTION_DEG = 1.0 / 32.0

DEFAULT_CACHE_DIR = pathlib.Path("data/interim/nasa_power_cache")


class PowerCoverageError(ValueError):
    """Raised when a request runs past the data the store actually holds.

    **The POWER Zarr time axes are pre-allocated and NaN-filled.** The daily
    merra2 store's axis runs to 2029-12-31 while real data ends 2026-07-31 --
    1,249 trailing days of NaN. `.sel(time=slice(...))` past the real end
    returns those silently, as a full-length series of nothing.

    So the bound comes from the bucket's own `last_available.json`, not from
    `ds.time[-1]`, which is a lie by construction. This raises rather than
    clipping: a validation that quietly compared against NaN would report
    perfect agreement or none at all, and neither would look like an error.
    """


class PowerCacheMiss(LookupError):
    """Raised when a cache-only read finds nothing.

    Deliberately an exception rather than a silent live fetch. Its counterpart
    in ``cal_adapt.fetch_point_cached`` returns data either way, and callers in
    ``hazards/drought.py`` and ``scripts/validate_loca2_eto_at_cimis.py`` have
    to gate on ``cell_cache_path().exists()`` to defend against it -- a cache
    miss there presents as a very slow success rather than a failure. A new API
    should not reproduce a trap the codebase already works around.
    """


@register("nasa_power")
class NasaPowerSource(DataSource):
    """Point reads from the NASA POWER Zarr stores, cache-first.

    Fronts both collections from one class because anything wanting ETo inputs
    needs meteorology *and* solar, and two adapters would push that join onto
    every caller.
    """

    name: ClassVar[str] = "nasa_power"
    source_metadata_key: ClassVar[str] = "nasa_power"

    #: Carried into `describe()`. This adapter is a cross-check; nothing in
    #: `cal_resilience/hazards/` imports it, and a test enforces that.
    scoring_eligible: ClassVar[bool] = False

    def __init__(
        self,
        cache_dir: str | pathlib.Path | None = DEFAULT_CACHE_DIR,
        *,
        allow_live_query: bool = False,
        stores: dict[str, str] | None = None,
        coverage: dict[str, str] | None = None,
    ) -> None:
        """
        Parameters
        ----------
        cache_dir
            Where point reads are memoised as NetCDF. ``None`` disables caching
            entirely, which only makes sense with ``allow_live_query=True``.
        allow_live_query
            Defaults to **False**, the opposite of most adapters here. POWER is
            a validation aid, so an unattended run should never reach the
            network for it; a caller that wants live data is doing something
            deliberate and can say so.
        stores
            Override the store URLs. Tests point this at a synthetic Zarr in
            ``tmp_path`` so no test touches the network.
        """
        self._cache_dir = pathlib.Path(cache_dir) if cache_dir is not None else None
        self._allow_live = allow_live_query
        self._stores = dict(stores) if stores is not None else dict(POWER_STORES)
        self._coverage_override = dict(coverage) if coverage is not None else None
        self._coverage: dict[str, str] | None = None
        self._open: dict[str, object] = {}

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        return self._allow_live or self._has_any_cache()

    def is_offline_ready(self) -> bool:
        # Live S3 does not count -- see DataSource.is_offline_ready.
        return self._has_any_cache()

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "provider": "NASA Langley Research Center POWER Project",
            "url": "https://power.larc.nasa.gov",
            "collections": sorted(self._stores),
            # Only the collections THIS instance actually fronts -- describe()
            # must not advertise a store it was not built with and would reject
            # with "unknown collection" (CR-5).
            "grid_resolution_deg": {
                k: list(POWER_RESOLUTION_DEG[k])
                for k in sorted(self._stores)
                if k in POWER_RESOLUTION_DEG
            },
            # The framework's own grid, quoted alongside, so a reader of any
            # provenance block sees the mismatch without going looking for it.
            "loca2_resolution_deg": round(LOCA2_RESOLUTION_DEG, 5),
            "scoring_eligible": self.scoring_eligible,
            "role": "independent cross-check of LOCA2 historical fields; not a scoring input",
            "licence": "CC BY 4.0",
        }

    # ------------------------------------------------------------------ #
    # Coverage
    # ------------------------------------------------------------------ #
    def coverage_end(self, collection: str = "merra2") -> str | None:
        """Last date ``collection`` really carries, as ``YYYY-MM-DD``.

        From the bucket manifest, memoised per instance. ``None`` when the
        manifest cannot be read and no override was supplied -- in which case
        the range check is skipped and a warning is logged, because failing
        closed on a network hiccup would be worse than the NaN tail it guards.
        """
        if self._coverage is not None:
            return self._coverage.get(collection)
        if self._coverage_override is not None:
            self._coverage = dict(self._coverage_override)
            return self._coverage.get(collection)
        try:
            import json
            import urllib.request

            with urllib.request.urlopen(COVERAGE_MANIFEST_URL, timeout=30) as fh:
                raw = json.load(fh)
            parsed: dict[str, str] = {}
            for key, entry in raw.items():
                # The manifest is not uniformly shaped: alongside the
                # per-collection dicts it carries a scalar `updated` timestamp.
                # Calling .get() on that raises, and because the exception is
                # caught below, the guard would degrade to "range check
                # skipped" -- silently giving up the NaN-tail protection this
                # method exists to provide. It only ever worked because merra2
                # is parsed before `updated` in insertion order.
                if not isinstance(entry, dict):
                    continue
                last = entry.get("temporal", {}).get("daily", {}).get("lst")
                if last:
                    parsed[key] = last
        except Exception as exc:
            # Memoise only on success (F5). A transient failure used to memoise
            # an empty dict, disabling the NaN-tail guard for the instance's whole
            # life; instead skip the check for *this* call and retry on the next
            # one -- a live fetch already accepts network cost, so a retry is fine.
            log.warning(
                "could not read POWER coverage manifest (%r); range check skipped "
                "this call, will retry",
                exc,
            )
            return None
        self._coverage = parsed
        return self._coverage.get(collection)

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def available_variables(self, collection: str = "merra2") -> tuple[str, ...]:
        """Variable names published by ``collection``."""
        ds = self._store(collection)
        return tuple(sorted(str(v) for v in ds.data_vars))

    def daily_point(
        self,
        variables: str | list[str] | tuple[str, ...],
        lat: float,
        lon: float,
        start_year: int,
        end_year: int,
        collection: str = "merra2",
    ):
        """Daily series at the grid cell nearest ``(lat, lon)``.

        Returns an ``xarray.Dataset`` with dim ``time`` and one data variable
        per requested name. Attributes record the collection, its resolution,
        and the cell centre actually read -- which can be tens of kilometres
        from the requested point, and the caller should be able to see that
        without recomputing it.
        """
        if collection not in self._stores:
            raise ValueError(f"unknown collection {collection!r}; have {sorted(self._stores)}")
        names = [variables] if isinstance(variables, str) else list(variables)
        if not names:
            raise ValueError("no variables requested")

        # Snap to the POWER cell centre and key both the cache and the fetch on
        # it, so every point inside one ~55 km cell shares a single NetCDF and the
        # cell the fetch reads is identical to the cache key by construction (F4).
        clat, clon = self._snap_to_cell(lat, lon, collection)

        cached = self._read_cache(names, clat, clon, start_year, end_year, collection)
        if cached is not None:
            return cached
        if not self._allow_live:
            raise PowerCacheMiss(
                f"no cached POWER data for {names} at ({lat}, {lon}) "
                f"{start_year}-{end_year} in {collection}; pass allow_live_query=True "
                f"to fetch it, or populate {self._cache_dir}"
            )

        # Live fetch only from here. Bound it by the manifest BEFORE fetching:
        # the POWER Zarr time axes are pre-allocated and NaN-filled past real
        # coverage, and everything downstream of a NaN tail looks like data. The
        # check lives on the live path so a cached/offline read never reaches the
        # network manifest -- cached bytes were already bounded when written, and
        # coverage_end() would otherwise stall an offline run on its 30s timeout.
        # Compare full ISO dates, not just the year: real coverage can end
        # mid-year (merra2 lst ends 2026-07-31) while the request runs to
        # end_year-12-31, so a year-granular check let the current partial year's
        # NaN tail through.
        first = COVERAGE_START.get(collection)
        if first is not None and start_year < first:
            raise PowerCoverageError(
                f"{collection} coverage starts at {first}; {start_year} is before it. "
                f"A request reaching before the store's first year returns a "
                f"silently-shortened series (xarray slices from the axis start), "
                f"not an error."
            )
        last = self.coverage_end(collection)
        if last is not None and f"{end_year}-12-31" > str(last):
            raise PowerCoverageError(
                f"{collection} carries data through {last}; a request through "
                f"{end_year}-12-31 runs past it. The store's time axis extends "
                f"further and is NaN-filled, so slicing there returns silence "
                f"rather than an error."
            )
        ds = self._fetch(
            names, clat, clon, start_year, end_year, collection, req_lat=lat, req_lon=lon
        )
        self._write_cache(ds, names, clat, clon, start_year, end_year, collection)
        return ds

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _snap_to_cell(self, lat: float, lon: float, collection: str) -> tuple[float, float]:
        """Nearest POWER grid-cell centre for ``(lat, lon)``.

        Each store is a regular grid at a fixed step (``POWER_RESOLUTION_DEG``),
        so rounding to the nearest step-multiple gives a stable per-cell key.
        Keying the cache on the snapped centre -- and selecting the fetch at that
        same centre -- collapses every point inside one ~55 km cell onto a single
        NetCDF, and makes the cell the fetch reads deterministic per key: it no
        longer depends on where inside the cell the request fell, and there is no
        midpoint tiebreak to disagree with. This is the collapse
        ``cal_adapt.fetch_point_cached`` does; POWER needs it more, since one cell
        holds far more facilities than a 3 km LOCA2 cell.
        """
        step_lat, step_lon = POWER_RESOLUTION_DEG.get(collection, (0.5, 0.625))
        return (
            round(round(lat / step_lat) * step_lat, 6),
            round(round(lon / step_lon) * step_lon, 6),
        )

    def _store(self, collection: str):
        if collection in self._open:
            return self._open[collection]
        # Opening the Zarr is a live network read, so gate it here -- the single
        # chokepoint every remote open passes through. daily_point() gates its
        # point read separately (and reaches _fetch only when live is allowed);
        # this also covers available_variables(), which otherwise opened the
        # remote store regardless of allow_live_query.
        if not self._allow_live:
            raise PowerCacheMiss(
                f"opening the POWER Zarr for {collection!r} is a live network "
                f"read, but this source was built with allow_live_query=False. "
                f"Pass allow_live_query=True to list variables or fetch an "
                f"uncached point."
            )
        import fsspec
        import xarray as xr

        url = self._stores[collection]
        mapper = fsspec.get_mapper(url)
        try:
            ds = xr.open_zarr(store=mapper, consolidated=True)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            # Same degradation as the cadcat path: a store without consolidated
            # metadata gets slower, not broken.
            log.debug("no consolidated metadata for %s (%r); opening unconsolidated", url, exc)
            ds = xr.open_zarr(store=mapper, consolidated=False)
        self._open[collection] = ds
        return ds

    def _fetch(
        self, names, lat, lon, start_year, end_year, collection, *, req_lat=None, req_lon=None
    ):
        # lat/lon are the snapped cell centre (the selection point); req_lat/
        # req_lon are the caller's original request, recorded for provenance.
        ds = self._store(collection)
        missing = [n for n in names if n not in ds.data_vars]
        if missing:
            raise KeyError(
                f"{missing} not in POWER collection {collection!r}. "
                f"Note RH2M_MIN/RH2M_MAX do not exist -- POWER publishes mean RH2M "
                f"only; derive bounds from T2MDEW with T2M_MIN/T2M_MAX if you need them."
            )
        out = (
            ds[names]
            .sel(lat=lat, lon=lon, method="nearest")
            .sel(time=slice(f"{start_year}-01-01", f"{end_year}-12-31"))
        )
        if hasattr(out, "convert_calendar"):
            out = out.convert_calendar("proleptic_gregorian", missing=float("nan"))
        res = POWER_RESOLUTION_DEG.get(collection, (None, None))
        out.attrs.update(
            {
                "power_collection": collection,
                "power_resolution_deg_lat": res[0],
                "power_resolution_deg_lon": res[1],
                "requested_lat": float(lat if req_lat is None else req_lat),
                "requested_lon": float(lon if req_lon is None else req_lon),
                "cell_lat": float(out["lat"].item()),
                "cell_lon": float(out["lon"].item()),
                "scoring_eligible": "false",
            }
        )
        return out.load()

    def _cache_path(self, names, lat, lon, start_year, end_year, collection) -> pathlib.Path | None:
        if self._cache_dir is None:
            return None
        stem = "-".join(sorted(names))
        return (
            self._cache_dir
            / collection
            / f"{stem}_{lat:+08.3f}_{lon:+09.3f}_{start_year}_{end_year}.nc"
        )

    def _read_cache(self, names, lat, lon, start_year, end_year, collection):
        path = self._cache_path(names, lat, lon, start_year, end_year, collection)
        if path is None or not path.exists():
            return None
        import xarray as xr

        try:
            return xr.load_dataset(path)
        except Exception as exc:
            # A truncated/corrupt NetCDF that reads as a permanent cache hit is
            # #185. Catch broadly: xarray's backends (netCDF4 / h5netcdf / scipy)
            # raise their own error types for a corrupt file, not just
            # OSError/ValueError, and a disposable cache file that fails to read
            # for ANY reason must be discarded and refetched, never propagated.
            log.warning("discarding unreadable POWER cache %s (%r)", path, exc)
            path.unlink(missing_ok=True)
            return None

    def _write_cache(self, ds, names, lat, lon, start_year, end_year, collection) -> None:
        path = self._cache_path(names, lat, lon, start_year, end_year, collection)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write-then-rename: an interrupted write must not leave a truncated
        # file that later reads as a cache hit (#185).
        tmp = path.with_suffix(f".partial.{os.getpid()}")
        ds.to_netcdf(tmp)
        os.replace(tmp, path)

    def _has_any_cache(self) -> bool:
        if self._cache_dir is None or not self._cache_dir.exists():
            return False
        return any(self._cache_dir.rglob("*.nc"))
