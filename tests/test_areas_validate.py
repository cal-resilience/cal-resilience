"""The tract-slice validation (proposal 0012 PR 6; ``areas/validate.py``).

On the synthetic slice of ``tests/test_areas_writers.py``: every gate passes,
and each gate fails on the defect it exists to catch.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import tests.test_areas_writers as _writers
from cal_resilience.areas.aggregate import tract_horizon_id
from cal_resilience.areas.grid import N
from cal_resilience.areas.validate import (
    check_facilities,
    check_governing,
    check_spread,
    check_weights,
    locate_facilities,
    report_markdown,
    validate_slice,
)
from cal_resilience.areas.writers import INDICATORS_FILE, SUMMARY_FILE, TRACTS_FILE
from cal_resilience.gridded.store import LandStore

ROOT = Path(__file__).resolve().parents[1]

# the synthetic slice and config, shared with the writer tests
built = _writers.built
cfg = _writers.cfg


@pytest.fixture(scope="module")
def report(built, cfg):
    out, _, _, horizons = built
    store = LandStore.open(out.parent / "store")
    return validate_slice(out, store, out.parent / "layer", cfg, horizons)


def _summary(out: Path) -> pd.DataFrame:
    return pd.read_csv(
        out / SUMMARY_FILE, dtype={"tract_geoid": str, "county_fips": str}, keep_default_na=False
    )


def test_the_synthetic_slice_passes_every_gate(report) -> None:
    assert report.passed, [(c.name, c.detail) for c in report.checks if not c.passed]
    v6 = next(c for c in report.checks if c.name.startswith("V6"))
    assert v6.detail["tract_hazards_compared"] > 0
    assert report.facts["cells_outside_store"] == 1  # the not-assessed tract's cell
    assert set(report.tables["distributions"].unit) >= {
        "cells",
        "tracts (population)",
        "tracts (area)",
        "weighting_divergence",
    }


def test_v7_fails_on_weights_that_do_not_sum_to_one_or_a_wrong_population(built) -> None:
    out, _, _, _ = built
    w = pd.read_parquet(out / "weights_tract_cell.parquet")
    s = _summary(out)
    assert check_weights(w, s, float(w["pop"].sum())).passed
    assert not check_weights(w, s, float(w["pop"].sum()) + 1).passed
    bad = w.copy()
    bad.loc[0, "area_weight"] += 0.01
    c = check_weights(bad, s, None)
    assert not c.passed and list(c.detail["area_weight_sum_off"]) == [w.tract_geoid[0]]


def test_v8_fails_on_a_scored_tract_without_a_governing_metric(built, report, cfg) -> None:
    out, _, _, horizons = built
    s = _summary(out)
    end = tract_horizon_id(horizons[-1])
    i = s.index[s[end] != "NA"][0]
    s.loc[i, "governing_metric"] = "—"
    cells = pd.DataFrame(columns=["cell_id", "hazard_id", "scored", "governing_metric"]).astype(
        {"scored": bool}
    )
    c = check_governing(s, cells, horizons)
    assert not c.passed and c.detail["missing"] == [(s.tract_geoid[i], s.hazard_id[i], "_pop")]


def test_v10_gates_the_order_and_only_reports_the_median_outside_the_range(built) -> None:
    out, _, _, _ = built
    ind = pd.read_parquet(out / INDICATORS_FILE)
    assert check_spread(ind).passed
    # The documented case: cells with GCM values (10, 0, 0) and (0, 10, 0) have
    # median 0; the tract's (5, 5, 0) has median 5. Not a defect, so no gate.
    row = (
        ind[ind.assessed].iloc[[0]].assign(p50=5.0, spread_min=0.0, spread_p90=0.0, spread_max=0.0)
    )
    c = check_spread(row)
    assert c.passed and c.detail["median_inside_cell_range_share"] == 0.0
    c = check_spread(row.assign(spread_p90=1.0))  # p90 above max: a defect
    assert not c.passed and c.detail["unordered"] == 1


def _facilities(built, cfg):
    """One facility at the centre of each slice cell, carrying its cell's categories."""
    from cal_resilience.areas.validate import cell_table

    out, _, _, horizons = built
    store = LandStore.open(out.parent / "store")
    w = pd.read_parquet(out / "weights_tract_cell.parquet")
    idx = store.cells.set_index(["cell_i", "cell_j"]).cell_idx
    key = pd.MultiIndex.from_arrays([w.cell_i, w.cell_j]).unique()
    slice_cells = sorted(int(x) for x in idx.reindex(key).dropna())
    cells = cell_table(
        out.parent / "layer", store, cfg, horizons, slice_cells, ["extreme_heat", "drought"]
    )
    rows = store.cells.set_index("cell_idx").loc[slice_cells]
    coords = pd.DataFrame(
        {
            "bldg_id": [f"F{k}" for k in slice_cells],
            "latitude": (rows.cell_i.to_numpy() + 0.5) / N,
            "longitude": (rows.cell_j.to_numpy() + 0.5) / N,
        }
    )
    end = tract_horizon_id(horizons[-1])
    fsum = cells.assign(bldg_id=[f"F{k}" for k in cells.cell_idx], service_life=cells[end])[
        ["bldg_id", "hazard_id", "service_life"]
    ].assign(climate_sampling="own_cell")
    return store, coords, fsum, cells, horizons


def test_v4_a_facility_on_its_own_cell_has_its_cells_category(built, cfg) -> None:
    import geopandas as gpd

    out = built[0]
    store, coords, fsum, cells, horizons = _facilities(built, cfg)
    located = locate_facilities(coords, store, gpd.read_parquet(out / TRACTS_FILE))
    assert located.cell_idx.notna().all() and located.tract_geoid.notna().any()
    s = _summary(out)
    check, context = check_facilities(fsum, located, cells, s, horizons)
    assert check.passed and check.detail["own_cell_rows"] == len(fsum)
    assert len(context)

    heat = fsum.index[fsum.hazard_id == "extreme_heat"][0]
    flipped = fsum.copy()
    flipped.loc[heat, "service_life"] = "low" if fsum.service_life[heat] != "low" else "high"
    assert not check_facilities(flipped, located, cells, s, horizons)[0].passed

    # drought is reported with its deltas, not gated
    dr = fsum.index[fsum.hazard_id == "drought"][0]
    flipped = fsum.copy()
    flipped.loc[dr, "service_life"] = "low" if fsum.service_life[dr] != "low" else "high"
    c = check_facilities(flipped, located, cells, s, horizons)[0]
    assert (
        c.passed
        and c.detail["by_hazard"]["drought"]["equal"] == c.detail["by_hazard"]["drought"]["n"] - 1
    )

    # a substituted facility is listed separately, never compared
    sub = fsum.assign(
        climate_sampling=np.where(fsum.bldg_id == fsum.bldg_id[0], "substituted", "own_cell")
    )
    c = check_facilities(sub, located, cells, s, horizons)[0]
    assert c.detail["substituted_or_off_grid"] == [fsum.bldg_id[0]]


def test_facilities_outside_the_slice_stay_out_of_its_counts_and_shares(built, cfg) -> None:
    import geopandas as gpd

    out = built[0]
    store, coords, fsum, cells, horizons = _facilities(built, cfg)
    far = pd.DataFrame({"bldg_id": ["FAR"], "latitude": [41.9], "longitude": [-124.1]})
    far_rows = pd.DataFrame(
        {
            "bldg_id": "FAR",
            "hazard_id": ["extreme_heat", "drought"],
            "service_life": "high",
            "climate_sampling": "substituted",
        }
    )
    coords_all = pd.concat([coords, far], ignore_index=True)
    fsum_all = pd.concat([fsum, far_rows], ignore_index=True)
    located = locate_facilities(coords_all, store, gpd.read_parquet(out / TRACTS_FILE))
    c = check_facilities(fsum_all, located, cells, _summary(out), horizons)[0]
    assert c.passed and "FAR" not in c.detail["substituted_or_off_grid"]
    assert c.detail["facilities"] == fsum.bldg_id.nunique()

    r = validate_slice(
        out,
        store,
        out.parent / "layer",
        cfg,
        horizons,
        facility_summary=fsum_all,
        facility_coords=coords_all,
    )
    inside = located.bldg_id[located.tract_geoid.notna()].nunique()
    d = r.tables["distributions"]
    assert set(d[d.unit == "facilities"].n) == {inside}


def test_parity_outcomes_are_gates_and_the_report_lists_them(built, cfg) -> None:
    out, _, _, horizons = built
    store = LandStore.open(out.parent / "store")
    r = validate_slice(
        out, store, out.parent / "layer", cfg, horizons, parity={"V3 kernel": "failed"}
    )
    assert not r.passed
    md = report_markdown(r, "Synthetic slice")
    assert md.startswith("# Synthetic slice") and "| V3 kernel | yes | **FAIL** |" in md
    assert "## Distributions" in md and "## Coverage" in md


def test_the_script_writes_the_report_and_exits_by_the_gates(built, tmp_path, monkeypatch) -> None:
    out = built[0]
    spec = importlib.util.spec_from_file_location("vts", ROOT / "scripts/validate_tract_slice.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    argv = [
        "validate_tract_slice.py",
        str(out.parent / "store"),
        str(out.parent / "layer"),
        str(out),
        "--report",
        str(tmp_path / "r.md"),
        "--json",
        str(tmp_path / "r.json"),
    ]
    monkeypatch.setattr(sys, "argv", argv)
    assert mod.main() == 0
    doc = json.loads((tmp_path / "r.json").read_text())
    assert doc["passed"] and doc["facts"]["store_bytes"] > 0
    assert "engine_timing" in doc["facts"]
    monkeypatch.setattr(sys, "argv", [*argv, "--parity", "V2 gather=failed"])
    assert mod.main() == 1
