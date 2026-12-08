"""The number behind each category: the governing metric and its bands.

A ``low`` / ``medium`` / ``high`` category is a threshold applied to a measured
quantity. Publishing only the category hides both halves: the reader cannot see
the quantity ("44.5 days a year above the local extreme-heat mark") or the rule
that banded it ("high at 30 or more"). This module recovers both for every
(facility, hazard), so every output can carry them beside the category.

**Which metric.** A hazard with several indicators scores the worst of them, so
the *governing* metric (the engineering sense: the case that controls) is the scored indicator whose own category is highest at
the service-life horizon. Ties go to the first indicator in the hazard's output
order. Reported-but-unscored indicators (SPI and Penman-Monteith drought
companions, water-supply diagnostics) carry ``scored: False`` and are skipped.
If no single indicator reproduces the hazard's category, the result says so
rather than showing a number that did not set it.

Validated against statewide-run-015: the worst scored indicator reproduces the
published service-life category on every facility-hazard row.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from cal_resilience.config import CategoricalThreshold, NumericThreshold, ThresholdsConfig
from cal_resilience.hazards.base import HazardResult, IndicatorResult

_RANK = {"NA": 0, "low": 1, "medium": 2, "high": 3}
_LEVELS = {"low", "medium", "high"}

#: The groundwater band is derived from DWR SGMA basin priority, not a threshold
#: table, so its bands are stated here (water_supply_drought.md, groundwater).
_GROUNDWATER_BANDS = (
    "DWR SGMA 2019 basin priority: High -> high, Medium -> medium, Low / Very Low -> low; "
    "one step higher only where marked (escalated) by observed decline or InSAR subsidence"
)

NO_METRIC = "—"


@dataclass(frozen=True)
class GoverningMetric:
    """The quantity that set a hazard's service-life category."""

    metric: str
    value: str
    likely_range: str
    units: str
    bands: str
    current_value: str
    #: Other scored indicators that ALSO reach the hazard's category (a tie),
    #: comma-separated, or the dash. The hazard would hold its category
    #: through any of them; ``metric`` is the first in output order.
    also: str = "—"

    def as_row(self) -> dict[str, str]:
        return {
            "governing_metric": self.metric,
            "governing_also": self.also,
            "governing_value": self.value,
            "governing_likely_range": self.likely_range,
            "governing_units": self.units,
            "governing_bands": self.bands,
            "governing_current_value": self.current_value,
        }


EMPTY = GoverningMetric(NO_METRIC, NO_METRIC, NO_METRIC, NO_METRIC, NO_METRIC, NO_METRIC, NO_METRIC)


def _fmt(v: object) -> str:
    if v is None:
        return NO_METRIC
    if isinstance(v, float):
        if math.isnan(v):
            return NO_METRIC
        return f"{v:.3g}" if abs(v) < 1 else f"{v:,.1f}".rstrip("0").rstrip(".")
    return str(v)


def _scored(ir: IndicatorResult) -> bool:
    return ir.source_metadata.get("scored", True) is not False


def _point_value(ir: IndicatorResult) -> object:
    """The value the classifier saw: the ensemble median, else the value."""
    return ir.p50 if ir.ensemble is not None else ir.value


def _category(ir: IndicatorResult, hazard_id: str, thresholds: ThresholdsConfig) -> str | None:
    t = thresholds.get(hazard_id, ir.indicator_name)
    v = _point_value(ir)
    if t is not None:
        return t.classify(v)
    # A band-valued indicator (the SGMA groundwater band) carries its category.
    if isinstance(v, str) and v.lower() in _LEVELS:
        return v.lower()
    return None


def describe_bands(hazard_id: str, indicator: str, thresholds: ThresholdsConfig) -> str:
    """The banding rule an indicator was classified against, in one line."""
    if indicator == "groundwater_sustainability":
        return _GROUNDWATER_BANDS
    t = thresholds.get(hazard_id, indicator)
    if isinstance(t, NumericThreshold):
        m, h = _fmt(float(t.medium_lower_bound)), _fmt(float(t.high_lower_bound))
        if t.direction == "ascending":
            return f"low < {m} <= medium < {h} <= high"
        return f"low > {m} >= medium > {h} >= high"
    if isinstance(t, CategoricalThreshold):
        return "; ".join(f"{k} -> {v}" for k, v in t.categorical.items())
    return NO_METRIC


def _groundwater_value(ir: IndicatorResult) -> str:
    """The SGMA priority behind the band, from the worst groundwater source."""
    sources = ir.source_metadata.get("groundwater_sources") or []
    band = str(ir.value)
    pick = next((s for s in sources if s.get("band") == band), sources[0] if sources else None)
    if not pick:
        return band
    name = pick.get("basin_name") or pick.get("basin_number") or ""
    pr = pick.get("priority") or "unknown"
    esc = " (escalated)" if pick.get("gw_corroboration_escalated") else ""
    return f"SGMA {pr} priority{esc}: {name} [{pick.get('basin_number', '')}]".strip()


def _values(ir: IndicatorResult, result: HazardResult) -> tuple[str, str, str]:
    """(value, likely range, current value) for one indicator at its horizon."""
    gw = ir.indicator_name == "groundwater_sustainability"
    if gw:
        value, likely = _groundwater_value(ir), NO_METRIC
    else:
        value = _fmt(_point_value(ir))
        likely = (
            f"{_fmt(ir.p17)} to {_fmt(ir.p83)}"
            if ir.ensemble is not None and ir.p17 is not None and ir.p83 is not None
            else NO_METRIC
        )
    first_horizon = result.indicator_results[0].horizon_id
    current = next(
        (
            c
            for c in result.indicator_results
            if c.horizon_id == first_horizon and c.indicator_name == ir.indicator_name
        ),
        None,
    )
    current_value = NO_METRIC
    if current is not None:
        current_value = _groundwater_value(current) if gw else _fmt(_point_value(current))
    return value, likely, current_value


def _top(
    result: HazardResult, thresholds: ThresholdsConfig, horizon_id: str | None = None
) -> tuple[IndicatorResult | None, list[IndicatorResult]]:
    """(governing, co-governing) at the service-life horizon, or at
    ``horizon_id`` (mid-century) when given.

    Every scored indicator whose own category equals the hazard's category
    reaches it; the hazard holds that category through any of them. The first
    in output order is named *governing* (one number for the map); the rest are
    *co-governing*. Both are empty when no indicator reproduces the category.
    Ties are not broken by comparing how far each indicator sits past its band:
    that would compare different units, a judgement this framework avoids.
    """
    if not result.indicator_results:
        return None, []
    if horizon_id is None:
        horizon = result.indicator_results[-1].horizon_id
        target = str(result.service_life_score)
    else:
        horizon, target = horizon_id, str(result.score_at(horizon_id).p50)
    if target == "NA":
        return None, []
    reaching: list[IndicatorResult] = []
    highest = 0
    for ir in result.indicator_results:
        if ir.horizon_id != horizon or not _scored(ir):
            continue
        # Sea-level rise carries every evaluation year at every horizon; at
        # mid-century only the 2050 value sets the category (sea_level_rise.md).
        if horizon_id and ir.source_metadata.get("applicable_for_horizon") is False:
            continue
        cat = _category(ir, result.hazard_id, thresholds)
        if cat is None:
            continue
        rank = _RANK.get(cat, 0)
        highest = max(highest, rank)
        if cat == target:
            reaching.append(ir)
    # The category must be the worst-of: nothing may sit above it.
    if not reaching or highest != _RANK.get(target, -1):
        return None, []
    return reaching[0], reaching[1:]


def _governing(result: HazardResult, thresholds: ThresholdsConfig) -> IndicatorResult | None:
    """The governing indicator (the first of any tie)."""
    return _top(result, thresholds)[0]


def governing_metric(
    result: HazardResult, thresholds: ThresholdsConfig, horizon_id: str | None = None
) -> GoverningMetric:
    """The scored indicator that set ``result``'s service-life category, or
    its category at ``horizon_id`` (mid-century) when given."""
    ir, ties = _top(result, thresholds, horizon_id)
    if ir is None:
        return EMPTY
    value, likely, current_value = _values(ir, result)
    return GoverningMetric(
        also=", ".join(t.indicator_name for t in ties) or NO_METRIC,
        metric=ir.indicator_name,
        value=value,
        likely_range=likely,
        units=str(ir.units or NO_METRIC),
        bands=describe_bands(result.hazard_id, ir.indicator_name, thresholds),
        current_value=current_value,
    )


#: Columns of the per-indicator breakdown (one row per facility, hazard, indicator).
#: ``role`` names each indicator's part in the hazard's category:
#:   governing             -- set the hazard's service-life category (the first
#:                            of a tie, and the one the map shows)
#:   co-governing          -- also reaches the hazard's category: a tie; the
#:                            hazard would hold its category through it alone
#:   contributing          -- scored, but below the hazard's category
#:   reported (not scored) -- context only; never classified
ROLE_GOVERNING = "governing"
ROLE_CO_GOVERNING = "co-governing"
ROLE_CONTRIBUTING = "contributing"
ROLE_REPORTED = "reported (not scored)"

INDICATOR_METRIC_KEYS = [
    "hazard_id",
    "indicator",
    "role",
    "category",
    "value",
    "likely_range",
    "units",
    "bands",
    "current_value",
    "hazard_service_life",
]


def indicator_metrics(result: HazardResult, thresholds: ThresholdsConfig) -> list[dict[str, str]]:
    """Every indicator behind a hazard at the service-life horizon.

    One dict per indicator: its value, likely range, units, the bands it is
    classified against, the category it alone would give, its current value,
    and its ``role``: ``governing`` (set the hazard's category),
    ``contributing`` (scored, not governing) or ``reported (not scored)``
    (unscored companions and diagnostics: no category, never governing).
    """
    if not result.indicator_results:
        return []
    horizon = result.indicator_results[-1].horizon_id
    governing, ties = _top(result, thresholds)
    tied = {id(t) for t in ties}
    rows: list[dict[str, str]] = []
    for ir in result.indicator_results:
        if ir.horizon_id != horizon:
            continue
        scored = _scored(ir)
        cat = _category(ir, result.hazard_id, thresholds) if scored else None
        value, likely, current_value = _values(ir, result)
        is_scored = scored and cat is not None
        if ir is governing:
            role = ROLE_GOVERNING
        elif id(ir) in tied:
            role = ROLE_CO_GOVERNING
        elif is_scored:
            role = ROLE_CONTRIBUTING
        else:
            role = ROLE_REPORTED
        rows.append(
            {
                "hazard_id": result.hazard_id,
                "indicator": ir.indicator_name,
                "role": role,
                "category": cat if (scored and cat is not None) else NO_METRIC,
                "value": value,
                "likely_range": likely,
                "units": str(ir.units or NO_METRIC),
                "bands": (
                    describe_bands(result.hazard_id, ir.indicator_name, thresholds)
                    if scored and cat is not None
                    else NO_METRIC
                ),
                "current_value": current_value,
                "hazard_service_life": str(result.service_life_score),
            }
        )
    return rows
