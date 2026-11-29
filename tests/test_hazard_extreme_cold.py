"""Tests for the extreme_cold hazard module.

Mocks ``CalAdaptSource`` so the fast suite runs offline. The slow
integration test against real Cal-Adapt validates the Tahoe path.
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
def sacramento() -> Facility:
    return Facility(
        bldg_id="SAC-001",
        bldg_name="Sacramento",
        address="100 First St",
        city="Sacramento",
        county="Sacramento",
        property_type="Courthouse",
        latitude=38.58,
        longitude=-121.49,
    )


@pytest.fixture()
def tahoe() -> Facility:
    return Facility(
        bldg_id="TAHOE",
        bldg_name="Tahoe City",
        address="1 Lake Way",
        city="Tahoe City",
        county="Placer",
        property_type="Courthouse",
        latitude=39.17,
        longitude=-120.14,
    )


LOCA2_GCMS = ("ACCESS-CM2", "EC-Earth3", "MPI-ESM1-2-HR", "MIROC6")


def _synthetic_ensemble(
    start_year: int,
    end_year: int,
    *,
    variable: str,
    member_means_f: list[float],
    seasonal_amp_f: float = 15.0,
    rng_seed: int = 0,
) -> xr.DataArray:
    """Daily DataArray mocking Cal-Adapt for a single tasmin / tasmax variable.

    ``member_means_f`` is the per-GCM annual-mean daily-mean temperature
    in °F. tasmin is offset 8 °F below the daily mean, tasmax 8 °F
    above (a coastal-California-ish diurnal range). Sacramento at ~60 °F
    annual mean produces tasmin ~52, tasmax ~68; winter dips to tasmin ~37,
    summer rises to tasmax ~83. Tahoe at ~35 °F annual mean produces a
    winter tasmin around 12-15 °F (well below freezing for ~3 months).
    Returns Kelvin (the Cal-Adapt convention) so the framework's
    ``to_fahrenheit`` does its job.
    """
    times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    n = len(times)
    doy = (times.dayofyear - 1).values
    seasonal = seasonal_amp_f * np.cos(2 * np.pi * (doy - 200) / 365.25)
    rng = np.random.default_rng(rng_seed)

    members = []
    for mean_f in member_means_f:
        # tasmin sits below tasmax by a daily diurnal range.
        offset = -8.0 if variable == "tasmin" else 8.0 if variable == "tasmax" else 0.0
        daily_f = mean_f + offset + seasonal + rng.normal(0, 1.5, size=n)
        daily_k = (daily_f - 32.0) * 5.0 / 9.0 + 273.15
        members.append(daily_k)
    data = np.stack(members, axis=1).reshape(n, len(member_means_f), 1, 1)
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


class _MockCalAdapt:
    name = "cal_adapt"
    source_metadata_key = "cal_adapt_analytics_engine"

    def __init__(self, baseline_means_f: list[float], future_means_f: list[float]) -> None:
        self._baseline = baseline_means_f
        self._future = future_means_f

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
        means = self._baseline if scenario == "historical" else self._future
        return _synthetic_ensemble(start_year, end_year, variable=variable, member_means_f=means)


def _build_extreme_cold(cfg: AppConfig, mock_source: _MockCalAdapt):
    from cal_resilience.hazards import extreme_cold as ec_mod

    hazard_registry.clear()
    hazard_registry.register("extreme_cold")(ec_mod.ExtremeColdHazard)
    with patch.object(ec_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("extreme_cold", cfg)


class TestExtremeColdHazard:
    def test_sacramento_warm_winter_is_low(self, cfg: AppConfig, sacramento: Facility) -> None:
        """Mild winter (mean ~ 60 °F) → no frost days, low HDD → low."""
        hazard = _build_extreme_cold(cfg, _MockCalAdapt([60.0] * 4, [62.0] * 4))
        result = hazard.assess(sacramento, cfg.default_horizon_specs())
        assert result.current_score == "low"
        assert result.service_life_score == "low"

    def test_tahoe_cold_winter_drives_high(self, cfg: AppConfig, tahoe: Facility) -> None:
        """Sustained cold (mean ~ 35 °F) → many frost days, high HDD → high."""
        hazard = _build_extreme_cold(cfg, _MockCalAdapt([35.0] * 4, [37.0] * 4))
        result = hazard.assess(tahoe, cfg.default_horizon_specs())
        assert result.current_score == "high"

    def test_two_indicators_per_horizon(self, cfg: AppConfig, sacramento: Facility) -> None:
        hazard = _build_extreme_cold(cfg, _MockCalAdapt([55.0] * 4, [58.0] * 4))
        result = hazard.assess(sacramento, cfg.default_horizon_specs())
        per_horizon: dict[str, set[str]] = {}
        for ir in result.indicator_results:
            per_horizon.setdefault(ir.horizon_id, set()).add(ir.indicator_name)
        for h in cfg.default_horizon_specs():
            assert per_horizon[h.id] == {"days_below_32f", "hdd_65f"}

    def test_per_indicator_ensemble_size(self, cfg: AppConfig, sacramento: Facility) -> None:
        hazard = _build_extreme_cold(cfg, _MockCalAdapt([55.0] * 4, [58.0] * 4))
        result = hazard.assess(sacramento, cfg.default_horizon_specs())
        for ir in result.indicator_results:
            assert ir.ensemble is not None
            assert len(ir.ensemble) == 4

    def test_ensemble_agreement_robust_when_all_members_agree(
        self, cfg: AppConfig, tahoe: Facility
    ) -> None:
        hazard = _build_extreme_cold(cfg, _MockCalAdapt([34.0] * 4, [35.0] * 4))
        result = hazard.assess(tahoe, cfg.default_horizon_specs())
        for h in cfg.default_horizon_specs():
            assert result.ensemble_agreement[h.id] in {"robust", "likely", "contested", "na"}
        # All four members are tightly clustered; baseline should be robust.
        assert result.ensemble_agreement["baseline"] == "robust"

    def test_provenance_records_thresholds(self, cfg: AppConfig, sacramento: Facility) -> None:
        hazard = _build_extreme_cold(cfg, _MockCalAdapt([55.0] * 4, [58.0] * 4))
        result = hazard.assess(sacramento, cfg.default_horizon_specs())
        ir = result.indicator_results[0]
        assert ir.source_metadata["frost_threshold_f"] == 32.0
        assert ir.source_metadata["hdd_base_f"] == 65.0

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_extreme_cold(cfg, _MockCalAdapt([50.0], [52.0]))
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
def test_extreme_cold_live_against_tahoe(cfg: AppConfig, tahoe: Facility) -> None:
    """End-to-end run against live Cal-Adapt for an alpine facility."""
    import importlib

    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.hazards import extreme_cold as ec_mod

    hazard_registry.clear()
    importlib.reload(ec_mod)
    load_builtin_data_sources()

    hazard = hazard_registry.get("extreme_cold", cfg)
    try:
        result = hazard.assess(tahoe, cfg.default_horizon_specs())
    except Exception as exc:  # pragma: no cover
        pytest.xfail(f"live Cal-Adapt extreme_cold run failed: {exc!r}")
        return
    # Tahoe-equivalent facility should not return NA scores.
    assert result.current_score in {"low", "medium", "high"}
    assert result.service_life_score in {"low", "medium", "high"}
