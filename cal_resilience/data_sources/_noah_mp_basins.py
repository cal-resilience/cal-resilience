"""Noah-MP/VIC basin-aggregated hydrology data source (v0.3 water supply).

Adapter for the Cal-Adapt CEC 3 km Noah-MP/VIC hybrid ``Summarized_Basins_*.nc``
files — the pre-aggregated, watershed-level hydrology record that the
``water_supply_drought`` hazard consumes (proposal 0007). One file per
``(forcing, gcm, scenario, realization)`` holds **142 California water-supply
basins** (dim ``GageID``) x **37 daily variables** (dims ``(GageID, Time)``)
over 1953-2014 (historical) or 2015-2099 (SSP).

Unlike ``cal_adapt`` (a per-cell Zarr fetch over the ``cadcat`` bucket), this is
a **per-year netCDF** product on a *different* bucket
(``wrf-cmip6-noversioning``), so it needs a bespoke adapter — the Architecture-D
``xr.open_zarr`` path does not apply. The file is opened lazily over anonymous
S3 via ``h5netcdf`` (metadata + small slices stream without downloading the
~940 MB payload), or read directly from a local prefetch cache when present.

Ground-truth facts verified by ``scripts/inspect_noah_mp_basins.py`` (issues
R1/R2, #91/#92):

* ``Time`` is a proper ``datetime64[ns]`` daily axis (no reconstruction needed).
* ``GageID`` is a ``<U26`` string coordinate; ``.sel(GageID=...)`` works.
* Per-basin **KGE** and **Calibrated** are *global attributes*, each a JSON
  string keyed by GageID — NOT per-basin variables. Parsed once and cached.
* Variable ``units`` attributes are **empty in-file**; units come from
  ``CEC_Noah_MP_VIC_Hydrology_Output_Description.pdf`` and are encoded in
  :data:`VARIABLE_UNITS`.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import ClassVar

import xarray as xr

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

S3_ROOT = "wrf-cmip6-noversioning/ben_temp/d03_3km/CEC/2_NOAH_MP_SIMULATIONS/GCMs"
DEFAULT_CACHE_DIR = Path("data/interim/noah_mp_basins")

HISTORICAL_END_YEAR = 2014  # Noah-MP historical run boundary (Time ends 2014-12-31)

# The 14 LOCA2-forced GCMs (verified against the S3 listing). The 4 WRF-forced
# GCMs (ssp370 only) are enumerated lazily from S3 when the WRF arm is requested
# — see issue R6 (#96) for the dual-forcing sensitivity work.
LOCA2_GCMS: tuple[str, ...] = (
    "ACCESS-CM2",
    "CESM2-LENS",
    "CNRM-ESM2-1",
    "EC-Earth3-Veg",
    "FGOALS-g3",
    "GFDL-ESM4",
    "HadGEM3-GC31-LL",
    "INM-CM5-0",
    "IPSL-CM6A-LR",
    "KACE-1-0-G",
    "MIROC6",
    "MPI-ESM1-2-HR",
    "MRI-ESM2-0",
    "TaiESM1",
)

LOCA2_SCENARIOS: tuple[str, ...] = ("historical", "ssp245", "ssp370", "ssp585")
WRF_SCENARIOS: tuple[str, ...] = ("ssp370",)


def _norm_scenario(scenario: str) -> str:
    """Map a Cal-Adapt / hazard scenario name to the Noah-MP file naming.

    The hazard layer speaks the LOCA2/Cal-Adapt names (``ssp3-7.0``, ``ssp2-4.5``,
    ``ssp5-8.5``); the Noah-MP `Summarized_Basins` tree is keyed by the compact
    IPCC codes (``ssp370``, ``ssp245``, ``ssp585``). Stripping the ``-``/``.``
    punctuation converts one to the other and is idempotent on already-compact
    names. Without this every surface-B2 fetch fails ("no GCM members readable")."""
    if scenario == "historical":
        return "historical"
    return scenario.replace("-", "").replace(".", "")


# The CMIP6 realization varies BY GCM (not global): most LOCA2-forced runs are
# r1i1p1f1, but a few use a different forcing member. Verified against S3
# (2026-07-24). A hardcoded realization missing these silently drops the GCM
# from the ensemble (14 → 12 members). Unlisted GCMs fall back to the default.
GCM_REALIZATIONS: dict[str, str] = {
    "CNRM-ESM2-1": "r1i1p1f2",
    "HadGEM3-GC31-LL": "r1i1p1f3",
}
DEFAULT_REALIZATION = "r1i1p1f1"

# Units per the CEC output-description PDF (the file's own `units` attrs are
# empty — issue R2/#92). Only the indicator-relevant subset is enumerated;
# variables not listed report an empty unit string.
VARIABLE_UNITS: dict[str, str] = {
    "SNEQV": "mm",
    "SNEQV_m3": "m3",
    "RNFRATE": "mm/day",
    "RNFRATE_m3_s": "m3/s",
    "SOIL_M_Top_Layer": "fraction",
    "SOIL_M_Integrated": "fraction",
    "RAINRATE": "mm/day",
    "ACCET_Rate": "mm/day",
    "prec": "mm/day",
}


@register("noah_mp_basins")
class NoahMpBasinsSource(DataSource):
    """Basin-aggregated Noah-MP/VIC hydrology over the 142 California gauges.

    Primary API for the water-supply hazard:

    * :meth:`fetch_basin_timeseries` — one GCM's ``(Time,)`` series for a
      ``(gage_id, variable, scenario, year-range)``, splicing historical +
      scenario when the range crosses 2014.
    * :meth:`fetch_basin_members` — the same across an ensemble of GCMs,
      returned as a ``{gcm: DataArray}`` map so the hazard reduces each member
      to a scalar indicator *before* stacking (mirrors ``drought.py``; avoids
      per-GCM calendar-alignment issues).
    * :meth:`get_basin_kge` / :meth:`is_calibrated` — per-basin model skill.
    * :meth:`list_gage_ids` / :meth:`available_gcms`.
    """

    name: ClassVar[str] = "noah_mp_basins"
    source_metadata_key: ClassVar[str] = "noah_mp_basins"

    def __init__(
        self,
        config: object | None = None,
        *,
        cache_dir: str | Path | None = DEFAULT_CACHE_DIR,
        storage_options: dict | None = None,
        realization: str = DEFAULT_REALIZATION,
        allow_s3_fallback: bool = True,
    ) -> None:
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._storage_options = {"anon": True} if storage_options is None else storage_options
        self._realization = realization
        # When False, a missing local cache file raises instead of streaming from
        # S3 — used by tests for hermeticity and by prefetched deployments that
        # want to guarantee no network reads at scoring time.
        self._allow_s3_fallback = allow_s3_fallback
        # In-process memo of opened datasets and parsed skill maps, keyed by the
        # (forcing, gcm, scenario) tuple. The 940 MB files are expensive to open.
        self._open_ds: dict[tuple[str, str, str], xr.Dataset] = {}
        self._skill: dict[tuple[str, str, str], tuple[dict[str, float], dict[str, int]]] = {}

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        # Local prefetch-cache reads need only a netCDF backend via xarray;
        # the S3 streaming path additionally needs s3fs + h5netcdf, checked at
        # call time so a cache-only deployment stays "available" without them.
        try:
            import s3fs  # noqa: F401
            import xarray  # noqa: F401
        except ImportError:
            return False
        return True

    def is_offline_ready(self) -> bool:
        # Ready without S3 streaming only when the prefetch cache directory is
        # present (built by scripts/prefetch_noah_mp_basins.py). The S3 path in
        # is_available() does NOT count — see DataSource.is_offline_ready.
        return self._cache_dir is not None and self._cache_dir.exists()

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "assessment": "California 5th Climate Change Assessment",
            "product": "Noah-MP/VIC basin-aggregated hydrology (CEC 3 km)",
            "spatial_unit": "142 California water-supply gauges (GageID)",
            "bias_correction": "per-basin KGE vs observed natural flow (published)",
            "realization": self._realization,
            "s3_root": f"s3://{S3_ROOT}",
        }

    # ------------------------------------------------------------------ #
    # Path resolution + dataset open
    # ------------------------------------------------------------------ #
    def _realization_for(self, gcm: str) -> str:
        """The CMIP6 realization for a GCM (per-GCM, not global; see
        :data:`GCM_REALIZATIONS`). Unknown GCMs use the instance default."""
        return GCM_REALIZATIONS.get(gcm, self._realization)

    def _s3_key(self, forcing: str, gcm: str, scenario: str) -> str:
        realization = self._realization_for(gcm)
        return (
            f"{S3_ROOT}/{forcing}/{gcm}/{scenario}/{realization}/"
            f"Processed_Runoff_Output/Summarized_Basins_{realization}.nc"
        )

    def _local_path(self, forcing: str, gcm: str, scenario: str) -> Path | None:
        if self._cache_dir is None:
            return None
        realization = self._realization_for(gcm)
        return self._cache_dir / forcing / gcm / scenario / realization / "Summarized_Basins.nc"

    def _open(self, forcing: str, gcm: str, scenario: str) -> xr.Dataset:
        """Open a Summarized_Basins dataset, preferring a local prefetch cache
        over a lazy anonymous-S3 open. Memoised per (forcing, gcm, scenario)."""
        cache_key = (forcing, gcm, scenario)
        cached = self._open_ds.get(cache_key)
        if cached is not None:
            return cached

        local = self._local_path(forcing, gcm, scenario)
        if local is not None and local.exists():
            # Local cache: default engine (netCDF4), matching the rest of the
            # codebase (cal_adapt cache, utils.caching) — no h5netcdf/h5py dep.
            ds = xr.open_dataset(local)
        elif self._allow_s3_fallback:
            # S3: an fsspec file object must be read with h5netcdf (netCDF4
            # cannot open a Python file-like object). h5netcdf is declared in
            # the project dependencies for this path.
            import s3fs

            fs = s3fs.S3FileSystem(**self._storage_options)
            fobj = fs.open(self._s3_key(forcing, gcm, scenario), "rb")
            ds = xr.open_dataset(fobj, engine="h5netcdf")
        else:
            raise FileNotFoundError(
                f"no local Noah-MP cache for {forcing}/{gcm}/{scenario} "
                f"(expected {local}) and S3 fallback is disabled"
            )
        self._open_ds[cache_key] = ds
        return ds

    # ------------------------------------------------------------------ #
    # Basin metadata + model skill
    # ------------------------------------------------------------------ #
    def list_gage_ids(
        self, *, forcing: str = "LOCA2", gcm: str = "ACCESS-CM2", scenario: str = "historical"
    ) -> list[str]:
        ds = self._open(forcing, gcm, scenario)
        return [str(g) for g in ds["GageID"].values]

    def available_gcms(self, forcing: str = "LOCA2") -> tuple[str, ...]:
        if forcing == "LOCA2":
            return LOCA2_GCMS
        # WRF arm enumerated from S3 (4 GCMs, ssp370 only) — see R6/#96.
        import s3fs

        fs = s3fs.S3FileSystem(**self._storage_options)
        entries = fs.ls(f"{S3_ROOT}/{forcing}", detail=False)
        return tuple(e.split("/")[-1] for e in entries)

    def _skill_maps(
        self, forcing: str, gcm: str, scenario: str
    ) -> tuple[dict[str, float], dict[str, int]]:
        """Parse and cache the GageID-keyed KGE + Calibrated global-attr JSON.

        Model skill is a calibration property of the basin (fit against observed
        natural flow), so it is stable across GCMs/scenarios; we still key the
        cache by the file we read it from for provenance clarity.
        """
        cache_key = (forcing, gcm, scenario)
        cached = self._skill.get(cache_key)
        if cached is not None:
            return cached
        ds = self._open(forcing, gcm, scenario)
        kge = _parse_gage_json(ds.attrs.get("KGE"))
        calibrated = {k: int(v) for k, v in _parse_gage_json(ds.attrs.get("Calibrated")).items()}
        self._skill[cache_key] = (kge, calibrated)
        return kge, calibrated

    def get_basin_kge(
        self,
        gage_id: str,
        *,
        forcing: str = "LOCA2",
        gcm: str = "ACCESS-CM2",
        scenario: str = "historical",
    ) -> float | None:
        """Kling-Gupta Efficiency for a basin, or ``None`` when the basin is
        non-calibrated (KGE is ``NaN`` in the file for those)."""
        kge, _ = self._skill_maps(forcing, gcm, scenario)
        value = kge.get(gage_id)
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return None
        return float(value)

    def is_calibrated(
        self,
        gage_id: str,
        *,
        forcing: str = "LOCA2",
        gcm: str = "ACCESS-CM2",
        scenario: str = "historical",
    ) -> bool:
        _, calibrated = self._skill_maps(forcing, gcm, scenario)
        return bool(calibrated.get(gage_id, 0))

    # ------------------------------------------------------------------ #
    # Timeseries fetch
    # ------------------------------------------------------------------ #
    def fetch_basin_timeseries(
        self,
        gage_id: str,
        variable: str,
        *,
        scenario: str,
        start_year: int,
        end_year: int,
        forcing: str = "LOCA2",
        gcm: str = "ACCESS-CM2",
    ) -> xr.DataArray:
        """Return one GCM's ``(Time,)`` daily series for a basin + variable.

        For ``historical`` this is a single-file read. For an SSP scenario whose
        year range dips below 2015 (a baseline window) the historical run
        (…-2014) is spliced with the scenario run (2015-…) along ``Time`` — the
        two files share the same GageID/variable axes (verified for one GCM;
        issue R6/#96 extends the check across all GCMs).
        """
        scen = _norm_scenario(scenario)  # ssp3-7.0 -> ssp370 (Noah-MP file naming)
        if scen == "historical" or start_year > HISTORICAL_END_YEAR:
            src_scenario = "historical" if scen == "historical" else scen
            series = self._select(gage_id, variable, forcing, gcm, src_scenario)
            out = _subset_years(series, start_year, end_year)
        else:
            hist = self._select(gage_id, variable, forcing, gcm, "historical")
            fut = self._select(gage_id, variable, forcing, gcm, scen)
            hist = _subset_years(hist, start_year, HISTORICAL_END_YEAR)
            fut = _subset_years(fut, HISTORICAL_END_YEAR + 1, end_year)
            out = xr.concat([hist, fut], dim="Time", join="exact")
        out.attrs["units"] = VARIABLE_UNITS.get(variable, "")
        out.attrs["gage_id"] = gage_id
        out.attrs["gcm"] = gcm
        out.attrs["forcing"] = forcing
        out.attrs["scenario"] = scenario
        return out

    def fetch_basin_members(
        self,
        gage_id: str,
        variable: str,
        *,
        scenario: str,
        start_year: int,
        end_year: int,
        forcing: str = "LOCA2",
        gcms: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, xr.DataArray]:
        """Fetch the series across a GCM ensemble as a ``{gcm: DataArray}`` map.

        Returned as a map (not a stacked ``simulation`` axis) so the hazard can
        reduce each member to a scalar indicator before combining — sidestepping
        the risk of per-GCM calendar differences (leap vs 365-day) that would
        break an exact ``Time`` concat. A GCM whose file cannot be read is
        logged and dropped rather than aborting the ensemble.
        """
        members = tuple(gcms) if gcms is not None else self.available_gcms(forcing)
        out: dict[str, xr.DataArray] = {}
        for gcm in members:
            try:
                out[gcm] = self.fetch_basin_timeseries(
                    gage_id,
                    variable,
                    scenario=scenario,
                    start_year=start_year,
                    end_year=end_year,
                    forcing=forcing,
                    gcm=gcm,
                )
            except Exception as exc:  # one bad GCM must not sink the ensemble
                log.warning(
                    "noah_mp_basins: dropping GCM %s for gage=%s var=%s scenario=%s: %s",
                    gcm,
                    gage_id,
                    variable,
                    scenario,
                    exc,
                )
        if not out:
            raise RuntimeError(
                f"no GCM members readable for gage={gage_id!r} var={variable!r} "
                f"scenario={scenario!r} forcing={forcing!r}"
            )
        return out

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _select(
        self, gage_id: str, variable: str, forcing: str, gcm: str, scenario: str
    ) -> xr.DataArray:
        ds = self._open(forcing, gcm, scenario)
        if variable not in ds.variables:
            raise KeyError(
                f"variable {variable!r} not in Summarized_Basins "
                f"({forcing}/{gcm}/{scenario}); known indicator vars: "
                f"{sorted(VARIABLE_UNITS)}"
            )
        gage_ids = {str(g) for g in ds["GageID"].values}
        if gage_id not in gage_ids:
            raise KeyError(
                f"gage_id {gage_id!r} not among the 142 Noah-MP basins ({forcing}/{gcm}/{scenario})"
            )
        return ds[variable].sel(GageID=gage_id)


def _parse_gage_json(raw: object) -> dict[str, float]:
    """Parse a GageID-keyed JSON global attribute (KGE / Calibrated).

    The values include bare ``NaN`` tokens (numpy JSON-encoding), which strict
    JSON rejects; ``json.loads`` accepts them by default via its constant
    handling, but we guard explicitly for robustness across writers.
    """
    if raw is None:
        return {}
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        # Some writers emit unquoted NaN/Infinity; json.loads handles those, so
        # a failure here is a genuinely malformed attr — surface it empty.
        log.warning("noah_mp_basins: could not parse GageID-keyed skill attr")
        return {}
    return {str(k): float(v) for k, v in parsed.items()}


def _subset_years(da: xr.DataArray, start_year: int, end_year: int) -> xr.DataArray:
    """Subset a ``Time``-indexed DataArray to ``[start_year, end_year]`` inclusive."""
    years = da["Time"].dt.year
    return da.sel(Time=(years >= start_year) & (years <= end_year))
