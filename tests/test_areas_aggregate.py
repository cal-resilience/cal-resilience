"""Cells to tracts (proposal 0012 PRs 5a and 5b; ``tract_surface.md`` §2-3).

Five cells: c0, c1, a masked ocean cell c2 (c1 is its west neighbour), c3, and
an isolated masked cell c4 with no land within one ring. Tracts:

    T1  c0 (1.0)                    one cell: equals c0, bit for bit
    T2  c0 0.5, c1 0.5              the order of operations
    T3  c1 0.4, c2 0.6              coverage 0.4 < 0.5: c2 takes c1 (D3), equals c1
    T4  c1 0.7, c2 0.3              c2 drops out, renormalised: equals c1
    T5  no residents                falls back to area weights (c0 0.25, c3 0.75)
    T6  c3 0.5 + a cell not in the store 0.5   coverage 0.5: assessed, equals c3
    T7  c4 (1.0)                    nothing within one ring: not assessed
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cal_resilience import load_config
from cal_resilience.areas.aggregate import (
    NA_OUTSIDE_LAND_MASK,
    build_weights,
    coverage,
    tract_hazard_results,
    tract_values,
)
from cal_resilience.gridded.engine import CellLayer, cell_results, run_engine
from cal_resilience.gridded.store import ArraySpec, create_store, window_days
from cal_resilience.hazards._climate_utils import to_fahrenheit
from cal_resilience.hazards._kernels import heat_per_run, percentile_threshold_nd

HIST = ("LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f1")
SSP = ("LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f1")
CELLS = pd.DataFrame(
    {"cell_i": [1230, 1230, 1230, 1231, 1240], "cell_j": [-3890, -3889, -3888, -3890, -3870]}
)
#: base temperature (K) per cell: c0 cool, c1 hot, c2 ocean, c3 mild, c4 ocean
BASE = {
    (1230, -3890): 293.0,
    (1230, -3889): 303.0,
    (1230, -3888): np.nan,
    (1231, -3890): 298.0,
    (1240, -3870): np.nan,
}


def _weights() -> pd.DataFrame:
    c0, c1, c2, c3, c4 = [tuple(x) for x in CELLS[["cell_i", "cell_j"]].to_numpy()]
    rows = [
        ("T1", c0, 1.0, 1.0),
        ("T2", c0, 0.5, 0.5),
        ("T2", c1, 0.5, 0.5),
        ("T3", c1, 0.4, 0.4),
        ("T3", c2, 0.6, 0.6),
        ("T4", c1, 0.7, 0.7),
        ("T4", c2, 0.3, 0.3),
        ("T5", c0, np.nan, 0.25),
        ("T5", c3, np.nan, 0.75),
        ("T6", c3, 0.5, 0.5),
        ("T6", (1300, -3800), 0.5, 0.5),
        ("T7", c4, 1.0, 1.0),
    ]
    return pd.DataFrame(
        [(t, i, j, 0.0, 0.0, p, a) for t, (i, j), p, a in rows],
        columns=["tract_geoid", "cell_i", "cell_j", "pop", "land_m2", "pop_weight", "area_weight"],
    )


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def setup(tmp_path_factory, cfg):
    root = tmp_path_factory.mktemp("agg")
    store = create_store(
        root / "s",
        CELLS,
        [
            ArraySpec(v, exp, runs, "K")
            for v in ("tasmax", "tasmin")
            for exp, runs in (("historical", HIST), ("ssp370", SSP))
        ],
    )
    rng = np.random.default_rng(3)
    for exp, runs in (("historical", HIST), ("ssp370", SSP)):
        days = window_days(exp)
        doy = (days.dayofyear - 1).to_numpy()
        season = 12.0 * np.cos(2 * np.pi * (doy - 200) / 365.25)
        base = np.array(
            [BASE[(i, j)] for i, j in zip(store.cells.cell_i, store.cells.cell_j, strict=True)]
        )
        for r, run in enumerate(runs):
            warm = 3.0 if exp == "ssp370" else 0.0
            slab = (
                base[None, :]
                + season[:, None]
                + warm
                + r
                + rng.normal(0, 3, (len(days), len(base)))
            ).astype(np.float32)
            store.write_run("tasmax", exp, run, slab, {})
            store.write_run("tasmin", exp, run, slab - np.float32(10.0), {})
    run_engine(store.root, root / "layer", cfg.default_horizon_specs(), hazards=("extreme_heat",))
    return store, root / "layer"


def _idx(store, cell):
    return int(store.cells.set_index(["cell_i", "cell_j"]).loc[cell, "cell_idx"])


def test_order_of_operations_mean_of_indicators_not_indicator_of_means(setup, cfg) -> None:
    """T2's days above threshold is the mean of its cells' days, each counted
    against that cell's own threshold, not the count over an averaged series."""
    store, layer = setup
    tw = build_weights(_weights(), store.cells, "pop", ["T2"])
    v, _ = CellLayer(layer).read("extreme_heat", "days_above_threshold", "end_century")
    got = tract_values(tw, v)[:, 0]
    c0, c1 = _idx(store, (1230, -3890)), _idx(store, (1230, -3889))
    np.testing.assert_allclose(got, 0.5 * v[:, c0] + 0.5 * v[:, c1], rtol=0, atol=1e-12)

    # The rejected order: average the two cells' daily series, then compute.
    h = cfg.default_horizon_specs()
    base = to_fahrenheit(
        store.read("tasmax", "historical", [c0, c1], time=slice("1961-01-01", "1990-12-31")).mean(
            "cell"
        )
    )
    end = to_fahrenheit(
        store.read("tasmax", "ssp370", [c0, c1], time=slice("2070-01-01", "2099-12-31")).mean(
            "cell"
        )
    )
    eht = float(percentile_threshold_nd(base, 98.0))
    naive = heat_per_run(
        end,
        eht,
        tasmin_f=end - 18.0,
        heatwave_min_days=3,
        cdd_base_f=65.0,
        absolute_thresholds_f=(),
    )
    assert not np.allclose(
        got, naive["days_above_threshold"].values
    ), "the two orders should differ"
    assert h[-1].id == "end_century"


def test_a_one_cell_tract_equals_its_cell_bit_for_bit(setup, cfg) -> None:
    store, layer = setup
    h = cfg.default_horizon_specs()
    tract = tract_hazard_results(layer, store, _weights(), cfg, h, tracts=["T1"])[0]
    cell = cell_results(layer, store, cfg, h, [_idx(store, (1230, -3890))])[0]
    for a, b in zip(tract.indicator_results, cell.indicator_results, strict=True):
        assert (a.ensemble, a.p17, a.p50, a.p83, a.p5, a.p95) == (
            b.ensemble,
            b.p17,
            b.p50,
            b.p83,
            b.p5,
            b.p95,
        )
    assert (tract.current_score, tract.service_life_score, tract.ensemble_agreement) == (
        cell.current_score,
        cell.service_life_score,
        cell.ensemble_agreement,
    )


def test_a_masked_cell_drops_out_and_the_weights_renormalise(setup) -> None:
    store, layer = setup
    tw = build_weights(_weights(), store.cells, "pop", ["T4"])
    v, _ = CellLayer(layer).read("extreme_heat", "cdd_65f", "mid_century")
    c1 = _idx(store, (1230, -3889))
    np.testing.assert_array_equal(tract_values(tw, v)[:, 0], v[:, c1])  # 0.7 / 0.7 = 1, exactly
    eht = CellLayer(layer).threshold("eht_f")
    assert coverage(tw, ~np.isnan(eht))[0] == pytest.approx(0.7)


def test_below_the_floor_a_masked_cell_takes_its_nearest_land_cell(setup, cfg) -> None:
    """T3 covers 0.4 on its own cells, so its masked cell c2 takes c1, its west
    neighbour (D3). Its value is then c1's, exactly, and it is flagged."""
    store, layer = setup
    h = cfg.default_horizon_specs()
    r = tract_hazard_results(layer, store, _weights(), cfg, h, tracts=["T3"])[0]
    cell = cell_results(layer, store, cfg, h, [_idx(store, (1230, -3889))])[0]
    assert [ir.ensemble for ir in r.indicator_results] == [
        ir.ensemble for ir in cell.indicator_results
    ]
    assert r.metadata["loca2_coverage"] == pytest.approx(0.4)
    cov = r.metadata["indicator_coverage"]["days_above_threshold"]
    assert cov["own"] == pytest.approx(0.4) and cov["after_substitution"] == pytest.approx(1.0)
    assert r.metadata["climate_sampling"] == "substituted"
    (sub,) = r.metadata["substitutes"]
    assert (sub["cell"], sub["substitute"]) == ("1230_-3888", "1230_-3889")
    assert 2.7 < sub["km"] < 3.0  # an east-west step at ~38.4°N
    # The substituted cell is not in the spread: only c1, T3's own cell with data.
    s = r.metadata["spread"]["days_above_threshold"]["end_century"]
    assert s["min"] == s["max"] == s["p90"]


def test_a_tract_above_the_floor_is_never_substituted(setup, cfg) -> None:
    store, layer = setup
    r = tract_hazard_results(
        layer, store, _weights(), cfg, cfg.default_horizon_specs(), tracts=["T4"]
    )[0]
    assert r.metadata["climate_sampling"] == "own_cells" and r.metadata["substitutes"] == []
    cov = r.metadata["indicator_coverage"]["days_above_threshold"]
    assert cov["own"] == cov["after_substitution"] == pytest.approx(0.7)


def test_with_no_land_within_one_ring_a_tract_is_not_assessed(setup, cfg) -> None:
    store, layer = setup
    r = tract_hazard_results(
        layer, store, _weights(), cfg, cfg.default_horizon_specs(), tracts=["T7"]
    )[0]
    assert r.service_life_score == "NA" and r.indicator_results == []
    assert r.metadata["na_reason"] == NA_OUTSIDE_LAND_MASK
    assert r.metadata["loca2_coverage"] == 0.0
    assert r.metadata["climate_sampling"] == "own_cells"  # nothing was substituted
    assert {d["indicator"] for d in r.metadata["not_assessed_indicators"]} >= {
        "days_above_threshold"
    }


def test_a_tract_without_residents_falls_back_to_area_weights(setup, cfg) -> None:
    store, layer = setup
    tw = build_weights(_weights(), store.cells, "pop", ["T5"])
    assert tw.used.tolist() == ["area_no_population"]
    v, _ = CellLayer(layer).read("extreme_heat", "annual_mean_max_temp", "baseline")
    c0, c3 = _idx(store, (1230, -3890)), _idx(store, (1231, -3890))
    np.testing.assert_allclose(
        tract_values(tw, v)[:, 0], 0.25 * v[:, c0] + 0.75 * v[:, c3], rtol=1e-15
    )
    r = tract_hazard_results(
        layer, store, _weights(), cfg, cfg.default_horizon_specs(), tracts=["T5"]
    )[0]
    assert r.metadata["weighting_used"] == "area_no_population"


def test_weight_on_a_cell_outside_the_store_counts_as_uncovered(setup, cfg) -> None:
    store, layer = setup
    r = tract_hazard_results(
        layer, store, _weights(), cfg, cfg.default_horizon_specs(), tracts=["T6"]
    )[0]
    assert r.metadata["loca2_coverage"] == pytest.approx(0.5)
    assert r.service_life_score != "NA"  # 0.5 is at the floor: assessed
    cell = cell_results(
        layer, store, cfg, cfg.default_horizon_specs(), [_idx(store, (1231, -3890))]
    )[0]
    assert r.indicator_results[-1].ensemble == cell.indicator_results[-1].ensemble


def test_area_weighting_is_available_alongside(setup, cfg) -> None:
    store, layer = setup
    rs = tract_hazard_results(
        layer, store, _weights(), cfg, cfg.default_horizon_specs(), weighting="area"
    )
    assert {r.metadata["weighting"] for r in rs} == {"area"}
    assert len(rs) == 7
