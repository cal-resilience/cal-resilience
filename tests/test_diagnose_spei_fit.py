"""Tests for ``scripts/diagnose_spei_fit.py`` (#196).

The first version of this script imported ``daily_pet_hargreaves`` from
``_climate_utils`` when it lives in ``_drought_utils``. The smoke test at the
time only exercised ``_fit_one_month``, so the import inside ``diagnose_cell``
never ran and the wrong module name survived to a production run, where all 38
cells failed with ImportError and the run produced nothing.

So the load-bearing test here is the one that actually calls ``diagnose_cell``.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
import xarray as xr


@pytest.fixture(scope="module")
def diag():
    path = Path(__file__).resolve().parents[1] / "scripts" / "diagnose_spei_fit.py"
    spec = importlib.util.spec_from_file_location("diagnose_spei_fit", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


class TestFitClassification:
    """The two raise conditions in climate_indices/lmoments.py."""

    def test_a_normal_spread_fits(self, diag) -> None:
        v = np.random.default_rng(0).normal(-100, 40, 30)
        assert diag._fit_one_month(v)["failed"] is False

    def test_no_dispersion_is_l_scale(self, diag) -> None:
        r = diag._fit_one_month(np.full(30, -250.0))
        assert r["failed"] and "L-scale" in r["cause"]

    def test_out_of_range_skew(self, diag) -> None:
        r = diag._fit_one_month(np.array([-250.0] * 29 + [5000.0]))
        assert r["failed"] and "L-skew" in r["cause"]

    def test_nan_values_are_excluded_not_counted(self, diag) -> None:
        v = np.random.default_rng(1).normal(-100, 40, 30)
        v[:5] = np.nan
        r = diag._fit_one_month(v)
        assert r["n"] == 30 and r["n_finite"] == 25


class TestAccumulate:
    def test_first_scale_minus_one_are_nan(self, diag) -> None:
        out = diag._accumulate(np.ones(36), scale=12)
        assert np.isnan(out[:11]).all()
        assert out[11] == pytest.approx(12.0)

    def test_a_gap_propagates(self, diag) -> None:
        v = np.ones(36)
        v[5] = np.nan
        out = diag._accumulate(v, scale=12)
        assert np.isnan(out[11])


class TestDiagnoseCellRunsEndToEnd:
    """The test whose absence let a wrong import reach production."""

    def test_it_produces_one_row_per_gcm_per_month(self, diag) -> None:
        t = pd.date_range(f"{diag.HIST_START}-01-01", f"{diag.HIST_END}-12-31", freq="D")
        rng = np.random.default_rng(0)

        def _da(vals):
            return xr.DataArray(
                np.stack([vals, vals * 1.01], axis=-1),
                dims=("time", "simulation"),
                coords={"time": t, "simulation": ["GCM_A", "GCM_B"]},
            )

        class _Src:
            def fetch_point_cached(self, var, lat, lon, scen, y0, y1, **k):
                n = len(t)
                if var == "pr":
                    # As LOCA2 delivers it: a flux, labelled (#383).
                    return _da(rng.gamma(1.0, 2.0, n) / 86_400).assign_attrs(units="kg m-2 s-1")
                if var == "tasmin":
                    return _da(rng.normal(283.0, 6.0, n))
                return _da(rng.normal(298.0, 8.0, n))

        with (
            patch("cal_resilience.data_sources.registry.get_source", return_value=_Src()),
            patch("cal_resilience.data_sources.load_builtin_data_sources", lambda: None),
        ):
            rows = diag.diagnose_cell(36.5, -119.5)

        assert len(rows) == 24, "2 GCMs x 12 calendar months"
        assert {r["gcm"] for r in rows} == {"GCM_A", "GCM_B"}
        assert sorted({r["month"] for r in rows}) == list(range(1, 13))
        for r in rows:
            assert {"cell_i", "cell_j", "l_scale", "l_skew", "failed", "cause"} <= set(r)


class TestDailyToMonthlyDoesNotLaunderNaNIntoZero:
    """The root cause of the 388 SPEI fit failures (#196 -> #199).

    ``Series.sum()`` skips NaN and returns 0.0 for an all-NaN month. For a
    masked LOCA2 cell that turned "no data" into a constant 0.0, so P - PET was
    identical across all 30 calibration years and Pearson Type III failed every
    calendar month with L-scale <= 0.

    The diagnostic proved it: 840 failures, ALL of cause "L-scale <= 0", ALL
    from one cell of 38, every failing series with variance=0 and n_unique=1.
    """

    def test_an_empty_month_is_nan_not_zero(self) -> None:
        from cal_resilience.hazards._drought_utils import daily_to_monthly

        t = pd.date_range("1961-01-01", "1961-12-31", freq="D")
        out = daily_to_monthly(np.full(len(t), np.nan), t)
        assert np.isnan(out).all(), "an absence of data must not read as zero"

    def test_a_real_zero_month_is_still_zero(self) -> None:
        """A genuinely rainless month is 0.0 and must stay 0.0 -- the fix
        distinguishes 'no data' from 'no rain', which is the whole point."""
        from cal_resilience.hazards._drought_utils import daily_to_monthly

        t = pd.date_range("1961-01-01", "1961-01-31", freq="D")
        assert daily_to_monthly(np.zeros(len(t)), t)[0] == 0.0

    def test_a_partial_month_still_sums(self) -> None:
        from cal_resilience.hazards._drought_utils import daily_to_monthly

        t = pd.date_range("1961-01-01", "1961-01-31", freq="D")
        v = np.full(len(t), np.nan)
        v[:10] = 2.0
        assert daily_to_monthly(v, t)[0] == pytest.approx(20.0)

    def test_the_masked_cell_no_longer_fits_a_constant(self, diag) -> None:
        """End to end: an all-NaN cell must not reach Pearson III with a
        constant series. It should have nothing to fit at all."""
        from cal_resilience.hazards._drought_utils import (
            daily_pet_hargreaves,
            daily_to_monthly,
        )

        t = pd.date_range("1961-01-01", "1990-12-31", freq="D")
        nan_daily = np.full(len(t), np.nan)
        p = daily_to_monthly(nan_daily, t)
        pet = daily_to_monthly(
            daily_pet_hargreaves(
                daily_tmin_celsius=nan_daily,
                daily_tmax_celsius=nan_daily,
                latitude_degrees=37.94,
                day_of_year=t.dayofyear.to_numpy(),
            ),
            t,
        )
        balance = diag._accumulate(p - pet)
        assert np.isnan(balance).all()
        # and the fit sees no finite values, rather than 30 identical ones
        r = diag._fit_one_month(balance[:30])
        assert r["n_finite"] == 0


class TestFitStatusIsReportedNotAsserted:
    """Provenance must report the distribution actually used (#196).

    The string it replaces claimed Pearson Type III unconditionally, which was
    false for exactly the values a reader would most want flagged: a failed fit
    yields loc = scale = skew = 0 and an ordinary-looking number.
    """

    @staticmethod
    def _months(n_years: int, value_fn):
        # 12 months/year over the calibration window plus the 12-month warmup.
        return np.array([value_fn(i) for i in range(n_years * 12)], dtype=float)

    def test_a_healthy_series_reports_zero_failures(self) -> None:
        from cal_resilience.hazards._drought_utils import count_failed_pearson_months

        rng = np.random.default_rng(0)
        n = 31 * 12
        p = rng.gamma(2.0, 30.0, n)
        pet = rng.uniform(40, 160, n)
        assert count_failed_pearson_months(p, pet, data_start_year=1960) == 0

    def test_a_constant_series_fails_every_month(self) -> None:
        """The masked-cell signature, before daily_to_monthly was fixed: P - PET
        identical across all 30 years, so no month has dispersion."""
        from cal_resilience.hazards._drought_utils import count_failed_pearson_months

        n = 31 * 12
        p = np.zeros(n)
        pet = np.zeros(n)
        assert count_failed_pearson_months(p, pet, data_start_year=1960) == 12

    def test_an_all_nan_series_fails_every_month(self) -> None:
        """Post-fix, a masked cell yields NaN rather than a constant. There is
        nothing to fit, and that is reported rather than passing silently."""
        from cal_resilience.hazards._drought_utils import count_failed_pearson_months

        n = 31 * 12
        nan = np.full(n, np.nan)
        assert count_failed_pearson_months(nan, nan, data_start_year=1960) == 12
