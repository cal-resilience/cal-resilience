"""Array-native kernels (proposal 0012, PR 2a).

The per-cell engine and the facility path share these kernels. Three claims:

1. each kernel equals the code it replaced, exactly (the legacy heatwave loop is
   kept here as the oracle);
2. computing on ``(time, simulation, cell)`` equals computing each cell's
   ``(time, simulation)`` slice on its own, bit for bit. This is what lets a
   cell's value stand for a facility's in that cell;
3. the guard and helpers behave as the tract memo requires.
"""

from __future__ import annotations

import json
import pathlib

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.hazards._climate_utils import (
    count_consecutive_events,
    per_member_indicator,
    percentile_threshold,
    reduce_to_point,
    to_fahrenheit,
)
from cal_resilience.hazards._ensemble import (
    representative_labels,
    representative_runs,
    select_gcm_labels,
    select_gcm_runs,
)
from cal_resilience.hazards._kernels import (
    count_consecutive_events_nd,
    heat_per_run,
    percentile_threshold_nd,
)

LABELS = json.loads(
    (
        pathlib.Path(__file__).parent / "fixtures" / "refactor_golden" / "loca2_tasmax_labels.json"
    ).read_text()
)


def _legacy_count_consecutive_events(values, years, threshold, min_length):
    """The loop the kernel replaced, verbatim in logic: the oracle."""
    hot = np.asarray(values) > threshold
    unique_years = sorted(set(int(y) for y in years))
    counts = {y: 0 for y in unique_years}
    run_length, run_start_year = 0, None
    for idx, v in enumerate(hot):
        if v:
            if run_length == 0:
                run_start_year = int(years[idx])
            run_length += 1
        else:
            if run_length >= min_length and run_start_year is not None:
                counts[run_start_year] += 1
            run_length, run_start_year = 0, None
    if run_length >= min_length and run_start_year is not None:
        counts[run_start_year] += 1
    return np.asarray(unique_years), np.asarray([counts[y] for y in unique_years])


def _daily(start: str, end: str) -> pd.DatetimeIndex:
    return pd.date_range(start, end, freq="D")


# --------------------------------------------------------------------------- #
# 1. kernels equal the code they replaced
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("seed", range(200))
def test_run_length_kernel_matches_the_legacy_loop(seed: int) -> None:
    rng = np.random.default_rng(seed)
    times = _daily("2000-12-01", f"{2001 + seed % 3}-01-31")
    n = len(times)
    years = times.year.to_numpy()
    # Bursty series: runs of every length, NaN days, runs across 31 Dec and
    # (often) a run still going on the last day.
    values = rng.normal(0.0, 1.0, size=(n, 5)).astype(np.float32)
    values[rng.random(size=(n, 5)) < 0.03] = np.nan
    values[-rng.integers(0, 6) or n :, rng.integers(0, 5)] = 9.0
    threshold = float(rng.normal(0.3, 0.3))
    min_length = int(rng.integers(1, 5))

    got_years, got = count_consecutive_events_nd(values, years, threshold, min_length)
    assert got.dtype == np.int64 and got.shape == (len(got_years), 5)
    for c in range(5):
        want_years, want = _legacy_count_consecutive_events(
            values[:, c], years, threshold, min_length
        )
        np.testing.assert_array_equal(got_years, want_years)
        np.testing.assert_array_equal(got[:, c], want)


def test_run_length_kernel_counts_a_run_in_its_start_year_and_a_trailing_run() -> None:
    times = _daily("2000-12-29", "2001-01-06")
    v = np.array([1, 1, 1, 1, 0, 0, 1, 1, 1], dtype=float)  # 29 Dec-1 Jan; 4-6 Jan
    years, counts = count_consecutive_events_nd(v, times.year.to_numpy(), 0.5, 3)
    assert dict(zip(years.tolist(), counts.tolist(), strict=True)) == {2000: 1, 2001: 1}


def test_the_1d_wrapper_still_returns_a_year_series() -> None:
    times = _daily("2001-01-01", "2002-12-31")
    da = xr.DataArray(np.zeros(len(times)), dims=["time"], coords={"time": times})
    da[10:14] = 5.0
    out = count_consecutive_events(da, threshold=1.0, min_length=3)
    assert (
        out.dims == ("year",) and out.sel(year=2001).item() == 1 and out.sel(year=2002).item() == 0
    )


def test_the_pooled_percentile_equals_the_facility_routine_per_cell() -> None:
    rng = np.random.default_rng(7)
    times = _daily("1961-01-01", "1964-12-31")
    labels = LABELS["historical"]
    data = rng.normal(300.0, 8.0, size=(len(times), len(labels), 4)).astype(np.float32)
    data[:, :3, 1] = np.nan
    data[:, :, 3] = np.nan  # a masked cell
    da = xr.DataArray(
        data,
        dims=["time", "simulation", "cell"],
        coords={"time": times, "simulation": labels},
    )
    got = percentile_threshold_nd(da, 98.0)
    assert got.dims == ("cell",)
    for c in range(4):
        want = percentile_threshold(da.isel(cell=c), 98.0)
        got_c = float(got.values[c])
        assert (np.isnan(want) and np.isnan(got_c)) or got_c == want


def test_the_pooled_percentile_is_0d_at_a_facility() -> None:
    times = _daily("1961-01-01", "1961-12-31")
    da = xr.DataArray(
        np.arange(len(times) * 2, dtype=np.float32).reshape(-1, 2),
        dims=["time", "simulation"],
        coords={"time": times, "simulation": ["A", "B"]},
    )
    assert percentile_threshold_nd(da, 50.0).ndim == 0
    assert float(percentile_threshold_nd(da, 50.0)) == percentile_threshold(da, 50.0)


# --------------------------------------------------------------------------- #
# 2. a cell computed in a grid equals the cell computed alone
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def grid() -> xr.DataArray:
    """Float32 Kelvin tasmax, ``(time, simulation, cell)``, like a gathered store."""
    rng = np.random.default_rng(11)
    times = _daily("2031-01-01", "2040-12-31")
    labels = LABELS["ssp3-7.0"]
    n, m, c = len(times), len(labels), 6
    doy = (times.dayofyear - 1).to_numpy()
    base = 300.0 + 12.0 * np.cos(2 * np.pi * (doy - 200) / 365.25)
    data = (
        base[:, None, None]
        + rng.normal(0.0, 3.0, size=(n, m, c))
        + np.linspace(-6, 6, c)[None, None, :]
    ).astype(np.float32)
    data[rng.random(size=(n, m, c)) < 0.002] = np.nan
    data[:, :, 5] = np.nan  # a masked cell
    return xr.DataArray(
        data,
        dims=["time", "simulation", "cell"],
        coords={"time": times, "simulation": labels},
        attrs={"units": "K"},
    )


def _heat(da: xr.DataArray, eht) -> dict[str, xr.DataArray]:
    return heat_per_run(
        da,
        eht,
        tasmin_f=da - 20.0,  # a daily minimum 20 °F under the maximum
        heatwave_min_days=3,
        cdd_base_f=65.0,
        absolute_thresholds_f=(("days_above_95f", 95.0), ("days_above_100f", 100.0)),
    )


def test_heat_on_a_grid_equals_each_cell_alone_bit_for_bit(grid: xr.DataArray) -> None:
    per_member = to_fahrenheit(select_gcm_runs(grid))
    eht = percentile_threshold_nd(per_member, 98.0)
    together = _heat(per_member, eht)
    for c in range(grid.sizes["cell"]):
        alone = _heat(per_member.isel(cell=c), float(eht.values[c]))
        for name, da in together.items():
            got = np.asarray(da.isel(cell=c).values)
            want = np.asarray(alone[name].values)
            assert got.dtype == want.dtype, name
            np.testing.assert_array_equal(got, want, err_msg=f"{name}, cell {c}")


def test_cooling_degree_days_are_counted_on_the_daily_mean(grid: xr.DataArray) -> None:
    """``docs/methods/degree_days.md``: (tasmin + tasmax) / 2, not the maximum."""
    per_member = to_fahrenheit(select_gcm_runs(grid)).isel(cell=0)
    got = _heat(per_member, 100.0)["cdd_65f"]
    excess = (per_member - 10.0 - 65.0).clip(min=0.0)  # the mean is 10 °F under the maximum
    want = excess.groupby("time.year").sum("time", min_count=1).mean("year")
    np.testing.assert_allclose(got.values, want.values, rtol=1e-5)
    on_the_maximum = (per_member - 65.0).clip(min=0.0).groupby("time.year").sum("time")
    assert (got.values < 0.8 * on_the_maximum.mean("year").values).all()


def test_heat_refuses_a_daily_minimum_on_other_runs(grid: xr.DataArray) -> None:
    per_member = to_fahrenheit(select_gcm_runs(grid)).isel(cell=0)
    with pytest.raises(ValueError, match="same days, runs and cells"):
        heat_per_run(
            per_member,
            100.0,
            tasmin_f=(per_member - 20.0).isel(simulation=slice(1, None)),
            heatwave_min_days=3,
            cdd_base_f=65.0,
            absolute_thresholds_f=(),
        )


def test_a_cell_alone_equals_the_facility_path(grid: xr.DataArray) -> None:
    """The facility path reduces to a point first; for a single cell that is
    the same array, so the kernel sees the same input."""
    one = grid.isel(cell=0)
    facility_input = to_fahrenheit(per_member_indicator(one))
    grid_input = to_fahrenheit(select_gcm_runs(one))
    xr.testing.assert_identical(facility_input, grid_input)


# --------------------------------------------------------------------------- #
# 3. guard and helpers
# --------------------------------------------------------------------------- #
def test_reduce_to_point_refuses_a_cell_dimension(grid: xr.DataArray) -> None:
    with pytest.raises(ValueError, match="cell"):
        reduce_to_point(grid)


def test_reduce_to_point_still_averages_a_lat_lon_box() -> None:
    times = _daily("2000-01-01", "2000-01-03")
    da = xr.DataArray(np.ones((3, 2, 2)), dims=["time", "lat", "lon"], coords={"time": times})
    assert reduce_to_point(da).dims == ("time",)


@pytest.mark.parametrize("scenario", ["historical", "ssp3-7.0"])
def test_label_helpers_select_exactly_what_the_array_functions_keep(scenario: str) -> None:
    labels = LABELS[scenario]
    da = xr.DataArray(np.arange(len(labels)), dims=["simulation"], coords={"simulation": labels})
    assert [labels[i] for i in select_gcm_labels(labels)] == list(
        select_gcm_runs(da).simulation.values
    )
    assert [labels[i] for i in representative_labels(labels)] == list(
        representative_runs(da).simulation.values
    )


def test_run_selection_on_the_real_label_sets() -> None:
    """15 GCMs historical (70 runs), 14 under SSP3-7.0 (62 runs; no HadGEM3).

    Selection keeps each GCM's r1i1p1f1 run, and all three HadGEM3 runs (it has
    no r1i1p1f1): 17 selected historical runs, 14 SSP3-7.0, as in proposal 0012.
    """
    hist, ssp = LABELS["historical"], LABELS["ssp3-7.0"]
    assert len(select_gcm_labels(hist)) == 17
    assert len(select_gcm_labels(ssp)) == 14
    rep_hist = [hist[i] for i in representative_labels(hist)]
    assert len(rep_hist) == 15
    assert "LOCA2_HadGEM3-GC31-LL_r1i1p1f3" in rep_hist  # lowest member stands in
    assert len(representative_labels(ssp)) == 14


def test_normalise_daily_time_floors_to_the_day() -> None:
    from cal_resilience.data_sources._cal_adapt_zarr import normalise_daily_time

    times = pd.date_range("2000-01-01 12:00", periods=4, freq="D")
    da = xr.DataArray(np.arange(4.0), dims=["time"], coords={"time": times})
    out = normalise_daily_time(da)
    assert (out["time"].dt.hour == 0).all()
    np.testing.assert_array_equal(out.values, da.values)
