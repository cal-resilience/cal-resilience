"""Unit tests for the hazard base classes and registry."""

from __future__ import annotations

from collections.abc import Generator

import pytest

from cal_resilience import load_config
from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.hazards import registry
from cal_resilience.hazards.base import (
    HazardAssessor,
    HazardResult,
    IndicatorResult,
)
from cal_resilience.portfolio.schema import Facility


@pytest.fixture()
def cfg() -> AppConfig:
    return load_config()


@pytest.fixture()
def sample_facility() -> Facility:
    return Facility(
        bldg_id="TEST-001",
        bldg_name="Test Courthouse",
        address="100 First St",
        city="Sacramento",
        county="Sacramento",
        zip_code="95814",
        property_type="Courthouse",
        latitude=38.58,
        longitude=-121.49,
    )


@pytest.fixture()
def sample_horizons(cfg: AppConfig) -> list[HorizonDefinition]:
    return cfg.default_horizon_specs()


@pytest.fixture(autouse=True)
def _clean_registry() -> Generator[None, None, None]:
    # Preserve any hazards registered by package import; restore afterwards.
    saved = dict(registry._REGISTRY)  # type: ignore[attr-defined]
    registry.clear()
    yield
    registry._REGISTRY.clear()  # type: ignore[attr-defined]
    registry._REGISTRY.update(saved)  # type: ignore[attr-defined]


class TestIndicatorResult:
    def test_is_frozen(self) -> None:
        r = IndicatorResult(
            indicator_name="days_above_threshold",
            horizon_id="baseline",
            value=5.0,
            units="days_per_year",
            source_metadata={"source_metadata_key": "cal_adapt"},
        )
        with pytest.raises(AttributeError):
            r.value = 999  # type: ignore[misc]

    def test_from_ensemble_without_overlay_leaves_p5_p95_none(self) -> None:
        """The primary 17/50/83 path stays backward-compatible: no overlay
        argument means p5 and p95 are None."""
        import numpy as np

        ir = IndicatorResult.from_ensemble(
            indicator_name="test",
            horizon_id="current",
            values=np.linspace(0, 100, 15),
            units="degF",
        )
        assert ir.p17 is not None
        assert ir.p50 is not None
        assert ir.p83 is not None
        assert ir.p5 is None
        assert ir.p95 is None

    def test_from_ensemble_with_overlay_populates_p5_p95(self) -> None:
        """Passing overlay_percentiles=(5, 95) populates the wider-tail
        fields without disturbing the primary bracket."""
        import numpy as np

        ir = IndicatorResult.from_ensemble(
            indicator_name="test",
            horizon_id="current",
            values=np.linspace(0, 100, 15),
            units="degF",
            percentiles=(17, 50, 83),
            overlay_percentiles=(5, 95),
        )
        # Primary bracket unchanged.
        assert ir.p17 == pytest.approx(17.0)
        assert ir.p50 == pytest.approx(50.0)
        assert ir.p83 == pytest.approx(83.0)
        # Overlay populated and brackets the primary range as expected.
        assert ir.p5 == pytest.approx(5.0)
        assert ir.p95 == pytest.approx(95.0)
        assert ir.p5 < ir.p17 < ir.p50 < ir.p83 < ir.p95

    def test_from_ensemble_empty_array_leaves_overlay_unset(self) -> None:
        """The empty-array short-circuit path returns before the overlay
        block; p5 and p95 stay None even if overlay_percentiles was given."""
        import numpy as np

        ir = IndicatorResult.from_ensemble(
            indicator_name="test",
            horizon_id="current",
            values=np.array([np.nan, np.nan]),
            units="degF",
            overlay_percentiles=(5, 95),
        )
        assert ir.value is None
        assert ir.p5 is None
        assert ir.p95 is None


class TestHazardResult:
    def test_minimum_fields(self) -> None:
        r = HazardResult(
            hazard_id="extreme_heat",
            facility_bldg_id="TEST-001",
            current_score="low",
            service_life_score="high",
            indicator_results=[],
            risk_class=1,
        )
        assert r.hazard_id == "extreme_heat"
        assert r.notes == ""


class TestWorstAggregator:
    def test_high_beats_medium(self) -> None:
        assert HazardAssessor.worst(["low", "medium", "high"]) == "high"

    def test_medium_beats_low(self) -> None:
        assert HazardAssessor.worst(["low", "medium", "NA"]) == "medium"

    def test_all_na(self) -> None:
        assert HazardAssessor.worst(["NA", "NA"]) == "NA"

    def test_empty(self) -> None:
        assert HazardAssessor.worst([]) == "NA"

    def test_single_high(self) -> None:
        assert HazardAssessor.worst(["high"]) == "high"


class _MockHazard(HazardAssessor):
    def assess(self, facility: Facility, horizons: list[HorizonDefinition]) -> HazardResult:
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score="low",
            service_life_score="medium",
            indicator_results=[],
            risk_class=1,
            notes="mocked",
        )


class TestRegistry:
    def test_register_and_lookup(
        self,
        cfg: AppConfig,
        sample_facility: Facility,
        sample_horizons: list[HorizonDefinition],
    ) -> None:
        decorated = registry.register("mock_hazard")(_MockHazard)
        assert decorated is _MockHazard
        assert "mock_hazard" in registry.all()

        instance = registry.get("mock_hazard", cfg)
        assert isinstance(instance, _MockHazard)
        assert instance.hazard_id == "mock_hazard"

        result = instance.assess(sample_facility, sample_horizons)
        assert result.hazard_id == "mock_hazard"
        assert result.facility_bldg_id == "TEST-001"
        assert result.current_score == "low"
        assert result.service_life_score == "medium"

    def test_duplicate_registration_raises(self) -> None:
        registry.register("dup")(_MockHazard)
        with pytest.raises(ValueError):
            registry.register("dup")(_MockHazard)

    def test_unknown_hazard_raises(self, cfg: AppConfig) -> None:
        with pytest.raises(KeyError):
            registry.get("does-not-exist", cfg)

    def test_non_hazard_class_rejected(self) -> None:
        class NotAHazard:
            pass

        with pytest.raises(TypeError):
            registry.register("bad")(NotAHazard)  # type: ignore[arg-type]


class TestDataSourceRegistry:
    def test_registers_and_lists(self) -> None:
        from cal_resilience.data_sources import DataSource
        from cal_resilience.data_sources import registry as ds_registry

        ds_registry.clear()

        @ds_registry.register("mock_source")
        class _MockSource(DataSource):
            source_metadata_key = "cal_adapt_analytics_engine"

            def is_available(self) -> bool:
                return True

            def describe(self) -> dict:
                return {"source_metadata_key": self.source_metadata_key}

        assert "mock_source" in ds_registry.list_sources()
        instance_a = ds_registry.get_source("mock_source")
        instance_b = ds_registry.get_source("mock_source")
        assert instance_a is instance_b  # memoised
        assert instance_a.is_available()

    def test_unknown_source_raises(self) -> None:
        from cal_resilience.data_sources import registry as ds_registry

        ds_registry.clear()
        with pytest.raises(KeyError):
            ds_registry.get_source("nope")


class TestClassifyHelper:
    def test_numeric_threshold_classify(self, cfg: AppConfig) -> None:
        mock = _MockHazard(cfg)
        mock.hazard_id = "extreme_heat"  # type: ignore[misc]
        # days_above_threshold has medium_lower_bound=10, high_lower_bound=20
        assert mock.classify("days_above_threshold", 5) == "low"
        assert mock.classify("days_above_threshold", 15) == "medium"
        assert mock.classify("days_above_threshold", 30) == "high"
        assert mock.classify("days_above_threshold", None) == "NA"

    def test_missing_threshold_returns_na(self, cfg: AppConfig) -> None:
        mock = _MockHazard(cfg)
        mock.hazard_id = "nonexistent"  # type: ignore[misc]
        assert mock.classify("anything", 5) == "NA"
