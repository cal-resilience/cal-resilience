"""Array-native kernels for cold, wind, drought and compound fire weather
(proposal 0012, PR 2b).

The facility results are pinned byte for byte by ``test_refactor_golden.py``.
This file covers what the golden cannot:

1. computing on ``(time, simulation, cell)`` equals computing each cell's
   ``(time, simulation)`` slice alone, bit for bit, and a masked cell is NaN;
2. P2: the antecedent-precipitation sum is rolled within the window it is
   given, so a storm just before a horizon starts does not reach into it;
3. P3: each compound threshold is pooled over its own variable's models, not
   over the models the four variables share;
4. the drought kernel is the composition it replaced.
"""

from __future__ import annotations

import json
import pathlib

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.hazards._climate_utils import (
    percentile_threshold,
    to_fahrenheit,
    vapor_pressure_deficit,
)
from cal_resilience.hazards._drought_utils import (
    compute_spei_series,
    compute_spi_series,
    count_failed_pearson_months,
    daily_pet_hargreaves,
    daily_to_monthly,
    drought_fraction,
    subset_monthly_to_year_range,
)
from cal_resilience.hazards._ensemble import representative_runs, select_gcm_runs
from cal_resilience.hazards._kernels import (
    CompoundThresholds,
    antecedent_sum,
    cold_per_run,
    compound_days_per_run,
    compound_inputs,
    compound_thresholds,
    drought_run,
    threshold_value,
    wind_per_run,
)

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "refactor_golden"
TASMAX_LABELS = json.loads((FIXTURES / "loca2_tasmax_labels.json").read_text())
OTHER_LABELS = json.loads((FIXTURES / "loca2_labels_by_variable.json").read_text())
N_CELLS = 5
MASKED = 4


def _labels(variable: str) -> list[str]:
    if variable in ("tasmax", "tasmin", "pr"):
        return TASMAX_LABELS["ssp3-7.0"]
    return OTHER_LABELS[variable]["ssp3-7.0"]


def _field(variable: str, seed: int, times: pd.DatetimeIndex) -> xr.DataArray:
    """A ``(time, simulation, cell)`` float32 field in the fetch layer's units."""
    rng = np.random.default_rng(seed)
    labels = _labels(variable)
    n, m = len(times), len(labels)
    doy = (times.dayofyear - 1).to_numpy()
    summer = np.cos(2 * np.pi * (doy - 200) / 365.25)[:, None, None]
    spread = np.linspace(-1.0, 1.0, N_CELLS)[None, None, :]
    noise = rng.normal(0.0, 1.0, size=(n, m, N_CELLS))
    if variable == "tasmax":
        data, units = 295.0 + 10.0 * summer + 4.0 * spread + 3.0 * noise, "K"
    elif variable == "tasmin":
        data, units = 280.0 + 9.0 * summer + 4.0 * spread + 3.0 * noise, "K"
    elif variable == "wspeed":
        data, units = np.clip(4.0 + 1.5 * spread + 2.0 * noise, 0.1, None), "m s-1"
    elif variable == "hursmin":
        data, units = np.clip(30.0 - 15.0 * summer + 8.0 * noise, 2.0, 98.0), "percent"
    else:  # pr, mm/day
        wet = rng.random(size=(n, m, N_CELLS)) < np.clip(0.25 - 0.2 * summer, 0.02, 0.6)
        data, units = np.where(wet, rng.gamma(0.8, 4.0, size=(n, m, N_CELLS)), 0.0), "mm/day"
    data = data.astype(np.float32)
    data[rng.random(size=data.shape) < 0.002] = np.nan
    data[:, :, MASKED] = np.nan  # a cell over water
    return xr.DataArray(
        data,
        dims=["time", "simulation", "cell"],
        coords={"time": times, "simulation": labels},
        attrs={"units": units},
    )


@pytest.fixture(scope="module")
def fields() -> dict[str, xr.DataArray]:
    times = pd.date_range("2031-01-01", "2040-12-31", freq="D")
    return {
        v: select_gcm_runs(_field(v, seed, times))
        for seed, v in enumerate(("tasmax", "tasmin", "wspeed", "hursmin", "pr"), start=1)
    }


def _assert_cells_equal_alone(together: dict, alone_of) -> None:
    for c in range(N_CELLS):
        alone = alone_of(c)
        for name, da in together.items():
            got = np.asarray(da.isel(cell=c).values)
            want = np.asarray(alone[name].values)
            assert got.dtype == want.dtype, name
            np.testing.assert_array_equal(got, want, err_msg=f"{name}, cell {c}")


# --------------------------------------------------------------------------- #
# 1. a cell in a grid equals the cell alone; a masked cell is NaN
# --------------------------------------------------------------------------- #
def _cold(tasmin, tasmax):
    return cold_per_run(
        to_fahrenheit(tasmin), to_fahrenheit(tasmax), frost_threshold_f=32.0, hdd_base_f=65.0
    )


def test_cold_on_a_grid_equals_each_cell_alone(fields) -> None:
    together = _cold(fields["tasmin"], fields["tasmax"])
    _assert_cells_equal_alone(
        together,
        lambda c: _cold(fields["tasmin"].isel(cell=c), fields["tasmax"].isel(cell=c)),
    )
    for da in together.values():
        assert np.isnan(da.isel(cell=MASKED).values).all()  # no data is not "no frost"


def test_wind_on_a_grid_equals_each_cell_alone(fields) -> None:
    together = wind_per_run(fields["wspeed"])
    _assert_cells_equal_alone(together, lambda c: wind_per_run(fields["wspeed"].isel(cell=c)))
    assert np.isnan(together["annual_max_daily_wind"].isel(cell=MASKED).values).all()


def _compound(tasmax, rh, wspeed, pr, thresholds=None):
    inputs = compound_inputs(tasmax, rh, wspeed, pr, antecedent_days=30)
    if thresholds is None:
        thresholds = compound_thresholds(inputs, percentile=85.0, deficit_percentile=15.0)
    return {"compound": compound_days_per_run(inputs, thresholds, n_required=3)}, thresholds


def test_compound_on_a_grid_equals_each_cell_alone(fields) -> None:
    f = fields
    together, thr = _compound(f["tasmax"], f["hursmin"], f["wspeed"], f["pr"])
    assert isinstance(thr.tasmax, xr.DataArray) and thr.tasmax.dims == ("cell",)

    def alone(c):
        cell = {k: v.isel(cell=c) for k, v in f.items()}
        out, thr_c = _compound(cell["tasmax"], cell["hursmin"], cell["wspeed"], cell["pr"])
        for name in ("tasmax", "vpd_kpa", "wspeed", "precip_ante_low"):
            grid_value = getattr(thr, name).values[c]
            assert isinstance(getattr(thr_c, name), float)  # a facility gets floats
            assert np.array_equal(grid_value, getattr(thr_c, name), equal_nan=True), name
        return out

    _assert_cells_equal_alone(together, alone)
    assert np.isnan(together["compound"].isel(cell=MASKED).values).all()


def test_threshold_value_is_a_float_at_a_facility_and_per_cell_on_a_grid(fields) -> None:
    one = fields["tasmax"].isel(cell=0)
    assert threshold_value(one, 85.0) == percentile_threshold(one, 85.0)
    assert isinstance(threshold_value(one, 85.0), float)
    assert threshold_value(fields["tasmax"], 85.0).dims == ("cell",)


# --------------------------------------------------------------------------- #
# 2. P2: antecedent precipitation is rolled within the horizon's own window
# --------------------------------------------------------------------------- #
def test_a_storm_before_the_window_does_not_reach_into_it() -> None:
    """The 30-day sum on a horizon's first days covers only days inside the
    horizon. Rolling over a longer record and slicing afterwards would let a
    storm in the last days before the horizon wet its first weeks. The facility
    path has always rolled on the horizon slice; the engine must do the same."""
    times = pd.date_range("2030-12-01", "2031-03-31", freq="D")
    labels = ["LOCA2_AAA_r1i1p1f1", "LOCA2_BBB_r1i1p1f1"]
    pr = xr.DataArray(
        np.zeros((len(times), 2), dtype=np.float32),
        dims=["time", "simulation"],
        coords={"time": times, "simulation": labels},
    )
    pr.loc["2030-12-20":"2030-12-31"] = 50.0  # the storm, before the horizon

    def ante(window: xr.DataArray) -> xr.DataArray:
        same = window * 0 + 300.0
        return compound_inputs(same, same * 0 + 20.0, same * 0 + 5.0, window, antecedent_days=30)

    horizon = pr.sel(time=slice("2031-01-01", None))
    in_window = ante(horizon).precip_ante
    sliced_after = ante(pr).precip_ante.sel(time=slice("2031-01-01", None))

    assert float(in_window.sel(time="2031-01-01").max()) == 0.0
    assert float(sliced_after.sel(time="2031-01-01").max()) == 600.0
    # The difference lasts until the storm leaves the 30-day window.
    assert (in_window.sel(time="2031-01-29") != sliced_after.sel(time="2031-01-29")).all()
    xr.testing.assert_equal(
        in_window.sel(time=slice("2031-01-30", None)),
        sliced_after.sel(time=slice("2031-01-30", None)),
    )


def test_the_first_day_of_a_window_sums_only_itself() -> None:
    times = pd.date_range("2070-01-01", "2070-02-28", freq="D")
    pr = xr.DataArray(
        np.arange(len(times), dtype=np.float32)[:, None] + 1.0,
        dims=["time", "simulation"],
        coords={"time": times, "simulation": ["LOCA2_AAA_r1i1p1f1"]},
    )
    same = pr * 0 + 300.0
    out = compound_inputs(same, same * 0, same * 0, pr, antecedent_days=30).precip_ante
    out = out.isel(simulation=0)
    assert float(out.isel(time=0)) == 1.0  # min_periods=1: a partial window
    assert float(out.isel(time=29)) == float(pr.isel(time=slice(0, 30)).sum())


def test_a_rain_free_window_sums_to_exactly_zero() -> None:
    """A moving sum carries a residue of earlier rain into a dry window; the
    fuel-dryness p15 is 0 in most cells, so the sign of that residue decided
    the test through statewide-run-018 (wildfire_methodology.md, correction
    2026-12-03)."""
    rng = np.random.default_rng(7)
    times = pd.date_range("1961-01-01", periods=400, freq="D")
    rain = rng.gamma(0.5, 3.7, size=200).astype(np.float32)
    values = np.concatenate([rain, np.zeros(200, dtype=np.float32)])[:, None]
    pr = xr.DataArray(
        values,
        dims=["time", "simulation"],
        coords={"time": times, "simulation": ["LOCA2_AAA_r1i1p1f1"]},
    )
    out = antecedent_sum(pr, 30).isel(simulation=0)
    dry = out.isel(time=slice(229, None)).values  # windows wholly after the rain
    assert (dry == 0.0).all()
    assert out.isel(time=199).item() == pytest.approx(
        float(rain[170:].astype(np.float64).sum()), rel=1e-6
    )


def test_the_fuel_dryness_window_and_bands_are_the_measured_ones() -> None:
    from cal_resilience import load_config

    block = load_config().thresholds.thresholds["wildfire"]["compound_fire_weather_days"]
    assert block["antecedent_precip_days"] == 180
    assert (block["medium_lower_bound"], block["high_lower_bound"]) == (22, 45)


# --------------------------------------------------------------------------- #
# 3. P3: each threshold is pooled over its own variable's models
# --------------------------------------------------------------------------- #
def test_each_threshold_pools_its_own_variables_models(fields) -> None:
    """tasmax and pr publish 14 GCMs under SSP3-7.0, hursmin 12 and wspeed 10.
    Each threshold pools that variable's own representative runs. VPD needs
    tasmax and hursmin together, so its pool is their intersection. The daily
    test then uses the models all four share."""
    cell = {k: v.isel(cell=0) for k, v in fields.items()}
    inputs = compound_inputs(
        cell["tasmax"], cell["hursmin"], cell["wspeed"], cell["pr"], antecedent_days=30
    )
    thr = compound_thresholds(inputs, percentile=85.0, deficit_percentile=15.0)

    def pooled(da: xr.DataArray, q: float) -> float:
        v = np.asarray(representative_runs(da).values).ravel()
        return float(np.percentile(v[~np.isnan(v)], q))

    gcms = {k: {s.split("_")[1] for s in v.simulation.values} for k, v in cell.items()}
    assert len(gcms["tasmax"]) == 14 and len(gcms["hursmin"]) == 12 and len(gcms["wspeed"]) == 10
    assert thr.tasmax == pooled(cell["tasmax"], 85.0)
    assert thr.wspeed == pooled(cell["wspeed"], 85.0)
    vpd = vapor_pressure_deficit(cell["tasmax"], cell["hursmin"])
    assert {s.split("_")[1] for s in vpd.simulation.values} == gcms["tasmax"] & gcms["hursmin"]
    assert thr.vpd_kpa == pooled(vpd, 85.0)

    # Pooling tasmax over only the models all four share gives another number.
    shared = gcms["tasmax"] & gcms["hursmin"] & gcms["wspeed"]
    keep = [s for s in cell["tasmax"].simulation.values if s.split("_")[1] in shared]
    assert thr.tasmax != pooled(cell["tasmax"].sel(simulation=keep), 85.0)

    days = compound_days_per_run(inputs, thr, n_required=3)
    assert {s.split("_")[1] for s in days.simulation.values} == shared


def test_compound_thresholds_carry_the_names_provenance_reports() -> None:
    assert [f for f in CompoundThresholds.__dataclass_fields__] == [
        "tasmax",
        "vpd_kpa",
        "wspeed",
        "precip_ante_low",
    ]


# --------------------------------------------------------------------------- #
# 4. the drought kernel is the composition it replaced
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("seed", range(3))
def test_drought_run_equals_the_inline_composition(seed: int) -> None:
    rng = np.random.default_rng(seed)
    times = pd.date_range("1961-01-01", "2060-12-31", freq="D")
    doy = (times.dayofyear - 1).to_numpy()
    summer = np.cos(2 * np.pi * (doy - 200) / 365.25)
    years_on = np.clip(times.year.to_numpy() - 1990, 0, None)
    tmax = 25.0 + 10.0 * summer + 0.03 * years_on + rng.normal(0, 3, len(times))
    tmin = tmax - 14.0
    wet = rng.random(len(times)) < np.clip(0.25 - 0.2 * summer, 0.02, 0.6)
    pr = np.where(wet, rng.gamma(0.8, 5.0, len(times)), 0.0) * (1 - 0.003 * years_on)

    got = drought_run(
        pr,
        tmin,
        tmax,
        times,
        latitude=38.59,
        data_start_year=1961,
        horizon_start_year=2031,
        horizon_end_year=2060,
        cutoff=-1.5,
    )

    pet = daily_pet_hargreaves(
        daily_tmin_celsius=tmin,
        daily_tmax_celsius=tmax,
        latitude_degrees=38.59,
        day_of_year=times.dayofyear.to_numpy(),
    )
    mp, mpet = daily_to_monthly(pr, times), daily_to_monthly(pet, times)
    window = {"data_start_year": 1961, "horizon_start_year": 2031, "horizon_end_year": 2060}
    spei = compute_spei_series(monthly_precip_mm=mp, monthly_pet_mm=mpet, data_start_year=1961)
    spi = compute_spi_series(mp, data_start_year=1961)
    assert got.spei_fraction == drought_fraction(
        subset_monthly_to_year_range(spei, **window), cutoff=-1.5
    )
    assert got.spi_fraction == drought_fraction(
        subset_monthly_to_year_range(spi, **window), cutoff=-1.5
    )
    assert got.failed_months == count_failed_pearson_months(mp, mpet, data_start_year=1961)
    assert 0.0 <= got.spi_fraction <= 1.0 and 0.0 <= got.spei_fraction <= 1.0
