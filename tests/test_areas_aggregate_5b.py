"""Tract aggregation for every Pattern A hazard (proposal 0012 PR 5b).

On PR 4b's synthetic store (``tests/test_gridded_engine_4b.py``): 3 x 5 cells,
an ocean column at ``cell_j = -3800`` with no data, and one cell with no
``hursmin``, which wildfire cannot assess and every other hazard can.

- A one-cell tract equals its cell for every hazard, bit for bit.
- Coverage is per hazard (D11): a tract over the no-``hursmin`` cell is
  substituted for wildfire only, and the tie between its east and west
  neighbours goes west, as for a building (D3).
- Spread (D4) and the governing metric on every scored tract.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.sparse import csr_matrix

from cal_resilience import load_config
from cal_resilience.areas.aggregate import (
    SPREAD_MIN_WEIGHT,
    TractWeights,
    nearest_land_cells,
    spread,
    tract_hazard_results,
    tract_horizon_id,
)
from cal_resilience.gridded.engine import HAZARDS, cell_results, run_engine
from cal_resilience.gridded.store import ArraySpec, LandStore, create_store
from cal_resilience.scoring.metric import governing_metric
from tests.test_gridded_engine_4b import CELLS, NO_RH, OCEAN_J, RUNS, UNITS, _slab

#: West and east neighbours of the no-hursmin cell; both have hursmin.
WEST, EAST = (NO_RH[0], NO_RH[1] - 1), (NO_RH[0], NO_RH[1] + 1)


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> LandStore:
    root = tmp_path_factory.mktemp("store5b")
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
def layer(store, cfg, tmp_path_factory):
    out = tmp_path_factory.mktemp("layer5b")
    run_engine(store.root, out, cfg.default_horizon_specs(), workers=1, cfg=cfg)
    return out


def _land(store):
    return [
        (int(k), int(i), int(j))
        for k, i, j in zip(
            store.cells.cell_idx, store.cells.cell_i, store.cells.cell_j, strict=True
        )
        if j != OCEAN_J
    ]


def _weights(rows) -> pd.DataFrame:
    return pd.DataFrame(
        [(t, i, j, 0.0, 0.0, p, a) for t, (i, j), p, a in rows],
        columns=["tract_geoid", "cell_i", "cell_j", "pop", "land_m2", "pop_weight", "area_weight"],
    )


@pytest.mark.parametrize("hazard", HAZARDS)
def test_a_one_cell_tract_equals_its_cell_for_every_hazard(store, layer, cfg, hazard) -> None:
    h = cfg.default_horizon_specs()
    land = _land(store)
    w = _weights([(f"T{k:03d}", (i, j), 1.0, 1.0) for k, i, j in land])  # sorts as land
    tracts = tract_hazard_results(layer, store, w, cfg, h, hazard=hazard)
    cells = cell_results(layer, store, cfg, h, [k for k, _, _ in land], hazard)
    for t, c in zip(tracts, cells, strict=True):
        if t.metadata["climate_sampling"] == "substituted":
            # Only the no-hursmin cell, for wildfire: NA in the per-cell layer,
            # scored at the tract from its west neighbour (D3).
            assert hazard == "wildfire" and c.service_life_score == "NA"
            assert t.metadata["substitutes"][0]["cell"] == f"{NO_RH[0]}_{NO_RH[1]}"
            continue
        assert [
            (ir.indicator_name, ir.horizon_id, ir.ensemble, ir.p17, ir.p50, ir.p83, ir.p5, ir.p95)
            for ir in t.indicator_results
        ] == [
            (ir.indicator_name, ir.horizon_id, ir.ensemble, ir.p17, ir.p50, ir.p83, ir.p5, ir.p95)
            for ir in c.indicator_results
        ]
        assert (t.current_score, t.service_life_score, t.ensemble_agreement) == (
            c.current_score,
            c.service_life_score,
            c.ensemble_agreement,
        )


def test_coverage_is_per_hazard_and_the_tie_goes_west(store, layer, cfg) -> None:
    """60% of the tract is the no-hursmin cell. Heat covers it fully; wildfire
    covers 40% on its own cells, so the masked cell takes a neighbour. East and
    west are equidistant and both hold data: west wins (D3, D11)."""
    h = cfg.default_horizon_specs()
    w = _weights([("T", NO_RH, 0.6, 0.6), ("T", EAST, 0.4, 0.4)])
    heat = tract_hazard_results(layer, store, w, cfg, h, hazard="extreme_heat")[0]
    fire = tract_hazard_results(layer, store, w, cfg, h, hazard="wildfire")[0]
    assert heat.metadata["loca2_coverage"] == pytest.approx(1.0)
    assert heat.metadata["climate_sampling"] == "own_cells"
    assert fire.metadata["loca2_coverage"] == pytest.approx(0.4)
    assert fire.metadata["climate_sampling"] == "substituted"
    (sub,) = fire.metadata["substitutes"]
    assert sub["substitute"] == f"{WEST[0]}_{WEST[1]}"
    assert fire.service_life_score != "NA"
    assert fire.metadata["scoring_path"] == "compound_only"
    assert heat.metadata["scoring_path"] == "as_building"


def test_nearest_land_cell_prefers_east_west_over_north_south_over_diagonal() -> None:
    cells = pd.DataFrame(
        {
            "cell_idx": range(5),
            "cell_i": [1200, 1201, 1199, 1200, 1201],
            "cell_j": [-3900, -3900, -3900, -3899, -3899],
        }
    )
    has = np.array([False, True, True, False, True])
    # c0: N (c1) and S (c2) have data, E (c3) has none -> S wins the N/S tie.
    # c3: W is c0 (masked), NW diagonal is c1, N is c4 -> N beats the diagonal.
    subs = nearest_land_cells(cells, has, [0, 3])
    assert subs[0][0] == 2 and subs[3][0] == 4
    assert subs[0][1] == pytest.approx(3.48, abs=0.01)


def _tw(rows, n_cells, missing=None) -> TractWeights:
    r, c, w = zip(*rows, strict=True)
    n = max(r) + 1
    return TractWeights(
        np.array([f"T{i}" for i in range(n)]),
        csr_matrix((w, (r, c)), shape=(n, n_cells)),
        np.full(n, "pop", dtype=object),
        np.zeros(n) if missing is None else np.asarray(missing, dtype=float),
    )


def test_spread_is_min_max_and_the_inverted_cdf_p90() -> None:
    med = np.array([1.0, 2.0, 3.0, 10.0, 5.0, np.nan])
    has = np.array([True, True, True, True, True, False])
    tw = _tw(
        [
            (0, 0, 0.5),
            (0, 1, 0.3),
            (0, 2, 0.15),
            (0, 3, 0.05),  # T0: cumulative 0.5, 0.8, 0.95 -> p90 = 3, not interpolated
            (1, 4, 1.0),  # T1: one cell: min = max = p90
            (2, 0, 0.995),
            (2, 3, 0.005),  # T2: c3 holds < 1% of the weight -> left out
            (3, 5, 1.0),  # T3: masked only -> NaN
        ],
        6,
    )
    s = spread(tw, has, med)
    assert (s["min"][0], s["max"][0], s["p90"][0]) == (1.0, 10.0, 3.0)
    assert s["min"][1] == s["max"][1] == s["p90"][1] == 5.0
    assert s["max"][2] == 1.0 and SPREAD_MIN_WEIGHT > 0.005
    assert np.isnan([s["min"][3], s["max"][3], s["p90"][3]]).all()


def test_p90_reached_exactly_by_equal_weights_counts() -> None:
    """Ten equal weights: the ninth cell's cumulative share is 0.9 up to
    rounding, and the inverted CDF takes it."""
    tw = _tw([(0, c, 0.1) for c in range(10)], 10)
    s = spread(tw, np.ones(10, dtype=bool), np.arange(10.0))
    assert s["p90"][0] == 8.0


@pytest.mark.parametrize("hazard", HAZARDS)
def test_every_scored_tract_has_a_governing_metric_and_three_horizons(
    store, layer, cfg, hazard
) -> None:
    h = cfg.default_horizon_specs()
    land = _land(store)
    rows = [("A", (i, j), 1.0, 1.0) for _, i, j in land[:6]]
    rows += [("B", (i, j), float(k + 1), 1.0) for k, (_, i, j) in enumerate(land[6:])]
    for weighting in ("pop", "area"):
        rs = tract_hazard_results(
            layer, store, _weights(rows), cfg, h, hazard=hazard, weighting=weighting
        )
        for r in rs:
            assert r.service_life_score != "NA"
            assert governing_metric(r, cfg.thresholds).metric not in ("", "—", None)
            assert set(r.metadata["horizon_scores"]) == {x.id for x in h}
            for name, by_h in r.metadata["spread"].items():
                assert set(by_h) == {x.id for x in h}, name
                s = by_h[h[-1].id]
                assert s["min"] <= s["p90"] <= s["max"]


def test_tract_horizon_ids(cfg) -> None:
    assert [tract_horizon_id(h) for h in cfg.default_horizon_specs()] == [
        "baseline_1961_1990",
        "mid_2031_2060",
        "end_2070_2099",
    ]
