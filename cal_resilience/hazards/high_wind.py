"""High-Wind Areas hazard — Pattern A continuous-ensemble.

Single indicator: ``annual_max_daily_wind`` — the maximum daily-mean
wind speed observed in each year of the horizon, computed per GCM
from Cal-Adapt's ``wspeed`` variable (10 m daily mean wind).

Per-GCM ensemble propagation, 17/50/83 percentile aggregation, and
cross-GCM agreement classification follow the same Pattern A
treatment as ``extreme_heat``.

Methodological caveat — daily mean is not gust
-----------------------------------------------
``wspeed`` is the daily-mean wind speed at 10 m. ASCE 7 design wind
speeds are 3-second peak gust values; the two are different beasts
(typical gust-to-mean ratio is 1.5-1.7 over open terrain, higher
over complex). The framework's high_wind indicator captures **trend
and exposure**, not design-load compliance. See
``docs/methods/wind_variable_choice.md`` for the variable-selection
record and ``docs/hazards/high_wind.md`` for the operational
implications.

Most California public buildings sit in low-to-moderate daily-mean wind
microclimates and are expected to score ``low``. Diablo / Santa Ana
corridors and exposed coastal sites are the interesting cases.
"""

from __future__ import annotations

import logging
from typing import ClassVar

import numpy as np

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source
from cal_resilience.hazards._climate_utils import per_member_indicator
from cal_resilience.hazards._kernels import wind_per_run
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

INDICATOR_NAME = "annual_max_daily_wind"


#: Why this column rests on fewer models than the 15/14 the temperature and
#: precipitation hazards use (ensemble_handling.md decision 3, #355).
REDUCED_ENSEMBLE_NOTE = (
    "Scored on a reduced ensemble: LOCA2 publishes wspeed for 11 GCMs "
    "historical and 10 under SSP3-7.0 (CESM2-LENS, FGOALS-g3, KACE-1-0-G and "
    "TaiESM1 do not publish it; HadGEM3-GC31-LL has no SSP3-7.0). There is no "
    "all-model alternative for wind, so the indicator is scored and the "
    "reduction is disclosed (ensemble_handling.md decision 3)."
)


@register("high_wind")
class HighWindHazard(HazardAssessor):
    """LEED v5 High-Wind Areas hazard — annual max of daily-mean wind."""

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
            wspeed_da = self._fetch_point(lat, lon, horizon)
            wspeed_per_member = per_member_indicator(wspeed_da)
            # Per horizon, not the first horizon's labels reused (#355).
            gcm_labels = simulation_labels(wspeed_per_member)

            # The mean of each year's maximum, per ensemble member (the kernel
            # the per-cell engine shares, proposal 0012).
            annual_max_per_gcm = np.asarray(
                wind_per_run(wspeed_per_member)[INDICATOR_NAME].values
            ).ravel()

            provenance = {
                **self._cal_adapt.describe(),
                "indicator": INDICATOR_NAME,
                "variable": "wspeed (daily mean, 10 m)",
                "scenario": horizon.scenario,
                "years": (horizon.start_year, horizon.end_year),
                "ensemble_size": int(annual_max_per_gcm.size),
                "percentiles": (
                    self.config.ensemble.percentiles.low,
                    self.config.ensemble.percentiles.median,
                    self.config.ensemble.percentiles.high,
                ),
                "caveat": "daily-mean wind, not 3-second gust",
                # Scored on a reduced ensemble under ensemble_handling.md
                # decision 3's disclosed exception (#355): wspeed is published
                # for fewer LOCA2 GCMs and there is no all-model alternative.
                "reduced_ensemble": True,
                "reduced_ensemble_variable": "wspeed",
                "reduced_ensemble_note": REDUCED_ENSEMBLE_NOTE,
            }

            percentiles_triplet = (
                self.config.ensemble.percentiles.low,
                self.config.ensemble.percentiles.median,
                self.config.ensemble.percentiles.high,
            )

            ir = IndicatorResult.from_ensemble(
                indicator_name=INDICATOR_NAME,
                horizon_id=horizon.id,
                values=annual_max_per_gcm,
                units="m_per_s",
                source_metadata=provenance,
                percentiles=percentiles_triplet,
                overlay_percentiles=overlay_pair,
                gcm_labels=gcm_labels,
            )
            indicator_results.append(ir)

            # One indicator: the shared scorer's n = 1 case. Agreement is over
            # the collapsed per-GCM values, not the runs (#355).
            scored = score_horizon(self, [ir])
            score_p50 = scored.p50
            horizon_scores_p17[horizon.id] = scored.p17
            horizon_scores_p50[horizon.id] = scored.p50
            horizon_scores_p83[horizon.id] = scored.p83
            horizon_scores_p5[horizon.id] = scored.p5
            horizon_scores_p95[horizon.id] = scored.p95
            horizon_agreement[horizon.id] = scored.agreement
            horizon_scored[horizon.id] = scored

            log.info(
                "facility=%s horizon=%s annual_max_wind p50=%.2f m/s score=%s",
                facility.bldg_id,
                horizon.id,
                ir.p50 if ir.p50 is not None else float("nan"),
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
                "Annual max of daily-mean wind (m/s, 10 m); "
                "captures trend in sustained-wind exposure, not "
                "ASCE 7 design-level gust statistics."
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
    def _fetch_point(self, lat: float, lon: float, horizon: HorizonDefinition) -> object:
        return self._cal_adapt.fetch_point_cached(
            variable="wspeed",
            lat=lat,
            lon=lon,
            scenario=horizon.scenario,
            start_year=horizon.start_year,
            end_year=horizon.end_year,
            timescale="daily",
            downscaling_method="Statistical",
        )
