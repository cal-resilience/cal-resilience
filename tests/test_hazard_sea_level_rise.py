"""Unit tests for the Sea Level Rise reference hazard module.

Mocks OpcSlrSource so tests run offline. The slow integration test that
hits EPQS lives in tests/test_data_source_opc_slr.py.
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
from cal_resilience.tier2.enums import ConfidenceLevel
from cal_resilience.tier2.metadata import FieldMetadata
from cal_resilience.tier2.models import FacilityDetail, FloodAndSLR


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
        city="Catalina",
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


class _MockOpc:
    """Stand-in for OpcSlrSource. ``elevation_ft`` is the facility's
    ground elevation; ``slr_table`` maps year → projected SLR feet
    above year-2000 MSL."""

    name = "opc_slr"
    source_metadata_key = "opc_slr_guidance"

    def __init__(
        self,
        elevation_ft: float,
        slr_table: dict[int, float] | None = None,
    ) -> None:
        self._elevation_ft = elevation_ft
        self._slr_table = slr_table or {2050: 0.8, 2100: 3.5}

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def elevation_feet(self, lat: float, lon: float) -> float:
        return self._elevation_ft

    def slr_feet(self, year: int, scenario: str = "intermediate_high") -> float:
        return self._slr_table[int(year)]

    def max_projection_feet(self, scenario: str = "intermediate_high") -> float:
        return max(self._slr_table.values())


def _build_slr_hazard(cfg: AppConfig, mock_source: _MockOpc):
    from cal_resilience.hazards import sea_level_rise as slr_mod

    hazard_registry.clear()
    hazard_registry.register("sea_level_rise")(slr_mod.SeaLevelRiseHazard)
    with patch.object(slr_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("sea_level_rise", cfg)


class TestSeaLevelRiseHazard:
    def test_low_elevation_coastal_is_exposed_at_2100(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        # Catalina-style: ground elevation 12 ft. With 3 ft surge buffer
        # and 3.5 ft 2100 SLR → threshold 6.5 ft. 12 > 6.5 → not exposed
        # for the OPC-only term, but the surge buffer alone doesn't flip
        # it. Use a lower-elevation facility for the exposed case.
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        assert result.service_life_score == "high"
        assert result.current_score == "low"  # baseline always not_exposed

    def test_inland_high_elevation_never_exposed(
        self, cfg: AppConfig, inland_facility: Facility
    ) -> None:
        # Sacramento at 30 ft well above the 2100 threshold (3.5 + 3 = 6.5).
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=30.0))
        result = hazard.assess(inland_facility, cfg.default_horizon_specs())
        assert result.current_score == "low"
        assert result.service_life_score == "low"

    def test_baseline_is_always_not_exposed(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """Baseline horizon evaluates against year-2000 MSL = 0 ft, plus
        the storm-surge buffer. A facility at 0.5 ft elevation is exposed
        at 2050+ but not at baseline (the framework treats baseline as
        not_exposed by definition — a current-day surge indicator would
        be a separate hazard)."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=0.5))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        assert result.current_score == "low"  # baseline always low
        assert result.service_life_score == "high"  # 2100 exposed

    def test_per_horizon_indicators_appear_with_applicable_flag(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        per_horizon: dict[str, dict[str, bool]] = {}
        for ir in result.indicator_results:
            per_horizon.setdefault(ir.horizon_id, {})[ir.indicator_name] = bool(
                ir.source_metadata.get("applicable_for_horizon")
            )
        # mid_century horizon → exposure_at_2050 is the applicable one.
        assert per_horizon["mid_century"] == {
            "exposure_at_2050": True,
            "exposure_at_2100": False,
        }
        # end_century → exposure_at_2100 is the applicable one.
        assert per_horizon["end_century"] == {
            "exposure_at_2050": False,
            "exposure_at_2100": True,
        }

    def test_storm_surge_buffer_reaches_metadata(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        any_ir = result.indicator_results[0]
        # Mirrors config/thresholds.yaml::sea_level_rise.storm_surge_buffer_ft.
        # If that value is recalibrated, update this expected here.
        assert any_ir.source_metadata["storm_surge_buffer_ft"] == pytest.approx(6.0)

    def test_deterministic_categorical_flag(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        for ir in result.indicator_results:
            assert ir.source_metadata.get("deterministic_categorical") is True
        for h in cfg.default_horizon_specs():
            assert result.ensemble_agreement[h.id] == "robust"

    def _datum_keys(self, result) -> set[str]:
        return {ir.source_metadata.get("elevation_datum") for ir in result.indicator_results}

    def test_no_detail_uses_ground_elevation_datum(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """With no FacilityDetail the result is unchanged: ground-elevation
        behaviour, and every indicator records the ground datum."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        # Ground 4.0 ft, 2100 threshold 3.5 + 6 = 9.5 ft → exposed.
        assert result.service_life_score == "high"
        assert result.current_score == "low"
        assert self._datum_keys(result) == {"ground_dem_or_epqs_ft"}

    def test_high_finish_floor_flips_exposed_to_not_exposed(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """A low-ground-elevation facility that WOULD be exposed becomes
        not_exposed once a raised finished-floor elevation is supplied via
        Tier 2 detail — the finished floor replaces the ground datum."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        detail = FacilityDetail(
            bldg_id="C-001",
            flood=FloodAndSLR(
                finish_floor_elevation_navd88_feet=FieldMetadata(
                    value=20.0,
                    source="Site survey 2026-01-15 (NAVD88 spot elevation)",
                    confidence=ConfidenceLevel.HIGH,
                )
            ),
        )
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs(), detail=detail)
        # Finish floor 20 ft > 9.5 ft 2100 threshold → not exposed.
        assert result.service_life_score == "low"
        assert result.current_score == "low"
        # Provenance records the Tier 2 finish-floor datum + its source/value.
        assert self._datum_keys(result) == {"finish_floor_navd88_ft (Tier 2)"}
        any_ir = result.indicator_results[0]
        assert any_ir.source_metadata["finish_floor_elevation_navd88_ft"] == pytest.approx(20.0)
        assert "Site survey" in any_ir.source_metadata["finish_floor_source"]
        assert any_ir.source_metadata["finish_floor_confidence"] == "high"
        # Ground elevation is still recorded as context.
        assert any_ir.source_metadata["ground_elevation_ft"] == pytest.approx(4.0)

    def test_low_finish_floor_creates_exposure_above_safe_ground(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """Vice-versa: a facility on safe high ground (not exposed by ground
        elevation) becomes exposed when a *low* finished-floor elevation is
        supplied — the datum can only reflect the number, not overstate
        safety."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=30.0))
        detail = FacilityDetail(
            bldg_id="C-001",
            flood=FloodAndSLR(
                finish_floor_elevation_navd88_feet=FieldMetadata(
                    value=2.0,
                    source="As-built drawings (finished-floor NAVD88)",
                    confidence=ConfidenceLevel.MEDIUM,
                )
            ),
        )
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs(), detail=detail)
        # Ground 30 ft would be not_exposed; finish floor 2 ft ≤ 9.5 ft → exposed.
        assert result.service_life_score == "high"
        assert self._datum_keys(result) == {"finish_floor_navd88_ft (Tier 2)"}

    def test_detail_without_finish_floor_keeps_ground_datum(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """A FacilityDetail present but with no finish-floor value must not
        change behaviour: detail-driven only, ground datum retained."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        detail = FacilityDetail(bldg_id="C-001")  # flood section empty
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs(), detail=detail)
        assert result.service_life_score == "high"
        assert self._datum_keys(result) == {"ground_dem_or_epqs_ft"}

    def test_finish_floor_does_not_override_non_tidal_gate(self, cfg: AppConfig) -> None:
        """The finish-floor datum must never re-open the coastal-connectivity
        gate: a non-tidal-county facility stays not_exposed even with a very
        low finished floor, and the gated path keeps its own provenance (no
        finish-floor datum key is emitted)."""
        non_tidal = Facility(
            bldg_id="EC-001",
            bldg_name="El Centro courthouse",
            address="939 Main St",
            city="El Centro",
            county="Imperial",  # not in CA_TIDAL_COUNTIES
            property_type="Courthouse",
            latitude=32.79,
            longitude=-115.56,
        )
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=-40.0))
        detail = FacilityDetail(
            bldg_id="EC-001",
            flood=FloodAndSLR(
                finish_floor_elevation_navd88_feet=FieldMetadata(
                    value=1.0, source="survey", confidence=ConfidenceLevel.LOW
                )
            ),
        )
        result = hazard.assess(non_tidal, cfg.default_horizon_specs(), detail=detail)
        assert result.service_life_score == "low"
        assert result.current_score == "low"
        # Gate fired: the finish-floor datum was never applied.
        assert self._datum_keys(result) == {None}
        assert result.indicator_results[0].source_metadata["coastal_connectivity"] == (
            "not_tidal_county"
        )

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        nogeo = Facility(
            bldg_id="NOGEO",
            bldg_name="no coords",
            address="N/A",
            city="Nowhere",
            county="Nowhere",
        )
        with pytest.raises(ValueError):
            hazard.assess(nogeo, cfg.default_horizon_specs())


class TestAboveCeilingShortCircuit:
    """The per-facility ceiling gate (#226 part 2, phase 1).

    A facility above the highest water level the framework can project cannot be
    exposed at any horizon. Short-circuiting there is a pure explainability win:
    it must change no verdict, only the stated reason. Measured on the statewide
    portfolio, 96.4% of tidal-county facilities land here (median elevation
    98 ft), so this is the answer most readers of the SLR column actually see.
    """

    def _meta(self, result) -> dict:
        return result.indicator_results[0].source_metadata

    def test_a_facility_above_the_ceiling_short_circuits(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        # ceiling = max(slr_table) 3.5 + 6.0 surge = 9.5 ft; ground 240 ft.
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=240.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        meta = self._meta(result)
        assert meta["coastal_connectivity"] == "above_max_projected_level"
        assert meta["max_projected_water_level_ft"] == pytest.approx(9.5)
        assert meta["ground_elevation_ft"] == pytest.approx(240.0)
        assert result.current_score == "low" and result.service_life_score == "low"

    def test_the_reason_is_per_facility_not_per_county(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """The whole point: a coastal-county facility that is simply high up now
        says so, instead of being indistinguishable from a low-lying one."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=240.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        assert "240.0 ft" in result.notes and "9.5 ft" in result.notes
        assert self._meta(result)["coastal_connectivity"] != "not_tidal_county"

    def test_a_facility_below_the_ceiling_takes_the_full_path(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs())
        assert self._meta(result)["coastal_connectivity"] != "above_max_projected_level"
        assert result.service_life_score == "high"

    def test_it_gates_on_the_datum_not_the_ground_elevation(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """The defect this guards against, caught while writing the gate.

        A Tier 2 finished-floor elevation can sit BELOW grade, and _exposure_datum
        documents that "a low one keeps/creates exposure". Ground here is 240 ft —
        far above the 9.5 ft ceiling — but the floor is at 2 ft. Gating on ground
        elevation would short-circuit to not_exposed and silently drop a facility
        the full path flags as exposed. The gate must test the number the
        comparison uses.
        """
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=240.0))
        detail = FacilityDetail(
            bldg_id="C-001",
            flood=FloodAndSLR(
                finish_floor_elevation_navd88_feet=FieldMetadata(
                    value=2.0,
                    source="As-built drawings (finished-floor NAVD88)",
                    confidence=ConfidenceLevel.MEDIUM,
                )
            ),
        )
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs(), detail=detail)
        assert result.service_life_score == "high"
        assert self._meta(result)["coastal_connectivity"] != "above_max_projected_level"

    def test_a_raised_floor_above_the_ceiling_does_short_circuit(
        self, cfg: AppConfig, coastal_facility: Facility
    ) -> None:
        """The mirror case: low ground, but a floor raised above the ceiling.
        Short-circuiting is correct here and the provenance must show which
        datum decided it."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        detail = FacilityDetail(
            bldg_id="C-001",
            flood=FloodAndSLR(
                finish_floor_elevation_navd88_feet=FieldMetadata(
                    value=40.0,
                    source="Site survey",
                    confidence=ConfidenceLevel.HIGH,
                )
            ),
        )
        result = hazard.assess(coastal_facility, cfg.default_horizon_specs(), detail=detail)
        meta = self._meta(result)
        assert meta["coastal_connectivity"] == "above_max_projected_level"
        assert meta["exposure_datum_ft"] == pytest.approx(40.0)
        assert meta["ground_elevation_ft"] == pytest.approx(4.0)
        assert meta["elevation_datum"] == "finish_floor_navd88_ft (Tier 2)"

    def test_the_county_gate_still_fires_first(self, cfg: AppConfig) -> None:
        """A non-tidal county must not reach the elevation lookup at all — that
        ordering is what keeps the Salton Sink out, and it is cheaper too."""
        inland = Facility(
            bldg_id="I-001",
            bldg_name="El Centro courthouse",
            address="939 Main St",
            city="El Centro",
            county="Imperial",
            latitude=32.792,
            longitude=-115.563,
        )
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=-40.0))
        result = hazard.assess(inland, cfg.default_horizon_specs())
        assert self._meta(result)["coastal_connectivity"] == "not_tidal_county"
        assert result.service_life_score == "low"
