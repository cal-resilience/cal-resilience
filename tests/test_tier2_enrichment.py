"""SPI record → Tier 2 enrichment (proposal 0006 capability 3, bounded slice).

Covers ``cal_resilience.portfolio.tier2_enrichment`` — writing agency-record
Section-1 fields (``year_built``, ``gross_floor_area_sf``) from a Tier 1
``Facility`` with a provenance badge, the explicit-records-win rule, and the
**guardrail** that encodes the issue #77 decision: SPI record data never drives
LEED columns 5-7 (those stay detail-driven from sections 2-10).
"""

from __future__ import annotations

from cal_resilience.hazards._tier2 import (
    derive_adaptive_capacity,
    derive_potential_impact,
    derive_sensitivity,
)
from cal_resilience.portfolio.schema import Facility
from cal_resilience.portfolio.tier2_enrichment import enrich_from_spi
from cal_resilience.tier2.enums import ConfidenceLevel
from cal_resilience.tier2.metadata import FieldMetadata
from cal_resilience.tier2.models import FacilityDetail


def _facility(**kw) -> Facility:
    base = dict(
        bldg_id="SPI-1-1",
        bldg_name="Structure",
        address="a",
        city="c",
        county="Napa",
        latitude=38.0,
        longitude=-121.0,
    )
    base.update(kw)
    return Facility(**base)


class TestEnrichFromSpi:
    def test_writes_record_fields_with_provenance(self) -> None:
        fac = _facility(construction_year=1974, building_gross_sf=42000.0, property_type="Jail")
        detail = enrich_from_spi(fac)
        assert detail.building.year_built is not None
        assert detail.building.year_built.value == 1974
        assert "Yr_Built" in detail.building.year_built.source
        assert "State Property Inventory" in detail.building.year_built.source
        assert detail.building.year_built.confidence == ConfidenceLevel.MEDIUM
        assert detail.building.gross_floor_area_sf.value == 42000.0
        assert detail.building.gross_floor_area_sf.confidence == ConfidenceLevel.MEDIUM

    def test_missing_tier1_fields_are_not_written(self) -> None:
        fac = _facility(construction_year=None, building_gross_sf=None)
        detail = enrich_from_spi(fac)
        assert detail.building.year_built is None
        assert detail.building.gross_floor_area_sf is None

    def test_explicit_record_wins(self) -> None:
        fac = _facility(construction_year=1974)
        base = FacilityDetail(bldg_id="SPI-1-1")
        base.building.year_built = FieldMetadata(
            value=1980, source="Owner FMS (field-verified)", confidence=ConfidenceLevel.HIGH
        )
        detail = enrich_from_spi(fac, base=base)
        # The explicit high-confidence value is not overwritten by the SPI record.
        assert detail.building.year_built.value == 1980
        assert detail.building.year_built.confidence == ConfidenceLevel.HIGH

    def test_base_is_not_mutated(self) -> None:
        fac = _facility(construction_year=1974)
        base = FacilityDetail(bldg_id="SPI-1-1")
        enrich_from_spi(fac, base=base)
        assert base.building.year_built is None  # deep-copied, original untouched

    def test_enrichment_never_populates_sections_2_to_10(self) -> None:
        fac = _facility(construction_year=1974, building_gross_sf=42000.0, property_type="Jail")
        detail = enrich_from_spi(fac)
        # Only Section 1 (building) may be populated; §2-§10 stay empty.
        assert detail.operational.model_dump(exclude_none=True) == {}
        assert detail.earthquake.model_dump(exclude_none=True) == {}
        assert detail.wildfire.model_dump(exclude_none=True) == {}
        assert detail.interventions == []


class TestColumns5to7Guardrail:
    """The issue #77 decision, encoded: SPI record data must not drive cols 5-7."""

    def test_spi_enriched_only_detail_does_not_drive_columns_5_to_7(self) -> None:
        # A Jail with a construction year + floor area — the property_type that a
        # property-type inference would happily turn into a sensitivity level.
        fac = _facility(construction_year=1974, building_gross_sf=42000.0, property_type="Jail")
        detail = enrich_from_spi(fac)
        for hazard_id in ("wildfire", "earthquake", "flooding", "drought"):
            assert derive_sensitivity(detail, hazard_id) is None
            assert derive_adaptive_capacity(detail, hazard_id) is None
            assert derive_potential_impact(detail, hazard_id, "high", None, None) is None
