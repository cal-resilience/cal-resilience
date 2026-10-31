"""Tier 2 §10 completed-intervention supporting boost (cols 6 + 7).

A completed ResilienceIntervention targeting the hazard is a hardening-tier
signal for Adaptive Capacity (can lift the score) and a subtract-by-rank
reduction for Potential Impact — but it can never lower Potential Impact below
a §9 prior-incident escalation ("no complete deletion" of demonstrated harm).
"""

from __future__ import annotations

from datetime import date

from cal_resilience.hazards._tier2 import derive_adaptive_capacity, derive_potential_impact
from cal_resilience.tier2 import FacilityDetail, FieldMetadata
from cal_resilience.tier2.models import (
    IncidentRecord,
    InsuranceAndIncidents,
    PowerAndWater,
    ResilienceIntervention,
)


def _intervention(
    *, itype: str = "hardening", hazard: str = "earthquake", status: str = "complete"
) -> ResilienceIntervention:
    return ResilienceIntervention(
        intervention_id="IV-1", intervention_type=itype, target_hazard=hazard, status=status
    )


def _incident_detail(incident_type: str, *interventions: ResilienceIntervention) -> FacilityDetail:
    return FacilityDetail(
        bldg_id="T-1",
        insurance_history=InsuranceAndIncidents(
            prior_climate_or_hazard_incidents=FieldMetadata(
                value=[IncidentRecord(incident_date=date(2020, 1, 1), incident_type=incident_type)],
                source="test",
            )
        ),
        interventions=list(interventions),
    )


# --------------------------------------------------------------------------- #
# Adaptive Capacity (col 6) — hardening-tier boost
# --------------------------------------------------------------------------- #
class TestAdaptiveBoost:
    def test_completed_intervention_lifts_weak_generic(self) -> None:
        # Generic earthquake capacity is weak (generator absent → low), but a
        # completed hardening intervention lifts the result to high.
        d = FacilityDetail(
            bldg_id="T-1",
            resilience_systems=PowerAndWater(
                backup_generator_present=FieldMetadata(value=False, source="test")
            ),
            interventions=[_intervention()],
        )
        assert derive_adaptive_capacity(d, "earthquake") == "high"

    def test_intervention_alone_produces_a_value(self) -> None:
        d = FacilityDetail(bldg_id="T-1", interventions=[_intervention()])
        assert derive_adaptive_capacity(d, "earthquake") == "high"

    def test_intervention_type_levels(self) -> None:
        d = FacilityDetail(bldg_id="T-1", interventions=[_intervention(itype="procedural")])
        assert derive_adaptive_capacity(d, "earthquake") == "medium"

    def test_non_complete_intervention_no_boost(self) -> None:
        d = FacilityDetail(bldg_id="T-1", interventions=[_intervention(status="proposed")])
        assert derive_adaptive_capacity(d, "earthquake") is None

    def test_intervention_for_other_hazard_no_boost(self) -> None:
        d = FacilityDetail(bldg_id="T-1", interventions=[_intervention(hazard="flooding")])
        assert derive_adaptive_capacity(d, "earthquake") is None


# --------------------------------------------------------------------------- #
# Potential Impact (col 7) — reduction, floored at the §9 incident level
# --------------------------------------------------------------------------- #
class TestImpactReduction:
    def test_completed_intervention_lowers_impact(self) -> None:
        # base worst(high, high)=high; no prior incident → reduction applies.
        d = FacilityDetail(bldg_id="T-1", interventions=[_intervention()])
        assert derive_potential_impact(d, "earthquake", "high", "high", None) == "medium"

    def test_no_complete_deletion_of_prior_incident(self) -> None:
        # A prior earthquake incident forces high; a completed intervention may
        # lower other contributions but not erase the demonstrated incident.
        d = _incident_detail("earthquake structural damage", _intervention())
        assert derive_potential_impact(d, "earthquake", "low", None, None) == "high"

    def test_intervention_alone_does_not_create_a_value(self) -> None:
        # No sensitivity, no §9/§2 escalation → placeholder despite the
        # intervention (you cannot lower an impact that was never anchored).
        d = FacilityDetail(bldg_id="T-1", interventions=[_intervention()])
        assert derive_potential_impact(d, "earthquake", "high", None, None) is None
