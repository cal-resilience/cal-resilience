"""Tier 2 → LEED column-5 Sensitivity derivation.

Covers ``cal_resilience.hazards._tier2.derive_sensitivity`` (worst-of over the
applicable, populated §2 operational drivers plus §3/§4/§5 hazard-specific
siting drivers) and its application through the pipeline. Detail-driven: no
detail / no applicable driver → ``None`` → placeholder; property type is never
consulted.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import ClassVar

import pytest

from cal_resilience import load_config
from cal_resilience.hazards import load_builtin_hazards
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.hazards._tier2 import derive_sensitivity
from cal_resilience.hazards.base import HazardAssessor, HazardResult
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.schema import Facility, Portfolio
from cal_resilience.tier2 import FacilityDetail, FieldMetadata
from cal_resilience.tier2.models import (
    EarthquakeSpecific,
    FloodAndSLR,
    OperationalSensitivity,
    WildfireFacility,
)


def _detail(**operational: object) -> FacilityDetail:
    """Build a FacilityDetail whose §2 fields are the given values."""
    fields = {k: FieldMetadata(value=v, source="test") for k, v in operational.items()}
    return FacilityDetail(bldg_id="T-1", operational=OperationalSensitivity(**fields))


def _wrap(d: dict) -> dict:
    return {k: FieldMetadata(value=v, source="test") for k, v in d.items()}


# --------------------------------------------------------------------------- #
# derive_sensitivity — unit
# --------------------------------------------------------------------------- #
class TestDeriveSensitivity:
    def test_none_detail_returns_none(self) -> None:
        assert derive_sensitivity(None, "extreme_heat") is None

    def test_empty_operational_returns_none(self) -> None:
        assert derive_sensitivity(FacilityDetail(bldg_id="T-1"), "extreme_heat") is None

    def test_operational_pattern_drives_thermal_only(self) -> None:
        d = _detail(operational_pattern="24_7")
        # 24/7 → high for a thermal hazard...
        assert derive_sensitivity(d, "extreme_heat") == "high"
        assert derive_sensitivity(d, "extreme_cold") == "high"
        # ...but operational_pattern does not apply to non-thermal hazards.
        assert derive_sensitivity(d, "earthquake") is None
        assert derive_sensitivity(d, "high_wind") is None

    def test_operational_pattern_levels(self) -> None:
        assert derive_sensitivity(
            _detail(operational_pattern="business_hours"), "extreme_heat"
        ) == ("low")
        assert derive_sensitivity(_detail(operational_pattern="court_hours"), "extreme_heat") == (
            "medium"
        )

    def test_detained_high_for_evacuation_hazards_only(self) -> None:
        d = _detail(serves_detained_populations=True)
        assert derive_sensitivity(d, "earthquake") == "high"
        assert derive_sensitivity(d, "flooding") == "high"
        assert derive_sensitivity(d, "wildfire") == "high"
        # Detained is an evacuation-difficulty driver — it does not apply to
        # thermal or otherwise-non-evacuation hazards on its own.
        assert derive_sensitivity(d, "extreme_heat") is None
        assert derive_sensitivity(d, "drought") is None

    def test_detained_false_contributes_nothing(self) -> None:
        assert derive_sensitivity(_detail(serves_detained_populations=False), "earthquake") is None

    def test_vulnerable_medium_for_evacuation_and_thermal(self) -> None:
        d = _detail(serves_vulnerable_populations=True)
        assert derive_sensitivity(d, "flooding") == "medium"
        assert derive_sensitivity(d, "extreme_heat") == "medium"
        assert derive_sensitivity(d, "high_wind") is None  # neither evacuation nor thermal

    def test_essential_services_applies_to_all_hazards(self) -> None:
        assert (
            derive_sensitivity(
                _detail(essential_services_classification="emergency_response"), "high_wind"
            )
            == "medium"
        )
        # support contributes nothing (null in config)
        assert (
            derive_sensitivity(_detail(essential_services_classification="support"), "high_wind")
            is None
        )

    def test_worst_of_takes_the_strongest_driver(self) -> None:
        # Detained (high) + judicial_continuity (medium) for earthquake → high.
        d = _detail(
            serves_detained_populations=True,
            essential_services_classification="judicial_continuity",
        )
        assert derive_sensitivity(d, "earthquake") == "high"
        # 24/7 (high) + vulnerable (medium) + emergency (medium) for heat → high.
        d2 = _detail(
            operational_pattern="24_7",
            serves_vulnerable_populations=True,
            essential_services_classification="emergency_response",
        )
        assert derive_sensitivity(d2, "extreme_heat") == "high"


class TestHazardSpecificSensitivity:
    """§3/§4/§5 siting drivers combine worst-of alongside the §2 drivers."""

    def test_liquefaction_zone_raises_earthquake_sensitivity(self) -> None:
        d = FacilityDetail(
            bldg_id="T-1",
            earthquake=EarthquakeSpecific(**_wrap({"liquefaction_zone_status": "inside"})),
        )
        assert derive_sensitivity(d, "earthquake") == "high"
        # Scoped to earthquake only.
        assert derive_sensitivity(d, "flooding") is None

    def test_fault_zone_outside_is_low(self) -> None:
        d = FacilityDetail(
            bldg_id="T-1",
            earthquake=EarthquakeSpecific(
                **_wrap({"surface_fault_rupture_zone_status": "outside"})
            ),
        )
        assert derive_sensitivity(d, "earthquake") == "low"

    def test_basement_raises_flood_and_slr(self) -> None:
        d = FacilityDetail(bldg_id="T-1", flood=FloodAndSLR(**_wrap({"basement_present": True})))
        assert derive_sensitivity(d, "flooding") == "high"
        assert derive_sensitivity(d, "sea_level_rise") == "high"
        assert derive_sensitivity(d, "wildfire") is None

    def test_wui_raises_wildfire_sensitivity(self) -> None:
        d = FacilityDetail(
            bldg_id="T-1", wildfire=WildfireFacility(**_wrap({"wui_classification": "interface"}))
        )
        assert derive_sensitivity(d, "wildfire") == "high"

    def test_hazard_specific_combines_worst_of_with_section_2(self) -> None:
        # §2 essential_services (medium) + §3 liquefaction inside (high) → high.
        d = FacilityDetail(
            bldg_id="T-1",
            operational=OperationalSensitivity(
                **_wrap({"essential_services_classification": "judicial_continuity"})
            ),
            earthquake=EarthquakeSpecific(**_wrap({"liquefaction_zone_status": "inside"})),
        )
        assert derive_sensitivity(d, "earthquake") == "high"


# --------------------------------------------------------------------------- #
# Pipeline application — integration
# --------------------------------------------------------------------------- #
class _FixedHazard(HazardAssessor):
    """Minimal hazard that returns a fixed result with no Tier 2 fields set."""

    required_sources: ClassVar[list[str]] = []

    def assess(
        self,
        facility: Facility,
        horizons: list,
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score="medium",
            service_life_score="high",
            indicator_results=[],
            risk_class=1,
        )


@pytest.fixture()
def _fake_hazard() -> Generator[str, None, None]:
    # Register a fixed hazard under the real "earthquake" id (an evacuation-group
    # hazard) so the pipeline exercises a real driver path. Load the builtins
    # first so earthquake.py's module-level @register runs once (before we swap
    # in the stand-in); setdefault in load_builtin_hazards then leaves the
    # stand-in in place during Pipeline init.
    load_builtin_hazards()
    saved = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.pop("earthquake", None)  # type: ignore[attr-defined]
    hazard_registry.register("earthquake")(_FixedHazard)
    yield "earthquake"
    hazard_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.update(saved)  # type: ignore[attr-defined]


def _portfolio(bldg_id: str) -> Portfolio:
    return Portfolio(
        facilities=[
            Facility(
                bldg_id=bldg_id,
                bldg_name="Fixture Facility",
                address="100 First St",
                city="Sacramento",
                county="Sacramento",
                property_type="Courthouse",
                latitude=38.58,
                longitude=-121.49,
            )
        ],
        source="test",
    )


def test_pipeline_derives_sensitivity_from_fixture_detail(_fake_hazard: str) -> None:
    # DEMO-A1 fixture §2: court_hours + serves_vulnerable=true + judicial_continuity.
    # For earthquake (evacuation): vulnerable→medium, judicial→medium → medium.
    pipeline = Pipeline(load_config())
    assessment = pipeline.assess_portfolio(
        _portfolio("DEMO-A1"),
        hazards=[_fake_hazard],
        details_dir="tests/fixtures/tier_2",
    )
    (fa,) = assessment.facilities
    assert fa.leed_row[_fake_hazard]["sensitivity"] == "medium"
    assert fa.hazard_results[0].sensitivity == "medium"


def test_pipeline_without_detail_leaves_placeholder(
    _fake_hazard: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CAL_RESILIENCE_DETAILS_DIR", raising=False)
    pipeline = Pipeline(load_config())
    assessment = pipeline.assess_portfolio(
        _portfolio("DEMO-A1"),
        hazards=[_fake_hazard],
        # no details_dir → detail is None → placeholder
    )
    (fa,) = assessment.facilities
    assert fa.leed_row[_fake_hazard]["sensitivity"] == "requires_site_assessment"
    assert fa.hazard_results[0].sensitivity is None
