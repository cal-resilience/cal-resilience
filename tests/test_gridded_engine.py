"""The per-cell engine (proposal 0012 PR 4a: extreme heat).

The gate: a cell's result equals the facility path's result for a facility at
that cell's centre, reading the same data. Both read one land store, the
facility through ``StoreBackedCalAdaptSource``, so any difference is the
engine's. Compared exactly:
- every indicator's per-GCM ensemble, percentiles, mean, std and labels;
- every category at every percentile, and the ensemble agreement;
- the extreme-heat threshold;
- the governing metric.
"""

from __future__ import annotations

import importlib.util
import pathlib
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from cal_resilience import load_config
from cal_resilience.gridded.cache_store import StoreBackedCalAdaptSource
from cal_resilience.gridded.engine import CellLayer, cell_results, compute_block, run_engine
from cal_resilience.gridded.store import ArraySpec, LandStore, create_store, window_days
from cal_resilience.hazards import extreme_heat as heat_mod
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.metric import governing_metric

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "golden", ROOT / "scripts" / "make_refactor_golden.py"
)
golden = importlib.util.module_from_spec(spec)
spec.loader.exec_module(golden)

HIST = ("LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f2", "LOCA2_HAD_r1i1p1f3", "LOCA2_HAD_r2i1p1f3")
SSP = ("LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f2")
CELLS = pd.DataFrame(
    [(1230 + i, -3890 + j) for i in range(10) for j in range(14)], columns=["cell_i", "cell_j"]
)


def _fill(store: LandStore, experiment: str, runs: tuple[str, ...], seed: int) -> None:
    days = window_days(experiment)
    doy = (days.dayofyear - 1).to_numpy()
    n = len(store.cells)
    rng = np.random.default_rng(seed)
    clim = 300.0 + 11.0 * np.cos(2 * np.pi * (doy - 200) / 365.25)
    gradient = np.linspace(-8.0, 8.0, n)  # cool coast to hot valley
    warming = np.linspace(0.0, 4.0, len(days)) if experiment == "ssp370" else 0.0
    for r, run in enumerate(runs):
        slab = (
            clim[:, None]
            + gradient[None, :]
            + (warming[:, None] if experiment == "ssp370" else 0.0)
            + rng.normal(0.0, 3.0, size=(len(days), n))
            + 0.7 * r
        ).astype(np.float32)
        slab[rng.random(size=slab.shape) < 0.001] = np.nan
        slab[:, store.cells.cell_j.to_numpy() == -3890] = np.nan  # an ocean column
        store.write_run("tasmax", experiment, run, slab, {"label": run})
        # The daily minimum, 10 K lower, for cooling degree days' daily mean.
        store.write_run("tasmin", experiment, run, slab - np.float32(10.0), {"label": run})


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> LandStore:
    root = tmp_path_factory.mktemp("store")
    s = create_store(
        root,
        CELLS,
        [
            ArraySpec(v, exp, runs, "K")
            for v in ("tasmax", "tasmin")
            for exp, runs in (("historical", HIST), ("ssp370", SSP))
        ],
    )
    _fill(s, "historical", HIST, 1)
    _fill(s, "ssp370", SSP, 2)
    return s


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def layer(store, cfg, tmp_path_factory) -> pathlib.Path:
    out = tmp_path_factory.mktemp("layer")
    summary = run_engine(
        store.root, out, cfg.default_horizon_specs(), workers=2, hazards=("extreme_heat",)
    )
    assert summary == {"blocks": 2, "cells": 140}
    return out


def _facility_result(store, cfg, i, j):
    src = StoreBackedCalAdaptSource(store)
    with patch.object(heat_mod, "get_source", return_value=src):
        hz = heat_mod.ExtremeHeatHazard(cfg)
        f = Facility(
            bldg_id="F",
            bldg_name="-",
            address="-",
            city="-",
            county="-",
            latitude=(i + 0.5) / 32,
            longitude=(j + 0.5) / 32,
        )
        return hz.assess(f, cfg.default_horizon_specs())


def _comparable(result) -> dict:
    """Everything but provenance text and the id."""
    d = golden.canon(result)
    d.pop("facility_bldg_id")
    d.pop("notes")
    for ir in d["indicator_results"]:
        md = ir.pop("source_metadata")
        ir["eht_f"] = md.get("eht_f")
        ir["ensemble_runs"] = md.get("ensemble_runs")
    return d


def test_every_cell_equals_the_facility_at_its_centre(store, cfg, layer) -> None:
    cells = store.cells.cell_idx.to_numpy()
    results = cell_results(layer, store, cfg, cfg.default_horizon_specs(), cells)
    assert len(results) == 140
    for res, (i, j) in zip(
        results, zip(store.cells.cell_i, store.cells.cell_j, strict=True), strict=True
    ):
        assert res.facility_bldg_id == f"{i}_{j}"
        if j == -3890:  # the ocean column is not assessed (next test)
            continue
        fac = _facility_result(store, cfg, i, j)
        problems = golden.diff(_comparable(fac), _comparable(res))
        assert not problems, f"cell {i}_{j}: {problems[:5]}"
        assert governing_metric(res, cfg.thresholds) == governing_metric(fac, cfg.thresholds)


def test_a_cell_without_data_is_not_assessed_rather_than_low(store, cfg, layer) -> None:
    """Scored, an all-NaN cell would read low (zero days counted over no data),
    which is what the facility path gives too. The facility pipeline never
    gets there (off-grid guard), so the engine marks the cell NA instead."""
    from cal_resilience.gridded.engine import NO_DATA_NOTE

    ocean = store.cells.cell_idx[store.cells.cell_j == -3890].to_numpy()
    results = cell_results(layer, store, cfg, cfg.default_horizon_specs(), ocean)
    assert len(results) == 10
    for r in results:
        assert (r.current_score, r.service_life_score, r.service_life_score_p83) == ("NA",) * 3
        assert r.indicator_results == [] and r.notes == NO_DATA_NOTE
        assert set(r.ensemble_agreement.values()) == {"na"}
    # the facility path, run on that cell anyway, says "low": the reason for the guard
    i, j = store.cells.loc[ocean[0], ["cell_i", "cell_j"]]
    assert _facility_result(store, cfg, int(i), int(j)).service_life_score == "low"


def test_the_threshold_equals_the_facility_eht(store, cfg, layer) -> None:
    eht = CellLayer(layer).threshold("eht_f")
    for k in (5, 77, 139):
        i, j = store.cells.loc[k, ["cell_i", "cell_j"]]
        fac = _facility_result(store, cfg, int(i), int(j))
        want = fac.indicator_results[0].source_metadata["eht_f"]
        assert (np.isnan(want) and np.isnan(eht[k])) or eht[k] == want


def test_values_are_float64_with_run_labels(layer) -> None:
    vals, runs = CellLayer(layer).read("extreme_heat", "days_above_threshold", "end_century")
    assert vals.dtype == np.float64 and vals.shape == (2, 140) and runs == list(SSP)
    base, hruns = CellLayer(layer).read("extreme_heat", "heatwave_count", "baseline")
    assert hruns == list(HIST) and base.shape == (4, 140)


def test_resume_recomputes_only_missing_blocks(store, cfg, layer) -> None:
    lay = CellLayer(layer)
    before = lay.read("extreme_heat", "cdd_65f", "mid_century")[0].copy()
    lay.done_path(1).unlink()
    assert (
        run_engine(store.root, layer, cfg.default_horizon_specs(), hazards=("extreme_heat",))[
            "blocks"
        ]
        == 1
    )
    np.testing.assert_array_equal(lay.read("extreme_heat", "cdd_65f", "mid_century")[0], before)


def test_a_layer_root_for_other_inputs_is_refused(store, cfg, layer) -> None:
    with pytest.raises(RuntimeError, match="other inputs"):
        run_engine(store.root, layer, cfg.default_horizon_specs()[:2], hazards=("extreme_heat",))


def test_hazards_outside_pattern_a_are_refused(store, cfg) -> None:
    with pytest.raises(ValueError, match="Pattern A"):
        compute_block(store, np.arange(4), cfg.default_horizon_specs(), hazards=("flooding",))


@pytest.mark.skipif(
    not (ROOT / "data/interim/cal_adapt_cache/tasmax").exists(), reason="needs the local cell cache"
)
def test_real_cached_cells_equal_the_facility_path(cfg, tmp_path) -> None:
    """Real LOCA2 data: every cached cell with all three heat horizons."""
    from cal_resilience.gridded.cache_store import build_store_from_cell_cache

    cache = ROOT / "data/interim/cal_adapt_cache"
    base = cache / "tasmax/statistical_daily"
    cells = []
    for d in sorted((base / "historical").glob("cell_*"))[:40]:
        if all(
            (cache / v / "statistical_daily" / s / d.name / f"{w}.nc").exists()
            for v in ("tasmax", "tasmin")
            for s, w in (
                ("historical", "1961_1990"),
                ("ssp3-7.0", "2031_2060"),
                ("ssp3-7.0", "2070_2099"),
            )
        ):
            _, i, j = d.name.split("_")
            cells.append((int(i), int(j)))
    store = build_store_from_cell_cache(
        ROOT / "data/interim/cal_adapt_cache",
        pd.DataFrame(cells, columns=["cell_i", "cell_j"]),
        tmp_path / "s",
        variables=["tasmax", "tasmin"],
    )
    run_engine(store.root, tmp_path / "l", cfg.default_horizon_specs(), hazards=("extreme_heat",))
    res = cell_results(
        tmp_path / "l", store, cfg, cfg.default_horizon_specs(), store.cells.cell_idx.to_numpy()
    )
    n_compared = n_masked = 0
    for r, (i, j) in zip(
        res, zip(store.cells.cell_i, store.cells.cell_j, strict=True), strict=True
    ):
        if not r.indicator_results:  # a masked cell (e.g. offshore): not assessed
            assert r.service_life_score == "NA"
            n_masked += 1
            continue
        problems = golden.diff(_comparable(_facility_result(store, cfg, i, j)), _comparable(r))
        assert not problems, f"cell {i}_{j}: {problems[:5]}"
        n_compared += 1
    assert n_compared > 0
