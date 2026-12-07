"""LEED v5 Climate Resilience Assessment scoring.

The LEED v5 template asks for seven scored fields per hazard: current,
service-life, exposure, sensitivity, adaptive capacity, risk, and
potential impact. Cal Resilience populates them honestly to the depth
its data supports — see ``docs/scope.md`` for the Class 1 / Class 2
boundary.

Class 1 columns (filled from public hazard data at facility coordinates):

* ``current``         — baseline-horizon (1961-1990) score
* ``service_life``    — end-of-design-life score
* ``exposure``        — current-day exposure (== ``current``)
* ``risk``            — exposure x likelihood, currently == ``service_life``
                        (see below)

Class 2 columns (Tier 2 building-detail driven):

* ``sensitivity``       → derived from FacilityDetail, else placeholder
* ``adaptive_capacity`` → derived from FacilityDetail, else placeholder
* ``potential_impact``  → derived from FacilityDetail, else placeholder

Detail-driven, not inferred
---------------------------
The Sensitivity, Adaptive Capacity, and Potential Impact columns require
building-level information (operational pattern, HVAC sizing, retrofit
history, business-continuity status) that is not present in a portfolio
property list. Inferring them from era and property type alone produces
something less trustworthy than the placeholder, so the framework does
**not** do that: a hazard populates ``HazardResult.sensitivity`` /
``adaptive_capacity`` / ``potential_impact`` in its ``assess()`` only when
a :class:`FacilityDetail` record is available for the facility (Tier 2
schema, ``docs/architecture/tier_2_schema.md``), answered with proper
provenance. Facilities with no detail keep the ``PLACEHOLDER_VALUE``.
:func:`assess_to_leed_row` renders those hazard-carried values, falling
back to the placeholder when ``None``.

Risk modification is suspended in v0.1
--------------------------------------
The LEED conceptual model multiplies exposure x likelihood x consequence
to derive risk. With sensitivity and adaptive capacity now placeholders,
risk reduces to the service-life category derived from Class 1 hazard
indicators alone — no sensitivity floor, no adaptive-capacity downgrade.
v0.2 will reintroduce the modification when Tier 2 data is available.

Backward compatibility
----------------------
:func:`apply_adaptive_capacity` and :func:`lookup_sensitivity` are kept
in the module so existing tests that exercise the underlying lookups
continue to work, but :func:`assess_to_leed_row` no longer calls them.
The ``adaptive_capacity_heuristic`` block in ``config/thresholds.yaml``
is retained but marked deprecated.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Literal

import yaml

from cal_resilience.config import DEFAULT_CONFIG_DIR, AdaptiveCapacityHeuristic, ThresholdsConfig
from cal_resilience.hazards.base import HazardResult, ScoreLevel
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.metric import EMPTY as _NO_METRIC
from cal_resilience.scoring.metric import NO_METRIC, governing_metric

log = logging.getLogger(__name__)

SENSITIVITY_DEFAULTS_PATH = DEFAULT_CONFIG_DIR / "sensitivity_defaults.yaml"

# Sentinel rendered in the LEED workbook for columns that require Tier 2
# building-detail data the framework does not have at Class 1. See
# docs/scope.md and docs/architecture/tier_2_schema.md.
PLACEHOLDER_VALUE: str = "requires_site_assessment"

# Columns whose values come from public hazard indicators evaluated at
# facility coordinates. Filled in v0.1.
CLASS_1_COLUMN_KEYS = ["current", "service_life", "exposure", "risk"]

# Columns that require Tier 2 building-detail data. Emit PLACEHOLDER_VALUE
# in v0.1; v0.2 fills these in from FacilityDetail.
PLACEHOLDER_COLUMN_KEYS = ["sensitivity", "adaptive_capacity", "potential_impact"]

LEED_COLUMN_KEYS = [
    "current",
    "service_life",
    "exposure",
    "sensitivity",
    "adaptive_capacity",
    "risk",
    "potential_impact",
]

# Additional Arup-extended columns carrying ensemble information.
# Added after the native LEED columns so strict-LEED exports can drop
# them without touching the native cell values.
ENSEMBLE_COLUMN_KEYS = [
    "ensemble_range",  # "[p17_cat, p50_cat, p83_cat]" for the service-life horizon
    "overlay_range",  # "[p5_cat, p50_cat, p95_cat]" overlay; "—" for hazards with no ensemble
    "ensemble_agreement",  # "robust" / "likely" / "contested" / "na" for service-life
    # GCMs behind the service-life score, e.g. "14", or "10 (reduced: wspeed)"
    # for an indicator scored on a disclosed reduced ensemble
    # (ensemble_handling.md decision 3, #355); "—" with no ensemble.
    "ensemble_gcms",
]

# The mid-century horizon (2031-2060, config/scenarios.yaml): its category,
# likely range, agreement and the metric that set it. Scored like the other
# two horizons with the same bands (ensemble_handling.md, "Horizons"). Not a
# LEED template column: the workbook keeps current and service life; these
# travel in the summary CSV and the GeoJSON. "NA" / "—" when a run did not
# assess the horizon.
MID_CENTURY_HORIZON_ID = "mid_century"
MID_CENTURY_COLUMN_KEYS = [
    "mid_century",
    "mid_century_range",
    "mid_century_agreement",
    "mid_century_governing_metric",
    "mid_century_governing_value",
    "mid_century_governing_likely_range",
]

# The number behind the category, and the rule that banded it
# (scoring/metric.py): the GOVERNING indicator -- the one that set the category at the service-life horizon, its
# ensemble-median value and likely range, units, the bands it was classified
# against, and its current (baseline) value. A category without its metric and
# bands cannot be checked; these travel beside it in every output.
METRIC_COLUMN_KEYS = [
    "governing_metric",
    # other indicators that also reach the category (a tie), or the dash
    "governing_also",
    "governing_value",
    "governing_likely_range",
    "governing_units",
    "governing_bands",
    "governing_current_value",
]

_ORDER: dict[ScoreLevel, int] = {"NA": 0, "low": 1, "medium": 2, "high": 3}
_REVERSE: dict[int, ScoreLevel] = {v: k for k, v in _ORDER.items()}


def _min_score(a: ScoreLevel, b: ScoreLevel) -> ScoreLevel:
    """Return the lower of two scores (NA < low < medium < high)."""
    return _REVERSE[min(_ORDER[a], _ORDER[b])]


def _max_score(a: ScoreLevel, b: ScoreLevel) -> ScoreLevel:
    return _REVERSE[max(_ORDER[a], _ORDER[b])]


def _downgrade_one_step(score: ScoreLevel) -> ScoreLevel:
    """Lower the score by one notch if possible. low → low, NA → NA."""
    if score in {"NA", "low"}:
        return score
    return _REVERSE[_ORDER[score] - 1]


# --------------------------------------------------------------------------- #
# Sensitivity defaults
# --------------------------------------------------------------------------- #
def load_sensitivity_defaults(
    path: Path | str = SENSITIVITY_DEFAULTS_PATH,
) -> dict:
    """Load the sensitivity-defaults YAML."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def lookup_sensitivity(defaults: dict, property_type: str | None, hazard_id: str) -> ScoreLevel:
    """Resolve the default sensitivity for (property_type, hazard_id).

    Resolution order:

    1. ``by_property_type[property_type][hazard_id]``
    2. ``by_property_type[property_type].default``
    3. top-level ``default``

    Returns ``medium`` as a last-resort default if nothing matches — this
    keeps the pipeline robust to new hazards added before the YAML is
    updated.
    """
    by_type = defaults.get("by_property_type", {}) or {}
    type_key = property_type or "Other"
    per_type: dict = by_type.get(type_key, {}) or {}
    if hazard_id in per_type:
        return _coerce(per_type[hazard_id])
    if "default" in per_type:
        return _coerce(per_type["default"])
    return _coerce(defaults.get("default", "medium"))


def _coerce(raw: object) -> ScoreLevel:
    s = str(raw).strip().lower()
    if s == "na":
        return "NA"
    if s in {"low", "medium", "high"}:
        return s  # type: ignore[return-value]
    return "medium"  # conservative fallback for unknown inputs


# --------------------------------------------------------------------------- #
# Adaptive-capacity heuristic
# --------------------------------------------------------------------------- #
def apply_adaptive_capacity(
    heuristic: AdaptiveCapacityHeuristic, facility: Facility
) -> Literal["low", "medium", "high"]:
    """Return the adaptive capacity for a facility per the heuristic.

    The heuristic starts at :attr:`AdaptiveCapacityHeuristic.default`
    (typically ``high``) and applies downgrades in order. The *most
    severe* downgrade that matches wins.
    """
    order = {"low": 0, "medium": 1, "high": 2}
    current: Literal["low", "medium", "high"] = heuristic.default

    for d in heuristic.downgrades:
        matched = False
        if d.condition == "construction_year_before":
            if facility.construction_year is not None and facility.construction_year < int(d.value):
                matched = True
        elif d.condition == "property_type_in":
            if facility.property_type is not None and facility.property_type in list(d.value):
                matched = True
        else:
            log.warning("unknown adaptive-capacity condition %r", d.condition)
            continue

        if matched and order[d.capacity] < order[current]:
            current = d.capacity
    return current


# --------------------------------------------------------------------------- #
# Core scoring
# --------------------------------------------------------------------------- #
def assess_to_leed_row(
    facility: Facility,
    hazard_results: list[HazardResult],
    adaptive_capacity_heuristic: AdaptiveCapacityHeuristic | None = None,
    sensitivity_defaults: dict | None = None,
    thresholds: ThresholdsConfig | None = None,
) -> dict[str, dict[str, str]]:
    """Return the LEED v5 per-hazard row dict for a facility.

    Class 1 columns (current, service_life, exposure, risk) come from
    the :class:`HazardResult` indicators. Class 2 columns (sensitivity,
    adaptive_capacity, potential_impact) are emitted as the placeholder
    string :data:`PLACEHOLDER_VALUE` until Tier 2 building-detail data
    is available in v0.2 (see ``docs/architecture/tier_2_schema.md``).

    Parameters
    ----------
    facility
        The facility being scored. Carried for future Tier 2 use; v0.1
        ignores it for column-5-7 emission.
    hazard_results
        One :class:`HazardResult` per hazard to include in the row.
    adaptive_capacity_heuristic
        Deprecated. Accepted for backward compatibility with v0.1 callers
        but no longer consulted by the scorer. Pass ``None`` in new code.
    sensitivity_defaults
        Deprecated. Accepted for backward compatibility but no longer
        consulted by the scorer.

    Returns
    -------
    dict
        Keys are hazard ids. Each value is a dict with the seven native
        LEED fields (:data:`LEED_COLUMN_KEYS`) plus the two Arup-extended
        ensemble fields (:data:`ENSEMBLE_COLUMN_KEYS`).
    """
    # Tier 2 columns 5-7 (Sensitivity, Adaptive Capacity, Potential Impact)
    # are populated ONLY from a hazard's detail-derived value (carried on
    # HazardResult, computed in assess() from a FacilityDetail record). With
    # no detail they stay the PLACEHOLDER_VALUE. This honors the documented
    # decision that property-type-only inference is less trustworthy than the
    # placeholder (see the module docstring). The deprecated
    # ``sensitivity_defaults`` / ``adaptive_capacity_heuristic`` params are
    # not consulted here.
    del adaptive_capacity_heuristic, sensitivity_defaults

    rows: dict[str, dict[str, str]] = {}
    for result in hazard_results:
        current = result.current_score
        service_life = result.service_life_score
        exposure = current

        # Class 1 risk: exposure x likelihood from public hazard
        # indicators alone. Without sensitivity / adaptive-capacity
        # modification this collapses to the service-life category.
        # v0.2 will reintroduce the LEED conceptual-model multiplication
        # once Tier 2 data is in hand.
        risk = service_life

        ensemble_range = _format_ensemble_range(
            result.service_life_score_p17,
            result.service_life_score,
            result.service_life_score_p83,
        )
        # Overlay (very-likely-range) bracket is the wider tail. Pattern A
        # hazards populate it; deterministic-categorical hazards leave the
        # p5/p95 fields None and the overlay renders as "—" so the column
        # is visibly distinct from a real triplet.
        overlay_range = _format_overlay_range(
            result.service_life_score_p5,
            result.service_life_score,
            result.service_life_score_p95,
        )
        service_horizon_id = _service_life_horizon_id(result)
        agreement_raw = (
            str(result.ensemble_agreement.get(service_horizon_id, "na"))
            if service_horizon_id
            else "na"
        )
        # Categorical-no-ensemble hazards (wildfire, tsunami, FEMA flood
        # zone) set ``deterministic_categorical=True`` on every
        # IndicatorResult's source_metadata. When that's the case for
        # the service-life horizon, distinguish "robust because the
        # lookup is deterministic" from "robust because every GCM
        # agreed".
        ensemble_agreement = (
            "robust (deterministic)"
            if agreement_raw == "robust"
            and _is_deterministic_categorical(result, service_horizon_id)
            else agreement_raw
        )

        rows[result.hazard_id] = {
            "current": current,
            "service_life": service_life,
            "exposure": exposure,
            # Tier 2 columns 5-7: the hazard's detail-derived value, or the
            # PLACEHOLDER_VALUE when the facility has no FacilityDetail.
            "sensitivity": result.sensitivity or PLACEHOLDER_VALUE,
            "adaptive_capacity": result.adaptive_capacity or PLACEHOLDER_VALUE,
            "risk": risk,
            "potential_impact": result.potential_impact or PLACEHOLDER_VALUE,
            "ensemble_range": ensemble_range,
            "overlay_range": overlay_range,
            "ensemble_agreement": ensemble_agreement,
            "ensemble_gcms": ensemble_gcms_summary(result, service_horizon_id)[0],
            # Without thresholds the metric is unknown, not guessed.
            **(
                governing_metric(result, thresholds) if thresholds is not None else _NO_METRIC
            ).as_row(),
            **_mid_century_columns(result, thresholds),
        }
    return rows


def _mid_century_columns(
    result: HazardResult, thresholds: ThresholdsConfig | None
) -> dict[str, str]:
    """The :data:`MID_CENTURY_COLUMN_KEYS` for one hazard result."""
    hs = result.score_at(MID_CENTURY_HORIZON_ID)
    scored = MID_CENTURY_HORIZON_ID in result.horizon_scores
    agreement = hs.agreement if scored else "na"
    if agreement == "robust" and _is_deterministic_categorical(result, MID_CENTURY_HORIZON_ID):
        agreement = "robust (deterministic)"
    gm = (
        governing_metric(result, thresholds, MID_CENTURY_HORIZON_ID)
        if thresholds is not None and scored
        else _NO_METRIC
    )
    return {
        "mid_century": hs.p50,
        "mid_century_range": (
            _format_ensemble_range(hs.p17, hs.p50, hs.p83) if scored else NO_METRIC
        ),
        "mid_century_agreement": agreement,
        "mid_century_governing_metric": gm.metric,
        "mid_century_governing_value": gm.value,
        "mid_century_governing_likely_range": gm.likely_range,
    }


def ensemble_gcms_summary(
    result: HazardResult, horizon_id: str | None = None
) -> tuple[str, bool | None]:
    """How many GCMs the service-life score rests on, and whether that is a
    disclosed reduced ensemble (ensemble_handling.md decision 3, #355).

    Returns ``(text, reduced)``: ``("14", False)``,
    ``("8 (reduced: wspeed, hursmin)", True)``, or ``("—", None)`` for a hazard
    with no ensemble. Only scored ensemble indicators count; reported
    companions (SPI, PM SPEI) carry ``scored: False`` and are excluded. One
    function feeds the summary CSV, the workbook and the GeoJSON so the three
    cannot disagree.
    """
    if horizon_id is None:
        horizon_id = _service_life_horizon_id(result)
    if horizon_id is None:
        return "—", None
    scored = [
        ir
        for ir in result.indicator_results
        if ir.horizon_id == horizon_id
        and ir.ensemble is not None
        and ir.source_metadata.get("scored", True) is not False
    ]
    if not scored:
        return "—", None
    sizes = sorted({int(ir.ensemble_size or 0) for ir in scored})
    text = str(sizes[0]) if len(sizes) == 1 else f"{sizes[0]}-{sizes[-1]}"
    reduced = sorted(
        {
            str(ir.source_metadata.get("reduced_ensemble_variable", "")).strip()
            for ir in scored
            if ir.source_metadata.get("reduced_ensemble")
        }
    )
    if reduced:
        what = ", ".join(v for v in reduced if v) or "variable set"
        return f"{text} (reduced: {what})", True
    return text, False


def _format_ensemble_range(
    p17: ScoreLevel | None, p50: ScoreLevel | None, p83: ScoreLevel | None
) -> str:
    """Render the [p17, p50, p83] category triplet for the Excel cell.

    Every v0.1 hazard sets p17/p50/p83 to a ScoreLevel string (the
    deterministic-categorical hazards just repeat the median for the
    p17/p83 fields). The ``or 'NA'`` guards keep this robust to a
    future hazard that passes ``None`` for one of the brackets.
    """
    return f"[{p17 or 'NA'}, {p50 or 'NA'}, {p83 or 'NA'}]"


def _format_overlay_range(
    p5: ScoreLevel | None, p50: ScoreLevel | None, p95: ScoreLevel | None
) -> str:
    """Render the [p5, p50, p95] very-likely-range overlay triplet.

    Pattern A hazards (drought, extreme_heat, extreme_cold, high_wind)
    populate p5 and p95; deterministic-categorical hazards leave them
    ``None``. When both brackets are ``None`` we render ``"—"`` so the
    column is visibly distinct from a real overlay triplet — this is
    the visual cue that the hazard has no ensemble to widen.
    """
    if p5 is None and p95 is None:
        return "—"
    return f"[{p5 or 'NA'}, {p50 or 'NA'}, {p95 or 'NA'}]"


def _service_life_horizon_id(result: HazardResult) -> str | None:
    """Return the horizon id whose service_life_score the result carries.

    We infer it from the last horizon_id seen in the indicator_results
    list. If the list is empty we cannot tell and return None; callers
    then fall back to the ``"na"`` agreement flag.
    """
    if not result.indicator_results:
        return None
    return result.indicator_results[-1].horizon_id


def _is_deterministic_categorical(result: HazardResult, horizon_id: str | None) -> bool:
    """True when every IndicatorResult at ``horizon_id`` is a deterministic
    categorical lookup (no ensemble, ``deterministic_categorical=True``).

    This is the signal the wildfire / tsunami / FEMA-flood-zone hazards
    raise so the LEED writer can render their agreement column as
    ``robust (deterministic)`` instead of plain ``robust``.
    """
    if horizon_id is None:
        return False
    horizon_irs = [ir for ir in result.indicator_results if ir.horizon_id == horizon_id]
    if not horizon_irs:
        return False
    return all(
        ir.ensemble is None and ir.source_metadata.get("deterministic_categorical")
        for ir in horizon_irs
    )


# --------------------------------------------------------------------------- #
# Water-supply drought — source-attribution extraction (proposal 0008 B2)
# --------------------------------------------------------------------------- #
WATER_SUPPLY_HAZARD_ID = "water_supply_drought"

#: Indicator names, mirrored from hazards/water_supply.py rather than imported,
#: because importing the hazard module here would make scoring depend on
#: hazards and hazards already imports scoring. A test pins them equal, so the
#: duplication cannot drift silently.
RUNOFF_INDICATOR_NAME = "annual_runoff_deficit"
GROUNDWATER_INDICATOR_NAME = "groundwater_sustainability"
SWE_INDICATOR_NAME = "april1_swe_percentile"
SOIL_MOISTURE_INDICATOR_NAME = "soil_moisture_deficit"


def _bracket(a: object, b: object, c: object) -> str:
    parts = [str(x) if x is not None else "—" for x in (a, b, c)]
    return "[" + ", ".join(parts) + "]"


def extract_water_supply(hazard_results: list[HazardResult]) -> dict | None:
    """Flatten the ``water_supply_drought`` result into a render-ready dict for
    the Water Supply sheet / CSV / GeoJSON block (proposal 0008 sub-sprint B2).

    Returns ``None`` when the run has no water-supply result for the facility
    (e.g. the hazard was not requested). A *degraded* result (no SABL match /
    unmapped PWSID / all-imported supply) returns ``{"assessed": False, ...}``
    so coverage gaps stay visible. Everything comes from the hazard's
    ``source_metadata`` (see ``hazards/water_supply.py``); nothing here feeds
    LEED columns 5-7 (Tier 2 discipline).
    """
    hr = next((h for h in hazard_results if h.hazard_id == WATER_SUPPLY_HAZARD_ID), None)
    if hr is None:
        return None
    if not hr.indicator_results:
        # Degraded result — no scored indicator. Surface the resolved PWSID when
        # SABL matched but the utility is unmapped (or all-imported): it is the
        # R3 worklist key, so it must be a structured field, not only prose. The
        # degraded HazardResult has no structured slot, so recover it from the
        # reason the hazard wrote (see water_supply.py::_resolve_with_reason).
        reason = hr.notes or "not assessed"
        # Prefer the structured slot. The regex below predates it and stays as a
        # fallback for a HazardResult built before `metadata` existed -- but it
        # can only recover what the sentence happens to mention, which is why
        # match quality was invisible for every unassessed facility (#277).
        meta = hr.metadata or {}
        m = re.search(r"\bPWSID\s+(CA\w+)", reason)
        return {
            "assessed": False,
            "pwsid": meta.get("pwsid") or (m.group(1) if m else None),
            "sabl_verified": meta.get("sabl_verified"),
            "sabl_matched_by": meta.get("sabl_matched_by"),
            # Structured "why NA" (cal_resilience.water_supply.na_reasons): a
            # stable code a map can style on, plus its plain-language label.
            "na_reason": meta.get("na_reason"),
            "na_reason_label": meta.get("na_reason_label"),
            "na_group": meta.get("na_group"),
            "na_group_label": meta.get("na_group_label"),
            "not_assessed_reason": reason,
            "b2_current": hr.current_score,
            "b2_service_life": hr.service_life_score,
        }
    # By NAME, not by position. This was `indicator_results[-1]`, which was the
    # B2 runoff indicator only while it was the last one appended. #161 added the
    # April-1 SWE indicator after it and #162 added soil moisture, so `[-1]`
    # silently started returning a provenance dict that carries
    # `per_basin_median_percentile` and `snow_fed_basins` -- not
    # `modelled_basins`, `kge_band` or `b1_conditional_band`.
    #
    # Measured on the shipped statewide artefact: modelled_basins, kge_band and
    # b1_conditional_band were empty in 26,206 of 26,206 rows. water_supply_drought.md
    # says the score "must be read alongside `modelled_fraction`" -- so the
    # memo's central defence was unverifiable against the deliverable.
    #
    # Positional indexing into a list other code appends to is the defect; the
    # merge below fixes the symptom AND keeps the newer indicators' provenance
    # rather than trading one loss for another.
    by_name = {ir.indicator_name: (ir.source_metadata or {}) for ir in hr.indicator_results}
    # Precedence: B2 last so its keys win where they overlap, because this block
    # renders the B2 columns.
    meta = {
        **by_name.get(SOIL_MOISTURE_INDICATOR_NAME, {}),
        **by_name.get(SWE_INDICATOR_NAME, {}),
        **by_name.get(GROUNDWATER_INDICATOR_NAME, {}),
        **by_name.get(RUNOFF_INDICATOR_NAME, {}),
    }
    imports = meta.get("unassessed_sources", []) or []
    gw_sources = meta.get("groundwater_sources", []) or []
    gw_basins = (
        ", ".join(f"{d.get('basin_number')}:{d.get('share')}({d.get('band')})" for d in gw_sources)
        or "—"
    )

    # Groundwater-primary: no modelled surface basin — the headline IS the SGMA
    # band (in hr.current_score). The B2 columns are NA; the band shows in the
    # groundwater columns (never conflated with a surface B2 score, Q9.6).
    if meta.get("water_supply_signal") == "groundwater_primary":
        return {
            "assessed": True,
            "primary_signal": "groundwater",
            "pwsid": meta.get("pwsid"),
            "utility_name": meta.get("utility_name"),
            "sabl_verified": meta.get("sabl_verified"),
            "sabl_matched_by": meta.get("sabl_matched_by"),
            "modelled_fraction": 0.0,
            "unassessed_fraction": meta.get("unassessed_fraction"),
            "modelled_basins": "—",
            "imports": ", ".join(f"{d.get('source', d.get('basin'))}:{d['share']}" for d in imports)
            or "—",
            "b2_current": "NA",
            "b2_service_life": "NA",
            "b2_bracket": "—",
            "b1_band": "—",
            "per_basin_deficit": "—",
            "kge_band": "—",
            "groundwater_fraction": meta.get("groundwater_fraction"),
            "groundwater_band": meta.get("groundwater_band", "—"),
            "groundwater_basins": gw_basins,
            "future_recharge_band": meta.get("future_recharge_band", "—"),
            "future_recharge_pr_change": meta.get("future_recharge_pr_change"),
            "source_mix_caveat": meta.get("source_mix_caveat", ""),
        }

    modelled = meta.get("modelled_basins", []) or []
    per_basin = meta.get("per_basin_median_deficit", {}) or {}
    b1_bracket = meta.get("b1_conditional_bracket")
    return {
        "primary_signal": "surface",
        "assessed": True,
        "pwsid": meta.get("pwsid"),
        "utility_name": meta.get("utility_name"),
        "sabl_verified": meta.get("sabl_verified"),
        "sabl_matched_by": meta.get("sabl_matched_by"),
        "modelled_fraction": meta.get("modelled_fraction"),
        "unassessed_fraction": meta.get("unassessed_fraction"),
        "modelled_basins": ", ".join(f"{d['basin']}:{d['share']}" for d in modelled) or "—",
        "imports": ", ".join(f"{d.get('source', d.get('basin'))}:{d['share']}" for d in imports)
        or "—",
        "b2_current": hr.current_score,
        "b2_service_life": hr.service_life_score,
        "b2_bracket": _bracket(
            hr.service_life_score_p17, hr.service_life_score, hr.service_life_score_p83
        ),
        "b1_band": meta.get("b1_conditional_band", "—"),
        "b1_bracket": (
            _bracket(*b1_bracket) if isinstance(b1_bracket, list) and len(b1_bracket) == 3 else "—"
        ),
        "per_basin_deficit": ", ".join(f"{k}:{round(float(v), 2)}" for k, v in per_basin.items())
        or "—",
        "kge_band": meta.get("kge_band", "—"),
        "kge_worst_basin": meta.get("kge_worst_basin"),
        # Parallel groundwater signal (SGMA/B118) — a separate band, never folded
        # into the B2 headline (Q9.6). Absent keys -> the utility draws no
        # groundwater; render as "—".
        "groundwater_fraction": meta.get("groundwater_fraction"),
        "groundwater_band": meta.get("groundwater_band", "—"),
        "groundwater_basins": gw_basins,
        "future_recharge_band": meta.get("future_recharge_band", "—"),
        "future_recharge_pr_change": meta.get("future_recharge_pr_change"),
        "source_mix_caveat": meta.get("source_mix_caveat", ""),
    }
