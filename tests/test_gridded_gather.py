"""The land-cell gather (proposal 0012 PR 3), on synthetic stores laid out like cadcat.

The fixture writes small local Zarr stores with the cadcat shape: a
``(time, lat, lon)`` float32 array on the 1/32° grid; per-GCM times of day
(12:00 for one GCM, 00:00 for the other); a NaN "ocean" column; one GCM with
``r1i1p1f1`` and one without. A local ``cae-zarr.csv`` points at them. Both the
gather and the facility path's own zarr fetch read the same stores, so they can
be compared directly.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.data_sources._cal_adapt_zarr import ZarrCatalog, fetch_point_via_zarr
from cal_resilience.gridded import gather as gather_mod
from cal_resilience.gridded.cache_store import (
    StoreBackedCalAdaptSource,
    build_store_from_cell_cache,
)
from cal_resilience.gridded.runs import assert_selection_commutes, selected_runs
from cal_resilience.gridded.store import CELL_CHUNK, LandStore, order_cells

LAT_K = range(1200, 1206)  # 6 rows
LON_K = range(-3920, -3911)  # 9 cols; -3920 is "ocean"
WINDOW = {"historical": ("1961-01-01", "2014-12-31"), "ssp370": ("2015-01-01", "2099-12-31")}
RUNS = {
    "historical": [
        ("AAA", "r1i1p1f1", 12),
        ("AAA", "r2i1p1f1", 12),
        ("HAD", "r1i1p1f3", 0),
        ("HAD", "r2i1p1f3", 0),
    ],
    "ssp370": [
        ("AAA", "r1i1p1f1", 12),
        ("AAA", "r2i1p1f1", 12),
        ("HAD", "r1i1p1f3", 0),
        ("HAD", "r2i1p1f3", 0),
    ],
}


def _write_store(
    path: Path, experiment: str, hour: int, seed: int, *, drop_day: str | None = None
) -> None:
    start, end = WINDOW[experiment]
    times = pd.date_range(start, end, freq="D") + pd.Timedelta(hours=hour)
    if drop_day:
        times = times[times.normalize() != pd.Timestamp(drop_day)]
    rng = np.random.default_rng(seed)
    data = rng.normal(290.0, 10.0, size=(len(times), len(LAT_K), len(LON_K))).astype(np.float32)
    data[:, :, 0] = np.nan  # ocean column
    lat = np.array([(k + 0.5) / 32 for k in LAT_K], dtype=np.float32)
    lon = np.array([(k + 0.5) / 32 for k in LON_K], dtype=np.float32)
    ds = xr.Dataset(
        {"tasmax": (("time", "lat", "lon"), data, {"units": "K"})},
        coords={"time": times, "lat": lat, "lon": lon},
    )
    ds.chunk({"time": 4000}).to_zarr(path, mode="w", consolidated=True)


@pytest.fixture(scope="module")
def cadcat(tmp_path_factory) -> dict:
    root = tmp_path_factory.mktemp("cadcat")
    rows = []
    for exp, runs in RUNS.items():
        for n, (gcm, member, hour) in enumerate(runs):
            p = root / gcm / exp / member / "tasmax.zarr"
            _write_store(p, exp, hour, seed=100 * n + len(exp))
            rows.append(("LOCA2", gcm, exp, member, "day", "tasmax", "d03", str(p)))
    csv = root / "cae-zarr.csv"
    pd.DataFrame(
        rows,
        columns=[
            "activity_id",
            "source_id",
            "experiment_id",
            "member_id",
            "table_id",
            "variable_id",
            "grid_label",
            "path",
        ],
    ).to_csv(csv, index=False)
    cells = pd.DataFrame([(i, j) for i in LAT_K for j in LON_K], columns=["cell_i", "cell_j"])
    return {"csv": str(csv), "cells": cells, "root": root}


@pytest.fixture(scope="module")
def gathered(cadcat, tmp_path_factory) -> LandStore:
    root = tmp_path_factory.mktemp("store")
    summary = gather_mod.gather(
        root,
        cadcat["cells"],
        catalog_source=cadcat["csv"],
        variables=["tasmax"],
        workers=1,
        time_block=3000,
    )
    assert summary["gathered"] == 6  # (AAA r1 + both HAD runs) x 2 experiments
    return LandStore.open(root)


# --------------------------------------------------------------------------- #
# selection
# --------------------------------------------------------------------------- #
def test_selection_keeps_r1_or_every_run_of_a_gcm_without_one(cadcat) -> None:
    cat = ZarrCatalog(cadcat["csv"])
    labels = [r.label for r in selected_runs(cat, "tasmax", "historical")]
    assert labels == ["LOCA2_AAA_r1i1p1f1", "LOCA2_HAD_r1i1p1f3", "LOCA2_HAD_r2i1p1f3"]
    assert [r.label for r in selected_runs(cat, "tasmax", "ssp3-7.0")] == labels


def test_a_catalog_where_selection_does_not_commute_is_refused(cadcat, tmp_path) -> None:
    df = pd.read_csv(cadcat["csv"])
    # SSP loses AAA's r1: historical selects r1, SSP selects r2, the shared set {r2}.
    df = df[
        ~((df.experiment_id == "ssp370") & (df.source_id == "AAA") & (df.member_id == "r1i1p1f1"))
    ]
    csv = tmp_path / "cae.csv"
    df.to_csv(csv, index=False)
    with pytest.raises(RuntimeError, match="does not commute"):
        assert_selection_commutes(ZarrCatalog(str(csv)), ["tasmax"])


# --------------------------------------------------------------------------- #
# the store
# --------------------------------------------------------------------------- #
def test_cells_are_ordered_by_tile_then_index_and_chunked() -> None:
    cells = pd.DataFrame(
        [(i, j) for i in range(0, 20) for j in range(0, 40)], columns=["cell_i", "cell_j"]
    )
    o = order_cells(cells)
    assert list(o.cell_idx) == list(range(len(o)))
    first_chunk = o.iloc[:CELL_CHUNK]
    assert first_chunk.cell_i.max() - first_chunk.cell_i.min() < 8  # one 8 x 16 tile
    assert first_chunk.cell_j.max() - first_chunk.cell_j.min() < 16


def test_the_gathered_values_equal_the_facility_fetch_at_every_cell(cadcat, gathered) -> None:
    """The parity claim: the store holds what the facility path reads."""
    cat = ZarrCatalog(cadcat["csv"])
    src = StoreBackedCalAdaptSource(gathered)
    for i, j in [(1200, -3919), (1203, -3915), (1205, -3912), (1202, -3920)]:
        lat, lon = (i + 0.5) / 32, (j + 0.5) / 32
        for scen, (y0, y1) in (("historical", (1961, 1990)), ("ssp3-7.0", (2070, 2099))):
            facility = fetch_point_via_zarr(
                cat,
                variable="tasmax",
                lat=lat,
                lon=lon,
                scenario=scen,
                start_year=y0,
                end_year=y1,
            )
            from cal_resilience.hazards._ensemble import select_gcm_runs

            facility = select_gcm_runs(facility)
            ours = src.fetch_point_cached("tasmax", lat, lon, scen, y0, y1)
            assert list(ours.simulation.values) == list(facility.simulation.values)
            assert ours.dtype == facility.dtype == np.float32
            np.testing.assert_array_equal(ours.time.values, facility.time.values)
            assert np.array_equal(
                ours.values, facility.transpose("time", "simulation").values, equal_nan=True
            )
            assert ours.attrs["units"] == "K"


def test_time_is_floored_daily_and_complete(gathered) -> None:
    da = gathered.read("tasmax", "historical", [0])
    days = pd.DatetimeIndex(da.time.values)
    assert (days == days.normalize()).all()
    assert days[0] == pd.Timestamp("1961-01-01") and days[-1] == pd.Timestamp("2014-12-31")
    assert len(days) == 19723


def test_has_data_is_false_for_the_ocean_column_only(gathered) -> None:
    hd = gathered.has_data()
    ocean = gathered.cells.cell_j.to_numpy() == -3920
    np.testing.assert_array_equal(hd, ~ocean)


def test_receipts_and_manifest(gathered, cadcat) -> None:
    m = gathered.manifest
    assert m["catalog_source"] == cadcat["csv"] and len(m["catalog_sha256"]) == 64
    assert {(a["variable"], a["experiment"]) for a in m["arrays"]} == {
        ("tasmax", "historical"),
        ("tasmax", "ssp370"),
    }
    r = json.loads(gathered.receipt_path("tasmax", "historical", "LOCA2_HAD_r1i1p1f3").read_text())
    assert r["shape"] == [19723, 54] and 0.8 < r["finite_fraction"] < 0.9  # 1 of 9 columns is ocean


# --------------------------------------------------------------------------- #
# failure modes
# --------------------------------------------------------------------------- #
def test_resume_after_an_interrupted_run_gives_the_same_bytes(
    cadcat, gathered, tmp_path, monkeypatch
) -> None:
    real = gather_mod.gather_run
    calls = {"n": 0}

    def flaky(spec, store, **kw):
        calls["n"] += 1
        if (
            spec.label == "LOCA2_HAD_r2i1p1f3"
            and spec.experiment == "historical"
            and calls["n"] < 99
        ):
            calls["n"] = 99
            raise OSError("connection reset")
        return real(spec, store, **kw)

    monkeypatch.setattr(gather_mod, "gather_run", flaky)
    kw = dict(catalog_source=cadcat["csv"], variables=["tasmax"], workers=1, time_block=3000)
    with pytest.raises(RuntimeError, match="1 run"):
        gather_mod.gather(tmp_path, cadcat["cells"], **kw)
    summary = gather_mod.gather(tmp_path, cadcat["cells"], **kw)
    assert summary == {"selected": 6, "skipped_done": 5, "gathered": 1, "failed": 0}
    store = LandStore.open(tmp_path)
    for exp in ("historical", "ssp370"):
        for run in store.runs("tasmax", exp):
            a = json.loads(store.receipt_path("tasmax", exp, run).read_text())["slab_sha256"]
            b = json.loads(gathered.receipt_path("tasmax", exp, run).read_text())["slab_sha256"]
            assert a == b, (exp, run)


def test_a_cell_off_the_store_grid_is_refused(cadcat, tmp_path) -> None:
    cells = pd.DataFrame({"cell_i": [1300], "cell_j": [-3915]})
    with pytest.raises(RuntimeError, match=r"1 run|not on the store"):
        gather_mod.gather(
            tmp_path, cells, catalog_source=cadcat["csv"], variables=["tasmax"], workers=1
        )


def test_a_store_with_a_missing_day_is_refused(cadcat, tmp_path) -> None:
    df = pd.read_csv(cadcat["csv"])
    bad = tmp_path / "gappy.zarr"
    _write_store(bad, "historical", 12, seed=1, drop_day="1999-06-01")
    df.loc[
        (df.experiment_id == "historical") & (df.source_id == "AAA") & (df.member_id == "r1i1p1f1"),
        "path",
    ] = str(bad)
    csv = tmp_path / "cae.csv"
    df.to_csv(csv, index=False)
    spec = next(
        r for r in selected_runs(ZarrCatalog(str(csv)), "tasmax", "historical") if r.gcm == "AAA"
    )
    store_root = tmp_path / "s"
    from cal_resilience.gridded.store import ArraySpec, create_store

    store = create_store(
        store_root, cadcat["cells"], [ArraySpec("tasmax", "historical", (spec.label,), "K")]
    )
    with pytest.raises(RuntimeError, match="1 missing"):
        gather_mod.gather_run(spec, store)
    assert not store.is_done("tasmax", "historical", spec.label)


def test_a_store_root_laid_out_for_other_runs_is_refused(cadcat, gathered) -> None:
    from cal_resilience.gridded.store import ArraySpec, create_store

    with pytest.raises(RuntimeError, match="different cells or runs"):
        create_store(
            gathered.root, cadcat["cells"], [ArraySpec("tasmax", "historical", ("X",), "K")]
        )


# --------------------------------------------------------------------------- #
# the cell-cache store
# --------------------------------------------------------------------------- #
def test_a_store_built_from_the_cell_cache_serves_the_cached_values(tmp_path) -> None:
    from cal_resilience.data_sources.cal_adapt import _save_cached_dataarray

    labels = ["LOCA2_AAA_r1i1p1f1", "LOCA2_AAA_r2i1p1f1", "LOCA2_HAD_r1i1p1f3"]
    cache = tmp_path / "cache"
    i, j = (1201, -3915)
    for scen, (y0, y1) in (("historical", (1961, 1990)), ("ssp3-7.0", (2031, 2060))):
        t = pd.date_range(f"{y0}-01-01", f"{y1}-12-31", freq="D")
        da = xr.DataArray(
            np.random.default_rng(y0).normal(290, 5, size=(len(t), 3)).astype(np.float32),
            dims=["time", "simulation"],
            coords={"time": t, "simulation": labels},
            attrs={"units": "K", "long_name": "tasmax"},
        )
        d = cache / "tasmax" / "statistical_daily" / scen / f"cell_{i:+06d}_{j:+06d}"
        d.mkdir(parents=True)
        _save_cached_dataarray(da, d / f"{y0}_{y1}.nc")
    cells = pd.DataFrame({"cell_i": [i, 1205], "cell_j": [j, -3912]})
    store = build_store_from_cell_cache(cache, cells, tmp_path / "store", variables=["tasmax"])
    assert store.runs("tasmax", "historical") == ["LOCA2_AAA_r1i1p1f1", "LOCA2_HAD_r1i1p1f3"]
    src = StoreBackedCalAdaptSource(store)
    got = src.fetch_point_cached("tasmax", (i + 0.5) / 32, (j + 0.5) / 32, "historical", 1961, 1990)
    assert got.shape == (10957, 2) and np.isfinite(got.values).all()
    # outside the cached windows the store is NaN, not invented
    gap = src.fetch_point_cached("tasmax", (i + 0.5) / 32, (j + 0.5) / 32, "historical", 1991, 2014)
    assert np.isnan(gap.values).all()
    assert not src.has_grid_data(
        (1205 + 0.5) / 32, (-3912 + 0.5) / 32, scenario="historical", start_year=1961, end_year=1990
    )
