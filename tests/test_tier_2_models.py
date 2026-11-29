"""Unit tests for cal_resilience.tier2 Pydantic models."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from cal_resilience.tier2 import FacilityDetail, FieldMetadata
from cal_resilience.tier2.enums import (
    AACECostClass,
    BMSSophistication,
    BuildingHeightCategory,
    ConfidenceLevel,
    EssentialServicesClass,
    HVACSystemType,
    InterventionStatus,
    InterventionType,
    OperationalPattern,
    RiskCategoryASCE7,
    WUIClass,
)
from cal_resilience.tier2.models import (
    BuildingCharacterization,
    EarthquakeSpecific,
    HeatAndCold,
    IncidentRecord,
    InsuranceAndIncidents,
    OperationalSensitivity,
    OperationsMaintenance,
    PowerAndWater,
    ResilienceIntervention,
    WildfireFacility,
)


class TestEmptyRecord:
    def test_empty_facility_detail_valid(self) -> None:
        d = FacilityDetail(bldg_id="SITE-07")
        assert d.bldg_id == "SITE-07"
        assert d.schema_version == "0.1"
        assert d.populated_field_count() == 0
        # All ten section sub-models default-construct.
        assert d.building.stories_above_grade is None
        assert d.operational.operational_pattern is None
        assert d.interventions == []

    def test_total_field_count_is_90(self) -> None:
        # Schema spec claims 80 fields; with the cleaner sub-field
        # decomposition the implementation lands at 82, plus the two
        # Section-1 SPI-record targets (year_built, gross_floor_area_sf)
        # added for enrichment (issue #77) → 84, plus the six Section-11
        # HAZUS flood-inventory fields (issue #86) → 90. This test pins the
        # count so future edits surface explicitly.
        d = FacilityDetail(bldg_id="X")
        assert d.total_field_count() == 90

    def test_blank_bldg_id_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FacilityDetail(bldg_id="")


class TestFieldMetadata:
    def test_minimal_field_metadata(self) -> None:
        fm = FieldMetadata[int](value=14, source="public records")
        assert fm.value == 14
        assert fm.source == "public records"
        assert fm.confidence == ConfidenceLevel.UNKNOWN

    def test_all_fields_populated(self) -> None:
        fm = FieldMetadata[int](
            value=14,
            source="SF Building Department, 2024-12 record",
            confidence=ConfidenceLevel.HIGH,
            last_updated=date(2026, 4, 26),
            last_reviewed_by="sloana",
            notes="surveyed 2024-12",
        )
        assert fm.confidence == ConfidenceLevel.HIGH
        assert fm.last_reviewed_by == "sloana"

    def test_blank_source_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FieldMetadata[int](value=14, source="")


class TestSectionSubModels:
    def test_building_characterization_partial(self) -> None:
        b = BuildingCharacterization(
            stories_above_grade=FieldMetadata(
                value=14, source="public records", confidence=ConfidenceLevel.HIGH
            ),
            building_height_category=FieldMetadata(
                value=BuildingHeightCategory.HIGH_RISE,
                source="derived from stories_above_grade",
                confidence=ConfidenceLevel.HIGH,
            ),
        )
        assert b.stories_above_grade.value == 14
        assert b.building_height_category.value == BuildingHeightCategory.HIGH_RISE
        # Untouched fields stay None.
        assert b.foundation_type is None

    def test_invalid_enum_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BuildingCharacterization(
                risk_category_asce_7=FieldMetadata(
                    value="bogus",
                    source="bad",
                    confidence=ConfidenceLevel.LOW,
                )
            )

    def test_all_ten_sections_default_constructible(self) -> None:
        # If any section sub-model regresses, instantiation fails.
        for cls in (
            BuildingCharacterization,
            OperationalSensitivity,
            EarthquakeSpecific,
            WildfireFacility,
            HeatAndCold,
            PowerAndWater,
            OperationsMaintenance,
            InsuranceAndIncidents,
        ):
            cls()  # default construct should not raise


class TestRoundTrip:
    def test_dict_roundtrip(self) -> None:
        d1 = FacilityDetail(
            bldg_id="SITE-05",
            last_record_review=date(2026, 4, 26),
            building=BuildingCharacterization(
                stories_above_grade=FieldMetadata(
                    value=4, source="SF assessor", confidence=ConfidenceLevel.HIGH
                ),
                risk_category_asce_7=FieldMetadata(
                    value=RiskCategoryASCE7.III,
                    source="Inference: courthouse → III",
                    confidence=ConfidenceLevel.LOW,
                ),
            ),
            operational=OperationalSensitivity(
                operational_pattern=FieldMetadata(
                    value=OperationalPattern.COURT_HOURS,
                    source="building program",
                    confidence=ConfidenceLevel.HIGH,
                ),
                essential_services_classification=FieldMetadata(
                    value=EssentialServicesClass.JUDICIAL_CONTINUITY,
                    source="LEED Risk Category mapping",
                    confidence=ConfidenceLevel.HIGH,
                ),
            ),
        )
        data = d1.model_dump()
        d2 = FacilityDetail.model_validate(data)
        assert d2 == d1
        # Verify the round-trip preserves enum values.
        assert d2.building.risk_category_asce_7.value == RiskCategoryASCE7.III

    def test_yaml_friendly_dump(self) -> None:
        # mode='json' produces strings for enums and dates, suitable for YAML.
        import yaml

        d = FacilityDetail(
            bldg_id="SITE-05",
            last_record_review=date(2026, 4, 26),
            building=BuildingCharacterization(
                risk_category_asce_7=FieldMetadata(
                    value=RiskCategoryASCE7.III,
                    source="Inference",
                    confidence=ConfidenceLevel.LOW,
                ),
            ),
        )
        data = d.model_dump(mode="json", exclude_none=True)
        text = yaml.safe_dump(data)
        assert "SITE-05" in text
        assert "iii" in text  # enum lowered to its string value
        # And it round-trips back through the model.
        reloaded = FacilityDetail.model_validate(yaml.safe_load(text))
        assert reloaded.building.risk_category_asce_7.value == RiskCategoryASCE7.III


class TestInterventions:
    def test_intervention_record(self) -> None:
        intervention = ResilienceIntervention(
            intervention_id="HVAC-01",
            intervention_type=InterventionType.HARDENING,
            target_hazard="extreme_heat",
            status=InterventionStatus.PROPOSED,
            aace_cost_class=AACECostClass.CLASS_4,
            estimated_cost_usd_low=2_500_000,
            estimated_cost_usd_high=4_000_000,
            estimated_benefit_qualitative=(
                "Replace 1990s RTUs with high-efficiency VRF; " "improves cooling redundancy."
            ),
            champion_identified=True,
            implementation_timeline_year=2028,
        )
        d = FacilityDetail(bldg_id="SITE-05", interventions=[intervention])
        assert d.populated_field_count() == 1
        assert d.interventions[0].intervention_type == InterventionType.HARDENING


class TestPopulatedFieldCount:
    def test_counts_per_section(self) -> None:
        d = FacilityDetail(
            bldg_id="X",
            building=BuildingCharacterization(
                stories_above_grade=FieldMetadata(
                    value=4, source="x", confidence=ConfidenceLevel.HIGH
                ),
                stories_below_grade=FieldMetadata(
                    value=1, source="x", confidence=ConfidenceLevel.HIGH
                ),
            ),
            operational=OperationalSensitivity(
                serves_detained_populations=FieldMetadata(
                    value=False, source="x", confidence=ConfidenceLevel.HIGH
                ),
            ),
            envelope=HeatAndCold(
                hvac_system_type=FieldMetadata(
                    value=HVACSystemType.PACKAGE_RTU,
                    source="x",
                    confidence=ConfidenceLevel.MEDIUM,
                ),
            ),
            wildfire=WildfireFacility(
                wui_classification=FieldMetadata(
                    value=WUIClass.URBAN,
                    source="x",
                    confidence=ConfidenceLevel.HIGH,
                ),
            ),
            operations=OperationsMaintenance(
                building_management_system_sophistication=FieldMetadata(
                    value=BMSSophistication.PROGRAMMABLE,
                    source="x",
                    confidence=ConfidenceLevel.MEDIUM,
                ),
            ),
        )
        assert d.populated_field_count() == 6


class TestIncidentRecord:
    def test_incident_record_valid(self) -> None:
        incident = IncidentRecord(
            incident_date=date(2020, 8, 19),
            incident_type="wildfire smoke",
            downtime_hours=48.0,
            cost_usd=15_000,
            narrative="Bay Area smoke event; HVAC filtration overwhelmed.",
        )
        assert incident.incident_type == "wildfire smoke"
        # Embed inside InsuranceAndIncidents.
        i = InsuranceAndIncidents(
            prior_climate_or_hazard_incidents=FieldMetadata(
                value=[incident],
                source="FMS incident log",
                confidence=ConfidenceLevel.HIGH,
            )
        )
        assert i.prior_climate_or_hazard_incidents.value[0] == incident
