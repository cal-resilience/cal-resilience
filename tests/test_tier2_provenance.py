"""Tier 2 provenance — contributors + conservative (min) confidence badge.

The ``derive_*_scored`` variants pair each derived LEED column level with the
Tier 2 fields that determined it; the confidence badge is the minimum
confidence across those contributors. The workbook writer surfaces this as a
cell comment plus an italic "confidence tint" for soft (low/unknown) evidence.
"""

from __future__ import annotations

from cal_resilience import load_config
from cal_resilience.hazards._tier2 import (
    derive_adaptive_capacity_scored,
    derive_potential_impact_scored,
    derive_sensitivity_scored,
)
from cal_resilience.hazards.base import Contributor, DerivedScore, HazardResult
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.excel_writer import build_leed_workbook
from cal_resilience.scoring.leed_v5 import assess_to_leed_row
from cal_resilience.tier2 import FacilityDetail, FieldMetadata
from cal_resilience.tier2.models import (
    EarthquakeSpecific,
    OperationalSensitivity,
    PowerAndWater,
)


def _fm(value: object, confidence: str = "high") -> FieldMetadata:
    return FieldMetadata(value=value, source=f"src-{value}", confidence=confidence)


# --------------------------------------------------------------------------- #
# DerivedScore.confidence — the conservative min
# --------------------------------------------------------------------------- #
class TestConfidenceBadge:
    def test_min_across_contributors(self) -> None:
        s = DerivedScore(
            "high",
            (
                Contributor("a", "sa", "high"),
                Contributor("b", "sb", "low"),
                Contributor("c", "sc", "medium"),
            ),
        )
        assert s.confidence == "low"

    def test_no_contributors_is_unknown(self) -> None:
        assert DerivedScore("high", ()).confidence == "unknown"


# --------------------------------------------------------------------------- #
# derive_*_scored — level + contributors
# --------------------------------------------------------------------------- #
class TestScored:
    def test_sensitivity_reports_only_winning_contributors_min_confidence(self) -> None:
        # detained → high (high conf) and liquefaction → high (low conf) both win;
        # essential_services → medium loses. Badge = min(high, low) = low.
        d = FacilityDetail(
            bldg_id="T-1",
            operational=OperationalSensitivity(
                serves_detained_populations=_fm(True, "high"),
                essential_services_classification=_fm("judicial_continuity", "high"),
            ),
            earthquake=EarthquakeSpecific(liquefaction_zone_status=_fm("inside", "low")),
        )
        scored = derive_sensitivity_scored(d, "earthquake")
        assert scored is not None
        assert scored.level == "high"
        fields = {c.field for c in scored.contributors}
        assert fields == {
            "operational.serves_detained_populations",
            "earthquake.liquefaction_zone_status",
        }  # the medium essential_services driver is not a winning contributor
        assert scored.confidence == "low"

    def test_sensitivity_none_when_no_detail(self) -> None:
        assert derive_sensitivity_scored(None, "earthquake") is None
        assert derive_sensitivity_scored(FacilityDetail(bldg_id="T-1"), "earthquake") is None

    def test_adaptive_reports_determining_dimension(self) -> None:
        # Only backup power populated (generator present → high); it determines
        # the score, so it is the contributor.
        d = FacilityDetail(
            bldg_id="T-1",
            resilience_systems=PowerAndWater(backup_generator_present=_fm(True, "medium")),
        )
        scored = derive_adaptive_capacity_scored(d, "earthquake")
        assert scored is not None
        assert scored.level == "high"
        assert [c.field for c in scored.contributors] == [
            "resilience_systems.backup_generator_present"
        ]
        assert scored.confidence == "medium"

    def test_potential_impact_reports_escalation_fields(self) -> None:
        d = FacilityDetail(
            bldg_id="T-1",
            operational=OperationalSensitivity(
                essential_services_classification=_fm("emergency_response", "low")
            ),
        )
        scored = derive_potential_impact_scored(d, "high_wind", "low", None, None)
        assert scored is not None
        assert scored.level == "high"  # emergency_response escalation
        assert [c.field for c in scored.contributors] == [
            "operational.essential_services_classification"
        ]
        assert scored.confidence == "low"


# --------------------------------------------------------------------------- #
# Writer — cell comment + confidence tint
# --------------------------------------------------------------------------- #
def test_writer_surfaces_provenance_comment_and_tint() -> None:
    facility = Facility(
        bldg_id="X-1",
        bldg_name="X",
        address="1 St",
        city="Sacramento",
        county="Sacramento",
        latitude=38.5,
        longitude=-121.5,
    )
    result = HazardResult(
        hazard_id="earthquake",
        facility_bldg_id="X-1",
        current_score="medium",
        service_life_score="high",
        indicator_results=[],
        risk_class=1,
        sensitivity="high",
        sensitivity_provenance=DerivedScore(
            "high",
            (Contributor("operational.essential_services_classification", "agency FMS", "low"),),
        ),
    )
    leed_row = assess_to_leed_row(facility, [result])
    wb = build_leed_workbook([(facility, [result], leed_row)], load_config().hazards)
    ws = wb["X-1"]

    commented = [c for r in ws.iter_rows() for c in r if c.comment is not None]
    assert commented, "expected a provenance comment on the derived Sensitivity cell"
    text = commented[0].comment.text
    assert "agency FMS" in text
    assert "Confidence: low" in text
    assert commented[0].font.italic is True  # low-confidence tint
