"""Smoke tests for the shared fixtures defined in tests/conftest.py.

Keeps the conftest from rotting silently — if a fixture's contract
changes (e.g., the data shape, dim names, or the patched method),
these tests will catch it before downstream callers do.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import xarray as xr

from cal_resilience.data_sources.cal_adapt import CalAdaptSource

# ----------------------------------------------------------------------
# synthetic_daily_temperature fixture
# ----------------------------------------------------------------------


def test_synthetic_returns_dataarray_with_expected_dims(synthetic_daily_temperature) -> None:
    da = synthetic_daily_temperature("tasmax", 2020, 2020)
    assert isinstance(da, xr.DataArray)
    assert set(da.dims) == {"simulation", "time"}
    assert da.attrs["units"] == "K"


def test_synthetic_is_deterministic(synthetic_daily_temperature) -> None:
    a = synthetic_daily_temperature("tasmax", 2020, 2020)
    b = synthetic_daily_temperature("tasmax", 2020, 2020)
    assert (a == b).all()


def test_synthetic_temperatures_are_physically_plausible(synthetic_daily_temperature) -> None:
    """K values should land in [240, 320] for the SF-ish synthetic site."""
    da = synthetic_daily_temperature("tasmax", 2020, 2020)
    assert (da > 240).all()
    assert (da < 320).all()


def test_synthetic_seasonal_cycle_is_warmer_in_july(synthetic_daily_temperature) -> None:
    """tasmax in July should beat tasmax in January for a Northern-Hemisphere site."""
    da = synthetic_daily_temperature("tasmax", 2020, 2020)
    july_mean = float(da.sel(time="2020-07-15").mean())
    jan_mean = float(da.sel(time="2020-01-15").mean())
    assert july_mean > jan_mean


def test_synthetic_tasmax_warmer_than_tasmin(synthetic_daily_temperature) -> None:
    """Sanity: per-day tasmax > tasmin via the diurnal_offset_k."""
    tmax = synthetic_daily_temperature("tasmax", 2020, 2020)
    tmin = synthetic_daily_temperature("tasmin", 2020, 2020)
    # The noise differs (separate random draws inside each call), so we
    # can't assert per-day; but the mean across the year should differ
    # by ~2 * diurnal_offset_k = 10 K.
    assert float(tmax.mean()) > float(tmin.mean()) + 5.0


def test_synthetic_carries_year_range(synthetic_daily_temperature) -> None:
    da = synthetic_daily_temperature("tasmax", 1990, 1991)
    years = pd.DatetimeIndex(da["time"].values).year.unique().tolist()
    assert sorted(years) == [1990, 1991]


# ----------------------------------------------------------------------
# fake_cal_adapt fixture
# ----------------------------------------------------------------------


def test_fake_cal_adapt_replaces_fetch_point_cached(fake_cal_adapt) -> None:
    """When the fixture is active, instantiating CalAdaptSource and calling
    fetch_point_cached returns synthetic data without any S3 access."""
    src = CalAdaptSource()
    da = src.fetch_point_cached(
        variable="tasmax",
        lat=37.7,
        lon=-122.4,
        scenario="ssp3-7.0",
        start_year=2020,
        end_year=2020,
    )
    assert isinstance(da, xr.DataArray)
    assert da.attrs.get("synthetic") is True


def test_fake_cal_adapt_records_fetches(fake_cal_adapt) -> None:
    src = CalAdaptSource()
    src.fetch_point_cached(
        variable="tasmax",
        lat=37.7,
        lon=-122.4,
        scenario="ssp3-7.0",
        start_year=2020,
        end_year=2020,
    )
    assert len(fake_cal_adapt.fetch_calls) == 1
    call = fake_cal_adapt.fetch_calls[0]
    assert call["variable"] == "tasmax"
    assert call["scenario"] == "ssp3-7.0"
    assert call["start_year"] == 2020
    assert call["end_year"] == 2020


def test_fake_cal_adapt_reset_clears_calls(fake_cal_adapt) -> None:
    src = CalAdaptSource()
    src.fetch_point_cached(
        variable="tasmax",
        lat=37.7,
        lon=-122.4,
        scenario="ssp3-7.0",
        start_year=2020,
        end_year=2020,
    )
    fake_cal_adapt.reset()
    assert fake_cal_adapt.fetch_calls == []


# ----------------------------------------------------------------------
# toy_portfolio_parquet fixture
# ----------------------------------------------------------------------


def test_toy_portfolio_parquet_round_trips(toy_portfolio_parquet: Path) -> None:
    from cal_resilience.portfolio.schema import Portfolio

    assert toy_portfolio_parquet.exists()
    pf = Portfolio.from_parquet(toy_portfolio_parquet)
    assert len(pf) == 1
    facility = pf.facilities[0]
    assert facility.bldg_id == "TEST-001"
    assert facility.has_coordinates
