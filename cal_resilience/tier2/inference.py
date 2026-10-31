"""Minimal Tier 1 → Tier 2 inference layer.

Several Tier 2 fields are plausibly inferable from Tier 1 data with
``confidence: low``. This module implements the **minimal** v0.1
subset: categorical and boolean rules only. Era-based numerical
inferences (envelope R-values, seismic-design-level periods) require
Title 24 vintage tables and similar lookup content that hasn't been
sourced yet — those land in a follow-up session.

Resolution policy
-----------------
:class:`Tier2Resolver` combines explicit Tier 2 records with
inferred values: explicit values win where present; inferred values
fill gaps. Every inferred value carries
``confidence=ConfidenceLevel.LOW`` and a ``source`` string starting
``"Inference rule:"`` so the LEED workbook (when v0.2 hazard
integration lands) can render inferred cells visibly distinct from
explicit ones.

Implemented rules (v0.1)
------------------------
* **Section 1 building.risk_category_asce_7** — from
  ``Facility.property_type``: Jail → IV, Courthouse → III,
  others → II (the ASCE 7 default).
* **Section 1 building.building_height_category** — from
  ``Facility.bldg_name`` is not enough; not implemented in v0.1
  (requires Tier 2 stories_above_grade or footprint).
* **Section 3 earthquake.seismic_design_code_year** — from
  ``Facility.construction_year`` (passes through with ``medium``
  confidence — the construction year is a high-confidence Tier 1
  field but the *applicable seismic code year* depends on
  jurisdictional adoption timelines).
* **Section 5 wildfire.chapter_7a_compliant** — strictly false for
  buildings constructed before 2008 (Chapter 7A took effect that
  year). Possibly true post-2008 but requires explicit Tier 2
  confirmation; v0.1 does not infer ``true``.
"""

from __future__ import annotations

from cal_resilience.portfolio.schema import Facility
from cal_resilience.tier2.enums import ConfidenceLevel, RiskCategoryASCE7
from cal_resilience.tier2.metadata import FieldMetadata
from cal_resilience.tier2.models import (
    FacilityDetail,
)


class Tier2Inferencer:
    """Produce low-confidence FacilityDetail values from Tier 1 data.

    Conservative, rule-based fallbacks for facilities without
    populated Tier 2 records. All inferred values carry
    ``confidence=LOW`` and a stable ``"Inference rule: …"`` source
    string so derivation is visible.
    """

    def infer(self, facility: Facility) -> FacilityDetail:
        """Return a FacilityDetail with inferred fields populated.

        Fields not amenable to inference remain ``None``. Callers
        should pass the result through :class:`Tier2Resolver`
        alongside any explicit Tier 2 record.
        """
        detail = FacilityDetail(bldg_id=facility.bldg_id)

        risk_cat = self._infer_risk_category(facility.property_type)
        if risk_cat is not None:
            detail.building.risk_category_asce_7 = FieldMetadata(
                value=risk_cat,
                source=(
                    "Inference rule: ASCE 7 Table 1.5-1 — Risk Category "
                    "by property type (Jail → IV, Courthouse → III, others → II)"
                ),
                confidence=ConfidenceLevel.LOW,
                notes="Inference; field-verified value in explicit Tier 2 supersedes",
            )

        if facility.construction_year is not None:
            detail.earthquake.seismic_design_code_year = FieldMetadata(
                value=facility.construction_year,
                source="Tier 1 construction_year",
                confidence=ConfidenceLevel.MEDIUM,
                notes=(
                    "Construction year is an authoritative Tier 1 field; the "
                    "*applicable seismic code year* may differ from this if "
                    "the facility was retrofitted to a later code. Carries "
                    "MEDIUM confidence rather than LOW because the year "
                    "itself is well-known even if its code mapping is "
                    "approximate."
                ),
            )

            # Chapter 7A took effect 2008 for new construction in WUI.
            # Strictly: pre-2008 → false (no compliance possible).
            if facility.construction_year < 2008:
                detail.wildfire.chapter_7a_compliant = FieldMetadata(
                    value=False,
                    source=(
                        "Inference rule: California Building Code Chapter 7A "
                        "took effect 2008 — pre-2008 construction is not "
                        "Chapter 7A compliant"
                    ),
                    confidence=ConfidenceLevel.LOW,
                    notes=(
                        "Strictly false for pre-2008. Post-2008 construction "
                        "may be compliant but requires explicit confirmation; "
                        "v0.1 does not infer compliance for post-2008 builds."
                    ),
                )

        return detail

    @staticmethod
    def _infer_risk_category(property_type: str | None) -> RiskCategoryASCE7 | None:
        if property_type is None:
            return None
        # The schema's literal property_types are: Courthouse, Office, Jail,
        # Parking Lot, Parking Structure, Modular, Warehouse/Storage, Land,
        # Other. Map according to ASCE 7 Table 1.5-1 with the schema spec:
        # Jail → IV, Courthouse → III, others → II.
        normalised = property_type.strip().lower()
        if "jail" in normalised or "detention" in normalised:
            return RiskCategoryASCE7.IV
        if "courthouse" in normalised or "court" in normalised:
            return RiskCategoryASCE7.III
        return RiskCategoryASCE7.II


class Tier2Resolver:
    """Combine an explicit Tier 2 record with inferred fallbacks.

    Field-by-field merge: explicit values win where present;
    inferred values fill gaps. Both records must reference the same
    ``bldg_id``; the merged result carries that id.
    """

    def resolve(
        self,
        explicit: FacilityDetail | None,
        inferred: FacilityDetail,
    ) -> FacilityDetail:
        """Return a merged FacilityDetail with explicit > inferred precedence.

        If ``explicit`` is ``None`` (no Tier 2 record on disk),
        the inferred record is returned as-is. If ``explicit`` is
        non-None, the merge happens section-by-section.
        """
        if explicit is None:
            return inferred
        if explicit.bldg_id != inferred.bldg_id:
            raise ValueError(
                f"resolver mismatch: explicit.bldg_id={explicit.bldg_id!r} "
                f"vs inferred.bldg_id={inferred.bldg_id!r}"
            )

        merged = explicit.model_copy(deep=True)
        # For each FieldMetadata field across the 9 simple sections,
        # fill with inferred value when explicit is None.
        for section_attr in (
            "building",
            "operational",
            "earthquake",
            "flood",
            "wildfire",
            "envelope",
            "resilience_systems",
            "operations",
            "insurance_history",
        ):
            merged_section = getattr(merged, section_attr)
            inferred_section = getattr(inferred, section_attr)
            for field_name in type(inferred_section).model_fields:
                explicit_value = getattr(merged_section, field_name)
                inferred_value = getattr(inferred_section, field_name)
                if explicit_value is None and inferred_value is not None:
                    setattr(merged_section, field_name, inferred_value)
        # Interventions list: explicit wins (no inferred interventions).
        return merged
