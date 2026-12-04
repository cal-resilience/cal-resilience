"""Per-cell indicators from the land store (proposal 0012 PRs 4a and 4b).

``tract_surface.md`` §2 fixes the order: indicators per cell and per run, on
each cell's own daily series, before any weighting. The engine reads blocks of
cells from the land store (PR 3) and runs the kernels the facility path runs
(PRs 2a and 2b), so a cell's per-run values are exactly a facility's at that
cell. Every Pattern A hazard is computed: extreme heat, extreme cold, high
wind, drought (SPEI-12, with its SPI companion reported) and wildfire's
compound fire-weather days (the tract wildfire category, ``tract_surface.md``
§7).

Output, ``<out>/cell_indicators.zarr``:

    value/{hazard}/{indicator}/{horizon}   [run, cell] float64; attrs: runs, units
    threshold/{name}                       [cell] float64 (eht_f, compound_*)
    has_data/{hazard}                      [cell] uint8
    diag/drought/failed_months/{horizon}   [run, cell] float64
    _done/{block}.json                     one marker per finished block, with
                                           seconds per hazard and peak RSS

Values are float64: the kernels' results widened exactly, which is what
``IndicatorResult.from_ensemble`` does to them anyway. Blocks are the store's
128-cell chunks, so workers never write the same chunk.

**Drought is fitted once per run.** SPEI-12 and SPI-12 are calibrated on
1961-1990 only, so a fit on the whole 1961-2099 record gives the same value
for every month a shorter record shares (``tract_surface.md`` §2). The engine
fits each run once and takes every horizon's fraction from that series. Runs
published for the historical experiment only (HadGEM3-GC31-LL, among others)
enter the baseline alone, as at a facility.
"""

from __future__ import annotations

import json
import logging
import resource
import sys
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import xarray as xr

from cal_resilience.config import HorizonDefinition
from cal_resilience.data_sources._cal_adapt_zarr import translate_experiment_id
from cal_resilience.data_sources.cal_adapt import LOCA2_GRID_DIVISIONS_PER_DEGREE
from cal_resilience.gridded.store import CELL_CHUNK, LandStore
from cal_resilience.hazards._climate_utils import to_fahrenheit
from cal_resilience.hazards._drought_utils import (
    CALIBRATION_YEAR_FINAL,
    CALIBRATION_YEAR_INITIAL,
    DEFAULT_SPEI_SCALE,
    kelvin_to_celsius,
    precip_to_mm_per_day,
)
from cal_resilience.hazards._ensemble import select_gcm_runs
from cal_resilience.hazards._kernels import (
    COLD_INDICATORS,
    HEAT_INDICATORS,
    WIND_INDICATORS,
    cold_per_run,
    compound_days_per_run,
    compound_inputs,
    compound_thresholds,
    drought_series,
    heat_per_run,
    percentile_threshold_nd,
    wind_per_run,
)
from cal_resilience.hazards.drought import (
    HISTORICAL_END_YEAR,
    DroughtHazard,
)
from cal_resilience.hazards.drought import (
    INDICATOR_NAME as SPEI_INDICATOR,
)
from cal_resilience.hazards.drought import (
    SPI_INDICATOR_NAME as SPI_INDICATOR,
)
from cal_resilience.hazards.extreme_cold import FROST_THRESHOLD_F, HDD_BASE_F
from cal_resilience.hazards.extreme_heat import (
    ABSOLUTE_HOT_DAY_THRESHOLDS_F,
    CDD_BASE_F,
    EHT_PERCENTILE,
    HEATWAVE_MIN_DAYS,
    ExtremeHeatHazard,
)
from cal_resilience.hazards.high_wind import REDUCED_ENSEMBLE_NOTE as WIND_REDUCED_NOTE
from cal_resilience.hazards.wildfire import (
    COMPOUND_INDICATOR_NAME,
    COMPOUND_REDUCED_ENSEMBLE_NOTE,
    RH_VARIABLE,
)

log = logging.getLogger(__name__)

HAZARDS = ("extreme_heat", "extreme_cold", "high_wind", "drought", "wildfire")

#: The LOCA2 variables each hazard reads. A cell is assessed for a hazard only
#: if it has baseline data for every one of them (proposal 0012 D11).
VARIABLES: dict[str, tuple[str, ...]] = {
    "extreme_heat": ("tasmax", "tasmin"),
    "extreme_cold": ("tasmin", "tasmax"),
    "high_wind": ("wspeed",),
    "drought": ("pr", "tasmin", "tasmax"),
    "wildfire": ("tasmax", RH_VARIABLE, "wspeed", "pr"),
}

#: hazard -> (scored indicators, reported-only indicators), each (name, units),
#: in the order the facility hazard reports them.
INDICATORS: dict[str, tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]] = {
    "extreme_heat": (HEAT_INDICATORS, ()),
    "extreme_cold": (COLD_INDICATORS, ()),
    "high_wind": (WIND_INDICATORS, ()),
    "drought": (((SPEI_INDICATOR, "fraction"),), ((SPI_INDICATOR, "fraction"),)),
    "wildfire": (((COMPOUND_INDICATOR_NAME, "days_per_year"),), ()),
}

#: Per-cell thresholds each hazard writes.
THRESHOLDS: dict[str, tuple[tuple[str, str], ...]] = {
    "extreme_heat": (("eht_f", "degF"),),
    "wildfire": (
        ("compound_tasmax", "K"),
        ("compound_vpd_kpa", "kPa"),
        ("compound_wspeed", "m s-1"),
        ("compound_precip_ante_low", "kg m-2 s-1, summed"),
    ),
}

#: Why a cell has no result for a hazard (``off_grid_facilities.md``).
NO_DATA_NOTE = "not assessed: no LOCA2 data in this cell (outside the LOCA2 land mask)"


@dataclass(frozen=True)
class EngineParams:
    """The configured values the kernels take, recorded in ``layer.json``."""

    drought_cutoff: float
    compound_percentile: float
    compound_n_required: int
    compound_antecedent_days: int
    compound_deficit_percentile: float


def engine_params(cfg) -> EngineParams:
    """Read the parameters exactly where the facility hazards read them."""
    # The drought cutoff property reads only ``self.config`` and validates it.
    cutoff = DroughtHazard._spei_cutoff.fget(SimpleNamespace(config=cfg))  # type: ignore[attr-defined]
    block = cfg.thresholds.thresholds.get("wildfire", {}).get(COMPOUND_INDICATOR_NAME) or {}
    return EngineParams(
        drought_cutoff=float(cutoff),
        compound_percentile=float(block.get("percentile", 85)),
        compound_n_required=int(block.get("n_required", 3)),
        compound_antecedent_days=int(block.get("antecedent_precip_days", 180)),
        compound_deficit_percentile=float(block.get("precip_deficit_percentile", 15)),
    )


@dataclass
class BlockResult:
    """One block's per-run values, per-cell thresholds and diagnostics."""

    cells: np.ndarray  # store cell_idx
    #: (hazard, indicator, horizon_id) -> DataArray[simulation, cell]
    values: dict[tuple[str, str, str], xr.DataArray] = field(default_factory=dict)
    #: name -> DataArray[cell]
    thresholds: dict[str, xr.DataArray] = field(default_factory=dict)
    #: hazard -> bool[cell]
    has_data: dict[str, np.ndarray] = field(default_factory=dict)
    #: (name, horizon_id) -> DataArray[simulation, cell]
    diagnostics: dict[tuple[str, str], xr.DataArray] = field(default_factory=dict)
    #: hazard -> seconds
    seconds: dict[str, float] = field(default_factory=dict)


def _baseline(horizons: Sequence[HorizonDefinition]) -> HorizonDefinition:
    return ExtremeHeatHazard._pick_baseline(list(horizons))


def _read_horizon(
    store: LandStore, variable: str, h: HorizonDefinition, cells: np.ndarray
) -> xr.DataArray:
    return store.read(
        variable,
        translate_experiment_id(h.scenario),
        cells,
        time=slice(f"{h.start_year}-01-01", f"{h.end_year}-12-31"),
    )


def _has_baseline_data(das: Sequence[xr.DataArray]) -> np.ndarray:
    """Per cell: every variable has a finite value somewhere in the baseline."""
    out = None
    for da in das:
        ok = np.isfinite(da.transpose("time", "simulation", "cell").values).any(axis=(0, 1))
        out = ok if out is None else out & ok
    return out


# --------------------------------------------------------------------------- #
# Hazard blocks
# --------------------------------------------------------------------------- #
def heat_block(
    store: LandStore, cells: np.ndarray, horizons: Sequence[HorizonDefinition], out: BlockResult
) -> None:
    """Extreme heat for a block of cells: the facility method, per cell.

    The facility path reduces to a point, selects one vote per GCM, converts
    to °F, pools the baseline over representative runs for the extreme-heat
    threshold, then computes each horizon's indicators per run. Here the same
    steps run with a ``cell`` dimension carried through. The daily minimum is
    read for the daily mean that cooling degree days are counted on
    (``docs/methods/degree_days.md``).
    """
    baseline = _baseline(horizons)
    base_f = to_fahrenheit(select_gcm_runs(_read_horizon(store, "tasmax", baseline, cells)))
    eht = percentile_threshold_nd(base_f, EHT_PERCENTILE)
    out.thresholds["eht_f"] = eht
    for h in horizons:
        per_f = (
            base_f
            if h is baseline
            else to_fahrenheit(select_gcm_runs(_read_horizon(store, "tasmax", h, cells)))
        )
        tasmin = select_gcm_runs(_read_horizon(store, "tasmin", h, cells))
        if h is baseline:
            # A cell whose threshold is NaN has no baseline tasmax at all; the
            # daily minimum must be there too (proposal 0012 D11).
            out.has_data["extreme_heat"] = ~np.isnan(np.asarray(eht.values)) & _has_baseline_data(
                [tasmin]
            )
        per_run = heat_per_run(
            per_f,
            eht,
            tasmin_f=to_fahrenheit(tasmin),
            heatwave_min_days=HEATWAVE_MIN_DAYS,
            cdd_base_f=CDD_BASE_F,
            absolute_thresholds_f=ABSOLUTE_HOT_DAY_THRESHOLDS_F,
        )
        for name, _units in HEAT_INDICATORS:
            out.values[("extreme_heat", name, h.id)] = per_run[name].transpose("simulation", "cell")


def cold_block(
    store: LandStore, cells: np.ndarray, horizons: Sequence[HorizonDefinition], out: BlockResult
) -> None:
    """Frost days and heating degree days, as ``ExtremeColdHazard.assess``."""
    baseline = _baseline(horizons)
    for h in horizons:
        tasmin = select_gcm_runs(_read_horizon(store, "tasmin", h, cells))
        tasmax = select_gcm_runs(_read_horizon(store, "tasmax", h, cells))
        if h is baseline:
            out.has_data["extreme_cold"] = _has_baseline_data([tasmin, tasmax])
        per_run = cold_per_run(
            to_fahrenheit(tasmin),
            to_fahrenheit(tasmax),
            frost_threshold_f=FROST_THRESHOLD_F,
            hdd_base_f=HDD_BASE_F,
        )
        for name, _units in COLD_INDICATORS:
            out.values[("extreme_cold", name, h.id)] = per_run[name].transpose("simulation", "cell")


def wind_block(
    store: LandStore, cells: np.ndarray, horizons: Sequence[HorizonDefinition], out: BlockResult
) -> None:
    """The mean annual maximum of daily-mean wind, as ``HighWindHazard.assess``."""
    baseline = _baseline(horizons)
    for h in horizons:
        wspeed = select_gcm_runs(_read_horizon(store, "wspeed", h, cells))
        if h is baseline:
            out.has_data["high_wind"] = _has_baseline_data([wspeed])
        for name, _units in WIND_INDICATORS:
            out.values[("high_wind", name, h.id)] = wind_per_run(wspeed)[name].transpose(
                "simulation", "cell"
            )


def compound_block(
    store: LandStore,
    cells: np.ndarray,
    horizons: Sequence[HorizonDefinition],
    out: BlockResult,
    params: EngineParams,
) -> None:
    """Compound fire-weather days, as ``WildfireHazard._compound_triggering``.

    Each horizon reads its own window, so the antecedent-precipitation sum
    restarts at the window's first day, as at a facility (``tract_surface.md``
    §2). Each threshold pools its own variable's runs over the baseline.
    """
    baseline = _baseline(horizons)

    def raw(h: HorizonDefinition) -> list[xr.DataArray]:
        return [select_gcm_runs(_read_horizon(store, v, h, cells)) for v in VARIABLES["wildfire"]]

    def inputs(fields: list[xr.DataArray]):
        return compound_inputs(*fields, antecedent_days=params.compound_antecedent_days)

    base_fields = raw(baseline)
    out.has_data["wildfire"] = _has_baseline_data(base_fields)
    base_inputs = inputs(base_fields)
    thr = compound_thresholds(
        base_inputs,
        percentile=params.compound_percentile,
        deficit_percentile=params.compound_deficit_percentile,
    )
    for name, value in (
        ("compound_tasmax", thr.tasmax),
        ("compound_vpd_kpa", thr.vpd_kpa),
        ("compound_wspeed", thr.wspeed),
        ("compound_precip_ante_low", thr.precip_ante_low),
    ):
        out.thresholds[name] = value
    for h in horizons:
        per_run = compound_days_per_run(
            base_inputs if h is baseline else inputs(raw(h)),
            thr,
            n_required=params.compound_n_required,
        )
        out.values[("wildfire", COMPOUND_INDICATOR_NAME, h.id)] = per_run.transpose(
            "simulation", "cell"
        )


def drought_block(
    store: LandStore,
    cells: np.ndarray,
    horizons: Sequence[HorizonDefinition],
    out: BlockResult,
    params: EngineParams,
) -> None:
    """SPEI-12 (scored) and SPI-12 (reported) drought fractions, as
    ``DroughtHazard.assess``, with one fit per run (module docstring).

    The facility path converts ``pr`` to mm/day on the fetched record, selects
    runs, then fits each run with Hargreaves PET at the cell-centre latitude.
    Projection horizons splice the historical run (1961-2014) onto the
    scenario run, keeping the runs both experiments publish.
    """
    baseline = _baseline(horizons)
    projections = [h for h in horizons if h is not baseline]
    if len({h.scenario for h in projections}) > 1:
        raise ValueError("drought's one fit per run needs every projection on one scenario")
    labels = drought_labels(store, horizons)
    base_runs = labels[baseline.id]
    shared = labels[projections[0].id] if projections else []
    end_year = max((h.end_year for h in projections), default=baseline.end_year)

    hist = {
        v: store.read(
            v, "historical", cells, time=slice(f"{CALIBRATION_YEAR_INITIAL}-01-01", None)
        ).transpose("time", "simulation", "cell")
        for v in VARIABLES["drought"]
    }
    out.has_data["drought"] = _has_baseline_data(
        [da.sel(time=slice(None, f"{baseline.end_year}-12-31")) for da in hist.values()]
    )
    ssp = {}
    if projections:
        exp = translate_experiment_id(projections[0].scenario)
        ssp = {
            v: store.read(
                v,
                exp,
                cells,
                time=slice(f"{HISTORICAL_END_YEAR + 1}-01-01", f"{end_year}-12-31"),
                runs=shared,
            ).transpose("time", "simulation", "cell")
            for v in VARIABLES["drought"]
        }
    units = {v: da.attrs.get("units") for v, da in hist.items()}

    def frame(h_ids: list[str], runs: list[str]) -> dict[str, np.ndarray]:
        return {hid: np.full((len(runs), len(cells)), np.nan) for hid in h_ids}

    spei = {**frame([baseline.id], base_runs), **frame([h.id for h in projections], shared)}
    spi = {**frame([baseline.id], base_runs), **frame([h.id for h in projections], shared)}
    failed = {**frame([baseline.id], base_runs), **frame([h.id for h in projections], shared)}

    def member_inputs(fields: dict[str, xr.DataArray], c: int, end: str):
        """One cell's record as the facility path builds it: pr in mm/day for
        all the record's runs (the unit check sees them together), tmin and
        tmax in °C, and the time index."""
        cut = {v: da.sel(time=slice(None, end)) for v, da in fields.items()}
        t_index = pd.DatetimeIndex(cut["pr"]["time"].values)
        precip = precip_to_mm_per_day(cut["pr"].values[:, :, c], units["pr"])
        tmin = kelvin_to_celsius(np.asarray(cut["tasmin"].values[:, :, c], dtype=float))
        tmax = kelvin_to_celsius(np.asarray(cut["tasmax"].values[:, :, c], dtype=float))
        return precip, tmin, tmax, t_index

    def put(h: HorizonDefinition, row: int, c: int, series) -> None:
        fr = series.fractions(h.start_year, h.end_year, cutoff=params.drought_cutoff)
        spei[h.id][row, c] = fr.spei_fraction
        spi[h.id][row, c] = fr.spi_fraction
        failed[h.id][row, c] = fr.failed_months

    # The projection record: the historical run spliced onto the scenario run,
    # for the runs both publish (DroughtHazard._fetch_long_record).
    spliced = (
        {
            v: xr.concat([hist[v].sel(simulation=shared), ssp[v]], dim="time", join="exact")
            for v in VARIABLES["drought"]
        }
        if projections
        else {}
    )
    hist_only = [run for run in base_runs if run not in shared]
    hist_pos = {run: k for k, run in enumerate(hist["pr"]["simulation"].values)}
    lat_of = (store.cells.set_index("cell_idx").loc[cells, "cell_i"].to_numpy() + 0.5) / (
        LOCA2_GRID_DIVISIONS_PER_DEGREE
    )
    for c in range(len(cells)):
        if not out.has_data["drought"][c]:
            continue  # nothing to fit: the cell is not assessed
        lat = float(lat_of[c])
        if shared:
            precip, tmin, tmax, t_index = member_inputs(spliced, c, f"{end_year}-12-31")
            for r, run in enumerate(shared):
                series = drought_series(
                    np.asarray(precip[:, r], dtype=float),
                    tmin[:, r],
                    tmax[:, r],
                    t_index,
                    latitude=lat,
                    data_start_year=CALIBRATION_YEAR_INITIAL,
                )
                for h in projections:
                    put(h, r, c, series)
                if run in base_runs:
                    put(baseline, base_runs.index(run), c, series)
        if hist_only:
            precip, tmin, tmax, t_index = member_inputs(hist, c, f"{baseline.end_year}-12-31")
            for run in hist_only:
                k = hist_pos[run]
                series = drought_series(
                    np.asarray(precip[:, k], dtype=float),
                    tmin[:, k],
                    tmax[:, k],
                    t_index,
                    latitude=lat,
                    data_start_year=CALIBRATION_YEAR_INITIAL,
                )
                put(baseline, base_runs.index(run), c, series)

    for h in horizons:
        runs = base_runs if h is baseline else shared

        def da(arr: np.ndarray, runs=runs) -> xr.DataArray:
            return xr.DataArray(
                arr, dims=("simulation", "cell"), coords={"simulation": runs, "cell": cells}
            )

        out.values[("drought", SPEI_INDICATOR, h.id)] = da(spei[h.id])
        out.values[("drought", SPI_INDICATOR, h.id)] = da(spi[h.id])
        out.diagnostics[("drought_failed_months", h.id)] = da(failed[h.id])


# --------------------------------------------------------------------------- #
# Run labels, as the facility path assigns them
# --------------------------------------------------------------------------- #
def _dummy(store: LandStore, variable: str, experiment: str, runs=None) -> xr.DataArray:
    labels = list(store.runs(variable, experiment)) if runs is None else list(runs)
    days = pd.date_range("2000-01-01", periods=366, freq="D")  # longer than any window
    return xr.DataArray(
        np.zeros((len(days), len(labels)), dtype=np.float32),
        dims=("time", "simulation"),
        coords={"time": days, "simulation": labels},
    )


def _labels(da: xr.DataArray) -> list[str]:
    return [str(x) for x in da["simulation"].values]


def drought_labels(store: LandStore, horizons: Sequence[HorizonDefinition]) -> dict[str, list[str]]:
    """Drought's runs per horizon. The facility path indexes pr, tasmin and
    tasmax by position, so their runs must match; the engine refuses otherwise."""
    baseline = _baseline(horizons)
    out: dict[str, list[str]] = {}
    for h in horizons:
        per_var = []
        for v in VARIABLES["drought"]:
            hist = _dummy(store, v, "historical")
            if h is baseline:
                per_var.append(_labels(select_gcm_runs(hist)))
                continue
            exp = translate_experiment_id(h.scenario)
            future = set(store.runs(v, exp))
            shared = [r for r in _labels(hist) if r in future]  # the splice keeps hist order
            per_var.append(_labels(select_gcm_runs(_dummy(store, v, exp, shared))))
        if any(p != per_var[0] for p in per_var):
            raise RuntimeError(f"drought {h.id}: pr, tasmin and tasmax runs differ: {per_var}")
        out[h.id] = per_var[0]
    return out


def indicator_runs(
    store: LandStore, hazard: str, horizons: Sequence[HorizonDefinition], params: EngineParams
) -> dict[str, list[str]]:
    """The run labels of a hazard's per-run values, per horizon.

    Computed by running the hazard's own steps on one-year placeholder arrays
    with the store's run labels, so the alignment of variables with different
    run sets (wind, minimum humidity) orders them exactly as the kernels do.
    """
    if hazard == "drought":
        return drought_labels(store, horizons)
    out = {}
    for h in horizons:
        exp = translate_experiment_id(h.scenario)
        fields = {v: select_gcm_runs(_dummy(store, v, exp)) for v in VARIABLES[hazard]}
        if hazard == "extreme_heat":
            result = fields["tasmax"]
            if _labels(fields["tasmin"]) != _labels(result):
                # ExtremeHeatHazard labels by tasmax's runs.
                raise RuntimeError(f"extreme_heat {h.id}: tasmin and tasmax runs differ")
        elif hazard == "extreme_cold":
            result = cold_per_run(
                fields["tasmin"], fields["tasmax"], frost_threshold_f=0.0, hdd_base_f=0.0
            )["hdd_65f"]
            if _labels(result) != _labels(fields["tasmin"]):
                # ExtremeColdHazard labels by tasmin's runs.
                raise RuntimeError(f"extreme_cold {h.id}: tasmin and tasmax runs differ")
        elif hazard == "high_wind":
            result = fields["wspeed"]
        else:
            inputs = compound_inputs(
                *(fields[v] for v in VARIABLES["wildfire"]),
                antecedent_days=params.compound_antecedent_days,
            )
            thr = compound_thresholds(inputs, percentile=50.0, deficit_percentile=50.0)
            result = compound_days_per_run(inputs, thr, n_required=params.compound_n_required)
        out[h.id] = _labels(result)
    return out


# --------------------------------------------------------------------------- #
# A block
# --------------------------------------------------------------------------- #
def compute_block(
    store: LandStore,
    cells: np.ndarray,
    horizons: Sequence[HorizonDefinition],
    hazards: Sequence[str] = HAZARDS,
    params: EngineParams | None = None,
) -> BlockResult:
    unknown = set(hazards) - set(HAZARDS)
    if unknown:
        raise ValueError(f"the engine computes the Pattern A hazards only, not {sorted(unknown)}")
    if params is None:
        from cal_resilience import load_config

        params = engine_params(load_config())
    out = BlockResult(cells=np.asarray(cells))
    for hazard in hazards:
        t0 = time.perf_counter()
        if hazard == "extreme_heat":
            heat_block(store, out.cells, horizons, out)
        elif hazard == "extreme_cold":
            cold_block(store, out.cells, horizons, out)
        elif hazard == "high_wind":
            wind_block(store, out.cells, horizons, out)
        elif hazard == "drought":
            drought_block(store, out.cells, horizons, out, params)
        else:
            compound_block(store, out.cells, horizons, out, params)
        out.seconds[hazard] = time.perf_counter() - t0
    return out


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 2**20 if sys.platform == "darwin" else peak / 2**10  # bytes vs KiB


# --------------------------------------------------------------------------- #
# The per-cell layer on disk
# --------------------------------------------------------------------------- #
class CellLayer:
    """``cell_indicators.zarr``: per-run indicator values and thresholds per cell."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.path = self.root / "cell_indicators.zarr"

    def _array(self, key: str, mode: str = "r"):
        import zarr

        return zarr.open_array(str(self.path / key), mode=mode)

    def _create(self, key: str, shape, chunks, attrs: dict, dtype="float64", fill=float("nan")):
        import zarr

        arr = zarr.create_array(
            store=str(self.path / key),
            shape=shape,
            chunks=chunks,
            dtype=dtype,
            fill_value=fill,
            overwrite=True,
        )
        arr.attrs.update(attrs)

    def meta(self) -> dict:
        return json.loads((self.root / "layer.json").read_text())

    def create(
        self,
        store: LandStore,
        horizons: Sequence[HorizonDefinition],
        hazards: Sequence[str] = HAZARDS,
        params: EngineParams | None = None,
    ) -> None:
        if params is None:
            from cal_resilience import load_config

            params = engine_params(load_config())
        n = len(store.cells)
        meta = {
            "store": str(store.root),
            "store_manifest": {k: store.manifest.get(k) for k in ("catalog_sha256", "code_sha")},
            "n_cells": n,
            "horizons": [h.model_dump() if hasattr(h, "model_dump") else vars(h) for h in horizons],
            "hazards": list(hazards),
            "params": asdict(params),
        }
        if (self.root / "layer.json").exists():
            if self.meta() != json.loads(json.dumps(meta, default=str)):
                raise RuntimeError(f"{self.root} holds a layer for other inputs; use a new root")
            return
        for hazard in hazards:
            runs = indicator_runs(store, hazard, horizons, params)
            scored, reported = INDICATORS[hazard]
            for h in horizons:
                for name, units in (*scored, *reported):
                    self._create(
                        f"value/{hazard}/{name}/{h.id}",
                        (len(runs[h.id]), n),
                        (len(runs[h.id]), CELL_CHUNK),
                        {"runs": runs[h.id], "units": units, "dims": ["run", "cell"]},
                    )
                if hazard == "drought":
                    self._create(
                        f"diag/drought/failed_months/{h.id}",
                        (len(runs[h.id]), n),
                        (len(runs[h.id]), CELL_CHUNK),
                        {"runs": runs[h.id], "units": "calendar months", "dims": ["run", "cell"]},
                    )
            for name, units in THRESHOLDS.get(hazard, ()):
                attrs = {"units": units}
                if name == "eht_f":
                    attrs["percentile"] = EHT_PERCENTILE
                self._create(f"threshold/{name}", (n,), (CELL_CHUNK,), attrs)
            self._create(
                f"has_data/{hazard}",
                (n,),
                (CELL_CHUNK,),
                {"variables": list(VARIABLES[hazard])},
                dtype="uint8",
                fill=0,
            )
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "layer.json").write_text(json.dumps(meta, indent=2, default=str) + "\n")

    def done_path(self, block: int) -> Path:
        return self.root / "_done" / f"{block:05d}.json"

    def write_block(self, block: int, res: BlockResult) -> None:
        sl = slice(int(res.cells.min()), int(res.cells.max()) + 1)
        if not np.array_equal(res.cells, np.arange(sl.start, sl.stop)):
            raise ValueError("a block must be a contiguous run of store cells")

        def put(key: str, da: xr.DataArray) -> None:
            arr = self._array(key, mode="r+")
            if [str(x) for x in da["simulation"].values] != list(arr.attrs["runs"]):
                raise RuntimeError(f"{key}: run labels differ from the layer's")
            arr[:, sl] = np.asarray(da.transpose("simulation", "cell").values, dtype=np.float64)

        for (hazard, name, hid), da in res.values.items():
            put(f"value/{hazard}/{name}/{hid}", da)
        for (name, hid), da in res.diagnostics.items():
            if name == "drought_failed_months":
                put(f"diag/drought/failed_months/{hid}", da)
        for name, da in res.thresholds.items():
            self._array(f"threshold/{name}", mode="r+")[sl] = np.asarray(
                da.values, dtype=np.float64
            )
        for hazard, ok in res.has_data.items():
            self._array(f"has_data/{hazard}", mode="r+")[sl] = np.asarray(ok, dtype=np.uint8)
        p = self.done_path(block)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(
                {
                    "block": block,
                    "cells": [sl.start, sl.stop],
                    "seconds": {k: round(v, 3) for k, v in res.seconds.items()},
                    "peak_rss_mb": round(_peak_rss_mb(), 1),
                }
            )
            + "\n"
        )

    def read(
        self, hazard: str, name: str, horizon_id: str, cells=None
    ) -> tuple[np.ndarray, list[str]]:
        """``(values[run, cell], run_labels)`` for an indicator and horizon."""
        arr = self._array(f"value/{hazard}/{name}/{horizon_id}")
        data = arr[:] if cells is None else arr.oindex[:, np.asarray(cells, dtype=np.int64)]
        return data, list(arr.attrs["runs"])

    def diagnostic(self, key: str, cells=None) -> tuple[np.ndarray, list[str]]:
        arr = self._array(f"diag/{key}")
        data = arr[:] if cells is None else arr.oindex[:, np.asarray(cells, dtype=np.int64)]
        return data, list(arr.attrs["runs"])

    def threshold(self, name: str) -> np.ndarray:
        return self._array(f"threshold/{name}")[:]

    def has_data(self, hazard: str) -> np.ndarray:
        return self._array(f"has_data/{hazard}")[:].astype(bool)


def timing(out_root: Path) -> dict:
    """Seconds per cell per hazard and the peak RSS, from the done markers."""
    markers = [json.loads(p.read_text()) for p in sorted((Path(out_root) / "_done").glob("*.json"))]
    n_cells = sum(m["cells"][1] - m["cells"][0] for m in markers)
    seconds: dict[str, float] = {}
    for m in markers:
        for k, v in m.get("seconds", {}).items():
            seconds[k] = seconds.get(k, 0.0) + v
    return {
        "blocks": len(markers),
        "cells": n_cells,
        "seconds_per_cell": {k: v / n_cells for k, v in seconds.items()} if n_cells else {},
        "peak_rss_mb": max((m.get("peak_rss_mb", 0.0) for m in markers), default=0.0),
    }


def _blocks(n_cells: int, cells: np.ndarray | None) -> list[int]:
    all_blocks = range((n_cells + CELL_CHUNK - 1) // CELL_CHUNK)
    if cells is None:
        return list(all_blocks)
    return sorted({int(c) // CELL_CHUNK for c in np.asarray(cells)})


def _run_block(store_root: str, out_root: str, block: int, horizons, hazards, params) -> int:
    store = LandStore.open(Path(store_root))
    n = len(store.cells)
    cells = np.arange(block * CELL_CHUNK, min((block + 1) * CELL_CHUNK, n))
    CellLayer(Path(out_root)).write_block(
        block, compute_block(store, cells, horizons, hazards, params)
    )
    return block


def run_engine(
    store_root: Path,
    out_root: Path,
    horizons: Sequence[HorizonDefinition],
    *,
    cells: np.ndarray | None = None,
    hazards: Sequence[str] = HAZARDS,
    workers: int = 1,
    resume: bool = True,
    cfg=None,
) -> dict[str, int]:
    """Compute every block (or the blocks holding ``cells``) into ``out_root``."""
    if cfg is None:
        from cal_resilience import load_config

        cfg = load_config()
    params = engine_params(cfg)
    store = LandStore.open(Path(store_root))
    layer = CellLayer(Path(out_root))
    layer.create(store, horizons, hazards, params)
    todo = [
        b for b in _blocks(len(store.cells), cells) if not (resume and layer.done_path(b).exists())
    ]
    args = (list(horizons), tuple(hazards), params)
    failed: list[tuple[int, str]] = []
    if workers <= 1:
        for b in todo:
            try:
                _run_block(str(store_root), str(out_root), b, *args)
            except Exception as exc:
                log.error("engine block %d failed: %r", b, exc)
                failed.append((b, repr(exc)))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(_run_block, str(store_root), str(out_root), b, *args): b for b in todo
            }
            for f in as_completed(futs):
                try:
                    f.result()
                except Exception as exc:
                    log.error("engine block %d failed: %r", futs[f], exc)
                    failed.append((futs[f], repr(exc)))
    if failed:
        raise RuntimeError(f"{len(failed)} block(s) failed; re-run to resume: {failed[:5]}")
    return {"blocks": len(todo), "cells": len(store.cells)}


# --------------------------------------------------------------------------- #
# Per-cell results (W = identity)
# --------------------------------------------------------------------------- #
def hazard_provenance(hazard: str, params: EngineParams) -> dict:
    """The method parameters behind a hazard's per-cell values (cell and tract provenance)."""
    if hazard == "extreme_heat":
        return {"variable": "tasmax", "eht_percentile": EHT_PERCENTILE}
    if hazard == "extreme_cold":
        return {"frost_threshold_f": FROST_THRESHOLD_F, "hdd_base_f": HDD_BASE_F}
    if hazard == "high_wind":
        return {
            "variable": "wspeed (daily mean, 10 m)",
            "caveat": "daily-mean wind, not 3-second gust",
            "reduced_ensemble": True,
            "reduced_ensemble_variable": "wspeed",
            "reduced_ensemble_note": WIND_REDUCED_NOTE,
        }
    if hazard == "drought":
        return {
            "spei_scale_months": DEFAULT_SPEI_SCALE,
            "spei_cutoff": params.drought_cutoff,
            "calibration_window": (CALIBRATION_YEAR_INITIAL, CALIBRATION_YEAR_FINAL),
            "pet_method": "Hargreaves-Samani",
            "fit": "one fit per run on 1961 to the last horizon's end",
        }
    return {
        "variables": ["tasmax", RH_VARIABLE, "wspeed", "pr"],
        "percentile": params.compound_percentile,
        "n_required": params.compound_n_required,
        "antecedent_precip_days": params.compound_antecedent_days,
        "precip_deficit_percentile": params.compound_deficit_percentile,
        "reduced_ensemble": True,
        "reduced_ensemble_variable": "wspeed, hursmin",
        "reduced_ensemble_note": COMPOUND_REDUCED_ENSEMBLE_NOTE,
    }


def _failed_fits(per_run: np.ndarray) -> int:
    return int(np.nansum(per_run))  # nan-ok: a count; masked cells are dropped


def _area_provenance(
    layer: CellLayer, hazard: str, cells: np.ndarray, store: LandStore, horizons
) -> dict[str, list]:
    if hazard == "extreme_heat":
        return {"eht_f": [float(x) for x in layer.threshold("eht_f")[cells]]}
    if hazard == "wildfire":
        thr = {name: layer.threshold(name)[cells] for name, _ in THRESHOLDS["wildfire"]}
        return {
            "thresholds": [
                {k.removeprefix("compound_"): float(v[c]) for k, v in thr.items()}
                for c in range(len(cells))
            ]
        }
    if hazard == "drought":
        rows = store.cells.set_index("cell_idx").loc[cells]
        failed = {
            h.id: layer.diagnostic(f"drought/failed_months/{h.id}", cells)[0] for h in horizons
        }
        return {
            "pet_latitude": [
                float((i + 0.5) / LOCA2_GRID_DIVISIONS_PER_DEGREE) for i in rows.cell_i
            ],
            "spei_failed_month_fits": [
                {hid: _failed_fits(a[:, c]) for hid, a in failed.items()} for c in range(len(cells))
            ],
        }
    return {}


def cell_results(
    out_root: Path,
    store: LandStore,
    cfg,
    horizons: Sequence[HorizonDefinition],
    cells: np.ndarray | Sequence[int],
    hazard: str = "extreme_heat",
) -> list:
    """Per-cell ``HazardResult``s for one hazard from the layer (W = identity).

    The cell id ``"<cell_i>_<cell_j>"`` goes in ``facility_bldg_id``.

    **A cell without baseline data for every variable the hazard reads is not
    assessed** (all categories ``NA``, no indicators). Scored anyway, such a
    cell can read ``low``, because a count over no data is zero days. The
    facility pipeline never scores such a point (its off-grid guard stops it
    first, ``off_grid_facilities.md``), so neither does the engine.
    """
    from cal_resilience.areas.score import area_hazard_results, not_assessed_result

    layer = CellLayer(Path(out_root))
    params = EngineParams(**layer.meta()["params"])
    cells = np.asarray(cells, dtype=np.int64)
    rows = store.cells.set_index("cell_idx").loc[cells]
    ids = [f"{i}_{j}" for i, j in zip(rows.cell_i, rows.cell_j, strict=True)]
    has = layer.has_data(hazard)[cells]
    scored_ind, reported_ind = INDICATORS[hazard]
    extra = _area_provenance(layer, hazard, cells, store, horizons)
    scored = iter(
        area_hazard_results(
            [x for x, h in zip(ids, has, strict=True) if h],
            {
                (name, h.id): (vals[:, has], runs)
                for h in horizons
                for name, _ in (*scored_ind, *reported_ind)
                for vals, runs in [layer.read(hazard, name, h.id, cells)]
            },
            hazard,
            cfg,
            horizons=horizons,
            indicators=scored_ind,
            reported=reported_ind,
            provenance=hazard_provenance(hazard, params),
            area_provenance={
                k: [v for v, h in zip(vs, has, strict=True) if h] for k, vs in extra.items()
            },
        )
    )
    out = []
    for cid, h in zip(ids, has, strict=True):
        if h:
            out.append(next(scored))
        else:
            out.append(not_assessed_result(cid, hazard, horizons, NO_DATA_NOTE))
    return out
