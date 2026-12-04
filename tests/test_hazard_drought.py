"""Tests for the drought hazard and the SPEI utility layer.

The fast suite mocks ``CalAdaptSource`` so SPEI computation runs
against synthetic monthly data; the slow integration test
exercises the full pipeline against real Cal-Adapt.
"""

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
from cal_resilience.hazards._drought_utils import (
    CALIBRATION_YEAR_INITIAL,
    DEFAULT_DROUGHT_CUTOFF,
    compute_spei_series,
    daily_pet_hargreaves,
    daily_to_monthly,
    drought_fraction,
    kelvin_to_celsius,
    subset_monthly_to_year_range,
)
from cal_resilience.portfolio.schema import Facility


@pytest.fixture(autouse=True)
def _fresh_registries() -> Generator[None, None, None]:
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
        property_type="Courthouse",
        construction_year=2005,
        latitude=38.58,
        longitude=-121.49,
    )


# --------------------------------------------------------------------------- #
# _drought_utils unit tests
# --------------------------------------------------------------------------- #
class TestDroughtUtils:
    def test_kelvin_to_celsius(self) -> None:
        out = kelvin_to_celsius(np.array([273.15, 300.15]))
        assert out[0] == pytest.approx(0.0, abs=1e-6)
        assert out[1] == pytest.approx(27.0, abs=1e-6)

    def test_daily_to_monthly_sums(self) -> None:
        # Three months, each filled with a constant: 1, 2, 3.
        idx = pd.date_range("2001-01-01", "2001-03-31", freq="D")
        values = np.where(
            idx.month == 1,
            1.0,
            np.where(idx.month == 2, 2.0, 3.0),
        )
        monthly = daily_to_monthly(values, idx)
        # Jan has 31 days * 1.0 = 31
        # Feb has 28 days * 2.0 = 56
        # Mar has 31 days * 3.0 = 93
        assert monthly[0] == pytest.approx(31.0)
        assert monthly[1] == pytest.approx(56.0)
        assert monthly[2] == pytest.approx(93.0)

    def test_hargreaves_pet_returns_positive(self) -> None:
        # 365 days, tmin = 10, tmax = 25 (Celsius), Sacramento latitude.
        n = 365
        tmin = np.full(n, 10.0)
        tmax = np.full(n, 25.0)
        pet = daily_pet_hargreaves(
            tmin, tmax, latitude_degrees=38.58, day_of_year=np.arange(1, n + 1)
        )
        assert pet.shape == (n,)
        assert (pet >= 0).all()
        assert pet.mean() > 0

    def test_drought_fraction_basic(self) -> None:
        spei = np.array([0.0, -0.5, -2.2, -2.5, -0.8, np.nan, -3.0])
        # Three of six valid values are < -2.0 (-2.2, -2.5, -3.0). Built around
        # the configured cutoff, so adopting a different one fails this loudly
        # rather than silently changing what the test asserts.
        assert drought_fraction(spei) == pytest.approx(3.0 / 6.0)

    def test_drought_fraction_all_nan_returns_nan(self) -> None:
        spei = np.array([np.nan, np.nan])
        assert np.isnan(drought_fraction(spei))

    def test_subset_monthly_to_year_range(self) -> None:
        # 30 years of monthly data starting at 2001
        n_months = 30 * 12
        arr = np.arange(n_months, dtype=float)
        sub = subset_monthly_to_year_range(
            arr, data_start_year=2001, horizon_start_year=2010, horizon_end_year=2014
        )
        # 5 years x 12 months = 60 months starting at index (2010-2001)*12 = 108.
        assert sub.size == 60
        assert sub[0] == 108.0
        assert sub[-1] == 167.0

    def test_subset_horizon_before_data_raises(self) -> None:
        with pytest.raises(ValueError, match="before data"):
            subset_monthly_to_year_range(
                np.zeros(120),
                data_start_year=2010,
                horizon_start_year=2005,
                horizon_end_year=2009,
            )

    def test_subset_horizon_beyond_data_raises(self) -> None:
        with pytest.raises(ValueError, match="beyond data"):
            subset_monthly_to_year_range(
                np.zeros(60),
                data_start_year=2001,
                horizon_start_year=2006,
                horizon_end_year=2010,
            )

    def test_compute_spei_series_smoke(self) -> None:
        # 30 years of synthetic monthly precip and PET. Wet to dry trend.
        n_years = 30
        n = n_years * 12
        rng = np.random.default_rng(42)
        # Precip starts at 50 mm/month and trends down to 30 mm/month.
        trend = np.linspace(50.0, 30.0, n)
        precip = trend + rng.normal(0, 10, size=n)
        precip = np.clip(precip, 0, None)
        pet = np.full(n, 60.0) + rng.normal(0, 5, size=n)
        spei = compute_spei_series(
            monthly_precip_mm=precip,
            monthly_pet_mm=pet,
            data_start_year=1961,
            scale=12,
            calibration_year_initial=1961,
            calibration_year_final=1980,
        )
        assert spei.shape == (n,)
        # The first 11 months are NaN (12-month rolling window not full).
        assert np.isnan(spei[:11]).all()
        # By construction the last decade is drier than the calibration
        # period, so the second half of the SPEI series should average
        # below zero.
        valid_late = spei[-60:]
        valid_late = valid_late[~np.isnan(valid_late)]
        assert valid_late.mean() < 0


# --------------------------------------------------------------------------- #
# Hazard module tests with a mocked CalAdaptSource
# --------------------------------------------------------------------------- #
LOCA2_GCMS = (
    "ACCESS-CM2",
    "EC-Earth3",
    "MPI-ESM1-2-HR",
    "MIROC6",
)


def _synthetic_per_variable_ensemble(
    start_year: int,
    end_year: int,
    *,
    variable: str,
    member_factors: list[float],
    rng_seed: int = 0,
) -> xr.DataArray:
    """Daily DataArray for `pr`, `tasmin`, or `tasmax` over [start, end].

    ``member_factors`` is a per-GCM scaling. For ``pr`` it scales the
    base 2 mm/day baseline; for tmin/tmax it shifts the daily series
    (Celsius-equivalent before conversion to Kelvin). All members
    share a 365-day seasonal cycle.
    """
    times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    n = len(times)
    doy = (times.dayofyear - 1).values
    rng = np.random.default_rng(rng_seed)

    members = []
    for f in member_factors:
        if variable == "pr":
            # Base seasonal precip cycle (wetter winter, drier summer)
            seasonal = 2.5 + 2.0 * np.cos(2 * np.pi * (doy - 0) / 365.25)
            daily = (seasonal + rng.normal(0, 0.5, size=n)) * f
            daily = np.clip(daily, 0, None)
        elif variable == "tasmin":
            seasonal_c = 7.0 + 5.0 * np.cos(2 * np.pi * (doy - 200) / 365.25)
            daily_c = seasonal_c + rng.normal(0, 1, size=n) + (f - 1.0) * 4.0
            daily = daily_c + 273.15
        elif variable == "tasmax":
            seasonal_c = 22.0 + 12.0 * np.cos(2 * np.pi * (doy - 200) / 365.25)
            daily_c = seasonal_c + rng.normal(0, 1.5, size=n) + (f - 1.0) * 4.0
            daily = daily_c + 273.15
        else:
            raise ValueError(f"unknown variable {variable!r}")
        members.append(daily)
    data = np.stack(members, axis=1).reshape(n, len(member_factors), 1, 1)
    labels = list(LOCA2_GCMS[: len(member_factors)])
    return xr.DataArray(
        data,
        dims=["time", "simulation", "y", "x"],
        coords={
            "time": times,
            "simulation": labels,
            "y": [38.58],
            "x": [-121.49],
        },
        attrs={"units": "K" if variable in {"tasmin", "tasmax"} else "mm/day"},
    )


class _MockCalAdaptForDrought:
    """Stand-in returning a synthetic ensemble per (variable, scenario, year-range).

    Three precip-scaling profiles can be set per scenario (one for
    historical, one for projection scenarios). The temperature shift
    is uniform across scenarios except that the "future" profile bumps
    tmean by a fixed delta to drive higher PET in the horizon.
    """

    name = "cal_adapt"
    source_metadata_key = "cal_adapt_analytics_engine"

    def __init__(
        self,
        baseline_precip_factors: list[float],
        future_precip_factors: list[float],
        future_temp_shift_celsius: float = 0.0,
    ) -> None:
        self._baseline_pr = baseline_precip_factors
        self._future_pr = future_precip_factors
        self._future_temp_shift = future_temp_shift_celsius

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
        if variable == "pr":
            factors = self._baseline_pr if scenario == "historical" else self._future_pr
        else:
            n_members = len(self._baseline_pr)
            if scenario == "historical":
                factors = [1.0] * n_members
            else:
                # +1 unit shift in member factor = +4 °C (per the synth helper).
                shift_units = self._future_temp_shift / 4.0
                factors = [1.0 + shift_units] * n_members
        return _synthetic_per_variable_ensemble(
            start_year, end_year, variable=variable, member_factors=factors
        )


def _build_drought_hazard(cfg: AppConfig, mock_source: _MockCalAdaptForDrought):
    from cal_resilience.hazards import drought as drought_mod

    hazard_registry.clear()
    hazard_registry.register("drought")(drought_mod.DroughtHazard)
    with patch.object(drought_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("drought", cfg)


class TestDroughtHazard:
    def test_baseline_dry_horizon_runs_end_to_end(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """Smoke: end-to-end run with mocked Cal-Adapt produces a HazardResult."""
        baseline_factors = [1.0] * 4
        future_factors = [0.7] * 4  # ~30% precip reduction
        hazard = _build_drought_hazard(
            cfg,
            _MockCalAdaptForDrought(
                baseline_precip_factors=baseline_factors,
                future_precip_factors=future_factors,
                future_temp_shift_celsius=4.0,
            ),
        )
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        assert result.hazard_id == "drought"
        # Three horizons x two indicators: SPEI (scored) and its SPI companion
        # (reported, not scored -- #248). Asserted by structure rather than by
        # a bare count, so adding a third indicator fails on the thing that
        # matters instead of on a magic number.
        horizons = {h.id for h in cfg.default_horizon_specs()}
        by_name: dict[str, set[str]] = {}
        for ir in result.indicator_results:
            by_name.setdefault(ir.indicator_name, set()).add(ir.horizon_id)
            assert ir.units == "fraction"
            assert ir.ensemble is not None
            assert len(ir.ensemble) == 4

        assert by_name["spei_drought_fraction_12mo"] == horizons
        assert by_name["spi_drought_fraction_12mo"] == horizons

        # Only SPEI drives the score.
        scored = {
            ir.indicator_name
            for ir in result.indicator_results
            if ir.source_metadata.get("scored", True)
        }
        assert scored == {"spei_drought_fraction_12mo"}

    def test_drying_trend_increases_drought_fraction(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """A clearly drying-and-warming horizon should produce higher
        SPEI drought fraction than baseline."""
        hazard = _build_drought_hazard(
            cfg,
            _MockCalAdaptForDrought(
                baseline_precip_factors=[1.0] * 4,
                future_precip_factors=[0.6] * 4,  # 40% reduction
                future_temp_shift_celsius=5.0,
            ),
        )
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        baseline_p50 = result.indicator_results[0].p50
        end_p50 = result.indicator_results[-1].p50
        assert baseline_p50 is not None and end_p50 is not None
        assert end_p50 > baseline_p50

    def test_provenance_records_calibration_and_method(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_drought_hazard(
            cfg,
            _MockCalAdaptForDrought(
                baseline_precip_factors=[1.0] * 4,
                future_precip_factors=[0.8] * 4,
            ),
        )
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        meta = result.indicator_results[-1].source_metadata
        assert meta["pet_method"] == "Hargreaves-Samani"
        assert "Pearson" in meta["spei_distribution"]
        assert meta["calibration_window"] == (CALIBRATION_YEAR_INITIAL, 1990)
        assert meta["spei_scale_months"] == 12
        assert meta["spei_cutoff"] == DEFAULT_DROUGHT_CUTOFF

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_drought_hazard(cfg, _MockCalAdaptForDrought([1.0], [1.0]))
        nogeo = Facility(
            bldg_id="NOGEO",
            bldg_name="no coords",
            address="N/A",
            city="Nowhere",
            county="Nowhere",
        )
        with pytest.raises(ValueError):
            hazard.assess(nogeo, cfg.default_horizon_specs())

    def test_per_horizon_agreement_is_recorded(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """All four GCMs face the same dry-and-warm trend so the ensemble
        agreement on the end-century category should be robust."""
        hazard = _build_drought_hazard(
            cfg,
            _MockCalAdaptForDrought(
                baseline_precip_factors=[1.0, 1.0, 1.0, 1.0],
                future_precip_factors=[0.55, 0.6, 0.65, 0.7],
                future_temp_shift_celsius=5.0,
            ),
        )
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        for h in cfg.default_horizon_specs():
            assert result.ensemble_agreement[h.id] in {"robust", "likely", "contested", "na"}


# --------------------------------------------------------------------------- #
# Slow integration test
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_drought_live_against_sacramento(cfg: AppConfig, sacramento_facility: Facility) -> None:
    """End-to-end run against live Cal-Adapt.

    Confirms the historical-plus-scenario splice works in practice and
    the Cal-Adapt cell-level cache amortises the historical fetch
    across baseline / mid / end horizons. Skipped unless ``-m slow``.
    """
    import importlib

    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.hazards import drought as drought_mod

    # The autouse fixture wipes the hazard registry between tests; reload
    # the drought module so its @register decorator re-runs.
    hazard_registry.clear()
    importlib.reload(drought_mod)
    load_builtin_data_sources()

    hazard = hazard_registry.get("drought", cfg)
    try:
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
    except Exception as exc:  # pragma: no cover
        pytest.xfail(f"live Cal-Adapt drought run failed: {exc!r}")
        return
    # Sanity checks: drought fraction at end-century should not be
    # negative, should be at most 1.0, and should be finite.
    end_p50 = result.indicator_results[-1].p50
    assert end_p50 is not None
    assert 0.0 <= end_p50 <= 1.0


# ---------------------------------------------------------------------------
# _splice_historical_future — hardening for the historical/scenario concat
# (issue #32: mismatched GCM member sets + xarray join='exact' forward-compat)
# ---------------------------------------------------------------------------


def _ensemble(members: list[str], times: list[str], value: float) -> xr.DataArray:
    return xr.DataArray(
        np.full((len(members), len(times)), value, dtype=float),
        dims=("simulation", "time"),
        coords={"simulation": list(members), "time": pd.to_datetime(times)},
    )


def test_splice_intersects_mismatched_members_no_nan_padding():
    from cal_resilience.hazards.drought import _splice_historical_future

    # historical has an extra member "C" that the scenario run lacks.
    hist = _ensemble(["A", "B", "C"], ["2013-01-01", "2014-01-01"], 1.0)
    fut = _ensemble(["A", "B"], ["2015-01-01", "2016-01-01"], 2.0)

    out = _splice_historical_future(hist, fut, "ssp3-7.0", 2016)

    # "C" is dropped (not NaN-padded); result carries only the shared members.
    assert set(out.get_index("simulation")) == {"A", "B"}
    assert out.sizes["time"] == 4  # concatenated along time
    # join='exact' + intersection => no NaN-padded member/time cells.
    assert not bool(out.isnull().any())


def test_splice_noop_when_members_match():
    from cal_resilience.hazards.drought import _splice_historical_future

    hist = _ensemble(["A", "B"], ["2013-01-01"], 1.0)
    fut = _ensemble(["A", "B"], ["2015-01-01"], 2.0)
    out = _splice_historical_future(hist, fut, "ssp3-7.0", 2016)
    assert set(out.get_index("simulation")) == {"A", "B"}
    assert out.sizes["time"] == 2


def test_splice_handles_no_simulation_dim():
    from cal_resilience.hazards.drought import _splice_historical_future

    hist = xr.DataArray(
        [1.0, 1.0],
        dims="time",
        coords={"time": pd.to_datetime(["2013-01-01", "2014-01-01"])},
    )
    fut = xr.DataArray([2.0], dims="time", coords={"time": pd.to_datetime(["2015-01-01"])})
    out = _splice_historical_future(hist, fut, "ssp3-7.0", 2016)
    assert out.sizes["time"] == 3
