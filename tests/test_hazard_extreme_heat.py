"""Unit tests for the Extreme Heat reference hazard module."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.data_sources import registry as ds_registry
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.hazards._climate_utils import (
    annual_cdd,
    annual_count_above,
    annual_mean,
    count_consecutive_events,
    percentile_threshold,
    to_fahrenheit,
)
from cal_resilience.portfolio.schema import Facility

# 15 LOCA2-Hybrid GCMs used in California's 5th Assessment, alphabetised so
# the mock is deterministic across runs.
LOCA2_GCMS = (
    "ACCESS-CM2",
    "ACCESS-ESM1-5",
    "CanESM5",
    "CNRM-ESM2-1",
    "EC-Earth3",
    "EC-Earth3-Veg",
    "FGOALS-g3",
    "GFDL-ESM4",
    "HadGEM3-GC31-LL",
    "INM-CM4-8",
    "INM-CM5-0",
    "IPSL-CM6A-LR",
    "MIROC6",
    "MPI-ESM1-2-HR",
    "MRI-ESM2-0",
)


# --------------------------------------------------------------------------- #
# Fixtures & helpers
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _fresh_registries() -> Generator[None, None, None]:
    """Snapshot and restore both registries so test ordering is stable."""
    saved_h = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    saved_d_cls = dict(ds_registry._REGISTRY)  # type: ignore[attr-defined]
    saved_d_inst = dict(ds_registry._INSTANCES)  # type: ignore[attr-defined]
    yield
    hazard_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.update(saved_h)  # type: ignore[attr-defined]
    ds_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    ds_registry._REGISTRY.update(saved_d_cls)  # type: ignore[attr-defined]
    ds_registry._INSTANCES.clear()  # type: ignore[attr-defined]
    ds_registry._INSTANCES.update(saved_d_inst)  # type: ignore[attr-defined]


@pytest.fixture()
def cfg() -> AppConfig:
    return load_config()


@pytest.fixture()
def sacramento_facility() -> Facility:
    return Facility(
        bldg_id="SAC-001",
        bldg_name="Downtown Sacramento Building",
        address="100 First St",
        city="Sacramento",
        county="Sacramento",
        zip_code="95814",
        property_type="Courthouse",
        latitude=38.58,
        longitude=-121.49,
    )


def _synthetic_tasmax_ensemble(
    start_year: int,
    end_year: int,
    *,
    member_means_f: list[float],
    seasonal_amp_f: float = 20.0,
    noise_f: float = 2.0,
    seed: int = 0,
) -> xr.DataArray:
    """Synthetic daily tasmax with a multi-member ensemble.

    Returns a DataArray with dimensions ``(time, simulation, y, x)``.
    ``member_means_f[i]`` is the annual-mean daily-max for GCM i. The
    ``simulation`` coordinate carries the GCM labels from ``LOCA2_GCMS``
    truncated to match the number of members.
    """
    times = pd.date_range(
        start=f"{start_year}-01-01",
        end=f"{end_year}-12-31",
        freq="D",
    )
    n = len(times)
    day_of_year = (times.dayofyear - 1).values
    seasonal = seasonal_amp_f * np.cos(2 * np.pi * (day_of_year - 200) / 365.25)

    rng = np.random.default_rng(seed)
    members = []
    for mean_f in member_means_f:
        daily_f = mean_f + seasonal + rng.normal(0, noise_f, size=n)
        daily_k = (daily_f - 32.0) * 5.0 / 9.0 + 273.15
        members.append(daily_k)
    data = np.stack(members, axis=1).reshape(n, len(members), 1, 1)

    labels = list(LOCA2_GCMS[: len(member_means_f)])
    return xr.DataArray(
        data,
        dims=["time", "simulation", "y", "x"],
        coords={
            "time": times,
            "simulation": labels,
            "y": [38.58],
            "x": [-121.49],
        },
        attrs={"units": "K"},
    )


def _synthetic_tasmax(
    start_year: int,
    end_year: int,
    *,
    mean_f: float,
    seasonal_amp_f: float = 20.0,
    noise_f: float = 2.0,
    seed: int = 0,
) -> xr.DataArray:
    """Single-member synthetic tasmax (kept for the climate-util tests)."""
    return _synthetic_tasmax_ensemble(
        start_year,
        end_year,
        member_means_f=[mean_f],
        seasonal_amp_f=seasonal_amp_f,
        noise_f=noise_f,
        seed=seed,
    )


# --------------------------------------------------------------------------- #
# Climate utility tests
# --------------------------------------------------------------------------- #
class TestClimateUtils:
    def test_to_fahrenheit_from_kelvin(self) -> None:
        da = xr.DataArray([273.15, 300.0], attrs={"units": "K"})
        out = to_fahrenheit(da)
        assert float(out[0]) == pytest.approx(32.0, abs=1e-6)
        assert float(out[1]) == pytest.approx(80.33, abs=0.05)

    def test_to_fahrenheit_from_celsius(self) -> None:
        da = xr.DataArray([0.0, 100.0], attrs={"units": "degC"})
        out = to_fahrenheit(da)
        assert float(out[0]) == pytest.approx(32.0)
        assert float(out[1]) == pytest.approx(212.0)

    def test_annual_mean_and_count(self) -> None:
        da = _synthetic_tasmax(2000, 2001, mean_f=75.0, seasonal_amp_f=0.0, noise_f=0.0)
        da_f = to_fahrenheit(da.squeeze(["simulation", "y", "x"], drop=True))
        mean_series = annual_mean(da_f)
        assert mean_series.sel(year=2000).item() == pytest.approx(75.0, abs=0.1)

        count = annual_count_above(da_f, 74.0)
        assert int(count.sel(year=2000).item()) > 200

    def test_cdd_simple(self) -> None:
        # a flat 75°F daily mean for 365 days → CDD base 65 = 10 * 365 = 3650
        da = _synthetic_tasmax(2001, 2001, mean_f=75.0, seasonal_amp_f=0.0, noise_f=0.0)
        da_f = to_fahrenheit(da.squeeze(["simulation", "y", "x"], drop=True))
        cdd = annual_cdd(da_f, base_f=65.0)
        assert cdd.sel(year=2001).item() == pytest.approx(3650.0, rel=1e-3)

    def test_cdd_all_nan_year_returns_nan_not_zero(self) -> None:
        """Regression for 2026-05-04: an all-NaN data-gap year must
        propagate as NaN, not silently sum to 0.

        Pre-fix, ``annual_cdd`` used xarray's default ``skipna=True``
        without ``min_count=1``, so a year with zero valid values
        returned 0 — indistinguishable from a real-world "0 cooling
        degree days" reading. This drove the run-007a 4-facility
        HDD-baseline-zero anomaly because edge-of-domain Cal-Adapt
        cells were failing into all-NaN at the data layer (separate
        timestamp-floor bug also fixed in this round).
        """
        from cal_resilience.hazards._climate_utils import annual_cdd as ann_cdd
        from cal_resilience.hazards._climate_utils import annual_hdd as ann_hdd

        times = pd.date_range("2001-01-01", "2002-12-31", freq="D")
        # Year 1: real data (75°F flat). Year 2: all NaN.
        values = np.full(len(times), 75.0)
        is_year_2 = times.year == 2002
        values[is_year_2] = np.nan
        da_f = xr.DataArray(values, dims=["time"], coords={"time": times})

        cdd = ann_cdd(da_f, base_f=65.0)
        assert cdd.sel(year=2001).item() == pytest.approx(3650.0, rel=1e-3)
        # 2002 is fully NaN — must propagate as NaN, not 0.
        assert np.isnan(cdd.sel(year=2002).item())

        # Symmetric assertion for HDD on a flat-cold series.
        cold = np.full(len(times), 50.0)
        cold[is_year_2] = np.nan
        cold_da = xr.DataArray(cold, dims=["time"], coords={"time": times})
        hdd = ann_hdd(cold_da, base_f=65.0)
        # Year 1: 365 days * (65 - 50) = 5475
        assert hdd.sel(year=2001).item() == pytest.approx(5475.0, rel=1e-3)
        assert np.isnan(hdd.sel(year=2002).item())

    def test_percentile_threshold(self) -> None:
        da = xr.DataArray(np.arange(100.0))
        # 98th percentile of 0..99 (linear interpolation default) is 97.02
        assert percentile_threshold(da, 98.0) == pytest.approx(97.02, abs=0.5)

    def test_count_consecutive_events(self) -> None:
        values = np.array([0, 0, 5, 5, 5, 5, 0, 0, 5, 5], dtype=float)
        times = pd.date_range("2001-01-01", periods=10, freq="D")
        da = xr.DataArray(values, dims=["time"], coords={"time": times})
        count = count_consecutive_events(da, threshold=0, min_length=3)
        assert count.sel(year=2001).item() == 1

    def test_count_consecutive_events_two_events(self) -> None:
        values = np.array([5] * 4 + [0] + [5] * 3 + [0] + [5] * 2, dtype=float)
        times = pd.date_range("2001-01-01", periods=len(values), freq="D")
        da = xr.DataArray(values, dims=["time"], coords={"time": times})
        assert count_consecutive_events(da, 0, 3).sel(year=2001).item() == 2


# --------------------------------------------------------------------------- #
# End-to-end hazard test (mocked CalAdaptSource with full 15-member ensemble)
# --------------------------------------------------------------------------- #
#: Daily maximum minus daily minimum in the mock, °F.
DIURNAL_RANGE_F = 24.0


class _MockCalAdapt:
    """Stand-in for CalAdaptSource that returns a multi-member ensemble.

    Constructor takes two member-mean lists — one for the historical
    baseline horizon, one for every other horizon. The list length drives
    the ensemble size.
    """

    name = "cal_adapt"
    source_metadata_key = "cal_adapt_analytics_engine"

    def __init__(
        self,
        baseline_member_means_f: list[float],
        future_member_means_f: list[float],
    ) -> None:
        self._baseline = baseline_member_means_f
        self._future = future_member_means_f

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def fetch_point_cached(
        self,
        *,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> xr.DataArray:
        members = self._baseline if scenario == "historical" else self._future
        # The daily minimum is the daily maximum's series (same seed, so the
        # same noise) DIURNAL_RANGE_F lower.
        offset_f = {"tasmax": 0.0, "tasmin": -DIURNAL_RANGE_F}[variable]
        return _synthetic_tasmax_ensemble(
            start_year, end_year, member_means_f=[m + offset_f for m in members]
        )


def _register_extreme_heat() -> None:
    from cal_resilience.hazards import extreme_heat as heat_mod

    hazard_registry.clear()
    hazard_registry.register("extreme_heat")(heat_mod.ExtremeHeatHazard)


def _build_hazard(cfg: AppConfig, mock_source: _MockCalAdapt):
    from cal_resilience.hazards import extreme_heat as heat_mod

    _register_extreme_heat()
    with patch.object(heat_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("extreme_heat", cfg)


class TestExtremeHeatHazard:
    def test_robust_agreement_for_tight_ensemble(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        # All 15 members cluster tightly around 95 °F → every GCM sees
        # the future as `high`. Agreement should be `robust`.
        baseline = [75.0] * 15
        future = [94.0 + 0.2 * i for i in range(15)]  # 94.0 ... 96.8
        hazard = _build_hazard(cfg, _MockCalAdapt(baseline, future))

        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        service_id = result.indicator_results[-1].horizon_id

        assert result.service_life_score == "high"
        assert result.service_life_score_p17 == "high"
        assert result.service_life_score_p83 == "high"
        assert result.ensemble_agreement[service_id] == "robust"

    def test_disagreement_when_members_straddle_categories(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        # Bimodal ensemble: half the members stay cool (CDD and days-above-EHT
        # both land `low`), half run hot (everything `high`). The worst-per-
        # GCM category splits and the agreement flag drops below `robust`.
        baseline = [70.0] * 15
        future = [55.0] * 7 + [95.0] * 8
        hazard = _build_hazard(cfg, _MockCalAdapt(baseline, future))

        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        service_id = result.indicator_results[-1].horizon_id

        assert result.ensemble_agreement[service_id] in {"likely", "contested"}
        # The spread should produce different p17 and p83 categories for at
        # least one indicator.
        assert any(
            ir.p17 is not None and ir.p83 is not None and self._classify_days(cfg, ir)
            for ir in result.indicator_results
            if ir.horizon_id == service_id
        )

    @staticmethod
    def _classify_days(cfg: AppConfig, ir) -> bool:
        """True iff the indicator's p17 and p83 classify into different categories."""
        if ir.p17 is None or ir.p83 is None:
            return False
        t = cfg.thresholds.get("extreme_heat", ir.indicator_name)
        if t is None:
            return False
        return t.classify(ir.p17) != t.classify(ir.p83)

    def test_ensemble_fields_populated(self, cfg: AppConfig, sacramento_facility: Facility) -> None:
        baseline = [75.0] * 15
        future = [90.0 + 0.3 * i for i in range(15)]
        hazard = _build_hazard(cfg, _MockCalAdapt(baseline, future))

        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        ir = next(
            i
            for i in result.indicator_results
            if i.indicator_name == "days_above_threshold"
            and i.horizon_id == result.indicator_results[-1].horizon_id
        )
        assert ir.ensemble is not None
        assert ir.ensemble_size == 15
        assert ir.p17 is not None and ir.p50 is not None and ir.p83 is not None
        assert ir.gcm_labels is not None
        assert len(ir.gcm_labels) == 15

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_hazard(cfg, _MockCalAdapt([75.0] * 15, [85.0] * 15))
        facility = Facility(
            bldg_id="NOGEO",
            bldg_name="no coords",
            address="N/A",
            city="Nowhere",
            county="Nowhere",
        )
        with pytest.raises(ValueError):
            hazard.assess(facility, cfg.default_horizon_specs())

    def test_baseline_score_at_or_below_service_life(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_hazard(cfg, _MockCalAdapt([70.0] * 15, [95.0] * 15))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        order = {"NA": 0, "low": 1, "medium": 2, "high": 3}
        assert order[result.service_life_score] >= order[result.current_score]

    def test_absolute_hot_day_indicators_are_present(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """``days_above_95f`` and ``days_above_100f`` must appear per horizon."""
        hazard = _build_hazard(cfg, _MockCalAdapt([70.0] * 15, [100.0] * 15))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        by_horizon: dict[str, set[str]] = {}
        for ir in result.indicator_results:
            by_horizon.setdefault(ir.horizon_id, set()).add(ir.indicator_name)
        for horizon_id, names in by_horizon.items():
            assert "days_above_95f" in names, f"{horizon_id} missing days_above_95f"
            assert "days_above_100f" in names, f"{horizon_id} missing days_above_100f"

    def test_absolute_threshold_counts_move_with_future_mean(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """A hotter future ensemble must produce more days over 95 °F."""
        hazard = _build_hazard(cfg, _MockCalAdapt([70.0] * 15, [100.0] * 15))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())

        def _days_above_95(horizon_id: str) -> float:
            ir = next(
                i
                for i in result.indicator_results
                if i.indicator_name == "days_above_95f" and i.horizon_id == horizon_id
            )
            return float(ir.p50)

        baseline_id = result.indicator_results[0].horizon_id
        service_id = result.indicator_results[-1].horizon_id
        assert _days_above_95(service_id) > _days_above_95(baseline_id)

    def test_absolute_indicator_diverges_from_location_relative(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """A cool site with large warming still scores low on absolute heat.

        Anchoring point for the Tahoe-style case in prototype run 001.
        Compare a cool-climate future (``mean`` 65 °F → summer peaks near
        85 °F) with a hot future (``mean`` 100 °F → summer peaks near
        120 °F). The cool run must have strictly fewer days above 100 °F
        than the hot run — that is the invariant that motivates the
        absolute indicator.
        """

        def _p50_days_above_100(future_member_means_f: list[float]) -> float:
            hazard = _build_hazard(cfg, _MockCalAdapt([55.0] * 15, future_member_means_f))
            result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
            service_id = result.indicator_results[-1].horizon_id
            ir = next(
                i
                for i in result.indicator_results
                if i.indicator_name == "days_above_100f" and i.horizon_id == service_id
            )
            return float(ir.p50)

        cool_future = _p50_days_above_100([65.0] * 15)
        hot_future = _p50_days_above_100([100.0] * 15)
        assert cool_future < hot_future
        # And the cool future must land in ``low`` by the current band —
        # exactly the distinction that the location-relative indicator
        # cannot make on its own.
        t = cfg.thresholds.get("extreme_heat", "days_above_100f")
        assert t is not None
        assert t.classify(cool_future) == "low"


class TestCoolingDegreeDaysUseTheDailyMean:
    """``docs/methods/degree_days.md``: CDD is counted on (tasmin + tasmax) / 2.

    Through statewide-run-018 it was counted on the daily maximum, which reads
    about three times the convention.
    """

    def _result(self, cfg: AppConfig, facility: Facility, mean_max_f: float):
        from cal_resilience.hazards import extreme_heat as heat_mod

        class _Flat(_MockCalAdapt):
            def fetch_point_cached(self, *, variable, start_year, end_year, **_):
                offset_f = {"tasmax": 0.0, "tasmin": -DIURNAL_RANGE_F}[variable]
                return _synthetic_tasmax_ensemble(
                    start_year,
                    end_year,
                    member_means_f=[mean_max_f + offset_f] * 3,
                    seasonal_amp_f=0.0,
                    noise_f=0.0,
                )

        _register_extreme_heat()
        with patch.object(heat_mod, "get_source", return_value=_Flat([], [])):
            return hazard_registry.get("extreme_heat", cfg).assess(
                facility, cfg.default_horizon_specs()
            )

    def test_the_value_is_the_daily_mean_excess(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        # Flat 89 °F maximum and 65 °F minimum: a 77 °F daily mean, 12 degree
        # days a day. On the daily maximum it would be 24 a day.
        result = self._result(cfg, sacramento_facility, 89.0)
        cdd = [ir for ir in result.indicator_results if ir.indicator_name == "cdd_65f"]
        assert len(cdd) == 3
        for ir in cdd:
            assert ir.p50 == pytest.approx(12.0 * 365.25, rel=2e-3)

    def test_a_day_with_a_hot_maximum_and_a_cool_mean_counts_nothing(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        # 75 °F maximum, 51 °F minimum: the mean is 63 °F, under the base.
        result = self._result(cfg, sacramento_facility, 75.0)
        for ir in result.indicator_results:
            if ir.indicator_name == "cdd_65f":
                assert ir.p50 == pytest.approx(0.0, abs=1e-6)

    def test_each_indicator_records_the_variable_it_was_computed_from(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        result = self._result(cfg, sacramento_facility, 89.0)
        seen = {
            ir.indicator_name: ir.source_metadata["variable"] for ir in result.indicator_results
        }
        assert seen.pop("cdd_65f") == "tmean=(tasmin+tasmax)/2"
        assert set(seen.values()) == {"tasmax"} and len(seen) == 5

    def test_the_daily_minimum_is_fetched_for_every_horizon(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        from cal_resilience.hazards import extreme_heat as heat_mod

        calls: list[tuple[str, int]] = []

        class _Recording(_MockCalAdapt):
            def fetch_point_cached(self, *, variable, start_year, **kw):
                calls.append((variable, start_year))
                return super().fetch_point_cached(variable=variable, start_year=start_year, **kw)

        _register_extreme_heat()
        with patch.object(heat_mod, "get_source", return_value=_Recording([75.0] * 3, [80.0] * 3)):
            hazard_registry.get("extreme_heat", cfg).assess(
                sacramento_facility, cfg.default_horizon_specs()
            )
        horizons = cfg.default_horizon_specs()
        assert sorted(calls) == sorted(
            (v, h.start_year) for h in horizons for v in ("tasmax", "tasmin")
        )

    def test_runs_that_differ_between_the_two_variables_are_refused(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """Aligned silently, the daily mean would keep only the shared runs
        and the result would carry labels for runs it has no value for."""
        from cal_resilience.hazards import extreme_heat as heat_mod

        class _FewerMinimumRuns(_MockCalAdapt):
            def fetch_point_cached(self, *, variable, start_year, end_year, **_):
                n = 3 if variable == "tasmax" else 2
                return _synthetic_tasmax_ensemble(start_year, end_year, member_means_f=[80.0] * n)

        _register_extreme_heat()
        with patch.object(heat_mod, "get_source", return_value=_FewerMinimumRuns([], [])):
            hazard = hazard_registry.get("extreme_heat", cfg)
            with pytest.raises(ValueError, match="same days, runs and cells"):
                hazard.assess(sacramento_facility, cfg.default_horizon_specs())


class TestLeedRowWithEnsemble:
    def test_leed_row_includes_ensemble_columns(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        from cal_resilience.scoring.leed_v5 import (
            ENSEMBLE_COLUMN_KEYS,
            assess_to_leed_row,
        )

        hazard = _build_hazard(cfg, _MockCalAdapt([75.0] * 15, [94.0 + 0.2 * i for i in range(15)]))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        rows = assess_to_leed_row(sacramento_facility, [result])
        row = rows["extreme_heat"]
        for key in ENSEMBLE_COLUMN_KEYS:
            assert key in row
        assert row["ensemble_range"].startswith("[")
        assert row["ensemble_agreement"] in {"robust", "likely", "contested", "na"}


# ---------------------------------------------------------------------------
# _pick_baseline — hardening: EHT must anchor to a historical baseline
# (issue #37: silent fallback to horizons[0] mis-anchored the threshold)
# ---------------------------------------------------------------------------


def _horizon(hid: str, scenario: str, start: int, end: int):
    from cal_resilience.config import HorizonDefinition

    return HorizonDefinition(id=hid, label=hid, start_year=start, end_year=end, scenario=scenario)


def test_pick_baseline_returns_historical_when_present():
    from cal_resilience.hazards.extreme_heat import ExtremeHeatHazard

    horizons = [
        _horizon("mid_century", "ssp3-7.0", 2031, 2060),
        _horizon("baseline", "historical", 1961, 1990),
        _horizon("end_century", "ssp3-7.0", 2070, 2099),
    ]
    assert ExtremeHeatHazard._pick_baseline(horizons).scenario == "historical"


def test_pick_baseline_raises_without_historical():
    from cal_resilience.hazards.extreme_heat import ExtremeHeatHazard

    horizons = [
        _horizon("mid_century", "ssp3-7.0", 2031, 2060),
        _horizon("end_century", "ssp3-7.0", 2070, 2099),
    ]
    with pytest.raises(ValueError, match="requires a historical baseline"):
        ExtremeHeatHazard._pick_baseline(horizons)
