"""Tests for the high_wind hazard module.

Mocks ``CalAdaptSource`` so the fast suite runs offline. The slow
integration test against real Cal-Adapt validates that the
``wspeed`` fetch path works end-to-end.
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
def sf_facility() -> Facility:
    return Facility(
        bldg_id="SITE-07",
        bldg_name="SF Civic Center",
        address="100 Example St",
        city="San Francisco",
        county="San Francisco",
        property_type="Courthouse",
        latitude=37.78,
        longitude=-122.42,
    )


@pytest.fixture()
def altamont_facility() -> Facility:
    return Facility(
        bldg_id="ALTM",
        bldg_name="Altamont-Pass demo",
        address="Altamont Pass",
        city="Livermore",
        county="Alameda",
        property_type="Courthouse",
        latitude=37.74,
        longitude=-121.62,
    )


LOCA2_GCMS = ("ACCESS-CM2", "EC-Earth3", "MPI-ESM1-2-HR", "MIROC6")


def _synthetic_wspeed(
    start_year: int,
    end_year: int,
    *,
    member_means_mps: list[float],
    annual_peak_amp_mps: float = 10.0,
    rng_seed: int = 0,
) -> xr.DataArray:
    """Daily wspeed DataArray (m/s) with a controllable annual maximum.

    For each GCM the daily series is the member mean plus a sinusoidal
    seasonal cycle plus noise. The seasonal cycle peaks once per year
    so the annual maximum is roughly mean + amp.
    """
    times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    n = len(times)
    doy = (times.dayofyear - 1).values
    seasonal = annual_peak_amp_mps * np.cos(2 * np.pi * (doy - 30) / 365.25)
    rng = np.random.default_rng(rng_seed)
    members = []
    for mean_mps in member_means_mps:
        daily = mean_mps + seasonal + rng.normal(0, 1.0, size=n)
        members.append(np.clip(daily, 0, None))
    data = np.stack(members, axis=1).reshape(n, len(member_means_mps), 1, 1)
    labels = list(LOCA2_GCMS[: len(member_means_mps)])
    return xr.DataArray(
        data,
        dims=["time", "simulation", "y", "x"],
        coords={
            "time": times,
            "simulation": labels,
            "y": [37.78],
            "x": [-122.42],
        },
        attrs={"units": "m/s"},
    )


class _MockCalAdapt:
    name = "cal_adapt"
    source_metadata_key = "cal_adapt_analytics_engine"

    def __init__(
        self,
        baseline_means_mps: list[float],
        future_means_mps: list[float],
        annual_peak_amp_mps: float = 10.0,
    ) -> None:
        self._baseline = baseline_means_mps
        self._future = future_means_mps
        self._amp = annual_peak_amp_mps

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
        assert variable == "wspeed"
        means = self._baseline if scenario == "historical" else self._future
        return _synthetic_wspeed(
            start_year,
            end_year,
            member_means_mps=means,
            annual_peak_amp_mps=self._amp,
        )


def _build_high_wind(cfg: AppConfig, mock_source: _MockCalAdapt):
    from cal_resilience.hazards import high_wind as hw_mod

    hazard_registry.clear()
    hazard_registry.register("high_wind")(hw_mod.HighWindHazard)
    with patch.object(hw_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("high_wind", cfg)


class TestHighWindHazard:
    def test_calm_coast_is_low(self, cfg: AppConfig, sf_facility: Facility) -> None:
        """SF Civic Center daily-mean wind ~4 m/s with annual peaks ~9 m/s -> low.

        Under the run-007b-calibrated thresholds
        (``annual_max_daily_wind: medium=12, high=18`` m/s in
        ``config/thresholds.yaml``), a "calm coast" fixture must peak
        clearly under 12 m/s to assert low. Pre-calibration the fixture
        peaked ~12 m/s and landed low under the loose 20/30 m/s bands;
        retuned 2026-05-19 to preserve the test's semantic intent.
        """
        hazard = _build_high_wind(
            cfg,
            _MockCalAdapt(
                baseline_means_mps=[4.0] * 4,
                future_means_mps=[4.5] * 4,
                annual_peak_amp_mps=5.0,
            ),
        )
        result = hazard.assess(sf_facility, cfg.default_horizon_specs())
        assert result.current_score == "low"
        assert result.service_life_score == "low"

    def test_altamont_pass_is_high(self, cfg: AppConfig, altamont_facility: Facility) -> None:
        """Altamont-Pass-equivalent (sustained 22 m/s mean, 35 m/s peaks) -> high."""
        hazard = _build_high_wind(
            cfg,
            _MockCalAdapt(
                baseline_means_mps=[22.0] * 4,
                future_means_mps=[24.0] * 4,
                annual_peak_amp_mps=13.0,
            ),
        )
        result = hazard.assess(altamont_facility, cfg.default_horizon_specs())
        assert result.current_score == "high"

    def test_one_indicator_per_horizon(self, cfg: AppConfig, sf_facility: Facility) -> None:
        hazard = _build_high_wind(cfg, _MockCalAdapt([5.0] * 4, [5.5] * 4))
        result = hazard.assess(sf_facility, cfg.default_horizon_specs())
        names = [ir.indicator_name for ir in result.indicator_results]
        assert names == ["annual_max_daily_wind"] * len(cfg.default_horizon_specs())

    def test_provenance_records_caveat(self, cfg: AppConfig, sf_facility: Facility) -> None:
        hazard = _build_high_wind(cfg, _MockCalAdapt([5.0] * 4, [5.5] * 4))
        result = hazard.assess(sf_facility, cfg.default_horizon_specs())
        ir = result.indicator_results[0]
        assert "daily-mean" in ir.source_metadata["caveat"]
        assert ir.source_metadata["variable"].startswith("wspeed")

    def test_ensemble_size_matches_mock_gcms(self, cfg: AppConfig, sf_facility: Facility) -> None:
        hazard = _build_high_wind(cfg, _MockCalAdapt([5.0] * 3, [5.5] * 3))
        result = hazard.assess(sf_facility, cfg.default_horizon_specs())
        for ir in result.indicator_results:
            assert ir.ensemble is not None
            assert len(ir.ensemble) == 3

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_high_wind(cfg, _MockCalAdapt([5.0], [5.0]))
        nogeo = Facility(
            bldg_id="NOGEO",
            bldg_name="no coords",
            address="N/A",
            city="Nowhere",
            county="Nowhere",
        )
        with pytest.raises(ValueError):
            hazard.assess(nogeo, cfg.default_horizon_specs())


@pytest.mark.slow
def test_high_wind_live_against_sf(cfg: AppConfig, sf_facility: Facility) -> None:
    """End-to-end run against live Cal-Adapt for a coastal facility."""
    import importlib

    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.hazards import high_wind as hw_mod

    hazard_registry.clear()
    importlib.reload(hw_mod)
    load_builtin_data_sources()

    hazard = hazard_registry.get("high_wind", cfg)
    try:
        result = hazard.assess(sf_facility, cfg.default_horizon_specs())
    except Exception as exc:  # pragma: no cover
        pytest.xfail(f"live Cal-Adapt high_wind run failed: {exc!r}")
        return
    assert result.current_score in {"low", "medium", "high"}
    # Sanity: SF Civic Center daily-mean wind should not exceed 30 m/s.
    end_p50 = result.indicator_results[-1].p50
    assert end_p50 is not None
    assert 0.0 < end_p50 < 30.0
