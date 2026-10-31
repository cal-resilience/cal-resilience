"""Tier 2 detail → LEED column derivations, shared across hazards.

v0.1 wired the Tier 2 seam (``HazardResult.sensitivity`` /
``adaptive_capacity`` / ``potential_impact`` carried from a
:class:`~cal_resilience.tier2.models.FacilityDetail`). This module holds the
**detail-driven** derivation logic those columns are populated from.

Currently implemented:

* :func:`derive_sensitivity` — LEED column 5 from Section 2 (operational) plus
  §3/§4/§5 hazard-specific siting drivers (liquefaction/fault zone, basement,
  WUI), combined **worst-of** (the strongest applicable driver wins). Config:
  ``config/sensitivity_drivers.yaml``.
* :func:`derive_adaptive_capacity` — LEED column 6 from Sections 6/7/8
  (generic protective dimensions, **weakest-link**) plus §3/§4/§5 hazard-
  specific **hardening** dimensions in a top-level best-of (a retrofit /
  Class-A roof can lift the floor). Config:
  ``config/adaptive_capacity_drivers.yaml``.
* :func:`derive_potential_impact` — LEED column 7, a **hybrid** of a formula
  base (worst-of ``service_life`` x ``sensitivity``, reduced by adaptive
  capacity) escalated by Section 9 (incidents) / Section 2 (essential
  services). Config: ``config/potential_impact_drivers.yaml``.

Section 10 (completed interventions) is consumed as a *supporting* signal: a
completed intervention targeting the hazard boosts Adaptive Capacity (hardening
tier) and lowers Potential Impact (but never below a §9 prior-incident level).
All derivations return ``None`` when no relevant field is populated, so the LEED
writer falls back to the placeholder — property type is never used to infer
these (see ``scoring/leed_v5.py`` "Detail-driven, not inferred").
"""

from __future__ import annotations

from functools import lru_cache

import yaml

from cal_resilience.config import DEFAULT_CONFIG_DIR
from cal_resilience.hazards.base import Contributor, DerivedScore, ScoreLevel
from cal_resilience.tier2.models import FacilityDetail

SENSITIVITY_DRIVERS_PATH = DEFAULT_CONFIG_DIR / "sensitivity_drivers.yaml"
ADAPTIVE_CAPACITY_DRIVERS_PATH = DEFAULT_CONFIG_DIR / "adaptive_capacity_drivers.yaml"
POTENTIAL_IMPACT_DRIVERS_PATH = DEFAULT_CONFIG_DIR / "potential_impact_drivers.yaml"

# Ordinal rank for the worst-of comparison. "NA" is not a candidate level here;
# a driver either proposes low/medium/high or contributes nothing (None).
_LEVEL_RANK: dict[ScoreLevel, int] = {"low": 1, "medium": 2, "high": 3}
_RANK_TO_LEVEL: dict[int, ScoreLevel] = {1: "low", 2: "medium", 3: "high"}


@lru_cache(maxsize=1)
def _load_sensitivity_drivers() -> dict:
    """Load and cache ``config/sensitivity_drivers.yaml``."""
    with SENSITIVITY_DRIVERS_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _hazard_in_scope(hazard_id: str, applies_to: list[str], groups: dict[str, list[str]]) -> bool:
    """Return whether ``hazard_id`` is covered by a driver's ``applies_to``.

    Each ``applies_to`` entry is the literal ``"all"`` (matches every hazard), a
    group name (a key of ``groups``, expanded to its hazard list), or a bare
    hazard id (matched directly).
    """
    for scope in applies_to:
        if scope == "all":
            return True
        if scope in groups:
            if hazard_id in groups[scope]:
                return True
        elif scope == hazard_id:
            return True
    return False


def derive_sensitivity(detail: FacilityDetail | None, hazard_id: str) -> ScoreLevel | None:
    """Derive the LEED column-5 Sensitivity for ``hazard_id`` from detail.

    Worst-of: each applicable, populated driver proposes a level and the
    strongest wins. Drivers read the §2 operational section by default, or a
    hazard-specific section named by the driver's ``section`` key (§3
    earthquake, §4 flood, §5 wildfire). Returns ``None`` — leaving the column
    as the placeholder — when ``detail`` is ``None`` or no applicable driver is
    populated for this hazard. See ``config/sensitivity_drivers.yaml`` and
    ``docs/architecture/tier_2_schema.md``.
    """
    if detail is None:
        return None

    cfg = _load_sensitivity_drivers()
    groups: dict[str, list[str]] = cfg.get("hazard_groups", {})

    candidates: list[ScoreLevel] = []
    for field_name, spec in cfg.get("drivers", {}).items():
        if not _hazard_in_scope(hazard_id, spec.get("applies_to", []), groups):
            continue
        section = getattr(detail, spec.get("section", "operational"), None)
        if section is None:
            continue
        field = getattr(section, field_name, None)
        if field is None:  # not populated for this facility
            continue
        level = _field_level(spec, field.value)
        if level is not None:
            candidates.append(level)

    if not candidates:
        return None
    return max(candidates, key=lambda lvl: _LEVEL_RANK[lvl])


@lru_cache(maxsize=1)
def _load_adaptive_capacity_drivers() -> dict:
    """Load and cache ``config/adaptive_capacity_drivers.yaml``."""
    with ADAPTIVE_CAPACITY_DRIVERS_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _threshold_level(value: float, spec: dict) -> ScoreLevel:
    """Classify a numeric/count magnitude: ``>=high``→high, ``>=medium``→medium."""
    if value >= spec["high"]:
        return "high"
    if value >= spec["medium"]:
        return "medium"
    return "low"


def _field_level(spec: dict, value: object) -> ScoreLevel | None:
    """Resolve one populated protective field's value to a level via its spec.

    Exactly one spec shape applies per field: ``when_true``/``when_false``
    (boolean), ``levels`` (enum/string), ``count`` (list length), or
    ``at_least`` (numeric). Returns ``None`` for a value that maps to no
    contribution (e.g. a ``null`` levels entry, or a falsey bool with no
    ``when_false``).
    """
    if "when_true" in spec or "when_false" in spec:
        return spec.get("when_true") if value else spec.get("when_false")
    if "levels" in spec:
        return spec["levels"].get(str(value))
    if "count" in spec:
        return _threshold_level(len(value or []), spec["count"])  # type: ignore[arg-type]
    if "at_least" in spec:
        return _threshold_level(float(value), spec["at_least"])  # type: ignore[arg-type]
    return None


def _combine(levels: list[ScoreLevel], mode: str) -> ScoreLevel | None:
    """Combine a dimension's field levels: ``best_of``→max, else worst-of→min."""
    if not levels:
        return None
    if mode == "best_of":
        return max(levels, key=lambda lvl: _LEVEL_RANK[lvl])
    return min(levels, key=lambda lvl: _LEVEL_RANK[lvl])


def _completed_interventions(detail: FacilityDetail, hazard_id: str) -> list:
    """Return the §10 interventions that target ``hazard_id`` and are complete."""
    return [
        iv
        for iv in detail.interventions
        if iv.target_hazard == hazard_id and str(iv.status) == "complete"
    ]


def _completed_intervention_boost(
    detail: FacilityDetail, hazard_id: str, cfg: dict
) -> ScoreLevel | None:
    """Best hardening level implied by a completed §10 intervention (or ``None``)."""
    levels: dict = cfg.get("completed_intervention_boost", {}).get("levels", {})
    best: ScoreLevel | None = None
    for iv in _completed_interventions(detail, hazard_id):
        level = levels.get(str(iv.intervention_type))
        if level is not None and (best is None or _LEVEL_RANK[level] > _LEVEL_RANK[best]):
            best = level
    return best


def derive_adaptive_capacity(detail: FacilityDetail | None, hazard_id: str) -> ScoreLevel | None:
    """Derive the LEED column-6 Adaptive Capacity for ``hazard_id`` from detail.

    Two-tier. Generic protective dimensions (backup power, envelope, O&M, …)
    combine **weakest-link** (MIN) — the weakest critical system caps the
    score. Hazard-specific **hardening** dimensions (``tier: hardening`` in
    config: §3 seismic retrofit, §4 floodproofing, §5 wildfire hardening) plus a
    completed §10 intervention targeting the hazard sit in a **top-level
    best-of**: a completed retrofit / Class-A roof / delivered intervention can
    lift Adaptive Capacity above the generic weakest-link floor for its own
    hazard. The result is ``MAX(weakest_link_generic, best_of_hardening)``.
    Returns ``None`` — leaving the placeholder — when ``detail`` is ``None`` or
    no applicable dimension is populated. See
    ``config/adaptive_capacity_drivers.yaml`` and
    ``docs/architecture/tier_2_schema.md``.
    """
    if detail is None:
        return None

    cfg = _load_adaptive_capacity_drivers()
    groups: dict[str, list[str]] = cfg.get("hazard_groups", {})

    generic_levels: list[ScoreLevel] = []
    hardening_levels: list[ScoreLevel] = []
    for dim in cfg.get("dimensions", {}).values():
        if not _hazard_in_scope(hazard_id, dim.get("applies_to", []), groups):
            continue
        section = getattr(detail, dim["section"], None)
        if section is None:
            continue
        field_levels: list[ScoreLevel] = []
        for field_name, spec in dim.get("fields", {}).items():
            field = getattr(section, field_name, None)
            if field is None:  # not populated for this facility
                continue
            level = _field_level(spec, field.value)
            if level is not None:
                field_levels.append(level)
        dim_level = _combine(field_levels, dim.get("combine", "worst_of"))
        if dim_level is None:
            continue
        if dim.get("tier") == "hardening":
            hardening_levels.append(dim_level)
        else:
            generic_levels.append(dim_level)

    # §10: a completed intervention targeting the hazard is a hardening signal.
    boost = _completed_intervention_boost(detail, hazard_id, cfg)
    if boost is not None:
        hardening_levels.append(boost)

    # Generic dimensions are weakest-link (MIN); hardening dimensions are
    # best-of (MAX); the two tiers combine best-of so hardening can lift the
    # generic floor but never lower it.
    candidates: list[ScoreLevel] = []
    if generic_levels:
        candidates.append(min(generic_levels, key=lambda lvl: _LEVEL_RANK[lvl]))
    if hardening_levels:
        candidates.append(max(hardening_levels, key=lambda lvl: _LEVEL_RANK[lvl]))

    if not candidates:
        return None
    return max(candidates, key=lambda lvl: _LEVEL_RANK[lvl])


@lru_cache(maxsize=1)
def _load_potential_impact_drivers() -> dict:
    """Load and cache ``config/potential_impact_drivers.yaml``."""
    with POTENTIAL_IMPACT_DRIVERS_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _prior_incident_rank(detail: FacilityDetail, hazard_id: str, cfg: dict) -> int:
    """Rank of the §9 prior-incident escalation for this hazard, or 0 if none.

    A free-form incident type matches the hazard when it contains one of the
    hazard's configured keywords. This is the level a completed §10 intervention
    may NOT lower Potential Impact below (demonstrated past harm is not erased).
    """
    incidents = detail.insurance_history.prior_climate_or_hazard_incidents
    if incidents is None:
        return 0
    keywords = [k.lower() for k in cfg.get("incident_keywords", {}).get(hazard_id, [])]
    for record in incidents.value:
        if any(kw in (record.incident_type or "").lower() for kw in keywords):
            return _LEVEL_RANK[cfg.get("escalation", {})["prior_incident_matching_hazard"]]
    return 0


def _hazard_specific_escalations(detail: FacilityDetail, hazard_id: str, cfg: dict) -> list[int]:
    """Collect §3/§4 direct consequence escalations for a hazard.

    A single-field enum escalation (config ``hazard_specific_escalation``, e.g.
    an ASCE 41 collapse-prevention-only earthquake building) plus, for
    flood/SLR, the relative check that critical equipment sits at or below the
    finish-floor elevation (a two-field comparison, handled here).
    """
    ranks: list[int] = []

    spec = cfg.get("hazard_specific_escalation", {}).get(hazard_id)
    if spec:
        section = getattr(detail, spec["section"], None)
        field = getattr(section, spec["field"], None) if section is not None else None
        if field is not None:
            level = spec.get("levels", {}).get(str(field.value))
            if level is not None:
                ranks.append(_LEVEL_RANK[level])

    if hazard_id in cfg.get("below_grade_equipment_hazards", []):
        flood = detail.flood
        ffe = flood.finish_floor_elevation_navd88_feet
        equip = flood.critical_equipment_elevation_feet
        if ffe is not None and equip is not None and equip.value <= ffe.value:
            ranks.append(_LEVEL_RANK[cfg.get("below_grade_equipment_level", "high")])

    return ranks


def _potential_impact_escalations(detail: FacilityDetail, hazard_id: str, cfg: dict) -> list[int]:
    """Collect §9 / §2 / §3-§4 escalation ranks that lift Potential Impact."""
    esc = cfg.get("escalation", {})
    ranks: list[int] = []

    incident_rank = _prior_incident_rank(detail, hazard_id, cfg)
    if incident_rank:
        ranks.append(incident_rank)

    ranks.extend(_hazard_specific_escalations(detail, hazard_id, cfg))

    insurance = detail.insurance_history.current_insurance_status
    if insurance is not None:
        level = esc.get("insurance_status", {}).get(str(insurance.value))
        if level is not None:
            ranks.append(_LEVEL_RANK[level])

    essential = detail.operational.essential_services_classification
    if essential is not None:
        level = esc.get("essential_services", {}).get(str(essential.value))
        if level is not None:
            ranks.append(_LEVEL_RANK[level])

    return ranks


def derive_potential_impact(
    detail: FacilityDetail | None,
    hazard_id: str,
    service_life: ScoreLevel,
    sensitivity: ScoreLevel | None,
    adaptive_capacity: ScoreLevel | None,
) -> ScoreLevel | None:
    """Derive the LEED column-7 Potential Impact for ``hazard_id`` (hybrid).

    Formula base = worst-of(``service_life``, ``sensitivity``), reduced by an
    adaptive-capacity subtract-by-rank, then escalated (worst-of) by Section 9
    incident history, Section 2 essential-services criticality, and hazard-
    specific §3/§4 consequence signals (ASCE 41 collapse-prevention;
    critical equipment below the finish floor). A completed
    §10 intervention targeting the hazard lowers the result (subtract-by-rank),
    but never below a §9 prior-incident escalation — demonstrated past harm is
    not erased by a mitigation record. Detail-gated: returns ``None`` — leaving
    the placeholder — when ``detail`` is ``None`` or no Tier 2 signal anchors it
    (``sensitivity`` absent *and* no §9/§2 escalation); ``service_life`` alone
    (Class 1) never yields a value. See
    ``config/potential_impact_drivers.yaml`` and
    ``docs/architecture/tier_2_schema.md``.
    """
    if detail is None:
        return None

    cfg = _load_potential_impact_drivers()
    escalations = _potential_impact_escalations(detail, hazard_id, cfg)

    # Detail-gating: a col-7 value requires a Tier 2 anchor — sensitivity (from
    # §2) or a §9/§2 escalation. Class-1 service_life alone is never enough.
    if sensitivity is None and not escalations:
        return None

    # Formula base: worst-of the valid levels among service_life and
    # sensitivity ("NA"/None contribute nothing).
    base_ranks = [_LEVEL_RANK[lvl] for lvl in (service_life, sensitivity) if lvl in _LEVEL_RANK]
    base = max(base_ranks, default=0)

    # Adaptive capacity reduces the consequence (subtract-by-rank).
    if adaptive_capacity is not None:
        base -= cfg.get("adaptive_capacity_reduction", {}).get(adaptive_capacity, 0)

    final = max([base, *escalations])

    # §10: a completed intervention lowers the consequence, but cannot erase a
    # demonstrated prior incident — floor the result at the §9 incident level.
    if _completed_interventions(detail, hazard_id):
        final -= cfg.get("completed_intervention_reduction", 0)
        final = max(final, _prior_incident_rank(detail, hazard_id, cfg))

    final = min(3, max(1, final))
    return _RANK_TO_LEVEL[final]


# --------------------------------------------------------------------------- #
# Provenance — which Tier 2 fields drove each derived column, and how confident.
#
# The ``_*_contributors`` collectors re-walk the config to report the fields
# that DETERMINED the level (the winning worst-of / best-of drivers); the
# ``derive_*_scored`` wrappers pair the existing level with those contributors
# so the LEED writer can surface a source + a conservative (min) confidence
# badge. The level functions above are intentionally left untouched.
# --------------------------------------------------------------------------- #


def _contributor(section_name: str, field_name: str, field: object) -> Contributor:
    """Build a Contributor from a populated FieldMetadata field."""
    return Contributor(
        field=f"{section_name}.{field_name}",
        source=field.source,  # type: ignore[attr-defined]
        confidence=str(field.confidence),  # type: ignore[attr-defined]
    )


def _intervention_contributor(iv: object) -> Contributor:
    """Build a Contributor for a completed §10 intervention (no FieldMetadata)."""
    return Contributor(
        field=f"interventions.{iv.intervention_id}",  # type: ignore[attr-defined]
        source=f"completed {iv.intervention_type} intervention",  # type: ignore[attr-defined]
        confidence="high",
    )


def _sensitivity_contributors(detail: FacilityDetail, hazard_id: str) -> list[Contributor]:
    """Fields whose level equals the winning (max) Sensitivity level."""
    cfg = _load_sensitivity_drivers()
    groups: dict[str, list[str]] = cfg.get("hazard_groups", {})
    scored: list[tuple[int, Contributor]] = []
    for field_name, spec in cfg.get("drivers", {}).items():
        if not _hazard_in_scope(hazard_id, spec.get("applies_to", []), groups):
            continue
        section_name = spec.get("section", "operational")
        section = getattr(detail, section_name, None)
        field = getattr(section, field_name, None) if section is not None else None
        if field is None:
            continue
        level = _field_level(spec, field.value)
        if level is not None:
            scored.append((_LEVEL_RANK[level], _contributor(section_name, field_name, field)))
    if not scored:
        return []
    best = max(rank for rank, _ in scored)
    return [c for rank, c in scored if rank == best]


def _adaptive_capacity_contributors(detail: FacilityDetail, hazard_id: str) -> list[Contributor]:
    """Fields of the dimension(s) that determined the final Adaptive Capacity."""
    cfg = _load_adaptive_capacity_drivers()
    groups: dict[str, list[str]] = cfg.get("hazard_groups", {})
    generic: list[tuple[int, tuple[Contributor, ...]]] = []
    hardening: list[tuple[int, tuple[Contributor, ...]]] = []
    for dim in cfg.get("dimensions", {}).values():
        if not _hazard_in_scope(hazard_id, dim.get("applies_to", []), groups):
            continue
        section_name = dim["section"]
        section = getattr(detail, section_name, None)
        if section is None:
            continue
        field_levels: list[tuple[ScoreLevel, Contributor]] = []
        for field_name, spec in dim.get("fields", {}).items():
            field = getattr(section, field_name, None)
            if field is None:
                continue
            level = _field_level(spec, field.value)
            if level is not None:
                field_levels.append((level, _contributor(section_name, field_name, field)))
        dim_level = _combine([lvl for lvl, _ in field_levels], dim.get("combine", "worst_of"))
        if dim_level is None:
            continue
        contribs = tuple(c for lvl, c in field_levels if lvl == dim_level)
        entry = (_LEVEL_RANK[dim_level], contribs)
        (hardening if dim.get("tier") == "hardening" else generic).append(entry)

    boost = _completed_intervention_boost(detail, hazard_id, cfg)
    if boost is not None:
        contribs = tuple(
            _intervention_contributor(iv) for iv in _completed_interventions(detail, hazard_id)
        )
        hardening.append((_LEVEL_RANK[boost], contribs))

    tier_results: list[tuple[int, tuple[Contributor, ...]]] = []
    if generic:
        tier_results.append(min(generic, key=lambda e: e[0]))  # weakest-link
    if hardening:
        tier_results.append(max(hardening, key=lambda e: e[0]))  # best-of
    if not tier_results:
        return []
    final_rank = max(rank for rank, _ in tier_results)
    return [c for rank, contribs in tier_results if rank == final_rank for c in contribs]


def _potential_impact_contributors(detail: FacilityDetail, hazard_id: str) -> list[Contributor]:
    """Tier 2 escalation fields that lifted Potential Impact (its concrete inputs)."""
    cfg = _load_potential_impact_drivers()
    esc = cfg.get("escalation", {})
    contribs: list[Contributor] = []
    history = detail.insurance_history

    incidents = history.prior_climate_or_hazard_incidents
    if incidents is not None and _prior_incident_rank(detail, hazard_id, cfg):
        contribs.append(
            Contributor(
                "insurance_history.prior_climate_or_hazard_incidents",
                incidents.source,
                str(incidents.confidence),
            )
        )

    insurance = history.current_insurance_status
    if insurance is not None and esc.get("insurance_status", {}).get(str(insurance.value)):
        contribs.append(_contributor("insurance_history", "current_insurance_status", insurance))

    essential = detail.operational.essential_services_classification
    if essential is not None and esc.get("essential_services", {}).get(str(essential.value)):
        contribs.append(_contributor("operational", "essential_services_classification", essential))

    spec = cfg.get("hazard_specific_escalation", {}).get(hazard_id)
    if spec:
        section = getattr(detail, spec["section"], None)
        field = getattr(section, spec["field"], None) if section is not None else None
        if field is not None and spec.get("levels", {}).get(str(field.value)):
            contribs.append(_contributor(spec["section"], spec["field"], field))

    if hazard_id in cfg.get("below_grade_equipment_hazards", []):
        flood = detail.flood
        ffe = flood.finish_floor_elevation_navd88_feet
        equip = flood.critical_equipment_elevation_feet
        if ffe is not None and equip is not None and equip.value <= ffe.value:
            contribs.append(_contributor("flood", "critical_equipment_elevation_feet", equip))

    return contribs


def derive_sensitivity_scored(detail: FacilityDetail | None, hazard_id: str) -> DerivedScore | None:
    """:func:`derive_sensitivity` paired with its provenance contributors."""
    level = derive_sensitivity(detail, hazard_id)
    if level is None or detail is None:
        return None
    return DerivedScore(level, tuple(_sensitivity_contributors(detail, hazard_id)))


def derive_adaptive_capacity_scored(
    detail: FacilityDetail | None, hazard_id: str
) -> DerivedScore | None:
    """:func:`derive_adaptive_capacity` paired with its provenance contributors."""
    level = derive_adaptive_capacity(detail, hazard_id)
    if level is None or detail is None:
        return None
    return DerivedScore(level, tuple(_adaptive_capacity_contributors(detail, hazard_id)))


def derive_potential_impact_scored(
    detail: FacilityDetail | None,
    hazard_id: str,
    service_life: ScoreLevel,
    sensitivity: ScoreLevel | None,
    adaptive_capacity: ScoreLevel | None,
) -> DerivedScore | None:
    """:func:`derive_potential_impact` paired with its provenance contributors."""
    level = derive_potential_impact(detail, hazard_id, service_life, sensitivity, adaptive_capacity)
    if level is None or detail is None:
        return None
    return DerivedScore(level, tuple(_potential_impact_contributors(detail, hazard_id)))
