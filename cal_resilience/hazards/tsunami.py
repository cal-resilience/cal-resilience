"""Tsunami hazard — deterministic-spatial, single-indicator pattern.

Read this after ``wildfire.py`` and ``sea_level_rise.py``. Tsunami is the
simplest case in the framework: a *boolean point-in-polygon* lookup
against the California Geological Survey Tsunami Hazard Areas layer.

Scientific summary
------------------
The CGS publishes a single statewide polygon layer (the 2022 update,
*California Tsunami Hazard Areas*) marking the maximum considered
inundation envelope for emergency planning. Each coastal county's
polygon is the union of:

* Modeled inundation from a suite of credible tsunami sources (local
  thrust faults, far-field Pacific basin earthquakes, submarine
  landslides).
* The county's evacuation planning zone, often broadened beyond the
  modeled envelope to account for uncertainty and ensure orderly
  evacuation.

A facility is "exposed" iff its (lat, lon) falls inside the union.

Methodological notes
--------------------
**Single binary indicator.** The CGS layer is a worst-case envelope:
*either* a facility's coordinate is inside it (exposed) *or* it isn't.
There are no class gradations equivalent to FHSZ's
moderate / high / very_high. The threshold table maps the boolean to
LEED `low` / `high` directly.

**Horizon-invariant.** The layer reflects today's modeling. Sea-level
rise will increase tsunami runup over the coming century, but CGS does
not (yet) publish horizon-specific hazard maps. The framework therefore
returns the same exposure boolean for baseline, mid-century, and
end-century. The same trade-off as wildfire's FHSZ — the trade-off is
explicit in the indicator design.

**Deterministic; no ensemble.** The CGS map is itself the consensus
output of a multi-disciplinary group (tsunami modelers, geologic
hazard scientists, Cal OES emergency-planning specialists). The
framework reports the exposure flag deterministically and flags
``ensemble_agreement = "robust"`` per horizon with
``deterministic_categorical = True`` so the LEED writer renders the
agreement column as ``robust (deterministic)``.

**Coast-only.** Inland facilities (Sacramento, Tahoe, Riverside, El
Dorado) are universally outside the layer. The interesting coastal
cases are the ones inland of the immediate beach: SF Civic Center,
Avalon (Catalina), San Diego (Linda Vista), Santa Rosa (Sonoma) — the
2022 layer extends inland up low-lying drainages and bay margins, so
"coastal" alone isn't enough to predict the result.

References
----------
* CGS (2022). California Tsunami Hazard Areas.
  <https://www.conservation.ca.gov/cgs/tsunami/maps>
* ``docs/hazards/tsunami.md`` — domain background
* ``cal_resilience/data_sources/cgs_tsunami.py`` — the source adapter
"""

from __future__ import annotations

import logging
from typing import ClassVar

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source
from cal_resilience.hazards.base import (
    HazardAssessor,
    HazardResult,
    IndicatorResult,
    ScoreLevel,
    invariant_horizon_scores,
    point_memo_key,
)
from cal_resilience.hazards.registry import register
from cal_resilience.portfolio.detail import FacilityDetail
from cal_resilience.portfolio.schema import Facility

log = logging.getLogger(__name__)

INDICATOR_NAME = "in_tsunami_hazard_area"


@register("tsunami")
class TsunamiHazard(HazardAssessor):
    """LEED v5 Tsunami hazard — boolean CGS hazard-area lookup."""

    required_sources: ClassVar[list[str]] = ["cgs_tsunami"]

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self._cgs = get_source("cgs_tsunami")

    # ------------------------------------------------------------------ #
    # HazardAssessor contract
    # ------------------------------------------------------------------ #
    def memo_key(
        self, facility: Facility, detail: FacilityDetail | None = None
    ) -> tuple[float, float] | None:
        # In/out of the CGS hazard-area polygons is a pure function of the
        # point, so one probe against the 133 MB geoparquet serves every
        # facility at that coordinate.
        return point_memo_key(facility)

    def assess(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        # TODO(v0.2): consume detail when available to refine
        # Sensitivity / Adaptive Capacity / Potential Impact for this
        # hazard. v0.1 ignores it (the LEED writer emits a placeholder
        # for those columns). See docs/architecture/tier_2_schema.md.
        if not facility.has_coordinates:
            raise ValueError(f"facility {facility.bldg_id!r} has no coordinates; geocode first")
        if not horizons:
            raise ValueError("at least one horizon is required")

        lat = float(facility.latitude)  # type: ignore[arg-type]
        lon = float(facility.longitude)  # type: ignore[arg-type]

        # Single deterministic lookup; cached layer load is paid once
        # then reused across all horizons.
        in_zone = bool(self._cgs.in_hazard_area(lat, lon))
        # threshold mapping uses the YAML literal strings "true" / "false";
        # convert here.
        zone_class = "true" if in_zone else "false"
        score: ScoreLevel = self.classify(INDICATOR_NAME, zone_class)
        log.info(
            "facility=%s in_tsunami_hazard_area=%s @ (%.4f, %.4f) → %s",
            facility.bldg_id,
            in_zone,
            lat,
            lon,
            score,
        )

        base_provenance = {
            **self._cgs.describe(),
            "in_tsunami_hazard_area": in_zone,
            "deterministic_categorical": True,
            "horizon_invariant": True,
            "ensemble_propagation": "not applicable (categorical lookup)",
        }

        indicator_results: list[IndicatorResult] = []
        ensemble_agreement: dict[str, str] = {}
        for horizon in horizons:
            indicator_results.append(
                IndicatorResult(
                    indicator_name=INDICATOR_NAME,
                    horizon_id=horizon.id,
                    value=zone_class,
                    units="class",
                    source_metadata={
                        **base_provenance,
                        "indicator": INDICATOR_NAME,
                        "scenario": horizon.scenario,
                        "years": (horizon.start_year, horizon.end_year),
                    },
                    ensemble=None,
                )
            )
            ensemble_agreement[horizon.id] = "robust"

        notes = (
            f"in_tsunami_hazard_area={in_zone} (CGS 2022; " f"deterministic, horizon-invariant)."
        )
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score=score,
            service_life_score=score,
            indicator_results=indicator_results,
            risk_class=1,
            notes=notes,
            current_score_p17=score,
            current_score_p83=score,
            service_life_score_p17=score,
            service_life_score_p83=score,
            ensemble_agreement=ensemble_agreement,  # type: ignore[arg-type]
            # Horizon-invariant: the same category at mid-century as at 2070-2099.
            horizon_scores=invariant_horizon_scores(horizons, score),
        )
