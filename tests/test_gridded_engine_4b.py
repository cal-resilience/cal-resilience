"""The per-cell engine for every Pattern A hazard (proposal 0012 PR 4b).

The gate is PR 4a's, for cold, wind, drought and compound fire weather: a
cell's result equals the facility path's result for a facility at the cell's
centre, both reading one land store (``StoreBackedCalAdaptSource``). Compared
exactly: every indicator's per-GCM ensemble, percentiles and labels, every
category at every percentile, and the agreement.

The synthetic store has the run-set mismatches real LOCA2 has:
- a GCM published for the historical experiment only (``HAD``, as
  HadGEM3-GC31-LL), which enters drought's baseline but not its splice;
- a GCM without ``r1i1p1f1`` (``CCC``), whose runs are median-collapsed;
- ``wspeed`` and ``hursmin`` published for fewer GCMs than tasmax and pr.
It also has an ocean column (no data in any variable) and one cell with no
``hursmin`` only, which wildfire cannot assess and every other hazard can.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from cal_resilience import load_config
from cal_resilience.gridded.cache_store import StoreBackedCalAdaptSource
from cal_resilience.gridded.engine import (
    NO_DATA_NOTE,
    CellLayer,
    cell_results,
    compute_block,
    engine_params,
    run_engine,
    timing,
)
from cal_resilience.gridded.store import ArraySpec, LandStore, create_store, window_days
from cal_resilience.hazards import drought as drought_mod
from cal_resilience.hazards import extreme_cold as cold_mod
from cal_resilience.hazards import high_wind as wind_mod
from cal_resilience.hazards import wildfire as wildfire_mod
from cal_resilience.hazards._kernels import drought_series
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.metric import governing_metric

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "golden", ROOT / "scripts" / "make_refactor_golden.py"
)
golden = importlib.util.module_from_spec(spec)
spec.loader.exec_module(golden)

FULL_HIST = (
    "LOCA2_AAA_r1i1p1f1",
    "LOCA2_BBB_r1i1p1f2",
    "LOCA2_CCC_r2i1p1f1",
    "LOCA2_CCC_r3i1p1f1",
    "LOCA2_HAD_r1i1p1f3",
)
FULL_SSP = ("LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f2", "LOCA2_CCC_r2i1p1f1", "LOCA2_CCC_r3i1p1f1")
RUNS = {
    "tasmax": (FULL_HIST, FULL_SSP),
    "tasmin": (FULL_HIST, FULL_SSP),
    "pr": (FULL_HIST, FULL_SSP),
    "wspeed": (
        ("LOCA2_AAA_r1i1p1f1", "LOCA2_CCC_r2i1p1f1", "LOCA2_CCC_r3i1p1f1"),
        ("LOCA2_AAA_r1i1p1f1", "LOCA2_CCC_r2i1p1f1", "LOCA2_CCC_r3i1p1f1"),
    ),
    "hursmin": (
        ("LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f2", "LOCA2_HAD_r1i1p1f3"),
        ("LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f2"),
    ),
}
UNITS = {"tasmax": "K", "tasmin": "K", "pr": "kg m-2 s-1", "wspeed": "m s-1", "hursmin": "%"}
CELLS = pd.DataFrame(
    [(1100 + i, -3800 + j) for i in range(3) for j in range(5)], columns=["cell_i", "cell_j"]
)
OCEAN_J = -3800
NO_RH = (1101, -3797)  # hursmin missing here only
HAZARDS = ("extreme_cold", "high_wind", "drought", "wildfire")


def _slab(variable: str, experiment: str, r: int, cells: pd.DataFrame, rng) -> np.ndarray:
    days = window_days(experiment)
    doy = (days.dayofyear - 1).to_numpy()
    n = len(cells)
    t = np.arange(len(days)) / 365.25
    season = np.cos(2 * np.pi * (doy - 200) / 365.25)
    gradient = np.linspace(-6.0, 6.0, n)
    future = experiment == "ssp370"
    if variable in ("tasmax", "tasmin"):
        base = 300.0 + 11.0 * season - (12.0 if variable == "tasmin" else 0.0)
        warm = 0.04 * t if future else 0.0
        v = base[:, None] + gradient[None, :] + (warm[:, None] if future else 0.0)
        v = v + rng.normal(0.0, 3.0, size=(len(days), n)) + 0.6 * r
    elif variable == "pr":
        wet = rng.random(size=(len(days), n)) < (0.25 + 0.2 * season[:, None])
        amount = rng.gamma(0.8, 6.0, size=(len(days), n)) * (0.85 if future else 1.0)
        v = np.where(wet, amount, 0.0) / 86400.0 * (1.0 + 0.05 * r)
    elif variable == "wspeed":
        v = 2.5 + rng.gamma(2.0, 1.2, size=(len(days), n)) + 0.1 * r
    else:  # hursmin, percent
        v = np.clip(35.0 - 15.0 * season[:, None] + rng.normal(0, 12, size=(len(days), n)), 2, 100)
    v = v.astype(np.float32)
    v[rng.random(size=v.shape) < 0.0005] = np.nan
    v[:, cells.cell_j.to_numpy() == OCEAN_J] = np.nan
    if variable == "hursmin":
        v[:, ((cells.cell_i == NO_RH[0]) & (cells.cell_j == NO_RH[1])).to_numpy()] = np.nan
    return v


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> LandStore:
    root = tmp_path_factory.mktemp("store")
    specs = [
        ArraySpec(v, exp, runs, UNITS[v])
        for v, (hist, ssp) in RUNS.items()
        for exp, runs in (("historical", hist), ("ssp370", ssp))
    ]
    s = create_store(root, CELLS, specs)
    rng = np.random.default_rng(7)
    for v, (hist, ssp) in RUNS.items():
        for exp, runs in (("historical", hist), ("ssp370", ssp)):
            for r, run in enumerate(runs):
                s.write_run(v, exp, run, _slab(v, exp, r, s.cells, rng), {"label": run})
    return s


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def layer(store, cfg, tmp_path_factory) -> pathlib.Path:
    out = tmp_path_factory.mktemp("layer")
    run_engine(store.root, out, cfg.default_horizon_specs(), workers=1, cfg=cfg)
    return out


def _facility(i: int, j: int) -> Facility:
    return Facility(
        bldg_id="F",
        bldg_name="-",
        address="-",
        city="-",
        county="-",
        latitude=(i + 0.5) / 32,
        longitude=(j + 0.5) / 32,
    )


def _facility_result(store, cfg, hazard: str, i: int, j: int):
    src = StoreBackedCalAdaptSource(store)
    horizons = cfg.default_horizon_specs()
    if hazard == "extreme_cold":
        with patch.object(cold_mod, "get_source", return_value=src):
            return cold_mod.ExtremeColdHazard(cfg).assess(_facility(i, j), horizons)
    if hazard == "high_wind":
        with patch.object(wind_mod, "get_source", return_value=src):
            return wind_mod.HighWindHazard(cfg).assess(_facility(i, j), horizons)
    if hazard == "drought":
        with (
            patch.object(drought_mod, "get_source", return_value=src),
            patch.object(drought_mod.DroughtHazard, "_pm_inputs_cached", return_value=False),
        ):
            return drought_mod.DroughtHazard(cfg).assess(_facility(i, j), horizons)
    raise ValueError(hazard)


def _comparable(result) -> dict:
    """Everything but provenance text and the id."""
    d = golden.canon(result)
    d.pop("facility_bldg_id")
    d.pop("notes")
    for ir in d["indicator_results"]:
        ir.pop("source_metadata")
    return d


def _cells(store, *, land_only: bool):
    for k, i, j in zip(store.cells.cell_idx, store.cells.cell_i, store.cells.cell_j, strict=True):
        if land_only and j == OCEAN_J:
            continue
        yield int(k), int(i), int(j)


@pytest.mark.parametrize("hazard", ["extreme_cold", "high_wind", "drought"])
def test_every_land_cell_equals_the_facility_at_its_centre(store, cfg, layer, hazard) -> None:
    horizons = cfg.default_horizon_specs()
    land = list(_cells(store, land_only=True))
    results = cell_results(layer, store, cfg, horizons, [k for k, _, _ in land], hazard)
    for res, (_, i, j) in zip(results, land, strict=True):
        assert res.facility_bldg_id == f"{i}_{j}"
        fac = _facility_result(store, cfg, hazard, i, j)
        problems = golden.diff(_comparable(fac), _comparable(res))
        assert not problems, f"{hazard} cell {i}_{j}: {problems[:5]}"
        assert governing_metric(res, cfg.thresholds) == governing_metric(fac, cfg.thresholds)


def test_compound_fire_weather_equals_the_facility_at_its_centre(store, cfg, layer) -> None:
    """The tract wildfire category is compound fire weather alone
    (``tract_surface.md`` §7), so the cell is compared with the facility's
    compound indicator, not its whole wildfire result."""
    horizons = cfg.default_horizon_specs()
    src = StoreBackedCalAdaptSource(store)
    land = [c for c in _cells(store, land_only=True) if (c[1], c[2]) != NO_RH]
    results = cell_results(layer, store, cfg, horizons, [k for k, _, _ in land], "wildfire")
    with patch.object(
        wildfire_mod,
        "get_source",
        side_effect=lambda sid: src if sid == "cal_adapt" else MagicMock(),
    ):
        hz = wildfire_mod.WildfireHazard(cfg)
        for res, (_, i, j) in zip(results, land, strict=True):
            fac = hz._compound_triggering((i + 0.5) / 32, (j + 0.5) / 32, horizons)
            want = [golden.canon(fac["indicators"][h.id]) for h in horizons]
            got = [golden.canon(ir) for ir in res.indicator_results]
            for w, g in zip(want, got, strict=True):
                w.pop("source_metadata"), g.pop("source_metadata")
            assert not golden.diff(want, got), f"cell {i}_{j}"
            cur, svc = fac["categories"][horizons[0].id], fac["categories"][horizons[-1].id]
            assert (res.current_score, res.current_score_p17, res.current_score_p83) == (
                cur["p50"],
                cur["p17"],
                cur["p83"],
            )
            assert (
                res.service_life_score,
                res.service_life_score_p5,
                res.service_life_score_p95,
            ) == (
                svc["p50"],
                svc["p5"],
                svc["p95"],
            )
            assert res.ensemble_agreement == fac["agreement"]


def test_compound_thresholds_are_the_facility_thresholds(store, cfg, layer) -> None:
    src = StoreBackedCalAdaptSource(store)
    lay = CellLayer(layer)
    with patch.object(
        wildfire_mod,
        "get_source",
        side_effect=lambda sid: src if sid == "cal_adapt" else MagicMock(),
    ):
        hz = wildfire_mod.WildfireHazard(cfg)
        for k, i, j in list(_cells(store, land_only=True))[:3]:
            fac = hz._compound_triggering(
                (i + 0.5) / 32, (j + 0.5) / 32, cfg.default_horizon_specs()
            )
            md = next(iter(fac["indicators"].values())).source_metadata["baseline_thresholds"]
            for name in ("tasmax", "vpd_kpa", "wspeed", "precip_ante_low"):
                assert lay.threshold(f"compound_{name}")[k] == md[name], name


def test_a_cell_missing_one_variable_is_not_assessed_for_that_hazard_only(
    store, cfg, layer
) -> None:
    """Proposal 0012 D11: a cell counts for a hazard only if it has data for
    every variable the hazard reads."""
    k = int(store.cell_idx(*NO_RH))
    horizons = cfg.default_horizon_specs()
    (fire,) = cell_results(layer, store, cfg, horizons, [k], "wildfire")
    assert fire.service_life_score == "NA" and fire.notes == NO_DATA_NOTE
    for hazard in ("extreme_heat", "extreme_cold", "high_wind", "drought"):
        (res,) = cell_results(layer, store, cfg, horizons, [k], hazard)
        assert res.service_life_score != "NA", hazard


@pytest.mark.parametrize("hazard", ["extreme_heat", *HAZARDS])
def test_an_ocean_cell_is_not_assessed(store, cfg, layer, hazard) -> None:
    ocean = [k for k, _, j in _cells(store, land_only=False) if j == OCEAN_J]
    for r in cell_results(layer, store, cfg, cfg.default_horizon_specs(), ocean, hazard):
        assert (r.current_score, r.service_life_score) == ("NA", "NA")
        assert r.indicator_results == [] and set(r.ensemble_agreement.values()) == {"na"}


def test_drought_runs_follow_the_facility_splice(layer, cfg) -> None:
    """The historical-only GCM is in the baseline and not in the projections;
    the reported SPI companion has the same runs and is never scored."""
    lay = CellLayer(layer)
    h = cfg.default_horizon_specs()
    _, base = lay.read("drought", "spei_drought_fraction_12mo", h[0].id)
    _, end = lay.read("drought", "spei_drought_fraction_12mo", h[-1].id)
    assert "LOCA2_HAD_r1i1p1f3" in base and "LOCA2_HAD_r1i1p1f3" not in end
    assert lay.read("drought", "spi_drought_fraction_12mo", h[-1].id)[1] == end


def test_spi_is_reported_not_scored(store, cfg, layer) -> None:
    k = next(k for k, _, _ in _cells(store, land_only=True))
    (res,) = cell_results(layer, store, cfg, cfg.default_horizon_specs(), [k], "drought")
    spi = [ir for ir in res.indicator_results if ir.indicator_name == "spi_drought_fraction_12mo"]
    assert spi and all(ir.source_metadata["scored"] is False for ir in spi)
    assert governing_metric(res, cfg.thresholds).metric == "spei_drought_fraction_12mo"


def test_one_drought_fit_equals_per_horizon_fits(store) -> None:
    """The SPEI regression guard (proposal 0012 plan, PR 4b): a fit on
    1961-2099 gives the same value for every month that a fit on 1961-1990 or
    1961-2060 gives, to max |delta| = 0."""
    k = int(store.cells.cell_idx[store.cells.cell_j != OCEAN_J].iloc[0])
    run = "LOCA2_AAA_r1i1p1f1"
    da = {
        v: np.concatenate(
            [
                store.read(v, "historical", [k], runs=[run]).values[:, 0, 0],
                store.read(v, "ssp370", [k], runs=[run]).values[:, 0, 0],
            ]
        )
        for v in ("pr", "tasmin", "tasmax")
    }
    days = window_days("historical").append(window_days("ssp370"))
    pr = da["pr"].astype(float) * 86400.0
    tmin, tmax = da["tasmin"].astype(float) - 273.15, da["tasmax"].astype(float) - 273.15
    full = drought_series(pr, tmin, tmax, days, latitude=34.4, data_start_year=1961)
    for end in (1990, 2060):
        n = int((days.year <= end).sum())
        part = drought_series(
            pr[:n], tmin[:n], tmax[:n], days[:n], latitude=34.4, data_start_year=1961
        )
        m = len(part.spei)
        assert np.array_equal(part.spei, full.spei[:m], equal_nan=True), end
        assert np.array_equal(part.spi, full.spi[:m], equal_nan=True), end
        assert part.failed_months == full.failed_months


def test_layer_records_parameters_and_timing(store, cfg, layer) -> None:
    lay = CellLayer(layer)
    assert lay.meta()["params"] == engine_params(cfg).__dict__
    t = timing(layer)
    assert t["cells"] == len(store.cells)
    assert set(t["seconds_per_cell"]) == {"extreme_heat", *HAZARDS}
    assert t["peak_rss_mb"] > 0


def test_unknown_hazards_are_refused(store, cfg) -> None:
    with pytest.raises(ValueError, match="Pattern A"):
        compute_block(store, np.arange(4), cfg.default_horizon_specs(), hazards=("flooding",))


CACHE = ROOT / "data/interim/cal_adapt_cache"
REAL_WINDOWS = {
    "extreme_cold": {
        "tasmin": (
            ("historical", "1961_1990"),
            ("ssp3-7.0", "2031_2060"),
            ("ssp3-7.0", "2070_2099"),
        ),
        "tasmax": (
            ("historical", "1961_1990"),
            ("ssp3-7.0", "2031_2060"),
            ("ssp3-7.0", "2070_2099"),
        ),
    },
    "high_wind": {
        "wspeed": (
            ("historical", "1961_1990"),
            ("ssp3-7.0", "2031_2060"),
            ("ssp3-7.0", "2070_2099"),
        ),
    },
    "drought": {
        v: (("historical", "1961_2014"), ("ssp3-7.0", "2015_2099"))
        for v in ("pr", "tasmin", "tasmax")
    },
}


def _cached_cells(windows: dict, limit: int) -> list[tuple[int, int]]:
    """Up to ``limit`` cached cells with every window; ``CELL_PARITY_LIMIT``
    raises the limit (on EC2 the warm cache holds every facility cell)."""
    limit = int(os.environ.get("CELL_PARITY_LIMIT", limit))
    first = next(iter(windows))
    out = []
    for d in sorted((CACHE / first / "statistical_daily" / "historical").glob("cell_*")):
        if all(
            (CACHE / v / "statistical_daily" / s / d.name / f"{w}.nc").exists()
            for v, ws in windows.items()
            for s, w in ws
        ):
            _, i, j = d.name.split("_")
            out.append((int(i), int(j)))
        if len(out) == limit:
            break
    return out


@pytest.mark.skipif(not CACHE.exists(), reason="needs the local cell cache")
@pytest.mark.parametrize("hazard,limit", [("extreme_cold", 20), ("high_wind", 20), ("drought", 6)])
def test_real_cached_cells_equal_the_facility_path(cfg, tmp_path, hazard, limit) -> None:
    """Real LOCA2 data and real run sets (HadGEM3-GC31-LL historical only,
    GCMs without r1i1p1f1, wspeed's smaller ensemble)."""
    from cal_resilience.gridded.cache_store import build_store_from_cell_cache

    cells = _cached_cells(REAL_WINDOWS[hazard], limit)
    if not cells:
        pytest.skip(f"no cached cells with every {hazard} window")
    store = build_store_from_cell_cache(
        CACHE,
        pd.DataFrame(cells, columns=["cell_i", "cell_j"]),
        tmp_path / "s",
        variables=list(REAL_WINDOWS[hazard]),
    )
    horizons = cfg.default_horizon_specs()
    run_engine(store.root, tmp_path / "l", horizons, hazards=(hazard,), cfg=cfg)
    res = cell_results(
        tmp_path / "l", store, cfg, horizons, store.cells.cell_idx.to_numpy(), hazard
    )
    n_compared = 0
    for r, (i, j) in zip(
        res, zip(store.cells.cell_i, store.cells.cell_j, strict=True), strict=True
    ):
        if not r.indicator_results:  # a masked cell (e.g. offshore): not assessed
            continue
        fac = _facility_result(store, cfg, hazard, int(i), int(j))
        problems = golden.diff(_comparable(fac), _comparable(r))
        assert not problems, f"{hazard} cell {i}_{j}: {problems[:5]}"
        n_compared += 1
    assert n_compared > 0


@pytest.mark.skipif(not CACHE.exists(), reason="needs the local cell cache")
def test_real_cached_cells_compound_equals_the_facility_path(cfg, tmp_path) -> None:
    """hursmin is rarely cached, so this covers the few cells that have it."""
    from cal_resilience.gridded.cache_store import build_store_from_cell_cache

    windows = {
        v: (("historical", "1961_1990"), ("ssp3-7.0", "2031_2060"), ("ssp3-7.0", "2070_2099"))
        for v in ("hursmin", "tasmax", "wspeed", "pr")
    }
    cells = _cached_cells(windows, 5)
    if not cells:
        pytest.skip("no cached cell has every compound window")
    store = build_store_from_cell_cache(
        CACHE,
        pd.DataFrame(cells, columns=["cell_i", "cell_j"]),
        tmp_path / "s",
        variables=list(windows),
    )
    horizons = cfg.default_horizon_specs()
    run_engine(store.root, tmp_path / "l", horizons, hazards=("wildfire",), cfg=cfg)
    res = cell_results(
        tmp_path / "l", store, cfg, horizons, store.cells.cell_idx.to_numpy(), "wildfire"
    )
    src = StoreBackedCalAdaptSource(store)
    with patch.object(
        wildfire_mod,
        "get_source",
        side_effect=lambda sid: src if sid == "cal_adapt" else MagicMock(),
    ):
        hz = wildfire_mod.WildfireHazard(cfg)
        n = 0
        for r, (i, j) in zip(
            res, zip(store.cells.cell_i, store.cells.cell_j, strict=True), strict=True
        ):
            if not r.indicator_results:
                continue
            fac = hz._compound_triggering((i + 0.5) / 32, (j + 0.5) / 32, horizons)
            want = [golden.canon(fac["indicators"][h.id]) for h in horizons]
            got = [golden.canon(ir) for ir in r.indicator_results]
            for w, g in zip(want, got, strict=True):
                w.pop("source_metadata"), g.pop("source_metadata")
            assert not golden.diff(want, got), f"cell {i}_{j}"
            assert r.ensemble_agreement == fac["agreement"]
            n += 1
    assert n > 0
