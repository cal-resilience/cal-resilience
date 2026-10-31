"""Tests for the flooding hazard module.

Mocks ``FemaNfhlSource`` so tests run offline. The slow integration
test exercises the full pipeline against the cached California
GeoParquet for a coastal-V reference point.
"""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import pytest

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.data_sources import registry as ds_registry
from cal_resilience.data_sources.fema_nfhl import DEFAULT_LAYER_PATH
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.hazards.flooding import classify_zone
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
def facility() -> Facility:
    return Facility(
        bldg_id="F-001",
        bldg_name="test facility",
        address="1 Riverside Dr",
        city="Sacramento",
        county="Sacramento",
        property_type="Courthouse",
        latitude=38.42,
        longitude=-121.60,
    )


class _MockFema:
    """Stand-in for FemaNfhlSource that returns a fixed FLD_ZONE string."""

    name = "fema_nfhl"
    source_metadata_key = "fema_nfhl"

    def __init__(self, zone: str) -> None:
        self._zone = zone

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def classify(self, lat: float, lon: float) -> str:
        return self._zone


def _build_flooding(cfg: AppConfig, mock_source: _MockFema):
    from cal_resilience.hazards import flooding as fl_mod

    hazard_registry.clear()
    hazard_registry.register("flooding")(fl_mod.FloodingHazard)
    with patch.object(fl_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("flooding", cfg)


class TestClassifyZone:
    """Pure-function unit tests for the zone-prefix mapping."""

    @pytest.mark.parametrize(
        "zone,expected",
        [
            ("V", (True, False)),
            ("VE", (True, False)),
            ("V5", (True, False)),
            ("A", (False, True)),
            ("AE", (False, True)),
            ("AH", (False, True)),
            ("AO", (False, True)),
            ("A99", (False, True)),
            ("AR", (False, True)),
            ("X", (False, False)),
            ("D", (False, False)),
            ("B", (False, False)),
            ("OPEN WATER", (False, False)),
            ("", (False, False)),
        ],
    )
    def test_zone_prefix_mapping(self, zone: str, expected: tuple[bool, bool]) -> None:
        assert classify_zone(zone) == expected


class TestFloodingHazard:
    def test_coastal_v_only_high(self, cfg: AppConfig, facility: Facility) -> None:
        """Facility in V zone: coastal high, riverine low, hazard high."""
        hazard = _build_flooding(cfg, _MockFema("VE"))
        result = hazard.assess(facility, cfg.default_horizon_specs())
        coastal_irs = [
            ir for ir in result.indicator_results if ir.indicator_name == "fema_sfha_coastal_vve"
        ]
        riverine_irs = [
            ir for ir in result.indicator_results if ir.indicator_name == "fema_sfha_riverine_ae"
        ]
        assert all(ir.value == "true" for ir in coastal_irs)
        assert all(ir.value == "false" for ir in riverine_irs)
        assert result.current_score == "high"
        assert result.service_life_score == "high"

    def test_riverine_a_only_high(self, cfg: AppConfig, facility: Facility) -> None:
        """Facility in A zone: coastal low, riverine high, hazard high."""
        hazard = _build_flooding(cfg, _MockFema("A"))
        result = hazard.assess(facility, cfg.default_horizon_specs())
        coastal_irs = [
            ir for ir in result.indicator_results if ir.indicator_name == "fema_sfha_coastal_vve"
        ]
        riverine_irs = [
            ir for ir in result.indicator_results if ir.indicator_name == "fema_sfha_riverine_ae"
        ]
        assert all(ir.value == "false" for ir in coastal_irs)
        assert all(ir.value == "true" for ir in riverine_irs)
        assert result.current_score == "high"

    def test_outside_sfha_low(self, cfg: AppConfig, facility: Facility) -> None:
        """X / D / B / blank zones: both indicators low, hazard low."""
        for zone in ("X", "D", "B", ""):
            hazard = _build_flooding(cfg, _MockFema(zone))
            result = hazard.assess(facility, cfg.default_horizon_specs())
            assert result.current_score == "low", zone
            assert result.service_life_score == "low", zone

    def test_horizon_invariance(self, cfg: AppConfig, facility: Facility) -> None:
        """All three horizons return identical results — FEMA NFHL is
        current-state mapping; horizon-variant climate-driven flood
        intensification is deferred to v0.2."""
        hazard = _build_flooding(cfg, _MockFema("VE"))
        result = hazard.assess(facility, cfg.default_horizon_specs())
        per_horizon: dict[str, set[str]] = {}
        for ir in result.indicator_results:
            per_horizon.setdefault(ir.horizon_id, set()).add(f"{ir.indicator_name}={ir.value}")
        unique_per_horizon = set(frozenset(s) for s in per_horizon.values())
        assert len(unique_per_horizon) == 1, per_horizon

    def test_per_horizon_two_indicators(self, cfg: AppConfig, facility: Facility) -> None:
        hazard = _build_flooding(cfg, _MockFema("AE"))
        result = hazard.assess(facility, cfg.default_horizon_specs())
        per_horizon: dict[str, set[str]] = {}
        for ir in result.indicator_results:
            per_horizon.setdefault(ir.horizon_id, set()).add(ir.indicator_name)
        for h in cfg.default_horizon_specs():
            assert per_horizon[h.id] == {"fema_sfha_coastal_vve", "fema_sfha_riverine_ae"}

    def test_provenance_records_zone_and_drivers(self, cfg: AppConfig, facility: Facility) -> None:
        hazard = _build_flooding(cfg, _MockFema("VE"))
        result = hazard.assess(facility, cfg.default_horizon_specs())
        for ir in result.indicator_results:
            assert ir.source_metadata["fld_zone"] == "VE"
            assert ir.source_metadata["deterministic_categorical"] is True
            assert ir.source_metadata["horizon_invariant"] is True
            assert "physical_driver" in ir.source_metadata
        for h in cfg.default_horizon_specs():
            assert result.ensemble_agreement[h.id] == "robust"

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_flooding(cfg, _MockFema("X"))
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
class TestFloodingLive:
    """End-to-end against the cached California GeoParquet."""

    @pytest.fixture(autouse=True)
    def _require_parquet(self) -> None:
        if not DEFAULT_LAYER_PATH.exists():
            pytest.skip(f"FEMA NFHL parquet missing at {DEFAULT_LAYER_PATH}")

    def test_known_v_polygon_classifies_high(self, cfg: AppConfig) -> None:
        """A facility seated on a real VE polygon centroid should land
        the framework on flooding=high through the coastal indicator."""
        import importlib

        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.hazards import flooding as fl_mod

        hazard_registry.clear()
        importlib.reload(fl_mod)
        load_builtin_data_sources()

        facility = Facility(
            bldg_id="VE-001",
            bldg_name="VE oceanfront demo",
            address="Newport Beach",
            city="Newport Beach",
            county="Orange",
            property_type="Other",
            latitude=33.59107,
            longitude=-117.87582,
        )
        hazard = hazard_registry.get("flooding", cfg)
        result = hazard.assess(facility, cfg.default_horizon_specs())
        assert result.current_score == "high"
        coastal_irs = [
            ir for ir in result.indicator_results if ir.indicator_name == "fema_sfha_coastal_vve"
        ]
        assert all(ir.value == "true" for ir in coastal_irs)
