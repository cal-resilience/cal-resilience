"""Tests for cal_resilience.tier2.energy_indicators.

Synthetic xarray inputs throughout - no Cal-Adapt access needed.
The Class 1 LEED hazards (extreme_heat::cdd_65f, extreme_cold::hdd_65f)
are NOT exercised here; they have their own tests under
test_hazard_extreme_heat.py / test_hazard_extreme_cold.py.

This file covers both the per-base computation API
(compute_degree_days_at_base / _at_bases) and the percentile-roll
(aggregate_to_percentiles), in all three aggregation modes:
'annual', 'monthly', 'both'.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.tier2.energy_indicators import (
    aggregate_to_percentiles,
    compute_degree_days_at_base,
    compute_degree_days_at_bases,
    generate_base_range,
    parse_degree_day_indicator_name,
)

# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------


def _constant_temp_da(temp_f: float, n_days: int = 365) -> xr.DataArray:
    """Daily mean temperature in F as a constant time series (single year)."""
    times = pd.date_range("1990-01-01", periods=n_days, freq="D")
    return xr.DataArray(
        np.full(n_days, temp_f, dtype=float),
        coords={"time": times},
        dims=["time"],
        name="tmean_f",
    )


def _two_year_constant_da(temp_f: float) -> xr.DataArray:
    """730-day constant-temperature daily series (1990 + 1991, no leap year)."""
    times = pd.date_range("1990-01-01", periods=730, freq="D")
    return xr.DataArray(
        np.full(730, temp_f, dtype=float),
        coords={"time": times},
        dims=["time"],
        name="tmean_f",
    )


def _ensemble_da(values_per_sim: list[float], n_days: int = 365) -> xr.DataArray:
    """`n_days`-day series with `len(values_per_sim)` simulations.

    Each simulation gets a constant temperature equal to its
    matching value in the list.
    """
    times = pd.date_range("1990-01-01", periods=n_days, freq="D")
    sims = [f"GCM_{i:02d}" for i in range(len(values_per_sim))]
    arr = np.repeat(np.array(values_per_sim, dtype=float)[:, None], n_days, axis=1)
    return xr.DataArray(
        arr,
        coords={"simulation": sims, "time": times},
        dims=["simulation", "time"],
        name="tmean_f",
    )


# ----------------------------------------------------------------------
# compute_degree_days_at_base — annual aggregation
# ----------------------------------------------------------------------


class TestComputeDegreeDaysAtBaseAnnual:
    """Annual rollup behaviour. Default aggregation is 'both', so tests
    pass aggregation='annual' explicitly when they want a DataArray
    back."""

    def test_cdd_at_70f_with_constant_70f_is_zero(self) -> None:
        da = _constant_temp_da(70.0)
        result = compute_degree_days_at_base(
            da, base_f=70.0, indicator_type="cdd", aggregation="annual"
        )
        assert float(result.sel(year=1990).values) == pytest.approx(0.0)

    def test_cdd_at_65f_with_constant_70f_is_5_times_365(self) -> None:
        da = _constant_temp_da(70.0)
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="annual"
        )
        assert float(result.sel(year=1990).values) == pytest.approx(5.0 * 365)

    def test_cdd_at_75f_with_constant_70f_is_zero(self) -> None:
        da = _constant_temp_da(70.0)
        result = compute_degree_days_at_base(
            da, base_f=75.0, indicator_type="cdd", aggregation="annual"
        )
        assert float(result.sel(year=1990).values) == pytest.approx(0.0)

    def test_hdd_at_65f_with_constant_50f_is_15_times_365(self) -> None:
        da = _constant_temp_da(50.0)
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="hdd", aggregation="annual"
        )
        assert float(result.sel(year=1990).values) == pytest.approx(15.0 * 365)

    def test_hdd_at_50f_with_constant_70f_is_zero(self) -> None:
        da = _constant_temp_da(70.0)
        result = compute_degree_days_at_base(
            da, base_f=50.0, indicator_type="hdd", aggregation="annual"
        )
        assert float(result.sel(year=1990).values) == pytest.approx(0.0)

    def test_two_year_input_produces_two_year_outputs(self) -> None:
        da = _two_year_constant_da(70.0)
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="annual"
        )
        assert int(result.sel(year=1990).values) == 5 * 365
        assert int(result.sel(year=1991).values) == 5 * 365

    def test_invalid_indicator_type_raises(self) -> None:
        da = _constant_temp_da(70.0)
        with pytest.raises(ValueError, match="must be 'cdd' or 'hdd'"):
            compute_degree_days_at_base(
                da, base_f=65.0, indicator_type="xdd", aggregation="annual"  # type: ignore[arg-type]
            )

    def test_ensemble_dim_preserved(self) -> None:
        da = _ensemble_da([60.0, 70.0, 80.0])
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="annual"
        )
        # GCM_00 (60 F): below base, CDD = 0
        # GCM_01 (70 F): 5 F above for 365 days = 1825
        # GCM_02 (80 F): 15 F above for 365 days = 5475
        assert float(result.sel(simulation="GCM_00", year=1990).values) == pytest.approx(0.0)
        assert float(result.sel(simulation="GCM_01", year=1990).values) == pytest.approx(1825.0)
        assert float(result.sel(simulation="GCM_02", year=1990).values) == pytest.approx(5475.0)


# ----------------------------------------------------------------------
# compute_degree_days_at_base — monthly aggregation (NEW)
# ----------------------------------------------------------------------


class TestComputeDegreeDaysAtBaseMonthly:
    def test_monthly_returns_dataarray_with_year_and_month_dims(self) -> None:
        da = _ensemble_da([70.0])
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="monthly"
        )
        assert isinstance(result, xr.DataArray)
        assert "year" in result.dims
        assert "month" in result.dims
        assert int(result["year"].size) == 1
        assert int(result["month"].size) == 12

    def test_monthly_january_has_31_days_at_5f_above_base(self) -> None:
        # 70 F constant, base 65 → daily CDD = 5; January = 31 days
        da = _ensemble_da([70.0])
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="monthly"
        )
        jan = float(result.sel(simulation="GCM_00", year=1990, month=1).values)
        assert jan == pytest.approx(31 * 5)

    def test_monthly_february_has_28_days_at_5f_above_base(self) -> None:
        """1990 is not a leap year — February is 28 days."""
        da = _ensemble_da([70.0])
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="monthly"
        )
        feb = float(result.sel(simulation="GCM_00", year=1990, month=2).values)
        assert feb == pytest.approx(28 * 5)

    def test_monthly_sums_to_annual(self) -> None:
        """Sum of monthly degree days equals annual total."""
        da = _ensemble_da([70.0])
        monthly = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="monthly"
        )
        annual = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="annual"
        )
        np.testing.assert_allclose(
            monthly.sum(dim="month").values,
            annual.values,
            rtol=1e-6,
        )

    def test_monthly_hdd_below_base_is_nonzero(self) -> None:
        da = _ensemble_da([50.0])
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="hdd", aggregation="monthly"
        )
        # 15 F below base * 31 days = 465 HDD-F for January
        jan = float(result.sel(simulation="GCM_00", year=1990, month=1).values)
        assert jan == pytest.approx(15 * 31)

    def test_monthly_hdd_above_base_clipped_to_zero(self) -> None:
        da = _ensemble_da([70.0])
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="hdd", aggregation="monthly"
        )
        # T_mean above base; HDD clipped per day, summing to 0
        jan = float(result.sel(simulation="GCM_00", year=1990, month=1).values)
        assert jan == pytest.approx(0.0)

    def test_monthly_two_year_input_carries_both_years(self) -> None:
        da = _two_year_constant_da(70.0)
        monthly = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="monthly"
        )
        assert sorted(monthly["year"].values.tolist()) == [1990, 1991]
        assert int(monthly["month"].size) == 12


# ----------------------------------------------------------------------
# compute_degree_days_at_base — both aggregation (NEW)
# ----------------------------------------------------------------------


class TestComputeDegreeDaysAtBaseBoth:
    def test_default_aggregation_is_both(self) -> None:
        """The default aggregation is 'both', returning a Dataset."""
        da = _ensemble_da([70.0])
        result = compute_degree_days_at_base(da, base_f=65.0, indicator_type="cdd")
        assert isinstance(result, xr.Dataset)
        assert set(result.data_vars) == {"monthly", "annual"}

    def test_both_dataset_monthly_sums_to_annual(self) -> None:
        da = _ensemble_da([70.0])
        result = compute_degree_days_at_base(
            da, base_f=65.0, indicator_type="cdd", aggregation="both"
        )
        np.testing.assert_allclose(
            result["monthly"].sum(dim="month").values,
            result["annual"].values,
            rtol=1e-6,
        )

    def test_invalid_aggregation_raises(self) -> None:
        da = _constant_temp_da(70.0)
        with pytest.raises(ValueError, match="aggregation must be"):
            compute_degree_days_at_base(
                da, base_f=65.0, indicator_type="cdd", aggregation="quarterly"  # type: ignore[arg-type]
            )


# ----------------------------------------------------------------------
# compute_degree_days_at_bases (multi-base; new dict return type)
# ----------------------------------------------------------------------


class TestComputeDegreeDaysAtBases:
    def test_returns_dict_keyed_by_int_base(self) -> None:
        da = _constant_temp_da(70.0)
        out = compute_degree_days_at_bases(
            da, [60, 65, 70], indicator_type="cdd", aggregation="annual"
        )
        assert isinstance(out, dict)
        assert set(out.keys()) == {60, 65, 70}

    def test_each_value_is_dataarray_for_single_aggregation(self) -> None:
        da = _constant_temp_da(70.0)
        annual_out = compute_degree_days_at_bases(
            da, [65], indicator_type="cdd", aggregation="annual"
        )
        assert isinstance(annual_out[65], xr.DataArray)
        monthly_out = compute_degree_days_at_bases(
            da, [65], indicator_type="cdd", aggregation="monthly"
        )
        assert isinstance(monthly_out[65], xr.DataArray)
        assert "month" in monthly_out[65].dims

    def test_each_value_is_dataset_for_both_aggregation(self) -> None:
        da = _constant_temp_da(70.0)
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="both")
        assert isinstance(out[65], xr.Dataset)
        assert set(out[65].data_vars) == {"monthly", "annual"}

    def test_float_bases_round_to_nearest_int_key(self) -> None:
        da = _constant_temp_da(70.0)
        out = compute_degree_days_at_bases(
            da, [65.0, 65.5], indicator_type="cdd", aggregation="annual"
        )
        # 65.5 rounds to 66
        assert sorted(out.keys()) == [65, 66]

    def test_empty_bases_raises(self) -> None:
        da = _constant_temp_da(70.0)
        with pytest.raises(ValueError, match="at least one"):
            compute_degree_days_at_bases(da, [], indicator_type="cdd")


# ----------------------------------------------------------------------
# aggregate_to_percentiles
# ----------------------------------------------------------------------


class TestAggregateToPercentilesAnnual:
    def test_annual_only_input_emits_annual_rows_with_month_NA(self) -> None:
        da = _ensemble_da([60.0, 70.0, 80.0])
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="annual")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        assert (df["aggregation"] == "annual").all()
        assert df["month"].isna().all()
        # 1 base * 1 year * 3 percentiles = 3 rows
        assert len(df) == 3
        # Median across {0, 1825, 5475} = 1825
        median = df[df["percentile"] == 50.0]["value"].iloc[0]
        assert median == pytest.approx(1825.0)

    def test_default_percentiles_are_17_50_83(self) -> None:
        da = _ensemble_da([60.0, 70.0, 80.0])
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="annual")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        assert sorted(df["percentile"].unique().tolist()) == [17.0, 50.0, 83.0]

    def test_no_ensemble_dim_returns_value_at_each_percentile(self) -> None:
        da = _constant_temp_da(70.0)
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="annual")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        values = df["value"].unique()
        assert len(values) == 1
        assert values[0] == pytest.approx(5 * 365)

    def test_indicator_column_uses_indicator_type_and_base(self) -> None:
        da = _ensemble_da([70.0])
        out = compute_degree_days_at_bases(da, [65, 72], indicator_type="cdd", aggregation="annual")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        assert set(df["indicator"].unique()) == {"cdd_65f", "cdd_72f"}


class TestAggregateToPercentilesMonthly:
    def test_monthly_input_emits_one_row_per_month_per_year_per_pct(self) -> None:
        da = _ensemble_da([60.0, 70.0, 80.0])
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="monthly")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        # 1 base * 1 year * 12 months * 3 percentiles = 36 rows
        assert len(df) == 36
        assert (df["aggregation"] == "monthly").all()
        assert sorted(df["month"].unique().tolist()) == list(range(1, 13))

    def test_monthly_january_median_matches_constant_temp_arithmetic(self) -> None:
        # GCM values [60, 70, 80]; CDD-65 daily = [0, 5, 15] → Jan totals
        # = [0, 155, 465] → median 155
        da = _ensemble_da([60.0, 70.0, 80.0])
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="monthly")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        jan_median = df[(df["month"] == 1) & (df["percentile"] == 50.0)]["value"].iloc[0]
        assert jan_median == pytest.approx(155.0)


class TestAggregateToPercentilesBoth:
    def test_both_input_emits_monthly_and_annual_rows(self) -> None:
        da = _ensemble_da([60.0, 70.0, 80.0])
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="both")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        # 12 monthly + 1 annual = 13 buckets * 3 percentiles = 39 rows
        assert len(df) == 39
        assert set(df["aggregation"].unique()) == {"monthly", "annual"}
        # Annual rows have month = NA
        annual_rows = df[df["aggregation"] == "annual"]
        assert annual_rows["month"].isna().all()
        # Monthly rows have month in 1-12
        monthly_rows = df[df["aggregation"] == "monthly"]
        assert sorted(monthly_rows["month"].dropna().unique().tolist()) == list(range(1, 13))

    def test_annual_value_equals_sum_of_monthly_values_at_same_percentile(self) -> None:
        """Sanity: in long-format, the median annual value equals the
        sum of the per-month median values for each (indicator, year)
        block."""
        da = _ensemble_da([60.0, 70.0, 80.0])
        out = compute_degree_days_at_bases(da, [65], indicator_type="cdd", aggregation="both")
        df = aggregate_to_percentiles(out, indicator_type="cdd")
        annual_med = df[(df["aggregation"] == "annual") & (df["percentile"] == 50.0)]["value"].iloc[
            0
        ]
        monthly_med_sum = df[(df["aggregation"] == "monthly") & (df["percentile"] == 50.0)][
            "value"
        ].sum()
        # The percentile-of-sum equals the sum-of-percentiles only when
        # the per-GCM sums are co-monotonic across months — which they
        # are here (every GCM has constant temp so its monthly values
        # all share the same rank). So this identity holds in this
        # synthetic case.
        assert annual_med == pytest.approx(float(monthly_med_sum), rel=1e-6)


# ----------------------------------------------------------------------
# parse_degree_day_indicator_name
# ----------------------------------------------------------------------


class TestParseIndicatorName:
    def test_cdd_65f_parses(self) -> None:
        assert parse_degree_day_indicator_name("cdd_65f") == ("cdd", 65.0)

    def test_hdd_72f_parses(self) -> None:
        assert parse_degree_day_indicator_name("hdd_72f") == ("hdd", 72.0)

    def test_three_digit_base_parses(self) -> None:
        assert parse_degree_day_indicator_name("cdd_100f") == ("cdd", 100.0)

    @pytest.mark.parametrize(
        "name",
        [
            "cdd_65",
            "foo",
            "cdd_65fc",
            "CDD_65f",
            "cdd_-5f",
            "cdd_65.5f",
            "",
        ],
    )
    def test_non_matching_returns_none(self, name: str) -> None:
        assert parse_degree_day_indicator_name(name) is None


# ----------------------------------------------------------------------
# generate_base_range
# ----------------------------------------------------------------------


class TestGenerateBaseRange:
    def test_default_step_1(self) -> None:
        bases = generate_base_range(40, 80)
        assert len(bases) == 41
        assert bases[0] == 40
        assert bases[-1] == 80

    def test_custom_step_5(self) -> None:
        bases = generate_base_range(40, 80, 5)
        assert bases == [40, 45, 50, 55, 60, 65, 70, 75, 80]

    def test_min_geq_max_raises(self) -> None:
        with pytest.raises(ValueError, match="must be <"):
            generate_base_range(80, 40)
        with pytest.raises(ValueError, match="must be <"):
            generate_base_range(65, 65)

    def test_zero_or_negative_step_raises(self) -> None:
        with pytest.raises(ValueError, match="must be positive"):
            generate_base_range(40, 80, 0)
        with pytest.raises(ValueError, match="must be positive"):
            generate_base_range(40, 80, -1)

    def test_step_larger_than_range_returns_min_only(self) -> None:
        bases = generate_base_range(40, 80, 100)
        assert bases == [40]
