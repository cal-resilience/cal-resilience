"""Extreme Heat hazard — reference implementation.

This module is the canonical pattern every other climate-driven hazard
should follow. Read it before writing a new one.

Scientific summary
------------------
Six indicators are computed per horizon; five are scored and one is
reported for context only. Four are *location-relative* (anchored to the
facility's own historical distribution) and two are *absolute* (fixed
temperature thresholds that let the portfolio be compared across climate
zones):

1. **annual_mean_max_temp** — mean of daily maximum air temperature over
   the year, in °F. *(location-relative context; reported, not scored:
   it has no bands, so it never sets the category)*
2. **days_above_threshold** — days per year whose daily max temperature
   exceeds the local Extreme Heat Threshold (EHT). The EHT is the 98th
   percentile of tasmax over the 1961-1990 historical baseline at that
   facility, computed once from the baseline fetch and reused across
   all future horizons. *(location-relative)*
3. **heatwave_count** — number of discrete heatwave events per year.
   An event is three or more consecutive days above the local EHT.
   *(location-relative)*
4. **cdd_65f** — annual cooling degree days with a base temperature of
   65 °F (ASHRAE HVAC convention), counted on the daily mean
   ``(tasmin + tasmax) / 2`` per ``docs/methods/degree_days.md``. It is the
   one heat indicator that reads the daily minimum as well.
   *(location-relative in effect — building cooling load scales with
   local climate)*
5. **days_above_95f** — days per year whose daily max temperature
   exceeds 95 °F absolute. *(absolute)*
6. **days_above_100f** — days per year whose daily max temperature
   exceeds 100 °F absolute. *(absolute)*

**Aggregation across indicators.** The hazard's per-percentile score
is the worst of the five scored indicators ("worst-of-all"). A reasonable
alternative is "two-axis": report the worst of the four location-
relative indicators and the worst of the two absolute indicators
separately, so that a Tahoe facility (``high`` on local-relative
indicators, ``low`` on absolute) is not scored the same as a
Riverside facility (``high`` on both). The current implementation
stays on worst-of-all for simplicity and because it is
LEED-compatible; a methods reviewer can flip to two-axis by
changing this single aggregation step without moving the indicator
set. See the Post-v1 section of
``docs/prototype_runs/001_five_facility_extreme_heat.md`` for the
real-data comparison that motivates the alternative.

Ensemble propagation follows ``docs/methods/ensemble_handling.md``. For
every indicator the module computes one value per GCM (per-member
reduction), then derives p17, p50, and p83 from that per-GCM vector.
Each percentile is classified independently; the median category is
headlined as ``current_score`` / ``service_life_score`` and the p17 /
p83 categories ride alongside. Ensemble agreement at each horizon is
the span of the p17 / p50 / p83 categories (``robust`` / ``likely`` /
``contested``; ``ensemble_handling.md`` decision 1, computed in
``hazards/_scoring.py``).

Categorical sources with no ensemble dimension (FHSZ, FEMA flood zone)
should not use this pattern — they stay on the simpler ``value``
field and set ``ensemble_agreement`` to ``"na"``.
"""

from __future__ import annotations

import logging
from typing import ClassVar

import numpy as np
import xarray as xr

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source
from cal_resilience.hazards._climate_utils import per_member_indicator, to_fahrenheit
from cal_resilience.hazards._kernels import (
    HEAT_INDICATORS,
    heat_per_run,
    percentile_threshold_nd,
)
from cal_resilience.hazards._scoring import HorizonScore, score_horizon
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

EHT_PERCENTILE = 98.0
HEATWAVE_MIN_DAYS = 3
CDD_BASE_F = 65.0
ABSOLUTE_HOT_DAY_THRESHOLDS_F: tuple[tuple[str, float], ...] = (
    ("days_above_95f", 95.0),
    ("days_above_100f", 100.0),
)
#: What each indicator is computed from, where it is not the daily maximum.
VARIABLE_BY_INDICATOR: dict[str, str] = {"cdd_65f": "tmean=(tasmin+tasmax)/2"}


@register("extreme_heat")
class ExtremeHeatHazard(HazardAssessor):
    """LEED v5 Extreme Heat hazard assessor (reference implementation)."""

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

        baseline_horizon = self._pick_baseline(horizons)
        baseline_da = self._fetch_point(lat, lon, "tasmax", baseline_horizon)
        # Per-member Fahrenheit series: (time, simulation).
        baseline_per_member = to_fahrenheit(per_member_indicator(baseline_da))
        # EHT is computed across the full baseline (pooling members and
        # years) — a single facility-local threshold, not per-GCM. The kernel
        # is the one the per-cell engine uses (proposal 0012).
        eht_f = float(percentile_threshold_nd(baseline_per_member, EHT_PERCENTILE))
        log.info(
            "facility=%s EHT(98th pct of 1961-1990 tasmax)=%.2f °F",
            facility.bldg_id,
            eht_f,
        )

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
            per_member_f = (
                baseline_per_member
                if horizon is baseline_horizon
                else to_fahrenheit(
                    per_member_indicator(self._fetch_point(lat, lon, "tasmax", horizon))
                )
            )
            # The daily minimum, for the daily mean that cooling degree days
            # are counted on (docs/methods/degree_days.md).
            tasmin_per_member_f = to_fahrenheit(
                per_member_indicator(self._fetch_point(lat, lon, "tasmin", horizon))
            )
            # Per horizon: the historical and ssp370 run sets differ (70 vs 62
            # runs, 15 vs 14 GCMs), so the baseline's labels do not describe a
            # projection's values (#355).
            gcm_labels = self._extract_gcm_labels(per_member_f)

            provenance = {
                **self._cal_adapt.describe(),
                "scenario": horizon.scenario,
                "years": (horizon.start_year, horizon.end_year),
                "eht_f": eht_f,
                "eht_percentile": EHT_PERCENTILE,
                "ensemble_size": int(per_member_f.sizes.get("simulation", 1)),
                "percentiles": (
                    self.config.ensemble.percentiles.low,
                    self.config.ensemble.percentiles.median,
                    self.config.ensemble.percentiles.high,
                ),
            }

            # Every indicator per ensemble member, as a horizon climatology
            # (the shared kernel; one value per run here, per run and cell on
            # the grid), then summarised across the ensemble.
            per_run = heat_per_run(
                per_member_f,
                eht_f,
                tasmin_f=tasmin_per_member_f,
                heatwave_min_days=HEATWAVE_MIN_DAYS,
                cdd_base_f=CDD_BASE_F,
                absolute_thresholds_f=ABSOLUTE_HOT_DAY_THRESHOLDS_F,
            )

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
                    source_metadata={
                        **provenance,
                        "variable": VARIABLE_BY_INDICATOR.get(name, "tasmax"),
                    },
                    percentiles=percentiles_triplet,
                    overlay_percentiles=overlay_pair,
                    gcm_labels=gcm_labels,
                )
                for name, units in HEAT_INDICATORS
            ]
            indicator_results.extend(horizon_indicators)

            # Per-percentile hazard score = worst scored indicator at that
            # percentile; agreement = span of the p17 / p50 / p83 categories.
            scored = score_horizon(self, horizon_indicators)
            horizon_scores_p17[horizon.id] = scored.p17
            horizon_scores_p50[horizon.id] = scored.p50
            horizon_scores_p83[horizon.id] = scored.p83
            horizon_scores_p5[horizon.id] = scored.p5
            horizon_scores_p95[horizon.id] = scored.p95
            horizon_agreement[horizon.id] = scored.agreement
            horizon_scored[horizon.id] = scored

        current_id = horizons[0].id
        service_id = horizons[-1].id
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score=horizon_scores_p50[current_id],
            service_life_score=horizon_scores_p50[service_id],
            indicator_results=indicator_results,
            risk_class=1,
            notes=f"EHT={eht_f:.1f} °F (98th percentile of 1961-1990 tasmax)",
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

    @staticmethod
    def _pick_baseline(horizons: list[HorizonDefinition]) -> HorizonDefinition:
        for h in horizons:
            if h.scenario == "historical":
                return h
        # The Extreme Heat Threshold is the 98th percentile of the
        # *historical* baseline (1961-1990 tasmax). Without a historical
        # horizon there is nothing correct to anchor it to, so fail loudly
        # rather than silently anchoring to the first (future) horizon and
        # producing wrong location-relative heat indicators.
        raise ValueError(
            "extreme_heat requires a historical baseline horizon to anchor the "
            "Extreme Heat Threshold (98th percentile of the historical tasmax); "
            f"none of the provided horizons is scenario='historical' "
            f"(got {[h.id for h in horizons]}). Include the baseline horizon."
        )

    @staticmethod
    def _extract_gcm_labels(da: xr.DataArray) -> tuple[str, ...] | None:
        """Return the ``simulation`` coordinate labels if present."""
        if "simulation" not in da.dims:
            return None
        coord = da.coords.get("simulation")
        if coord is None:
            return None
        return tuple(str(x) for x in coord.values)
