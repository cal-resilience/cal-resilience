"""Tier 2 → LEED column-7 Potential Impact derivation.

Covers ``cal_resilience.hazards._tier2.derive_potential_impact`` — the hybrid of
a formula base (worst-of service_life x sensitivity, reduced by adaptive
capacity via subtract-by-rank) escalated by §9 incidents / §2 essential
services — and its application through the pipeline. Detail-gated: no Tier 2
anchor → ``None`` → placeholder.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import date
from typing import ClassVar

import pytest

from cal_resilience import load_config
from cal_resilience.hazards import load_builtin_hazards
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.hazards._tier2 import derive_potential_impact
from cal_resilience.hazards.base import HazardAssessor, HazardResult
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.schema import Facility, Portfolio
from cal_resilience.tier2 import FacilityDetail, FieldMetadata
from cal_resilience.tier2.models import (
    EarthquakeSpecific,
    FloodAndSLR,
    IncidentRecord,
    InsuranceAndIncidents,
    OperationalSensitivity,
)


def _fm(value: object) -> FieldMetadata:
    return FieldMetadata(value=value, source="test")


def _detail(
    *,
    essential: str | None = None,
    insurance: str | None = None,
    incidents: list[str] | None = None,
) -> FacilityDetail:
    """Build a FacilityDetail with the given §2 / §9 escalation signals."""
    op = OperationalSensitivity()
    if essential is not None:
        op = OperationalSensitivity(
            essential_services_classification=FieldMetadata(value=essential, source="test")
        )
    ins_kwargs: dict = {}
    if insurance is not None:
        ins_kwargs["current_insurance_status"] = FieldMetadata(value=insurance, source="test")
    if incidents is not None:
        records = [
            IncidentRecord(incident_date=date(2020, 8, 19), incident_type=t) for t in incidents
        ]
        ins_kwargs["prior_climate_or_hazard_incidents"] = FieldMetadata(
            value=records, source="test"
        )
    return FacilityDetail(
        bldg_id="T-1", operational=op, insurance_history=InsuranceAndIncidents(**ins_kwargs)
    )


# --------------------------------------------------------------------------- #
# derive_potential_impact — unit
# --------------------------------------------------------------------------- #
class TestDerivePotentialImpact:
    def test_none_detail_returns_none(self) -> None:
        assert derive_potential_impact(None, "earthquake", "high", "high", None) is None

    def test_detail_gated_service_life_alone_is_not_enough(self) -> None:
        # No sensitivity and no §9/§2 signal → placeholder even though the
        # Class-1 service_life is high.
        assert derive_potential_impact(_detail(), "earthquake", "high", None, None) is None

    def test_formula_base_worst_of(self) -> None:
        # worst-of(service_life=high, sensitivity=medium) = high; no adaptive.
        assert derive_potential_impact(_detail(), "earthquake", "high", "medium", None) == "high"

    def test_adaptive_capacity_subtract_by_rank(self) -> None:
        # base high(3) - reduction[high]=2 → low.
        assert derive_potential_impact(_detail(), "earthquake", "high", "high", "high") == "low"
        # base high(3) - reduction[medium]=1 → medium.
        assert (
            derive_potential_impact(_detail(), "earthquake", "high", "high", "medium") == "medium"
        )
        # low adaptive is neutral (reduction 0).
        assert derive_potential_impact(_detail(), "earthquake", "high", "high", "low") == "high"

    def test_essential_services_escalation_overrides_adaptive_reduction(self) -> None:
        # base worst(low,low)=1 -2 = clamp; emergency_response escalates to high.
        d = _detail(essential="emergency_response")
        assert derive_potential_impact(d, "earthquake", "low", "low", "high") == "high"

    def test_prior_incident_matching_hazard_escalates(self) -> None:
        d = _detail(incidents=["wildfire smoke event, Bay Area"])
        # Unlocked by the §9 incident (sensitivity None); "smoke" matches.
        assert derive_potential_impact(d, "wildfire_smoke", "medium", None, None) == "high"

    def test_prior_incident_not_matching_hazard_does_not_escalate(self) -> None:
        d = _detail(incidents=["flood damage to basement"])
        # No keyword match for earthquake and no other signal → placeholder.
        assert derive_potential_impact(d, "earthquake", "high", None, None) is None

    def test_insurance_gap_escalates(self) -> None:
        d = _detail(insurance="uninsured")
        assert derive_potential_impact(d, "earthquake", "low", None, None) == "high"

    def test_fully_insured_is_not_a_signal(self) -> None:
        d = _detail(insurance="fully_insured")
        assert derive_potential_impact(d, "earthquake", "high", None, None) is None

    def test_na_service_life_is_skipped(self) -> None:
        # "NA" contributes nothing to the base; sensitivity anchors it.
        assert derive_potential_impact(_detail(), "earthquake", "NA", "medium", None) == "medium"


class TestHazardSpecificEscalation:
    """§3/§4 direct consequence escalations, which can also anchor col 7."""

    def test_collapse_prevention_escalates_and_anchors(self) -> None:
        # A collapse-prevention-only building → high, even with no other anchor.
        d = FacilityDetail(
            bldg_id="T-1",
            earthquake=EarthquakeSpecific(asce_41_performance_level=_fm("collapse_prevention")),
        )
        assert derive_potential_impact(d, "earthquake", "low", None, None) == "high"

    def test_life_safety_is_medium(self) -> None:
        d = FacilityDetail(
            bldg_id="T-1",
            earthquake=EarthquakeSpecific(asce_41_performance_level=_fm("life_safety")),
        )
        assert derive_potential_impact(d, "earthquake", "low", None, None) == "medium"

    def test_earthquake_escalation_scoped(self) -> None:
        # §3 escalation must not apply to a non-earthquake hazard.
        d = FacilityDetail(
            bldg_id="T-1",
            earthquake=EarthquakeSpecific(asce_41_performance_level=_fm("collapse_prevention")),
        )
        assert derive_potential_impact(d, "flooding", "low", None, None) is None

    def test_critical_equipment_below_finish_floor_escalates(self) -> None:
        d = FacilityDetail(
            bldg_id="T-1",
            flood=FloodAndSLR(
                finish_floor_elevation_navd88_feet=_fm(10.0),
                critical_equipment_elevation_feet=_fm(8.0),  # below FFE → high
            ),
        )
        assert derive_potential_impact(d, "flooding", "low", None, None) == "high"
        assert derive_potential_impact(d, "sea_level_rise", "low", None, None) == "high"

    def test_critical_equipment_above_finish_floor_no_escalation(self) -> None:
        d = FacilityDetail(
            bldg_id="T-1",
            flood=FloodAndSLR(
                finish_floor_elevation_navd88_feet=_fm(10.0),
                critical_equipment_elevation_feet=_fm(12.0),  # above FFE → no signal
            ),
        )
        # No other anchor → placeholder.
        assert derive_potential_impact(d, "flooding", "high", None, None) is None


# --------------------------------------------------------------------------- #
# Pipeline application — integration
# --------------------------------------------------------------------------- #
class _FixedHazard(HazardAssessor):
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
def _fake_smoke() -> Generator[str, None, None]:
    # Swap a fixed hazard in under the real "wildfire_smoke" id so DEMO-A1's §9
    # "wildfire smoke" incident matches; load builtins first so its module-level
    # @register runs once before the swap.
    load_builtin_hazards()
    saved = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.pop("wildfire_smoke", None)  # type: ignore[attr-defined]
    hazard_registry.register("wildfire_smoke")(_FixedHazard)
    yield "wildfire_smoke"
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


def test_pipeline_derives_potential_impact_from_fixture_detail(_fake_smoke: str) -> None:
    # DEMO-A1 for wildfire_smoke: sensitivity=medium, adaptive=high, service_life=high.
    # base = worst(high, medium)=high; -2 (adaptive high) → low; but the §9
    # wildfire-smoke incident escalates to high → demonstrated impact wins.
    pipeline = Pipeline(load_config())
    assessment = pipeline.assess_portfolio(
        _portfolio("DEMO-A1"),
        hazards=[_fake_smoke],
        details_dir="tests/fixtures/tier_2",
    )
    (fa,) = assessment.facilities
    assert fa.leed_row[_fake_smoke]["potential_impact"] == "high"
    assert fa.hazard_results[0].potential_impact == "high"


def test_pipeline_without_detail_leaves_placeholder(
    _fake_smoke: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CAL_RESILIENCE_DETAILS_DIR", raising=False)
    pipeline = Pipeline(load_config())
    assessment = pipeline.assess_portfolio(_portfolio("DEMO-A1"), hazards=[_fake_smoke])
    (fa,) = assessment.facilities
    assert fa.leed_row[_fake_smoke]["potential_impact"] == "requires_site_assessment"
    assert fa.hazard_results[0].potential_impact is None
