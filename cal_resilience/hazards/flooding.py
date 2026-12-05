"""Flooding hazard — Pattern B deterministic-categorical, two indicators.

Single point-in-polygon lookup against the FEMA NFHL Flood Hazard
Zones layer (`FemaNfhlSource`); the v0.1 hazard splits the result
into two separate boolean indicators that worst-of combine at the
hazard level:

* ``fema_sfha_coastal_vve`` — true if the facility lies in any
  V or VE zone (Coastal High Hazard Area). Storm-surge / wave-
  action / coastal-erosion driven.
* ``fema_sfha_riverine_ae`` — true if the facility lies in any
  A, AE, AH, AO, AR, A99, or A1-A30 zone (riverine SFHA).
  River-flooding / lake-inundation / sheet-flow driven.

The split is deliberate: V and A flood exposures have different
physical drivers and different engineering responses
(storm-surge resilience for V, finished-floor elevation and
floodproofing of MEP for A). Reporting them separately gives a
reviewer a direct read on which physical pathway triggered any
``high`` result.

A facility in either zone class — or both — earns ``flooding =
high`` via worst-of combination. Facilities outside both zone
classes get ``flooding = low``. There is no `medium` band: the
indicator is binary in / out per FEMA's published mapping.

Horizon invariance
------------------
FEMA NFHL is a current-state mapping. Climate-driven changes to
flood frequency / intensity (more atmospheric rivers, sea-level
rise expanding coastal floodplains) are **not** reflected in the
v0.1 indicator: all three horizon results equal the at-point
classification. The framework's separate ``sea_level_rise`` hazard
captures the SLR-driven coastal expansion piece. The continuous-
precipitation indicator that would address the riverine
intensification gap is deferred to v0.2 (proposal 0003 scope).

References
----------
* ``docs/hazards/flooding.md`` — domain background covering the
  V/A distinction and California's coastal-V reality.
* ``cal_resilience/data_sources/fema_nfhl.py`` — source adapter.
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

INDICATOR_VVE = "fema_sfha_coastal_vve"
INDICATOR_AE = "fema_sfha_riverine_ae"

# FEMA FLD_ZONE codes that map to each indicator. Anything starting
# with V is coastal V; anything starting with A is riverine A. The
# rest (X, D, B, OPEN WATER, ...) is non-SFHA and triggers neither.
COASTAL_PREFIXES: tuple[str, ...] = ("V",)
RIVERINE_PREFIXES: tuple[str, ...] = ("A",)


def classify_zone(fld_zone: str) -> tuple[bool, bool]:
    """Map a FEMA FLD_ZONE string to ``(in_coastal_vve, in_riverine_ae)``."""
    z = (fld_zone or "").strip().upper()
    in_v = z.startswith(COASTAL_PREFIXES)
    in_a = z.startswith(RIVERINE_PREFIXES)
    return in_v, in_a


@register("flooding")
class FloodingHazard(HazardAssessor):
    """LEED v5 Flooding hazard — FEMA NFHL V/VE and A/AE indicators."""

    required_sources: ClassVar[list[str]] = ["fema_nfhl"]

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self._fema = get_source("fema_nfhl")

    # ------------------------------------------------------------------ #
    # HazardAssessor contract
    # ------------------------------------------------------------------ #
    def memo_key(
        self, facility: Facility, detail: FacilityDetail | None = None
    ) -> tuple[float, float] | None:
        # Point-in-polygon against the NFHL: two facilities at the same
        # coordinate fall in the same flood zone, so assess once per point
        # (issue #83 machinery). NOT the LOCA2 cell — zone boundaries cut
        # through cells. Safe only while assess() ignores `detail`; the
        # depth-aware TODO below must extend this key when it lands.
        return point_memo_key(facility)

    def assess(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        # TODO(v0.2): consume detail when available to refine
        # Sensitivity / Adaptive Capacity / Potential Impact for this
        # hazard, and to use finish_floor_elevation_navd88_feet for a
        # depth-aware indicator. v0.1 ignores it (LEED writer emits
        # placeholder for columns 5-7). See
        # docs/architecture/tier_2_schema.md.
        if not facility.has_coordinates:
            raise ValueError(f"facility {facility.bldg_id!r} has no coordinates; geocode first")
        if not horizons:
            raise ValueError("at least one horizon is required")

        lat = float(facility.latitude)  # type: ignore[arg-type]
        lon = float(facility.longitude)  # type: ignore[arg-type]

        # Single deterministic lookup; reused across all horizons.
        fld_zone = str(self._fema.classify(lat, lon))
        in_coastal, in_riverine = classify_zone(fld_zone)
        coastal_class = "true" if in_coastal else "false"
        riverine_class = "true" if in_riverine else "false"

        coastal_score: ScoreLevel = self.classify(INDICATOR_VVE, coastal_class)
        riverine_score: ScoreLevel = self.classify(INDICATOR_AE, riverine_class)
        hazard_score: ScoreLevel = self.worst([coastal_score, riverine_score])
        log.info(
            "facility=%s fld_zone=%s coastal=%s (%s) riverine=%s (%s) → %s",
            facility.bldg_id,
            fld_zone,
            in_coastal,
            coastal_score,
            in_riverine,
            riverine_score,
            hazard_score,
        )

        base_provenance = {
            **self._fema.describe(),
            "fld_zone": fld_zone,
            "in_coastal_vve": in_coastal,
            "in_riverine_ae": in_riverine,
            "deterministic_categorical": True,
            "horizon_invariant": True,
            "ensemble_propagation": "not applicable (categorical lookup)",
            "limitation": (
                "FEMA NFHL is current-state mapping; future climate-driven "
                "changes to flood frequency / intensity are not reflected. "
                "See docs/hazards/flooding.md."
            ),
        }

        indicator_results: list[IndicatorResult] = []
        ensemble_agreement: dict[str, str] = {}
        for horizon in horizons:
            indicator_results.append(
                IndicatorResult(
                    indicator_name=INDICATOR_VVE,
                    horizon_id=horizon.id,
                    value=coastal_class,
                    units="class",
                    source_metadata={
                        **base_provenance,
                        "indicator": INDICATOR_VVE,
                        "physical_driver": "storm surge, wave action, coastal erosion",
                        "scenario": horizon.scenario,
                        "years": (horizon.start_year, horizon.end_year),
                    },
                    ensemble=None,
                )
            )
            indicator_results.append(
                IndicatorResult(
                    indicator_name=INDICATOR_AE,
                    horizon_id=horizon.id,
                    value=riverine_class,
                    units="class",
                    source_metadata={
                        **base_provenance,
                        "indicator": INDICATOR_AE,
                        "physical_driver": "river flooding, lake inundation, sheet flow",
                        "scenario": horizon.scenario,
                        "years": (horizon.start_year, horizon.end_year),
                    },
                    ensemble=None,
                )
            )
            ensemble_agreement[horizon.id] = "robust"

        notes = (
            f"FEMA NFHL FLD_ZONE={fld_zone}; coastal_vve={in_coastal}, "
            f"riverine_ae={in_riverine}; deterministic, horizon-invariant."
        )
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score=hazard_score,
            service_life_score=hazard_score,
            indicator_results=indicator_results,
            risk_class=1,
            notes=notes,
            current_score_p17=hazard_score,
            current_score_p83=hazard_score,
            service_life_score_p17=hazard_score,
            service_life_score_p83=hazard_score,
            ensemble_agreement=ensemble_agreement,  # type: ignore[arg-type]
            # Horizon-invariant: the same category at mid-century as at 2070-2099.
            horizon_scores=invariant_horizon_scores(horizons, hazard_score),
        )
