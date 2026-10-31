"""Unit tests for the compound-triggering climate primitives (wildfire v0.2)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr

from cal_resilience.hazards._climate_utils import (
    annual_concurrent_exceedance_days,
    vapor_pressure_deficit,
)


def _series(values: np.ndarray, units: str = "") -> xr.DataArray:
    times = pd.date_range("2000-01-01", periods=len(values), freq="D")
    return xr.DataArray(
        values.reshape(-1, 1),
        dims=["time", "simulation"],
        coords={"time": times, "simulation": [0]},
        attrs={"units": units},
    )


class TestVaporPressureDeficit:
    def test_known_value_kelvin(self) -> None:
        # 300 K = 26.85 C -> es ~ 3.533 kPa; at 20% RH -> VPD ~ 2.826 kPa.
        t = _series(np.full(3, 300.0), units="K")
        rh = _series(np.full(3, 20.0))
        vpd = vapor_pressure_deficit(t, rh)
        assert float(vpd.isel(time=0, simulation=0)) == __import__("pytest").approx(2.826, abs=0.01)

    def test_saturated_air_is_zero(self) -> None:
        vpd = vapor_pressure_deficit(_series(np.full(2, 295.0), "K"), _series(np.full(2, 100.0)))
        assert float(vpd.isel(time=0, simulation=0)) == __import__("pytest").approx(0.0, abs=1e-9)

    def test_dry_air_exceeds_moist_air(self) -> None:
        t = _series(np.full(2, 305.0), "K")
        dry = float(vapor_pressure_deficit(t, _series(np.full(2, 10.0))).isel(time=0, simulation=0))
        moist = float(
            vapor_pressure_deficit(t, _series(np.full(2, 80.0))).isel(time=0, simulation=0)
        )
        assert dry > moist


class TestConcurrentExceedanceDays:
    def test_all_masks_true_counts_every_day(self) -> None:
        m = _series(np.ones(365, dtype=bool).astype(float)).astype(bool)
        out = annual_concurrent_exceedance_days([m, m, m], 3)
        assert int(out.isel(simulation=0).sum()) == 365

    def test_below_n_required_counts_zero(self) -> None:
        true = _series(np.ones(365).astype(bool)).astype(bool)
        false = _series(np.zeros(365).astype(bool)).astype(bool)
        # only 2 True but 3 required -> 0
        assert (
            int(annual_concurrent_exceedance_days([true, true, false], 3).isel(simulation=0).sum())
            == 0
        )
        # 2 required, 2 True -> all days
        assert (
            int(annual_concurrent_exceedance_days([true, true, false], 2).isel(simulation=0).sum())
            == 365
        )

    def test_partial_days(self) -> None:
        a = np.zeros(365, dtype=bool)
        a[:100] = True
        b = np.zeros(365, dtype=bool)
        b[:100] = True
        c = np.zeros(365, dtype=bool)
        c[:60] = True  # only first 60 have all three
        out = annual_concurrent_exceedance_days(
            [
                _series(a.astype(float)).astype(bool),
                _series(b.astype(float)).astype(bool),
                _series(c.astype(float)).astype(bool),
            ],
            3,
        )
        assert int(out.isel(simulation=0).sum()) == 60


class TestEmptyCellIsNotABenignSite:
    """A masked LOCA2 cell must not report zero compound fire-weather days.

    The masks arrive already boolean -- ``tasmax > threshold`` is False for NaN
    -- so the missing-ness is destroyed before the primitive sees it. Without
    the `valid` argument an all-NaN cell reports 0 compound days,
    indistinguishable from a genuinely benign site, and wildfire scores "low"
    off an absence of data. Fourth instance of the #199 aggregation bug, after
    the frost count, the degree days, and daily_to_monthly.
    """

    @staticmethod
    def _da(value: float):
        t = pd.date_range("1990-01-01", "1990-12-31", freq="D")
        return xr.DataArray(np.full(len(t), value), dims=("time",), coords={"time": t})

    def test_all_nan_year_is_nan(self) -> None:
        nan = self._da(np.nan)
        out = annual_concurrent_exceedance_days([nan > 300, nan > 5.0], 2, valid=nan.notnull())
        assert np.isnan(out.values).all()

    def test_a_genuinely_quiet_site_is_still_zero(self) -> None:
        """The distinction the fix exists to preserve: no fire weather is 0,
        no data is NaN."""
        cool = self._da(280.0)
        out = annual_concurrent_exceedance_days([cool > 300, cool > 5.0], 2, valid=cool.notnull())
        assert out.values.tolist() == [0.0]

    def test_a_hot_year_counts_every_day(self) -> None:
        hot = self._da(310.0)
        out = annual_concurrent_exceedance_days([hot > 300, hot > 5.0], 2, valid=hot.notnull())
        assert out.values.tolist() == [365.0]

    def test_a_partial_year_still_counts(self) -> None:
        half = self._da(310.0)
        half[:100] = np.nan
        out = annual_concurrent_exceedance_days([half > 300, half > 5.0], 2, valid=half.notnull())
        assert out.values.tolist() == [265.0]
