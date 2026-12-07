"""Extreme Cold hazard — Pattern A continuous-ensemble.

Structurally similar to ``extreme_heat`` with two relabeled
indicators driven by ``tasmin`` and a derived daily mean
temperature:

1. ``days_below_32f`` — count of days per year with daily-min
   temperature below 32 °F (0 °C). The "frost day" count.
2. ``hdd_65f`` — annual heating degree days base 65 °F, computed
   on daily mean temperature (estimated as the average of
   ``tasmin`` and ``tasmax``).

Per-GCM ensemble propagation, 17/50/83 percentile aggregation, and
cross-GCM agreement classification follow the same Pattern A
treatment as ``extreme_heat``. The hazard's score per horizon is
the worst of the two indicators.

Cal-Adapt fetches: ``tasmin`` (always) and ``tasmax`` (only for the
HDD computation, since HDD is a daily-mean concept). The cell-level
cache amortises tasmax across hazards that already need it
(``extreme_heat``, ``drought``).

For California most facilities are mild-winter — the prototype
prototype run is expected to land in ``low`` for everything except
genuine alpine sites (Tahoe). The hazard is included for
completeness with the LEED v5 template and to keep the framework
honest about what it knows about cold exposure.
"""

from __future__ import annotations

import logging
from typing import ClassVar

import numpy as np

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source
from cal_resilience.hazards._climate_utils import per_member_indicator, to_fahrenheit
from cal_resilience.hazards._kernels import COLD_INDICATORS, cold_per_run
from cal_resilience.hazards._scoring import HorizonScore, score_horizon, simulation_labels
from cal_resilience.hazards.base import (
    HazardAssessor,
    HazardResult,
    IndicatorResult,
    ScoreLevel,
    loca2_cell_memo_key,
)
from cal_resilience.hazards.registry import register
from cal_resilience.portfolio.detail import FacilityDetail
from cal_resilience.portfolio.schema import Facility

log = logging.getLogger(__name__)

FROST_THRESHOLD_F: float = 32.0
HDD_BASE_F: float = 65.0


@register("extreme_cold")
class ExtremeColdHazard(HazardAssessor):
    """LEED v5 Extreme Cold hazard — frost days and HDD."""

    required_sources: ClassVar[list[str]] = ["cal_adapt"]

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self._cal_adapt = get_source("cal_adapt")

    # ------------------------------------------------------------------ #
    # HazardAssessor contract
    # ------------------------------------------------------------------ #
    def memo_key(
        self, facility: Facility, detail: FacilityDetail | None = None
    ) -> tuple[int, int] | None:
        # Pattern-A single-nearest-cell: every building in a LOCA2 cell scores
        # identically, so the pipeline assesses once per cell (issue #83).
        return loca2_cell_memo_key(facility)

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

        indicator_results: list[IndicatorResult] = []
        horizon_scores_p17: dict[str, ScoreLevel] = {}
        horizon_scores_p50: dict[str, ScoreLevel] = {}
        horizon_scores_p83: dict[str, ScoreLevel] = {}
        horizon_scores_p5: dict[str, ScoreLevel] = {}
        horizon_scores_p95: dict[str, ScoreLevel] = {}
        horizon_agreement: dict[str, str] = {}
        horizon_scored: dict[str, HorizonScore] = {}

        overlay_pair: tuple[int, int] = (
            self.config.ensemble.overlay_percentiles.low,
            self.config.ensemble.overlay_percentiles.high,
        )

        for horizon in horizons:
            tasmin_da = self._fetch_point(lat, lon, "tasmin", horizon)
            tasmax_da = self._fetch_point(lat, lon, "tasmax", horizon)
            tasmin_per_member = to_fahrenheit(per_member_indicator(tasmin_da))
            tasmax_per_member = to_fahrenheit(per_member_indicator(tasmax_da))

            # Per horizon, not the first horizon's labels reused (#355).
            gcm_labels = simulation_labels(tasmin_per_member)

            # Both indicators per ensemble member, as horizon climatologies
            # (the kernel the per-cell engine shares, proposal 0012). tasmin
            # and tasmax are aligned on the same time / simulation axes by
            # construction; HDD uses their mean.
            per_run = cold_per_run(
                tasmin_per_member,
                tasmax_per_member,
                frost_threshold_f=FROST_THRESHOLD_F,
                hdd_base_f=HDD_BASE_F,
            )
            variables = {"days_below_32f": "tasmin", "hdd_65f": "tmean=(tasmin+tasmax)/2"}

            provenance = {
                **self._cal_adapt.describe(),
                "scenario": horizon.scenario,
                "years": (horizon.start_year, horizon.end_year),
                "frost_threshold_f": FROST_THRESHOLD_F,
                "hdd_base_f": HDD_BASE_F,
                "ensemble_size": int(tasmin_per_member.sizes.get("simulation", 1)),
                "percentiles": (
                    self.config.ensemble.percentiles.low,
                    self.config.ensemble.percentiles.median,
                    self.config.ensemble.percentiles.high,
                ),
            }

            percentiles_triplet = (
                self.config.ensemble.percentiles.low,
                self.config.ensemble.percentiles.median,
                self.config.ensemble.percentiles.high,
            )

            horizon_indicators = [
                IndicatorResult.from_ensemble(
                    indicator_name=name,
                    horizon_id=horizon.id,
                    values=np.asarray(per_run[name].values).ravel(),
                    units=units,
                    source_metadata={**provenance, "variable": variables[name]},
                    percentiles=percentiles_triplet,
                    overlay_percentiles=overlay_pair,
                    gcm_labels=gcm_labels,
                )
                for name, units in COLD_INDICATORS
            ]
            indicator_results.extend(horizon_indicators)

            scored = score_horizon(self, horizon_indicators)
            score_p50 = scored.p50
            horizon_scores_p17[horizon.id] = scored.p17
            horizon_scores_p50[horizon.id] = scored.p50
            horizon_scores_p83[horizon.id] = scored.p83
            horizon_scores_p5[horizon.id] = scored.p5
            horizon_scores_p95[horizon.id] = scored.p95
            horizon_agreement[horizon.id] = scored.agreement
            horizon_scored[horizon.id] = scored

            log.info(
                "facility=%s horizon=%s frost_p50=%.1f hdd_p50=%.0f score=%s",
                facility.bldg_id,
                horizon.id,
                (
                    horizon_indicators[0].p50
                    if horizon_indicators[0].p50 is not None
                    else float("nan")
                ),
                (
                    horizon_indicators[1].p50
                    if horizon_indicators[1].p50 is not None
                    else float("nan")
                ),
                score_p50,
            )

        current_id = horizons[0].id
        service_id = horizons[-1].id
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score=horizon_scores_p50[current_id],
            service_life_score=horizon_scores_p50[service_id],
            indicator_results=indicator_results,
            risk_class=1,
            notes=(
                f"days_below_{int(FROST_THRESHOLD_F)}f and "
                f"hdd_{int(HDD_BASE_F)}f indicators; tmean = (tasmin+tasmax)/2."
            ),
            current_score_p17=horizon_scores_p17[current_id],
            current_score_p83=horizon_scores_p83[current_id],
            service_life_score_p17=horizon_scores_p17[service_id],
            service_life_score_p83=horizon_scores_p83[service_id],
            current_score_p5=horizon_scores_p5[current_id],
            current_score_p95=horizon_scores_p95[current_id],
            service_life_score_p5=horizon_scores_p5[service_id],
            service_life_score_p95=horizon_scores_p95[service_id],
            ensemble_agreement={h.id: horizon_agreement[h.id] for h in horizons},  # type: ignore[arg-type]
            horizon_scores=horizon_scored,
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _fetch_point(
        self, lat: float, lon: float, variable: str, horizon: HorizonDefinition
    ) -> object:
        return self._cal_adapt.fetch_point_cached(
            variable=variable,
            lat=lat,
            lon=lon,
            scenario=horizon.scenario,
            start_year=horizon.start_year,
            end_year=horizon.end_year,
            timescale="daily",
            downscaling_method="Statistical",
        )
