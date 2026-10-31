"""Tier 1 → Tier 2 Section-11 HAZUS flood-inventory derivation (issue #86).

Covers ``cal_resilience.portfolio.hazus_enrichment.derive_hazus_inventory``:
documented defaults fire with LOW-confidence ``"Default: …"`` provenance, real
Tier 2 values pass through, explicit Section-11 records win, the base is not
mutated, structure/content values derive from gross floor area, and the
guardrail that the HAZUS section never drives LEED columns 5-7.
"""

from __future__ import annotations

import pytest

from cal_resilience.hazards._tier2 import (
    derive_adaptive_capacity,
    derive_potential_impact,
    derive_sensitivity,
)
from cal_resilience.portfolio.hazus_enrichment import (
    DEFAULT_SOURCE_PREFIX,
    derive_hazus_inventory,
)
from cal_resilience.portfolio.schema import Facility
from cal_resilience.tier2.enums import (
    ConfidenceLevel,
    HazusFoundationType,
    HazusOccupancyClass,
)
from cal_resilience.tier2.metadata import FieldMetadata
from cal_resilience.tier2.models import FacilityDetail
from cal_resilience.tier2.storage import Tier2Storage


def _facility(**kw) -> Facility:
    base = dict(
        bldg_id="HZ-1",
        bldg_name="Courthouse",
        address="a",
        city="Sacramento",
        county="Sacramento",
        latitude=38.58,
        longitude=-121.49,
        property_type="Courthouse",
        building_gross_sf=40000.0,
    )
    base.update(kw)
    return Facility(**base)


class TestDefaultsFire:
    def test_all_six_fields_populated_for_bare_facility(self) -> None:
        detail = derive_hazus_inventory(_facility())
        inv = detail.hazus_flood
        assert inv.hazus_occupancy_class is not None
        assert inv.num_stories is not None
        assert inv.foundation_type is not None
        assert inv.first_floor_height_ft is not None
        assert inv.structure_replacement_value_usd is not None
        assert inv.content_value_usd is not None

    def test_defaults_carry_low_confidence_and_default_source(self) -> None:
        inv = derive_hazus_inventory(_facility()).hazus_flood
        for meta in (
            inv.hazus_occupancy_class,
            inv.num_stories,
            inv.foundation_type,
            inv.first_floor_height_ft,
            inv.structure_replacement_value_usd,
            inv.content_value_usd,
        ):
            assert meta.confidence == ConfidenceLevel.LOW
            assert meta.source.startswith(DEFAULT_SOURCE_PREFIX)

    def test_structural_default_values(self) -> None:
        inv = derive_hazus_inventory(_facility()).hazus_flood
        assert inv.num_stories.value == 2
        assert inv.foundation_type.value == HazusFoundationType.SLAB
        assert inv.first_floor_height_ft.value == pytest.approx(1.0)


class TestOccupancyMapping:
    @pytest.mark.parametrize(
        ("property_type", "expected"),
        [
            ("Courthouse", HazusOccupancyClass.GOV1),
            ("Office", HazusOccupancyClass.COM4),
            ("Jail", HazusOccupancyClass.GOV2),
            ("Warehouse/Storage", HazusOccupancyClass.IND2),
            ("Parking Structure", HazusOccupancyClass.COM1),
            (None, HazusOccupancyClass.COM1),  # falls back to config default
        ],
    )
    def test_occupancy_from_property_type(self, property_type, expected) -> None:
        inv = derive_hazus_inventory(_facility(property_type=property_type)).hazus_flood
        assert inv.hazus_occupancy_class.value == expected


class TestReplacementValues:
    def test_structure_value_is_area_times_unit_cost(self) -> None:
        # Courthouse → GOV1 → $350/sf; 40000 sf → $14.0M structure.
        inv = derive_hazus_inventory(_facility(building_gross_sf=40000.0)).hazus_flood
        assert inv.structure_replacement_value_usd.value == pytest.approx(40000.0 * 350.0)

    def test_content_value_is_structure_times_ratio(self) -> None:
        # GOV1 content ratio 1.0 → content == structure.
        inv = derive_hazus_inventory(_facility(building_gross_sf=40000.0)).hazus_flood
        assert inv.content_value_usd.value == pytest.approx(
            inv.structure_replacement_value_usd.value * 1.0
        )

    def test_industrial_content_ratio_exceeds_structure(self) -> None:
        # Warehouse → IND2 → $150/sf, content ratio 1.5.
        inv = derive_hazus_inventory(
            _facility(property_type="Warehouse/Storage", building_gross_sf=10000.0)
        ).hazus_flood
        assert inv.structure_replacement_value_usd.value == pytest.approx(10000.0 * 150.0)
        assert inv.content_value_usd.value == pytest.approx(10000.0 * 150.0 * 1.5)

    def test_missing_area_leaves_value_fields_unset(self) -> None:
        # No fabricated dollar values without a floor area (Land, Parking Lot).
        inv = derive_hazus_inventory(
            _facility(property_type="Land", building_gross_sf=None)
        ).hazus_flood
        assert inv.structure_replacement_value_usd is None
        assert inv.content_value_usd is None
        # The non-dollar structural defaults still fire.
        assert inv.first_floor_height_ft is not None

    def test_zero_area_leaves_value_fields_unset(self) -> None:
        inv = derive_hazus_inventory(_facility(building_gross_sf=0.0)).hazus_flood
        assert inv.structure_replacement_value_usd is None


class TestRealValuesPassThrough:
    def test_explicit_stories_reused_with_its_confidence(self) -> None:
        base = FacilityDetail(bldg_id="HZ-1")
        base.building.stories_above_grade = FieldMetadata(
            value=5, source="Owner FMS (field-verified)", confidence=ConfidenceLevel.HIGH
        )
        inv = derive_hazus_inventory(_facility(), base=base).hazus_flood
        assert inv.num_stories.value == 5
        assert inv.num_stories.confidence == ConfidenceLevel.HIGH
        assert not inv.num_stories.source.startswith(DEFAULT_SOURCE_PREFIX)

    def test_basement_flag_drives_foundation(self) -> None:
        base = FacilityDetail(bldg_id="HZ-1")
        base.flood.basement_present = FieldMetadata(
            value=True, source="site visit 2026-01-01", confidence=ConfidenceLevel.HIGH
        )
        inv = derive_hazus_inventory(_facility(), base=base).hazus_flood
        assert inv.foundation_type.value == HazusFoundationType.BASEMENT
        assert inv.foundation_type.confidence == ConfidenceLevel.HIGH

    def test_explicit_tier2_area_wins_over_tier1(self) -> None:
        base = FacilityDetail(bldg_id="HZ-1")
        base.building.gross_floor_area_sf = FieldMetadata(
            value=20000.0, source="Owner FMS", confidence=ConfidenceLevel.HIGH
        )
        # Tier 1 says 40000; Tier 2 record says 20000 → Tier 2 wins.
        inv = derive_hazus_inventory(_facility(building_gross_sf=40000.0), base=base).hazus_flood
        assert inv.structure_replacement_value_usd.value == pytest.approx(20000.0 * 350.0)
        assert "Tier 2 building.gross_floor_area_sf" in inv.structure_replacement_value_usd.source


class TestExplicitRecordWins:
    def test_populated_section11_field_not_overwritten(self) -> None:
        base = FacilityDetail(bldg_id="HZ-1")
        base.hazus_flood.first_floor_height_ft = FieldMetadata(
            value=4.5, source="survey 2026-02", confidence=ConfidenceLevel.HIGH
        )
        inv = derive_hazus_inventory(_facility(), base=base).hazus_flood
        assert inv.first_floor_height_ft.value == pytest.approx(4.5)
        assert inv.first_floor_height_ft.confidence == ConfidenceLevel.HIGH

    def test_explicit_occupancy_drives_cost_lookup(self) -> None:
        # A Courthouse (would map GOV1/$350) but explicit occupancy IND2/$150.
        base = FacilityDetail(bldg_id="HZ-1")
        base.hazus_flood.hazus_occupancy_class = FieldMetadata(
            value=HazusOccupancyClass.IND2, source="survey", confidence=ConfidenceLevel.HIGH
        )
        inv = derive_hazus_inventory(_facility(building_gross_sf=10000.0), base=base).hazus_flood
        assert inv.structure_replacement_value_usd.value == pytest.approx(10000.0 * 150.0)

    def test_base_is_not_mutated(self) -> None:
        base = FacilityDetail(bldg_id="HZ-1")
        derive_hazus_inventory(_facility(), base=base)
        assert base.hazus_flood.hazus_occupancy_class is None
        assert base.hazus_flood.structure_replacement_value_usd is None


class TestSectionIsolation:
    def test_only_section_11_is_written(self) -> None:
        detail = derive_hazus_inventory(_facility())
        # Reads §1/§4 but writes only §11 — sections 1-10 stay empty.
        assert detail.building.model_dump(exclude_none=True) == {}
        assert detail.flood.model_dump(exclude_none=True) == {}
        assert detail.operational.model_dump(exclude_none=True) == {}
        assert detail.interventions == []


class TestColumns5to7Guardrail:
    """Section 11 must never light up LEED columns 5-7 (detail-driven only)."""

    def test_hazus_enriched_only_detail_does_not_drive_columns_5_to_7(self) -> None:
        detail = derive_hazus_inventory(_facility(property_type="Jail"))
        for hazard_id in ("wildfire", "earthquake", "flooding", "drought"):
            assert derive_sensitivity(detail, hazard_id) is None
            assert derive_adaptive_capacity(detail, hazard_id) is None
            assert derive_potential_impact(detail, hazard_id, "high", None, None) is None


class TestYamlRoundTrip:
    def test_section11_survives_storage_round_trip(self, tmp_path) -> None:
        detail = derive_hazus_inventory(_facility(building_gross_sf=40000.0))
        store = Tier2Storage(base_dir=tmp_path)
        store.save(detail)
        loaded = store.load("HZ-1")
        assert loaded is not None
        assert loaded.hazus_flood.hazus_occupancy_class.value == HazusOccupancyClass.GOV1
        assert loaded.hazus_flood.structure_replacement_value_usd.value == pytest.approx(
            40000.0 * 350.0
        )
        assert loaded.hazus_flood.foundation_type.value == HazusFoundationType.SLAB


class TestFieldCounts:
    def test_full_derivation_populates_six_section11_fields(self) -> None:
        detail = derive_hazus_inventory(_facility(building_gross_sf=40000.0))
        # A bare facility with area → all six Section-11 fields populated.
        populated = sum(
            v is not None for v in detail.hazus_flood.model_dump(exclude_none=False).values()
        )
        assert populated == 6
