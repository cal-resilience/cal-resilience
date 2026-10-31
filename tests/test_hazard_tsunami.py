"""Unit tests for the Tsunami reference hazard module.

Mocks CgsTsunamiSource so tests run offline. The slow integration test
that hits the real CGS layer lives in tests/test_data_source_cgs_tsunami.py.
"""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import pytest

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
def coastal_facility() -> Facility:
    return Facility(
        bldg_id="C-001",
        bldg_name="Coastal courthouse",
        address="1 Beach Way",
        city="Avalon",
        county="Los Angeles",
        property_type="Courthouse",
        latitude=33.34,
        longitude=-118.33,
    )


@pytest.fixture()
def inland_facility() -> Facility:
    return Facility(
        bldg_id="I-001",
        bldg_name="Inland courthouse",
        address="100 Capitol Mall",
        city="Sacramento",
        county="Sacramento",
        property_type="Courthouse",
        latitude=38.58,
        longitude=-121.49,
    )


class _MockCgs:
    """Stand-in for CgsTsunamiSource."""

    name = "cgs_tsunami"
    source_metadata_key = "cgs_tsunami"

    def __init__(self, in_zone: bool) -> None:
        self._in_zone = in_zone

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def in_hazard_area(self, lat: float, lon: float) -> bool:
        return self._in_zone


def _build_tsunami_hazard(cfg: AppConfig, mock_source: _MockCgs):
    from cal_resilience.hazards import tsunami as ts_mod

    hazard_registry.clear()
    hazard_registry.register("tsunami")(ts_mod.TsunamiHazard)
    with patch.object(ts_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("tsunami", cfg)


class TestTsunamiHazard:
    def test_facility_in_zone_is_high(self, cfg: AppConfig, coastal_facility: Facility) -> None:
        hazard = _build_tsunami_hazard(cfg, _MockCgs(in_zone=True))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        assert result.current_score == "high"
        assert result.service_life_score == "high"

    def test_facility_outside_zone_is_low(self, cfg: AppConfig, inland_facility: Facility) -> None:
        hazard = _build_tsunami_hazard(cfg, _MockCgs(in_zone=False))
        result = hazard.assess(inland_facility, cfg.default_horizon_specs())
        assert result.current_score == "low"
        assert result.service_life_score == "low"

    def test_horizon_invariant(self, cfg: AppConfig, coastal_facility: Facility) -> None:
        """Same boolean across baseline, mid-century, end-century — every
        IndicatorResult carries the same value, and the per-percentile
        score fields collapse to the same category."""
        hazard = _build_tsunami_hazard(cfg, _MockCgs(in_zone=True))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        seen_values = {ir.value for ir in result.indicator_results}
        assert seen_values == {"true"}
        assert result.current_score_p17 == result.current_score_p83 == "high"
        assert result.service_life_score_p17 == result.service_life_score_p83 == "high"

    def test_deterministic_categorical_flag(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        hazard = _build_tsunami_hazard(cfg, _MockCgs(in_zone=False))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        for ir in result.indicator_results:
            assert ir.source_metadata.get("deterministic_categorical") is True
            assert ir.source_metadata.get("horizon_invariant") is True
        for h in cfg.default_horizon_specs():
            assert result.ensemble_agreement[h.id] == "robust"

    def test_one_indicator_per_horizon(self, cfg: AppConfig, coastal_facility: Facility) -> None:
        hazard = _build_tsunami_hazard(cfg, _MockCgs(in_zone=True))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        # one indicator (in_tsunami_hazard_area) per horizon
        names = [ir.indicator_name for ir in result.indicator_results]
        assert names == ["in_tsunami_hazard_area"] * len(cfg.default_horizon_specs())

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_tsunami_hazard(cfg, _MockCgs(in_zone=False))
        nogeo = Facility(
            bldg_id="NOGEO",
            bldg_name="no coords",
            address="N/A",
            city="Nowhere",
            county="Nowhere",
        )
        with pytest.raises(ValueError):
            hazard.assess(nogeo, cfg.default_horizon_specs())
