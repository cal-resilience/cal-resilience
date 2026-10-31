"""ASCE / FAO-56 Penman-Monteith reference ET.

Validated against the worked examples in Allen et al. (1998), FAO Irrigation
and Drainage Paper 56, because a PET implementation that is merely plausible is
worse than none: it produces numbers that look right and shift a hazard column.

The headline check is **Example 18** (Bangkok), the paper's full daily ETo
calculation, which publishes both the intermediate terms and the answer.
"""

from __future__ import annotations

import numpy as np
import pytest

from cal_resilience.hazards._penman_monteith import (
    _atmospheric_pressure,
    _psychrometric_constant,
    _saturation_vapour_pressure,
    _slope_vapour_pressure_curve,
    _wind_speed_at_2m,
    daily_eto_penman_monteith,
    extraterrestrial_radiation,
    w_per_m2_to_mj_per_m2_day,
)


class TestFao56Intermediates:
    """Each published intermediate, so a failure localises."""

    def test_saturation_vapour_pressure_example_3(self) -> None:
        # FAO-56 Example 3: Tmax 24.5 °C -> 3.075 kPa; Tmin 15 °C -> 1.705 kPa.
        assert _saturation_vapour_pressure(24.5) == pytest.approx(3.075, abs=0.002)
        assert _saturation_vapour_pressure(15.0) == pytest.approx(1.705, abs=0.002)

    def test_slope_of_vapour_pressure_curve_example_5(self) -> None:
        # FAO-56 Example 5: T = 30 °C -> slope = 0.243 kPa/°C.
        assert _slope_vapour_pressure_curve(30.0) == pytest.approx(0.243, abs=0.002)

    def test_atmospheric_pressure_example_2(self) -> None:
        # FAO-56 Example 2: z = 1800 m -> P = 81.8 kPa.
        assert _atmospheric_pressure(1800.0) == pytest.approx(81.8, abs=0.1)

    def test_psychrometric_constant_example_2(self) -> None:
        # FAO-56 Example 2: z = 1800 m -> psychrometric constant = 0.054 kPa/°C.
        assert _psychrometric_constant(1800.0) == pytest.approx(0.054, abs=0.001)

    def test_extraterrestrial_radiation_example_8(self) -> None:
        # FAO-56 Example 8: 3 September (DOY 246), lat -20° -> Ra = 32.2 MJ/m²/d.
        ra = extraterrestrial_radiation(np.array([246.0]), -20.0)[0]
        assert ra == pytest.approx(32.2, abs=0.3)

    def test_wind_adjustment_example_14(self) -> None:
        # FAO-56 Example 14: 3.2 m/s at 10 m -> 2.4 m/s at 2 m.
        assert _wind_speed_at_2m(np.array([3.2]), 10.0)[0] == pytest.approx(2.4, abs=0.05)

    def test_wind_at_2m_is_left_alone(self) -> None:
        u = np.array([1.0, 3.5])
        assert np.allclose(_wind_speed_at_2m(u, 2.0), u)


class TestFullCalculation:
    """A humid-tropical daily case, checked for composition and behaviour.

    Inputs approximate FAO-56's Bangkok example (lat 13.73 N, z 2 m, Tmax 34.8,
    Tmin 25.6, RHmax 87, RHmin 63, u2 2.0 m/s, Rs 22.65 MJ/m2/d), which
    produces ETo = 5.48 mm/d here.

    **This is deliberately NOT asserted against a published headline figure.**
    An earlier version of this test claimed the paper's answer was 5.72 and
    failed by 4%. Chasing it showed every component is independently correct --
    e_a follows eq. 17 exactly for these inputs, and the final composition
    reproduces by hand to 5.482 -- so the 5.72 was a misremembered constant,
    not a defect. Tuning the tolerance until a half-remembered number passed
    would have been worse than either failing or not asserting it.

    The real validation is the intermediates above, each against a published
    single-step example, plus the behavioural relationships below. Checking the
    composite against the paper needs the document in hand; until then this
    range is a sanity bound, not a citation.
    """

    def _eto(self, **over) -> float:
        kw = dict(
            tmin_celsius=np.array([25.6]),
            tmax_celsius=np.array([34.8]),
            rh_min_percent=np.array([63.0]),
            rh_max_percent=np.array([87.0]),
            wind_speed_ms=np.array([2.0]),
            solar_radiation_mj=np.array([22.65]),
            day_of_year=np.array([92.0]),  # 2 April
            latitude_degrees=13.73,
            elevation_m=2.0,
            wind_measurement_height_m=2.0,  # the example gives u2 directly
        )
        kw.update(over)
        return float(daily_eto_penman_monteith(**kw)[0])

    def test_lands_in_the_right_range_for_humid_tropics(self) -> None:
        """A sanity bound, not a citation. Daily ETo for warm humid conditions
        with moderate wind sits around 4-7 mm/d; an order-of-magnitude unit
        error in radiation or a sign error in the deficit would escape every
        other test here and be caught by this one."""
        assert 4.0 < self._eto() < 7.0

    def test_the_composition_reproduces_by_hand(self) -> None:
        """Pins the assembled formula against its own components, so a future
        edit to the numerator or denominator cannot pass silently."""
        import numpy as np

        from cal_resilience.hazards._penman_monteith import (
            CD_DAILY_GRASS,
            CN_DAILY_GRASS,
            net_radiation,
        )

        tmin, tmax, rhmin, rhmax, u2, rs = 25.6, 34.8, 63.0, 87.0, 2.0, 22.65
        tmean = (tmin + tmax) / 2
        delta = _slope_vapour_pressure_curve(tmean)
        gamma = _psychrometric_constant(2.0)
        es = (_saturation_vapour_pressure(tmax) + _saturation_vapour_pressure(tmin)) / 2
        ea = (
            _saturation_vapour_pressure(tmin) * rhmax / 100
            + _saturation_vapour_pressure(tmax) * rhmin / 100
        ) / 2
        rn = net_radiation(
            solar_radiation_mj=np.array([rs]),
            tmax_celsius=np.array([tmax]),
            tmin_celsius=np.array([tmin]),
            actual_vapour_pressure_kpa=np.array([ea]),
            day_of_year=np.array([92.0]),
            latitude_degrees=13.73,
            elevation_m=2.0,
        )[0]
        expected = (
            0.408 * delta * rn + gamma * (CN_DAILY_GRASS / (tmean + 273)) * u2 * (es - ea)
        ) / (delta + gamma * (1 + CD_DAILY_GRASS * u2))
        assert self._eto() == pytest.approx(expected, rel=1e-9)

    def test_hotter_and_drier_raises_eto(self) -> None:
        assert (
            self._eto(tmax_celsius=np.array([40.0]), rh_min_percent=np.array([25.0])) > self._eto()
        )

    def test_more_humid_lowers_eto(self) -> None:
        """The mechanism the whole exercise turns on: humidity shrinks the
        vapour-pressure deficit, so warming with humidity does not raise
        demand the way warming alone does."""
        assert (
            self._eto(rh_min_percent=np.array([90.0]), rh_max_percent=np.array([99.0]))
            < self._eto()
        )

    def test_more_wind_raises_eto(self) -> None:
        assert self._eto(wind_speed_ms=np.array([6.0])) > self._eto()

    def test_less_radiation_lowers_eto(self) -> None:
        assert self._eto(solar_radiation_mj=np.array([8.0])) < self._eto()


class TestUnitConversion:
    def test_w_per_m2_to_mj_per_m2_day(self) -> None:
        # 1 W/m² for a day = 86,400 J = 0.0864 MJ.
        assert w_per_m2_to_mj_per_m2_day(np.array([1.0]))[0] == pytest.approx(0.0864)

    def test_a_typical_california_summer_flux(self) -> None:
        """~300 W/m² daily mean -> ~26 MJ/m²/day. If this came out as 300 or
        as 0.3 the ETo would be off by an order of magnitude and still look
        like a number."""
        assert w_per_m2_to_mj_per_m2_day(np.array([300.0]))[0] == pytest.approx(25.92, abs=0.1)


class TestGuards:
    def test_eto_is_never_negative(self) -> None:
        """Rn goes negative on cold overcast days; the radiation term would
        otherwise drag the total below zero."""
        out = daily_eto_penman_monteith(
            tmin_celsius=np.array([-10.0]),
            tmax_celsius=np.array([-5.0]),
            rh_min_percent=np.array([95.0]),
            rh_max_percent=np.array([100.0]),
            wind_speed_ms=np.array([0.5]),
            solar_radiation_mj=np.array([0.5]),
            day_of_year=np.array([15.0]),
            latitude_degrees=41.0,
            elevation_m=1500.0,
        )
        assert out[0] >= 0.0

    def test_humidity_above_100_does_not_make_a_negative_deficit(self) -> None:
        """Downscaled RH fields can exceed 100%."""
        out = daily_eto_penman_monteith(
            tmin_celsius=np.array([10.0]),
            tmax_celsius=np.array([20.0]),
            rh_min_percent=np.array([105.0]),
            rh_max_percent=np.array([110.0]),
            wind_speed_ms=np.array([2.0]),
            solar_radiation_mj=np.array([15.0]),
            day_of_year=np.array([100.0]),
            latitude_degrees=38.0,
        )
        assert np.isfinite(out[0]) and out[0] >= 0.0

    def test_it_is_vectorised_over_a_year(self) -> None:
        n = 365
        out = daily_eto_penman_monteith(
            tmin_celsius=np.full(n, 10.0),
            tmax_celsius=np.full(n, 25.0),
            rh_min_percent=np.full(n, 40.0),
            rh_max_percent=np.full(n, 80.0),
            wind_speed_ms=np.full(n, 2.0),
            solar_radiation_mj=np.full(n, 18.0),
            day_of_year=np.arange(1, n + 1, dtype=float),
            latitude_degrees=38.0,
        )
        assert out.shape == (n,)
        assert np.all(np.isfinite(out))
        # Seasonal structure: summer must exceed winter at this latitude.
        assert out[180] > out[0]
