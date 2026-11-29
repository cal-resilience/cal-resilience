"""V11: the store against Cal-Adapt's county files (``areas/county_xcheck.py``).

A tiny store (3 x 4 land cells, two runs, 1981-1983) and a county file built
the way Cal-Adapt's are: the grid cut to a box, every touching cell kept,
monthly means of the daily values. No network.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.areas import county_xcheck as xc
from cal_resilience.gridded.store import ArraySpec, create_store, window_days

ROWS = range(1216, 1219)  # lat rows
COLS = range(-3904, -3900)  # lon cols
RUNS = ("LOCA2_AAA-1_r1i1p1f1", "LOCA2_BBB_r1i1p1f3")
YEARS = ("1981", "1983")


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    root = tmp_path_factory.mktemp("store")
    cells = pd.DataFrame([(i, j) for i in ROWS for j in COLS], columns=["cell_i", "cell_j"])
    s = create_store(root, cells, [ArraySpec("tasmax", "historical", RUNS, "K")])
    days = len(window_days("historical"))
    rng = np.random.default_rng(0)
    for r in RUNS:
        slab = rng.normal(290.0, 8.0, size=(days, len(cells))).astype(np.float32)
        s.write_run("tasmax", "historical", r, slab, {"label": r})
    return s


@pytest.fixture(scope="module")
def weights():
    rows = [("06067000100", i, j) for i in ROWS for j in COLS]
    return pd.DataFrame(rows, columns=["tract_geoid", "cell_i", "cell_j"])


def _county_file(store, run, path: Path, *, shift_days=0, units="K", move_cell=False, pad=1):
    """A Cal-Adapt-shaped county file from the store's own daily values."""
    cells = store.cells.sort_values("cell_idx")
    da = store.read("tasmax", "historical", cells.cell_idx.to_numpy(), runs=[run]).isel(
        simulation=0
    )
    if shift_days:
        da = da.shift(time=shift_days)
    mon = da.astype("float64").resample(time="MS").mean().astype("float32")
    ii = np.arange(min(ROWS) - pad, max(ROWS) + 1 + pad)
    jj = np.arange(min(COLS) - pad, max(COLS) + 1 + pad)
    grid = np.full((mon.sizes["time"], len(ii), len(jj)), np.nan, dtype=np.float32)
    for n, (ci, cj) in enumerate(zip(cells.cell_i, cells.cell_j, strict=True)):
        a, b = int(ci - ii[0]), int(cj - jj[0])
        if move_cell:
            b += 1
        grid[:, a, b] = mon.values[:, n]
    grid[:, 0, 0] = 290.0  # a touching cell the store does not hold
    ds = xr.Dataset(
        {"tasmax": (("time", "lat", "lon"), grid, {"units": units})},
        coords={
            "time": mon.time.values,
            "lat": ((ii + 0.5) / 32).astype(np.float32),
            "lon": ((jj + 0.5) / 32).astype(np.float32),
        },
    )
    ds.to_netcdf(path)
    return path


def _fetch_from(files: dict):
    return lambda name, cache: files.get(name)


def _samples(runs=RUNS):
    return [xc.Sample("067", "tasmax", "historical", r, YEARS) for r in runs]


def test_file_name_from_run_label() -> None:
    assert (
        xc.file_name("067", "pr", "ssp370", "LOCA2_ACCESS-CM2_r1i1p1f1")
        == "06067_pr_mon_ACCESS-CM2_ssp370_r1i1p1f1.nc"
    )
    assert (
        xc.file_name("001", "tasmax", "historical", "LOCA2_EC-Earth3-Veg_r1i1p1f1")
        == "06001_tasmax_mon_EC-Earth3-Veg_historical_r1i1p1f1.nc"
    )


def test_grid_keys_on_negative_longitudes() -> None:
    i, j = xc.grid_keys(np.array([(1216 + 0.5) / 32]), np.array([(-3904 + 0.5) / 32]))
    assert (i.tolist(), j.tolist()) == ([1216], [-3904])


def test_same_values_pass(store, weights, tmp_path) -> None:
    files = {
        xc.file_name("067", "tasmax", "historical", r): _county_file(store, r, tmp_path / f"{n}.nc")
        for n, r in enumerate(RUNS)
    }
    t = xc.run_xcheck(store, weights, _samples(), fetch=_fetch_from(files))
    assert t.status.tolist() == ["pass", "pass"]
    assert t.cells_compared.tolist() == [12, 12]
    assert t.cells_file_only.tolist() == [1, 1]  # reported, not gated
    assert t.months.tolist() == [36, 36]
    assert (t.max_rel <= 1e-6).all()
    check = xc.check_from_table(t)
    assert check.passed and check.detail["compared"] == 2


@pytest.mark.parametrize(
    "kw",
    [{"shift_days": 1}, {"units": "degC"}, {"move_cell": True}],
    ids=["one-day-shift", "units", "wrong-cell"],
)
def test_a_gather_defect_fails(store, weights, tmp_path, kw) -> None:
    run = RUNS[0]
    path = _county_file(store, run, tmp_path / "bad.nc", **kw)
    files = {xc.file_name("067", "tasmax", "historical", run): path}
    t = xc.run_xcheck(store, weights, _samples([run]), fetch=_fetch_from(files))
    assert t.status.tolist() == ["fail"]
    assert not xc.check_from_table(t).passed


def test_an_unpublished_run_is_reported_not_failed(store, weights, tmp_path) -> None:
    files = {
        xc.file_name("067", "tasmax", "historical", RUNS[0]): _county_file(
            store, RUNS[0], tmp_path / "a.nc"
        )
    }
    t = xc.run_xcheck(store, weights, _samples(), fetch=_fetch_from(files))
    assert t.status.tolist() == ["pass", "not_published"]
    check = xc.check_from_table(t)
    assert check.passed and check.detail["not_published"] == 1


def test_nothing_compared_fails(store, weights) -> None:
    t = xc.run_xcheck(store, weights, _samples(), fetch=_fetch_from({}))
    assert not xc.check_from_table(t).passed


def test_precipitation_floor_on_dry_months() -> None:
    ours = xr.DataArray(
        [[1e-12], [5e-6]],
        dims=["time", "cell"],
        coords={"time": pd.to_datetime(["1981-01-01", "1981-02-01"])},
    )
    theirs = xr.DataArray(
        np.array([[[0.0]], [[5e-6]]]),
        dims=["time", "lat", "lon"],
        coords={"time": ours.time, "lat": [(1216 + 0.5) / 32], "lon": [(-3904 + 0.5) / 32]},
    )
    cells = pd.DataFrame({"cell_idx": [0], "cell_i": [1216], "cell_j": [-3904]})
    assert xc.compare(ours, theirs, cells, "pr")["max_rel"] <= 1e-5


def test_default_sample_is_fixed_and_small(store) -> None:
    counties = [f"{c:03d}" for c in range(1, 116, 2)]  # 58 counties
    s = xc.default_samples(store, counties)
    assert len({x.county for x in s}) == xc.MAX_COUNTIES
    assert {x.run for x in s} == set(RUNS)
    assert s == xc.default_samples(store, list(reversed(counties)))
