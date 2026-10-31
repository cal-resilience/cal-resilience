"""Tier 1 → Tier 2 Section-11 HAZUS flood-inventory derivation (issue #86).

Fills the six FEMA HAZUS Flood structural fields the flood-loss consequence
engine needs (occupancy, stories, foundation, first-floor height, structure and
content replacement value) onto a Tier 2
:class:`~cal_resilience.tier2.models.HazusFloodInventory` block, from Tier 1 data
plus the documented defaults in ``config/hazus_flood_defaults.yaml``.

This mirrors :func:`cal_resilience.portfolio.tier2_enrichment.enrich_from_spi`
and :class:`cal_resilience.tier2.inference.Tier2Inferencer`:

* **Every derived value is an ESTIMATE.** Defaulted fields carry
  ``confidence=low`` and a ``"Default: …"`` source naming the basis, so a
  defaulted cell renders visibly distinct from a sourced one. No real
  per-facility attribute is invented.
* **Real values pass through.** Where a semantically-compatible explicit Tier 2
  value already exists — ``building.stories_above_grade``,
  ``flood.basement_present``, ``building.gross_floor_area_sf`` — it is used
  instead of the flat default and keeps its own (higher) confidence.
* **Explicit Section-11 records win.** A field already populated on
  ``base.hazus_flood`` is never overwritten.
* **Writes Section 11 only.** Sections 1-10 are never mutated, so this can never
  drive LEED columns 5-7 (detail-driven per ``docs/methods/tier2_leed_columns.md``).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import yaml

from cal_resilience.config import DEFAULT_CONFIG_DIR
from cal_resilience.portfolio.schema import Facility
from cal_resilience.tier2.enums import (
    ConfidenceLevel,
    HazusFoundationType,
    HazusOccupancyClass,
)
from cal_resilience.tier2.metadata import FieldMetadata
from cal_resilience.tier2.models import FacilityDetail

HAZUS_DEFAULTS_PATH = DEFAULT_CONFIG_DIR / "hazus_flood_defaults.yaml"

# Source prefix marking a value produced from the documented portfolio-wide
# defaults rather than a facility record. Kept stable so the workbook / CSV can
# flag defaulted cells and so tests can assert on it.
DEFAULT_SOURCE_PREFIX = "Default:"


@lru_cache(maxsize=1)
def _load_defaults() -> dict[str, Any]:
    """Load and cache ``config/hazus_flood_defaults.yaml``."""
    with HAZUS_DEFAULTS_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _occupancy_for(property_type: str | None, cfg: dict[str, Any]) -> HazusOccupancyClass:
    """Map a Tier 1 ``property_type`` to a HAZUS occupancy code via config."""
    occ_cfg = cfg["occupancy"]
    default = HazusOccupancyClass(occ_cfg["default"])
    if property_type is None:
        return default
    code = occ_cfg["by_property_type"].get(property_type)
    return HazusOccupancyClass(code) if code is not None else default


def _lookup(section: dict[str, Any], key: str) -> float:
    """Return ``by_occupancy[key]`` falling back to ``default``."""
    return float(section["by_occupancy"].get(key, section["default"]))


def derive_hazus_inventory(
    facility: Facility, *, base: FacilityDetail | None = None
) -> FacilityDetail:
    """Return a FacilityDetail with Section-11 HAZUS fields derived.

    Fills each unset ``base.hazus_flood`` field from Tier 1 data + documented
    defaults, stamping real-vs-defaulted provenance. Returns a deep copy of
    ``base`` (or a fresh empty detail) so the caller's record is never mutated.
    Only Section 11 is written; sections 1-10 are left untouched.
    """
    cfg = _load_defaults()
    detail = (
        base.model_copy(deep=True) if base is not None else FacilityDetail(bldg_id=facility.bldg_id)
    )
    inv = detail.hazus_flood

    # --- Occupancy (from Tier 1 property_type mapping) --------------------
    # The effective occupancy also drives the unit-cost / content-ratio
    # lookups below; prefer an explicit Section-11 value if the caller set one.
    if inv.hazus_occupancy_class is not None:
        occupancy = inv.hazus_occupancy_class.value
    else:
        occupancy = _occupancy_for(facility.property_type, cfg)
        inv.hazus_occupancy_class = FieldMetadata(
            value=occupancy,
            source=(
                f"{DEFAULT_SOURCE_PREFIX} HAZUS occupancy mapped from Tier 1 "
                f"property_type={facility.property_type!r} "
                f"(config/hazus_flood_defaults.yaml)"
            ),
            confidence=ConfidenceLevel.LOW,
            notes="Estimate; field-verified HAZUS occupancy supersedes this.",
        )

    # --- Number of stories (real pass-through, else default) -------------
    if inv.num_stories is None:
        stories_meta = detail.building.stories_above_grade
        if stories_meta is not None:
            inv.num_stories = FieldMetadata(
                value=int(stories_meta.value),
                source="Tier 2 building.stories_above_grade (record pass-through)",
                confidence=stories_meta.confidence,
                notes="Real above-grade story count reused for the HAZUS story bin.",
            )
        else:
            inv.num_stories = FieldMetadata(
                value=int(cfg["structural_defaults"]["num_stories"]),
                source=f"{DEFAULT_SOURCE_PREFIX} HAZUS 1-4 story low-rise bin",
                confidence=ConfidenceLevel.LOW,
                notes="Estimate; explicit story count supersedes this.",
            )

    # --- Foundation type (derive from basement flag, else default) -------
    if inv.foundation_type is None:
        basement_meta = detail.flood.basement_present
        if basement_meta is not None:
            derived = (
                HazusFoundationType.BASEMENT if basement_meta.value else HazusFoundationType.SLAB
            )
            inv.foundation_type = FieldMetadata(
                value=derived,
                source="Tier 2 flood.basement_present (record pass-through)",
                confidence=basement_meta.confidence,
                notes="HAZUS foundation inferred from the recorded basement flag.",
            )
        else:
            inv.foundation_type = FieldMetadata(
                value=HazusFoundationType(cfg["structural_defaults"]["foundation_type"]),
                source=f"{DEFAULT_SOURCE_PREFIX} slab-on-grade, no basement (CA default)",
                confidence=ConfidenceLevel.LOW,
                notes="Estimate; field-verified foundation type supersedes this.",
            )

    # --- First-floor height above grade (ft) -----------------------------
    if inv.first_floor_height_ft is None:
        inv.first_floor_height_ft = FieldMetadata(
            value=float(cfg["structural_defaults"]["first_floor_height_ft"]),
            source=f"{DEFAULT_SOURCE_PREFIX} HAZUS slab default first-floor height",
            confidence=ConfidenceLevel.LOW,
            notes=(
                "Estimate (height above grade, not a NAVD88 elevation); "
                "field-verified first-floor height supersedes this."
            ),
        )

    # --- Structure & content replacement value ---------------------------
    # Requires a gross floor area: prefer an explicit Tier 2 record, else the
    # Tier 1 field. With no positive area, both value fields are left unset
    # rather than fabricated (Land / Parking Lot / missing-area rows).
    area, area_source = _resolve_area(facility, detail)
    if area is not None and area > 0:
        occ_key = occupancy.value
        unit_cost = _lookup(cfg["unit_cost_usd_per_sf"], occ_key)
        content_ratio = _lookup(cfg["content_ratio"], occ_key)
        structure_value = area * unit_cost

        if inv.structure_replacement_value_usd is None:
            inv.structure_replacement_value_usd = FieldMetadata(
                value=structure_value,
                source=(
                    f"{DEFAULT_SOURCE_PREFIX} {area_source} x "
                    f"${unit_cost:g}/sf (HAZUS occupancy {occ_key}, "
                    f"config/hazus_flood_defaults.yaml)"
                ),
                confidence=ConfidenceLevel.LOW,
                notes=(
                    "Estimate: coarse RSMeans-style unit cost, not an AACE-class "
                    "cost estimate; field-verified replacement value supersedes this."
                ),
            )

        if inv.content_value_usd is None:
            inv.content_value_usd = FieldMetadata(
                value=structure_value * content_ratio,
                source=(
                    f"{DEFAULT_SOURCE_PREFIX} structure value x {content_ratio:g} "
                    f"HAZUS content ratio (occupancy {occ_key})"
                ),
                confidence=ConfidenceLevel.LOW,
                notes="Estimate; field-verified content value supersedes this.",
            )

    return detail


def _resolve_area(facility: Facility, detail: FacilityDetail) -> tuple[float | None, str]:
    """Return (gross floor area sf, human source label), preferring Tier 2.

    An explicit Tier 2 ``building.gross_floor_area_sf`` (which may itself be an
    SPI record) wins over the Tier 1 ``building_gross_sf`` field.
    """
    gfa_meta = detail.building.gross_floor_area_sf
    if gfa_meta is not None and gfa_meta.value is not None:
        return float(gfa_meta.value), "Tier 2 building.gross_floor_area_sf"
    if facility.building_gross_sf is not None:
        return float(facility.building_gross_sf), "Tier 1 building_gross_sf"
    return None, ""
