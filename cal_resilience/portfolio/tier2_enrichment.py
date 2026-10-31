"""SPI record → Tier 2 enrichment (proposal 0006 capability 3, bounded slice).

Writes **agency-record-sourced** Section-1 building-characterization fields into
a Tier 2 :class:`~cal_resilience.tier2.models.FacilityDetail`, each carrying a
:class:`~cal_resilience.tier2.metadata.FieldMetadata` provenance badge. This
encodes the 2026-07 methodology decision (issue #77):

* ✅ Agency-record values — SPI ``Yr_Built`` (original construction year) and
  ``Qty_of_Unit`` (gross floor area, square feet) — are acceptable to write,
  with ``source`` naming SPI and ``confidence = medium`` (recordkeeping-derived;
  ``Yr_Built`` is ~67% populated). These are *records*, not guesses.
* ❌ Property type is **never** used to infer values here. LEED columns 5-7
  (Sensitivity, Adaptive Capacity, Potential Impact) stay **detail-driven only**
  from Tier 2 sections 2-10 (``docs/methods/tier2_leed_columns.md``). This module
  writes **only Section 1** fields — it never touches sections 2-10 and never
  runs the property-type inference in ``cal_resilience.tier2.inference`` — so an
  SPI-enriched-only record leaves columns 5-7 at their placeholder.

Explicit Tier 2 records always win: :func:`enrich_from_spi` only fills a Section-1
field that is not already populated on the ``base`` detail (proposal 0006 open
decision 3 — user/agency-verified input overrides the SPI record).
"""

from __future__ import annotations

from cal_resilience.portfolio.schema import Facility
from cal_resilience.tier2.enums import ConfidenceLevel
from cal_resilience.tier2.metadata import FieldMetadata
from cal_resilience.tier2.models import FacilityDetail

# Source label for SPI-record-derived fields — names the dataset and the
# specific structure-record column so the workbook provenance cell is precise.
SPI_SOURCE = "DGS State Property Inventory (structure record)"


def enrich_from_spi(facility: Facility, *, base: FacilityDetail | None = None) -> FacilityDetail:
    """Return a FacilityDetail with SPI record fields written onto Section 1.

    Populates ``building.year_built`` from ``Facility.construction_year`` and
    ``building.gross_floor_area_sf`` from ``Facility.building_gross_sf`` — but
    only when the Tier 1 record carries the value **and** the field is not
    already populated on ``base`` (explicit records win). Returns a deep copy of
    ``base`` (or a fresh empty detail) so the caller's record is never mutated.

    Only Section-1 record fields are written; sections 2-10 are left untouched,
    so this can never light up LEED columns 5-7 — that is the point of the
    detail-driven boundary (issue #77).
    """
    detail = (
        base.model_copy(deep=True) if base is not None else FacilityDetail(bldg_id=facility.bldg_id)
    )

    if facility.construction_year is not None and detail.building.year_built is None:
        detail.building.year_built = FieldMetadata(
            value=facility.construction_year,
            source=f"{SPI_SOURCE}: Yr_Built",
            confidence=ConfidenceLevel.MEDIUM,
            notes=(
                "Agency record (SPI Yr_Built, ~67% populated statewide); "
                "an explicit/field-verified Tier 2 value supersedes this."
            ),
        )

    if facility.building_gross_sf is not None and detail.building.gross_floor_area_sf is None:
        detail.building.gross_floor_area_sf = FieldMetadata(
            value=facility.building_gross_sf,
            source=f"{SPI_SOURCE}: Qty_of_Unit (SQUARE FEET)",
            confidence=ConfidenceLevel.MEDIUM,
            notes=(
                "Agency record (SPI Qty_of_Unit, recorded in square feet); "
                "an explicit/field-verified Tier 2 value supersedes this."
            ),
        )

    return detail
