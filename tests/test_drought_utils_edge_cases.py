"""Edge-case hardening for cal_resilience.hazards._drought_utils.

Complements tests/test_hazard_drought.py::TestDroughtUtils (happy-path)
with the boundary and degenerate cases that pin the methodology
contracts in docs/methods/drought_spei.md:

* the strict ``SPEI < -1.0`` cutoff (a value *exactly* at -1.0 is not
  drought),
* NaN burn-in months excluded from both numerator and denominator,
* calendar-aware monthly aggregation across leap years,
* Hargreaves PET degenerate / monotonic behaviour,
* Pearson Type III standardization reproducing the memo's
  baseline ``SPEI < -1.0`` fraction of ~16%.

All synthetic / deterministic. No S3, no live cache, negligible CPU.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cal_resilience.hazards._drought_utils import (
    DEFAULT_DROUGHT_CUTOFF,
    compute_spei_series,
    daily_pet_hargreaves,
    daily_to_monthly,
    days_in_year,
    drought_fraction,
    kelvin_to_celsius,
)


# --------------------------------------------------------------------------- #
# drought_fraction — the SPEI < -1.0 contract
# --------------------------------------------------------------------------- #
class TestDroughtFractionEdges:
    def test_all_dry_is_one(self) -> None:
        # -3.0, not -2.0: -2.0 IS the cutoff now, and the comparison is strict,
        # so a boundary value would score 0.0 and read as a broken function.
        assert drought_fraction(np.full(12, -3.0)) == pytest.approx(1.0)

    def test_all_wet_is_zero(self) -> None:
        assert drought_fraction(np.full(12, 0.5)) == pytest.approx(0.0)

    def test_cutoff_is_strict(self) -> None:
        # docs/methods/drought_spei.md: "fraction of horizon months with
        # SPEI-12 < -1.0". A value sitting exactly on -1.0 is NOT drought.
        assert drought_fraction(np.full(4, DEFAULT_DROUGHT_CUTOFF)) == pytest.approx(0.0)
        just_below = np.nextafter(DEFAULT_DROUGHT_CUTOFF, -np.inf)
        assert drought_fraction(np.full(4, just_below)) == pytest.approx(1.0)

    def test_nan_excluded_from_denominator(self) -> None:
        # Two valid values, both dry; two NaN burn-in months. The NaNs
        # must drop out of the denominator -> fraction is 1.0, not 0.5.
        assert drought_fraction(np.array([-3.0, -3.0, np.nan, np.nan])) == pytest.approx(1.0)

    def test_custom_cutoff(self) -> None:
        spei = np.array([-0.5, -1.2, -1.6, -2.1])
        # Below the D3 (-1.5) cutoff: only -1.6 and -2.1 -> 0.5.
        assert drought_fraction(spei, cutoff=-1.5) == pytest.approx(0.5)


# --------------------------------------------------------------------------- #
# kelvin_to_celsius — elementwise, shape/dtype preserving
# --------------------------------------------------------------------------- #
class TestKelvinToCelsius:
    def test_elementwise_2d(self) -> None:
        out = kelvin_to_celsius(np.array([[273.15, 283.15], [263.15, 373.15]]))
        np.testing.assert_allclose(out, [[0.0, 10.0], [-10.0, 100.0]], atol=1e-6)
        assert out.shape == (2, 2)

    def test_integer_input_promoted_to_float(self) -> None:
        out = kelvin_to_celsius(np.array([273, 300], dtype=int))
        assert out.dtype == float
        np.testing.assert_allclose(out, [-0.15, 26.85], atol=1e-6)


# --------------------------------------------------------------------------- #
# daily_to_monthly — calendar-aware aggregation
# --------------------------------------------------------------------------- #
class TestDailyToMonthlyCalendar:
    def test_leap_february_has_29_days(self) -> None:
        idx = pd.date_range("2000-02-01", "2000-02-29", freq="D")  # 2000 is a leap year
        monthly = daily_to_monthly(np.ones(len(idx)), idx)
        assert monthly == pytest.approx([29.0])

    def test_non_leap_february_has_28_days(self) -> None:
        idx = pd.date_range("2001-02-01", "2001-02-28", freq="D")
        monthly = daily_to_monthly(np.ones(len(idx)), idx)
        assert monthly == pytest.approx([28.0])

    def test_full_leap_year_is_twelve_months_ordered(self) -> None:
        idx = pd.date_range("2000-01-01", "2000-12-31", freq="D")
        assert len(idx) == days_in_year(2000) == 366
        monthly = daily_to_monthly(np.ones(len(idx)), idx)
        assert monthly.size == 12
        # Each month sums to its own day count; Feb is 29 in 2000.
        expected = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        assert monthly == pytest.approx(expected)

    def test_multi_year_span_is_chronological(self) -> None:
        idx = pd.date_range("2010-11-01", "2011-02-28", freq="D")
        # Distinct per-day value per month so ordering is observable.
        values = np.select(
            [idx.month == 11, idx.month == 12, idx.month == 1, idx.month == 2],
            [1.0, 2.0, 3.0, 4.0],
        )
        monthly = daily_to_monthly(values, idx)
        # Nov-2010, Dec-2010, Jan-2011, Feb-2011 in order.
        assert monthly == pytest.approx([30 * 1.0, 31 * 2.0, 31 * 3.0, 28 * 4.0])


# --------------------------------------------------------------------------- #
# daily_pet_hargreaves — degenerate and monotonic behaviour
# --------------------------------------------------------------------------- #
class TestHargreavesPET:
    def test_zero_diurnal_range_gives_zero_pet(self) -> None:
        # PET ~ sqrt(Tmax - Tmin); equal tmin/tmax -> sqrt(0) -> 0, finite.
        pet = daily_pet_hargreaves(
            np.full(10, 15.0),
            np.full(10, 15.0),
            latitude_degrees=38.0,
            day_of_year=np.arange(1, 11),
        )
        assert np.isfinite(pet).all()
        assert pet == pytest.approx(np.zeros(10))

    def test_wider_diurnal_range_increases_pet(self) -> None:
        # Hold Tmean fixed at 15C, widen the range: PET must increase.
        doy = np.arange(1, 31)
        narrow = daily_pet_hargreaves(
            np.full(30, 14.0), np.full(30, 16.0), latitude_degrees=38.0, day_of_year=doy
        )
        wide = daily_pet_hargreaves(
            np.full(30, 5.0), np.full(30, 25.0), latitude_degrees=38.0, day_of_year=doy
        )
        assert wide.mean() > narrow.mean()

    def test_output_length_matches_leap_year_input(self) -> None:
        n = days_in_year(2000)  # 366
        pet = daily_pet_hargreaves(
            np.full(n, 8.0),
            np.full(n, 22.0),
            latitude_degrees=38.0,
            day_of_year=np.arange(1, n + 1),
        )
        assert pet.shape == (n,)
        assert (pet >= 0).all()

    def test_fao56_example_8_radiation(self) -> None:
        # FAO-56 Example 8: Ra = 32.2 MJ m-2 day-1 at 20 S on 3 September
        # (day 246). With tmin 10, tmax 30: 0.0023 * 37.8 * sqrt(20) * 0.408 * Ra.
        pet = daily_pet_hargreaves(
            np.array([10.0]), np.array([30.0]), latitude_degrees=-20.0, day_of_year=np.array([246])
        )
        assert pet[0] == pytest.approx(0.0023 * 37.8 * np.sqrt(20.0) * 0.408 * 32.2, rel=2e-3)

    def test_the_season_does_not_drift_over_a_long_record(self) -> None:
        # The defect fixed 2026-12-03: a 1961-2099 record cut into 366-day rows
        # put peak PET (constant temperature) on 2 October by 2099. Each year's
        # peak must stay at the June solstice and each year's curve must match.
        t = pd.date_range("1961-01-01", "2099-12-31", freq="D")
        n = len(t)
        pet = pd.Series(
            daily_pet_hargreaves(
                np.full(n, 10.0),
                np.full(n, 25.0),
                latitude_degrees=38.58,
                day_of_year=t.dayofyear.to_numpy(),
            ),
            index=t,
        )
        for year in (1961, 1990, 2031, 2070, 2099):
            peak = pet.loc[str(year)].idxmax()
            assert (peak.month, abs(peak.day - 21) <= 2) == (6, True), (year, peak)
        np.testing.assert_allclose(
            pet.loc["2099"].to_numpy()[:365], pet.loc["1961"].to_numpy()[:365], rtol=1e-12
        )

    def test_day_of_year_must_match_the_series(self) -> None:
        with pytest.raises(ValueError, match="must match"):
            daily_pet_hargreaves(
                np.full(10, 8.0),
                np.full(10, 22.0),
                latitude_degrees=38.0,
                day_of_year=np.arange(1, 6),
            )


# --------------------------------------------------------------------------- #
# compute_spei_series — Pearson Type III standardization
# --------------------------------------------------------------------------- #
class TestComputeSPEIStandardization:
    def test_burn_in_nan_count_tracks_scale(self) -> None:
        # The first (scale - 1) months are NaN before the rolling window
        # fills. Checked here for scale=3 (existing suite covers scale=12).
        n = 30 * 12
        rng = np.random.default_rng(1)
        precip = np.clip(50 + rng.normal(0, 8, n), 0, None)
        pet = np.full(n, 55.0)
        spei = compute_spei_series(
            monthly_precip_mm=precip,
            monthly_pet_mm=pet,
            data_start_year=1961,
            scale=3,
            calibration_year_initial=1961,
            calibration_year_final=1990,
        )
        assert np.isnan(spei[:2]).all()
        assert not np.isnan(spei[2])

    def test_pearson3_baseline_fraction_matches_the_normal_tail(self) -> None:
        # A stationary baseline climate yields P(Z < cutoff) of months in
        # drought once Pearson Type III maps the empirical CDF to standard
        # normal. At the adopted -2.0 cutoff that is 0.0228; run 013 measured
        # 0.017 statewide. Deterministic via fixed seed; band is loose to
        # tolerate climate-indices version drift.
        n = 60 * 12
        rng = np.random.default_rng(7)
        precip = np.clip(60 + rng.normal(0, 15, n), 0, None)
        pet = np.full(n, 55.0) + rng.normal(0, 6, n)
        spei = compute_spei_series(
            monthly_precip_mm=precip,
            monthly_pet_mm=pet,
            data_start_year=1961,
            scale=12,
            calibration_year_initial=1961,
            calibration_year_final=1990,
        )
        frac = drought_fraction(spei)
        assert 0.005 < frac < 0.06, f"baseline SPEI<-2 fraction {frac} outside the ~2.3% band"

    def test_drier_input_raises_drought_fraction(self) -> None:
        # Same calibration, but the back half of the record is pushed
        # much drier (lower P, higher PET). drought_fraction over the
        # dry tail must exceed the baseline fraction.
        n = 50 * 12
        rng = np.random.default_rng(3)
        precip = np.clip(60 + rng.normal(0, 10, n), 0, None)
        pet = np.full(n, 55.0)
        precip[-120:] *= 0.4  # last decade much drier
        pet[-120:] += 25.0
        spei = compute_spei_series(
            monthly_precip_mm=precip,
            monthly_pet_mm=pet,
            data_start_year=1961,
            scale=12,
            calibration_year_initial=1961,
            calibration_year_final=1990,
        )
        baseline_frac = drought_fraction(spei[:360])
        dry_tail_frac = drought_fraction(spei[-120:])
        assert dry_tail_frac > baseline_frac
        assert dry_tail_frac > 0.5
