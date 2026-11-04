"""The tract-surface writers (proposal 0012 PR 5b, "Outputs").

On PR 4b's synthetic store, every Pattern A hazard, both weightings. Tracts:

    06067000100  two cells, equal population, unequal area
    06067000200  two cells, population and area weights reversed
    06067000300  a cell outside the store only: not assessed
    06067000400  the no-hursmin cell 0.6 + its east neighbour: wildfire substituted
    06071000100  one cell, another county
    06067000500  homes on land, most of the area outside: scored by population,
                 NA by area, so the weightings diverge

The column sets are the whole contract (R13): hazards in rows, never in columns.
"""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from cal_resilience import load_config
from cal_resilience.areas.aggregate import WEIGHTINGS, tract_hazard_results, tract_horizon_id
from cal_resilience.areas.grid import cell_polygons
from cal_resilience.areas.writers import (
    CELL_LAYER_DIR,
    INDICATOR_COLUMNS,
    INDICATORS_FILE,
    README_FILE,
    RESOLUTION_CAVEAT,
    SUMMARY_COLUMNS,
    SUMMARY_FILE,
    TRACTS_FILE,
    Stamp,
    assert_one_hazard_per_column,
    geojson_file,
    read_stamp,
    write_tract_surface,
)
from cal_resilience.gridded.engine import HAZARDS, run_engine
from cal_resilience.gridded.store import ArraySpec, create_store
from cal_resilience.scoring.metric import governing_metric
from tests.test_gridded_engine_4b import CELLS, NO_RH, RUNS, UNITS, _slab

EAST = (NO_RH[0], NO_RH[1] + 1)
OUTSIDE = (1300, -3700)
TRACT_CELLS = {
    "06067000100": [((1100, -3799), 0.5, 0.2), ((1100, -3798), 0.5, 0.8)],
    "06067000200": [((1102, -3799), 0.9, 0.1), ((1102, -3796), 0.1, 0.9)],
    "06067000300": [(OUTSIDE, 1.0, 1.0)],
    "06067000400": [(NO_RH, 0.6, 0.6), (EAST, 0.4, 0.4)],
    "06071000100": [((1101, -3798), 1.0, 1.0)],
    "06067000500": [((1100, -3797), 0.9, 0.2), (OUTSIDE, 0.1, 0.8)],
}
STAMP = Stamp(run_id="tract-test-001", framework_commit="0123abc", doi="10.5281/zenodo.0")


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def built(tmp_path_factory, cfg):
    root = tmp_path_factory.mktemp("writers")
    specs = [
        ArraySpec(v, exp, runs, UNITS[v])
        for v, (hist, ssp) in RUNS.items()
        for exp, runs in (("historical", hist), ("ssp370", ssp))
    ]
    store = create_store(root / "store", CELLS, specs)
    rng = np.random.default_rng(7)
    for v, (hist, ssp) in RUNS.items():
        for exp, runs in (("historical", hist), ("ssp370", ssp)):
            for r, run in enumerate(runs):
                store.write_run(v, exp, run, _slab(v, exp, r, store.cells, rng), {"label": run})
    horizons = cfg.default_horizon_specs()
    run_engine(store.root, root / "layer", horizons, workers=1, cfg=cfg)

    weights = pd.DataFrame(
        [
            (t, i, j, 1000.0 * p, 1e6 * a, p, a)
            for t, cells in TRACT_CELLS.items()
            for (i, j), p, a in cells
        ],
        columns=["tract_geoid", "cell_i", "cell_j", "pop", "land_m2", "pop_weight", "area_weight"],
    )
    polys = []
    for t, cells in TRACT_CELLS.items():
        g = cell_polygons([c for c, _, _ in cells]).union_all()
        polys.append((t, t[2:5], f"Tract {t[-6:]}", 1, 0, g))
    geo = gpd.GeoDataFrame(
        polys,
        columns=["GEOID", "COUNTYFP", "NAMELSAD", "ALAND", "AWATER", "geometry"],
        geometry="geometry",
        crs="EPSG:4269",
    )
    surface = root / "surface"
    surface.mkdir()
    weights.to_parquet(surface / "weights_tract_cell.parquet")
    cell_polygons(CELLS[["cell_i", "cell_j"]].to_numpy()).to_parquet(surface / "cells.parquet")

    results = {
        hz: {
            w: tract_hazard_results(
                root / "layer", store, weights, cfg, horizons, hazard=hz, weighting=w
            )
            for w in WEIGHTINGS
        }
        for hz in HAZARDS
    }
    out = root / "out"
    written = write_tract_surface(
        out,
        results,
        horizons,
        cfg,
        STAMP,
        tracts_geo=geo,
        weights=weights,
        surface_dir=surface,
        layer_root=root / "layer",
    )
    return out, written, results, horizons


def test_every_artifact_is_written(built) -> None:
    out, written, _, _ = built
    expected = {
        SUMMARY_FILE,
        INDICATORS_FILE,
        TRACTS_FILE,
        README_FILE,
        CELL_LAYER_DIR,
        "cells.parquet",
        "weights_tract_cell.parquet",  # weights_block_cell is absent from the fixture
        *(geojson_file(h) for h in HAZARDS),
    }
    assert set(written) == expected
    assert all((out / f).exists() for f in expected)
    assert not (out / CELL_LAYER_DIR / "_done").exists()
    assert (out / CELL_LAYER_DIR / "layer.json").exists()


def test_the_column_sets_are_the_whole_contract_and_never_cross_hazards(built) -> None:
    """R13: the summary and the long table carry hazards in rows; no column
    names a hazard or combines them; each GeoJSON holds one hazard; the tract
    geometry holds none."""
    out, _, _, _ = built
    summary = pd.read_csv(out / SUMMARY_FILE, dtype={"tract_geoid": str, "county_fips": str})
    long = pd.read_parquet(out / INDICATORS_FILE)
    tracts = gpd.read_parquet(out / TRACTS_FILE)
    assert tuple(summary.columns) == SUMMARY_COLUMNS
    assert tuple(long.columns) == INDICATOR_COLUMNS
    assert list(tracts.columns) == [
        "tract_geoid",
        "county_fips",
        "name",
        "aland_m2",
        "awater_m2",
        "population",
        "n_cells",
        "geometry",
    ]
    for cols in (summary.columns, long.columns, tracts.columns):
        assert_one_hazard_per_column(cols, HAZARDS)
    assert set(summary.hazard_id) == set(long.hazard_id) == set(HAZARDS)
    for hz in HAZARDS:
        doc = json.loads((out / geojson_file(hz)).read_text())
        props = {k for f in doc["features"] for k in f["properties"]}
        assert props == set(SUMMARY_COLUMNS)
        assert {f["properties"]["hazard_id"] for f in doc["features"]} == {hz}
        assert doc["metadata"]["hazard_id"] == hz


@pytest.mark.parametrize(
    "bad", ["wildfire_service_life", "composite_category", "worst_hazard", "overall_p50"]
)
def test_the_guard_rejects_cross_hazard_columns(bad) -> None:
    with pytest.raises(AssertionError, match="cross-hazard"):
        assert_one_hazard_per_column(["tract_geoid", bad], HAZARDS)


def test_every_artifact_carries_the_stamp(built) -> None:
    out, _, _, _ = built
    summary = pd.read_csv(out / SUMMARY_FILE)
    assert set(summary.run_id) == {STAMP.run_id}
    assert set(summary.framework_commit) == {STAMP.framework_commit}
    for f in (INDICATORS_FILE, TRACTS_FILE, geojson_file("drought")):
        s = read_stamp(out / f)
        assert (s["run_id"], s["framework_commit"], s["doi"]) == (
            STAMP.run_id,
            STAMP.framework_commit,
            STAMP.doi,
        )
        assert s["resolution_caveat"] == RESOLUTION_CAVEAT
    assert gpd.read_parquet(out / TRACTS_FILE).crs is not None  # the geo key survives
    readme = (out / README_FILE).read_text()
    assert STAMP.run_id in readme and STAMP.framework_commit in readme
    assert RESOLUTION_CAVEAT in readme and "never" in readme


def test_the_summary_is_the_results(built, cfg) -> None:
    out, _, results, horizons = built
    summary = pd.read_csv(
        out / SUMMARY_FILE, dtype={"tract_geoid": str, "county_fips": str}, keep_default_na=False
    ).set_index(["hazard_id", "tract_geoid"])
    first, last = tract_horizon_id(horizons[0]), tract_horizon_id(horizons[-1])
    for hz, by_w in results.items():
        for p, a in zip(by_w["pop"], by_w["area"], strict=True):
            row = summary.loc[(hz, p.facility_bldg_id)]
            assert row[first] == p.current_score and row[last] == p.service_life_score
            assert row[f"{last}_p83"] == p.service_life_score_p83
            assert row[f"{last}_area"] == a.service_life_score
            assert row[f"{last}_area_p5"] == a.service_life_score_p5
            assert row["climate_sampling"] == p.metadata["climate_sampling"]
            if p.indicator_results:
                assert row["governing_metric"] == governing_metric(p, cfg.thresholds).metric
            if a.indicator_results:
                assert row["governing_metric_area"] == governing_metric(a, cfg.thresholds).metric
            diverge = any(
                row[tract_horizon_id(h)] != row[f"{tract_horizon_id(h)}_area"] for h in horizons
            )
            assert bool(row["weighting_divergence"]) == diverge


def test_a_tract_outside_the_store_is_na_in_every_column(built) -> None:
    out, _, _, horizons = built
    summary = pd.read_csv(out / SUMMARY_FILE, dtype={"tract_geoid": str}, keep_default_na=False)
    na = summary[summary.tract_geoid == "06067000300"]
    assert len(na) == len(HAZARDS)
    for h in horizons:
        hid = tract_horizon_id(h)
        assert set(na[hid]) == set(na[f"{hid}_area"]) == {"NA"}
        assert set(na[f"{hid}_agreement"]) == {"na"}
    assert set(na.na_reason) == {"outside_loca2_land_mask"}
    assert set(na.governing_metric) == {"—"}
    long = pd.read_parquet(out / INDICATORS_FILE)
    rows = long[long.tract_geoid == "06067000300"]
    assert not rows.assessed.any() and rows.p50.isna().all()
    assert (rows.coverage_own == 0).all()


def test_the_substituted_tract_names_its_substitute(built) -> None:
    out, _, _, _ = built
    summary = pd.read_csv(out / SUMMARY_FILE, dtype={"tract_geoid": str}, keep_default_na=False)
    fire = summary[(summary.tract_geoid == "06067000400") & (summary.hazard_id == "wildfire")]
    (row,) = fire.to_dict("records")
    assert row["climate_sampling"] == "substituted"
    assert row["substitutes"].startswith(f"{NO_RH[0]}_{NO_RH[1]}>{NO_RH[0]}_{NO_RH[1] - 1}:")
    assert row["scoring_path"] == "compound_only"
    heat = summary[(summary.tract_geoid == "06067000400") & (summary.hazard_id == "extreme_heat")]
    assert set(heat.climate_sampling) == {"own_cells"} and set(heat.substitutes) == {""}


def test_the_long_table_matches_the_indicator_results_and_the_spread(built) -> None:
    out, _, results, horizons = built
    long = pd.read_parquet(out / INDICATORS_FILE)
    n = 0
    for hz, by_w in results.items():
        for w, rs in by_w.items():
            for r in rs:
                for ir in r.indicator_results:
                    h = next(x for x in horizons if x.id == ir.horizon_id)
                    (row,) = long[
                        (long.tract_geoid == r.facility_bldg_id)
                        & (long.hazard_id == hz)
                        & (long.weighting == w)
                        & (long.indicator == ir.indicator_name)
                        & (long.horizon == tract_horizon_id(h))
                    ].to_dict("records")
                    assert row["assessed"] and row["p50"] == ir.p50 and row["p95"] == ir.p95
                    assert row["ensemble_gcms"] == ir.ensemble_size
                    sp = r.metadata["spread"][ir.indicator_name][ir.horizon_id]
                    assert (row["spread_min"], row["spread_max"]) == (sp["min"], sp["max"])
                    n += 1
    assert n == long.assessed.sum()
    # reported indicators carry no category; scored ones always do when assessed
    assert set(long[long.role == "reported"].category) == {""}
    assert (long[(long.role == "scored") & long.assessed].category != "").all()


def test_tract_attributes_carry_population_and_cells(built) -> None:
    out, _, _, _ = built
    tracts = gpd.read_parquet(out / TRACTS_FILE).set_index("tract_geoid")
    assert tracts.loc["06067000100", "population"] == pytest.approx(1000.0)
    assert tracts.loc["06067000400", "n_cells"] == 2
    assert tracts.loc["06071000100", "county_fips"] == "071"


def test_divergence_is_exercised(built) -> None:
    """06067000300 is NA both ways and does not diverge; 06067000500 is scored
    by population and NA by area (D11), and does."""
    out, _, _, _ = built
    s = pd.read_csv(out / SUMMARY_FILE, dtype={"tract_geoid": str}, keep_default_na=False)
    s = s.set_index(["tract_geoid", "hazard_id"])
    assert not s.loc["06067000300"].weighting_divergence.any()
    coastal = s.loc["06067000500"]
    assert coastal.weighting_divergence.all()
    assert set(coastal.na_reason) == {""}
    assert set(coastal.na_reason_area) == {"outside_loca2_land_mask"}
