"""Unit tests for the Landslides reference hazard module.

Mocks CgsLandslideSource so tests run offline. The slow integration
test that hits the real CGS REST endpoint lives in
tests/test_data_source_cgs_landslide.py.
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
def hill_facility() -> Facility:
    return Facility(
        bldg_id="H-001",
        bldg_name="Hillside courthouse",
        address="1 Steep Way",
        city="Big Sur",
        county="Monterey",
        property_type="Courthouse",
        latitude=35.8678,
        longitude=-121.4327,
    )


@pytest.fixture()
def flat_facility() -> Facility:
    return Facility(
        bldg_id="F-001",
        bldg_name="Flat courthouse",
        address="100 Capitol Mall",
        city="Sacramento",
        county="Sacramento",
        property_type="Courthouse",
        latitude=38.58,
        longitude=-121.49,
    )


class _MockCgs:
    """Stand-in for CgsLandslideSource."""

    name = "cgs_landslide"
    source_metadata_key = "cgs_landslide_ms58"

    def __init__(self, value: int) -> None:
        self._value = int(value)

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def class_value(self, lat: float, lon: float) -> int:
        return self._value

    def classify(self, lat: float, lon: float) -> str:
        from cal_resilience.data_sources.cgs_landslide import class_value_to_label

        return class_value_to_label(self._value)


def _build_landslides_hazard(cfg: AppConfig, mock_source: _MockCgs):
    from cal_resilience.hazards import landslides as ls_mod

    hazard_registry.clear()
    hazard_registry.register("landslides")(ls_mod.LandslidesHazard)
    with patch.object(ls_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("landslides", cfg)


class TestLandslidesHazard:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (0, "low"),
            (2, "low"),
            (4, "medium"),
            (5, "medium"),
            (7, "high"),
            (10, "high"),
        ],
    )
    def test_class_value_drives_score(
        self, cfg: AppConfig, hill_facility: Facility, value: int, expected: str
    ) -> None:
        hazard = _build_landslides_hazard(cfg, _MockCgs(value=value))
        result = hazard.assess(hill_facility, cfg.default_horizon_specs())
        assert result.current_score == expected
        assert result.service_life_score == expected

    def test_horizon_invariant(self, cfg: AppConfig, hill_facility: Facility) -> None:
        hazard = _build_landslides_hazard(cfg, _MockCgs(value=10))
        result = hazard.assess(hill_facility, cfg.default_horizon_specs())
        # Same susceptibility class across every horizon.
        seen_values = {ir.value for ir in result.indicator_results}
        assert seen_values == {"very_high"}
        assert result.current_score_p17 == result.current_score_p83 == "high"
        assert result.service_life_score_p17 == result.service_life_score_p83 == "high"

    def test_deterministic_categorical_flag(self, cfg: AppConfig, flat_facility: Facility) -> None:
        hazard = _build_landslides_hazard(cfg, _MockCgs(value=0))
        result = hazard.assess(flat_facility, cfg.default_horizon_specs())
        for ir in result.indicator_results:
            assert ir.source_metadata.get("deterministic_categorical") is True
            assert ir.source_metadata.get("horizon_invariant") is True
        for h in cfg.default_horizon_specs():
            assert result.ensemble_agreement[h.id] == "robust"

    def test_metadata_carries_raw_value(self, cfg: AppConfig, hill_facility: Facility) -> None:
        hazard = _build_landslides_hazard(cfg, _MockCgs(value=10))
        result = hazard.assess(hill_facility, cfg.default_horizon_specs())
        ir = result.indicator_results[0]
        assert ir.source_metadata.get("ms58_class_value") == 10
        assert ir.source_metadata.get("susceptibility_class") == "very_high"

    def test_one_indicator_per_horizon(self, cfg: AppConfig, hill_facility: Facility) -> None:
        hazard = _build_landslides_hazard(cfg, _MockCgs(value=4))
        result = hazard.assess(hill_facility, cfg.default_horizon_specs())
        names = [ir.indicator_name for ir in result.indicator_results]
        assert names == ["susceptibility_class"] * len(cfg.default_horizon_specs())

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_landslides_hazard(cfg, _MockCgs(value=5))
        nogeo = Facility(
            bldg_id="NOGEO",
            bldg_name="no coords",
            address="N/A",
            city="Nowhere",
            county="Nowhere",
        )
        with pytest.raises(ValueError):
            hazard.assess(nogeo, cfg.default_horizon_specs())
