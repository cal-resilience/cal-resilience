"""Unit tests for cal_resilience.tier2.inference."""

from __future__ import annotations

import pytest

from cal_resilience.portfolio.schema import Facility
from cal_resilience.tier2 import (
    BuildingCharacterization,
    FacilityDetail,
    FieldMetadata,
    OperationalSensitivity,
    Tier2Inferencer,
    Tier2Resolver,
)
from cal_resilience.tier2.enums import (
    ConfidenceLevel,
    OperationalPattern,
    RiskCategoryASCE7,
)


def _facility(
    bldg_id: str = "X-1",
    property_type: str = "Courthouse",
    construction_year: int | None = None,
) -> Facility:
    return Facility(
        bldg_id=bldg_id,
        bldg_name=f"{property_type} {bldg_id}",
        address="",
        city="X",
        county="X",
        property_type=property_type,
        construction_year=construction_year,
        latitude=37.0,
        longitude=-122.0,
    )


class TestRiskCategoryInference:
    @pytest.mark.parametrize(
        "property_type,expected",
        [
            ("Jail", RiskCategoryASCE7.IV),
            ("Courthouse", RiskCategoryASCE7.III),
            ("Office", RiskCategoryASCE7.II),
            ("Modular", RiskCategoryASCE7.II),
            ("Warehouse/Storage", RiskCategoryASCE7.II),
            ("Parking Structure", RiskCategoryASCE7.II),
        ],
    )
    def test_property_type_drives_category(
        self, property_type: str, expected: RiskCategoryASCE7
    ) -> None:
        inferencer = Tier2Inferencer()
        f = _facility(property_type=property_type)
        d = inferencer.infer(f)
        assert d.building.risk_category_asce_7 is not None
        assert d.building.risk_category_asce_7.value == expected
        assert d.building.risk_category_asce_7.confidence == ConfidenceLevel.LOW
        assert "Inference rule" in d.building.risk_category_asce_7.source


class TestChapter7AInference:
    def test_pre_2008_inferred_false(self) -> None:
        inferencer = Tier2Inferencer()
        f = _facility(construction_year=2005)
        d = inferencer.infer(f)
        assert d.wildfire.chapter_7a_compliant is not None
        assert d.wildfire.chapter_7a_compliant.value is False
        assert d.wildfire.chapter_7a_compliant.confidence == ConfidenceLevel.LOW

    def test_post_2008_not_inferred(self) -> None:
        inferencer = Tier2Inferencer()
        f = _facility(construction_year=2010)
        d = inferencer.infer(f)
        # Post-2008 buildings *might* be compliant but we don't infer
        # the value — explicit Tier 2 needs to confirm.
        assert d.wildfire.chapter_7a_compliant is None

    def test_no_construction_year_no_inference(self) -> None:
        inferencer = Tier2Inferencer()
        f = _facility(construction_year=None)
        d = inferencer.infer(f)
        assert d.wildfire.chapter_7a_compliant is None
        assert d.earthquake.seismic_design_code_year is None


class TestSeismicDesignYear:
    def test_construction_year_carries_through(self) -> None:
        inferencer = Tier2Inferencer()
        f = _facility(construction_year=1998)
        d = inferencer.infer(f)
        assert d.earthquake.seismic_design_code_year is not None
        assert d.earthquake.seismic_design_code_year.value == 1998
        # MEDIUM confidence — year is well-known but code mapping is approximate.
        assert d.earthquake.seismic_design_code_year.confidence == ConfidenceLevel.MEDIUM


class TestResolver:
    def test_no_explicit_returns_inferred(self) -> None:
        f = _facility(construction_year=1998, property_type="Courthouse")
        inferencer = Tier2Inferencer()
        inferred = inferencer.infer(f)
        merged = Tier2Resolver().resolve(None, inferred)
        assert merged is inferred  # same instance, no copy needed

    def test_explicit_overrides_inferred(self) -> None:
        f = _facility(construction_year=2005, property_type="Courthouse")
        inferencer = Tier2Inferencer()
        inferred = inferencer.infer(f)
        # Inferred carries: risk=III (low), seismic_year=2005 (med),
        # chapter_7a=False (low).
        explicit = FacilityDetail(
            bldg_id=f.bldg_id,
            building=BuildingCharacterization(
                # Override risk to IV (e.g. retrofitted to higher category)
                risk_category_asce_7=FieldMetadata(
                    value=RiskCategoryASCE7.IV,
                    source="ASCE 41 Tier 3 evaluation, 2024",
                    confidence=ConfidenceLevel.HIGH,
                ),
            ),
        )
        merged = Tier2Resolver().resolve(explicit, inferred)
        # Explicit wins for risk_category.
        assert merged.building.risk_category_asce_7.value == RiskCategoryASCE7.IV
        assert merged.building.risk_category_asce_7.confidence == ConfidenceLevel.HIGH
        # Inferred fills the gap on seismic_design_code_year.
        assert merged.earthquake.seismic_design_code_year.value == 2005
        # Inferred fills the gap on chapter_7a_compliant.
        assert merged.wildfire.chapter_7a_compliant.value is False

    def test_explicit_partial_record_inference_fills_gaps(self) -> None:
        f = _facility(construction_year=2005, property_type="Jail")
        inferencer = Tier2Inferencer()
        inferred = inferencer.infer(f)
        # Explicit covers operational only — leaves all building / earthquake
        # / wildfire fields to inference.
        explicit = FacilityDetail(
            bldg_id=f.bldg_id,
            operational=OperationalSensitivity(
                operational_pattern=FieldMetadata(
                    value=OperationalPattern.TWENTY_FOUR_SEVEN,
                    source="building program",
                    confidence=ConfidenceLevel.HIGH,
                ),
            ),
        )
        merged = Tier2Resolver().resolve(explicit, inferred)
        # Explicit operational preserved.
        assert merged.operational.operational_pattern.value == OperationalPattern.TWENTY_FOUR_SEVEN
        # Inferred building / earthquake / wildfire flow through.
        assert merged.building.risk_category_asce_7.value == RiskCategoryASCE7.IV
        assert merged.earthquake.seismic_design_code_year.value == 2005
        assert merged.wildfire.chapter_7a_compliant.value is False

    def test_bldg_id_mismatch_raises(self) -> None:
        explicit = FacilityDetail(bldg_id="A-1")
        inferred = FacilityDetail(bldg_id="B-1")
        with pytest.raises(ValueError, match="bldg_id"):
            Tier2Resolver().resolve(explicit, inferred)
