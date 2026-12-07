"""Drought hazard — Pattern A continuous-ensemble, SPEI-driven.

Single indicator: ``spei_drought_fraction_12mo`` — fraction of months
in the horizon at 12-month SPEI below the configured cutoff (-1.5, McKee
"severe"; ``config/hazards.yaml``).
Per-GCM computation, 17/50/83 percentile aggregation across the
ensemble, and a cross-GCM agreement flag, following the same
Pattern A treatment as ``extreme_heat``.

The methodology — Hargreaves-Samani PET, Pearson Type III SPEI
fit. The Pearson Type III choice deviates from Vicente-Serrano
2010's log-logistic recommendation in favor of operational
alignment with NIDIS drought monitoring practice; see
``docs/methods/drought_spei.md`` for full justification.
1961-1990 calibration window. Operational meaning for buildings
is in ``docs/hazards/drought.md``.

Pipeline per (facility, GCM, horizon):

1. Fetch daily ``pr``, ``tasmin``, ``tasmax`` from 1961 through the
   horizon's end year. For non-historical horizons this requires
   splicing historical (1961-2014) with the projection scenario
   (2015-end_year).
2. Convert ``pr`` from the LOCA2 flux (kg m-2 s-1) to mm/day, before the
   spatial reduction can drop its ``units`` attribute (#383).
3. Reduce to a per-GCM (time,) series at the facility coordinate.
4. Convert temperatures to Celsius, compute daily PET via
   Hargreaves-Samani at the LOCA2 cell-centre latitude, so every building in
   a cell gets the same value (#383).
5. Aggregate daily precip and PET to monthly totals.
6. Run SPEI-12 against the 1961-1990 calibration window with
   Pearson Type III.
7. Subset SPEI to the horizon period and compute the fraction of
   months below the cutoff — the indicator value for this (GCM, horizon).

Across the ensemble: take per-GCM fractions, derive 17/50/83
percentiles, classify each; agreement is the span of the three
categories (``_scoring.agreement_from_categories``).
"""

from __future__ import annotations

import logging
from typing import ClassVar

import numpy as np
import xarray as xr

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source
from cal_resilience.data_sources.cal_adapt import loca2_cell_center
from cal_resilience.hazards._climate_utils import per_member_indicator
from cal_resilience.hazards._drought_utils import (
    CALIBRATION_YEAR_FINAL,
    CALIBRATION_YEAR_INITIAL,
    DEFAULT_DROUGHT_CUTOFF,
    DEFAULT_SPEI_SCALE,
    compute_spei_series,
    daily_to_monthly,
    drought_fraction,
    kelvin_to_celsius,
    precip_to_mm_per_day,
    subset_monthly_to_year_range,
)
from cal_resilience.hazards._kernels import drought_run
from cal_resilience.hazards._penman_monteith import (
    daily_eto_penman_monteith,
    w_per_m2_to_mj_per_m2_day,
)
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

INDICATOR_NAME = "spei_drought_fraction_12mo"

#: The precipitation-only companion (#248, #6). REPORTED, NOT SCORED -- the
#: hazard's low/medium/high still comes from SPEI. Scoring both would change
#: nothing: the combiner takes the worst of all indicators, SPEI is always the
#: worse of the pair under a warming scenario, and the column would stay `high`
#: statewide while costing the compute. The April-1 SWE indicator in
#: water_supply is the cautionary precedent -- computed statewide and surfaced
#: nowhere.
#:
#: It earns its place by being reported: SPEI answers "is it getting drier
#: including the heat", SPI answers "is it getting drier from rainfall alone",
#: and the statewide run showed the first saturates while the second does not.
SPI_INDICATOR_NAME = "spi_drought_fraction_12mo"

#: SPEI computed with an ASCE Penman-Monteith PET instead of Hargreaves-Samani
#: (#248). REPORTED, NOT SCORED, and for a harder reason than SPI's.
#:
#: PM needs seven LOCA2 variables, and their intersection is smaller than the
#: framework's usual ensemble -- **9 of 15 models for the historical baseline
#: (31 of 70 simulations) and 8 for the ssp3-7.0 projections (25 simulations)**.
#: CESM2-LENS, FGOALS-g3, IPSL-CM6A-LR, KACE-1-0-G, MIROC6 and TaiESM1 do not
#: publish the full set at all; HadGEM3-GC31-LL publishes it for historical but
#: not for ssp370, which is why the projections lose one more. That is the
#: 25-31 range the statewide runs report. ensemble_handling.md
#: decision 3 commits this framework to all 15 LOCA2-Hybrid GCMs, so a PM-based
#: SCORE would silently break a stated commitment: the same column would rest
#: on 40% fewer models than every other Pattern A hazard, and nothing in the
#: workbook would say so.
#:
#: Reported, the reduced ensemble is a fact in provenance rather than a hidden
#: property of a score. Promoting it is a memo decision that has to weigh a
#: better PET against a smaller ensemble -- and the measurement says that trade
#: only pays at mid-century (pinned members 50.5% -> 10.5%), not at
#: end-century (drift +0.790 vs +0.824). See docs/methods/drought_spei.md.
PM_SPEI_INDICATOR_NAME = "spei_pm_drought_fraction_12mo"

#: The extra LOCA2 variables ASCE PM needs beyond pr/tasmin/tasmax.
PM_EXTRA_VARIABLES = ("rsds", "hursmin", "hursmax", "wspeed")
HISTORICAL_END_YEAR = 2014  # Cal-Adapt LOCA2-Hybrid historical run boundary


def _splice_historical_future(
    historical: xr.DataArray,
    future: xr.DataArray,
    scenario: str,
    end_year: int,
) -> xr.DataArray:
    """Concatenate a historical + scenario ensemble record along time.

    The historical and scenario experiments publish different GCM member
    sets (e.g. 70 vs 62 members for statistical downscaling). This splices
    them explicitly rather than relying on xarray's ``join='outer'``
    default, which silently NaN-pads the historical-only members (later
    dropped downstream) and will raise once xarray's default flips to
    ``join='exact'``. We intersect to the shared ``simulation`` members,
    log any dropped, then concat with an explicit ``join="exact"`` (the
    same discipline the direct-S3 fetch already applies).

    Result-preserving for projections: they already effectively used the
    shared member set after the downstream NaN-drop; this just makes the
    choice explicit, logged, and forward-compatible. Whether the
    historical-only baseline horizon should also be constrained to the
    shared set for a like-for-like baseline-vs-projection ensemble is a
    separate methodology question and is intentionally NOT changed here.
    """
    if "simulation" in historical.dims and "simulation" in future.dims:
        hist_members = historical.get_index("simulation")
        future_set = set(future.get_index("simulation"))
        shared = hist_members.intersection(future.get_index("simulation"))
        dropped = [m for m in hist_members if m not in future_set]
        if dropped:
            log.warning(
                "drought splice: %d GCM member(s) present in the historical "
                "run are absent from scenario %s and are excluded from the "
                "projection splice (end_year=%d): %s",
                len(dropped),
                scenario,
                end_year,
                list(dropped),
            )
        historical = historical.sel(simulation=shared)
        future = future.sel(simulation=shared)
    return xr.concat([historical, future], dim="time", join="exact")


@register("drought")
class DroughtHazard(HazardAssessor):
    """LEED v5 Drought hazard — SPEI-12 fraction with full GCM ensemble."""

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
        # PET latitude is the cell's, not the building's: drought is sampled
        # per LOCA2 cell and memoised per cell (memo_key), so a building-level
        # latitude would make the cell's value depend on which building in it
        # was assessed first (#383).
        pet_lat, _ = loca2_cell_center(lat, lon)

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
            pr_raw = self._fetch_long_record(lat, lon, "pr", horizon)
            pr_da = self._pr_in_mm_per_day(pr_raw)
            tmin_da = self._fetch_long_record(lat, lon, "tasmin", horizon)
            tmax_da = self._fetch_long_record(lat, lon, "tasmax", horizon)

            pr_per_member = per_member_indicator(pr_da)
            tmin_per_member = per_member_indicator(tmin_da)
            tmax_per_member = per_member_indicator(tmax_da)

            fraction_per_gcm, spi_per_gcm, gcm_labels, failed_months = self._spei_fraction_per_gcm(
                pr_per_member,
                tmin_per_member,
                tmax_per_member,
                lat=pet_lat,
                horizon=horizon,
            )

            provenance = {
                **self._cal_adapt.describe(),
                "indicator": INDICATOR_NAME,
                "scenario": horizon.scenario,
                "years": (horizon.start_year, horizon.end_year),
                "spei_scale_months": DEFAULT_SPEI_SCALE,
                # The CONFIGURED cutoff, not the module default. These two
                # diverge the moment drought.params.spei_cutoff is changed, and
                # provenance reporting the default while the values were
                # computed at another bar would be worse than reporting nothing.
                "spei_cutoff": self._spei_cutoff,
                "calibration_window": (CALIBRATION_YEAR_INITIAL, CALIBRATION_YEAR_FINAL),
                "pet_method": "Hargreaves-Samani",
                "pet_latitude": pet_lat,
                "precip_units_source": str(pr_raw.attrs.get("units")),
                "precip_units_used": "mm/day",
                # REPORTED, not asserted. This used to be a fixed string
                # claiming Pearson Type III unconditionally, which was false for
                # exactly the values a reader would most want flagged: a failed
                # fit yields loc = scale = skew = 0 and an ordinary-looking
                # number (#196).
                "spei_distribution": (
                    "Pearson Type III (climate-indices Distribution.pearson; "
                    "deviates from Vicente-Serrano 2010 log-logistic "
                    "recommendation — see docs/methods/drought_spei.md)"
                ),
                "spei_fit_ok": not any(failed_months),
                "spei_failed_month_fits": {
                    "total": int(sum(failed_months)),
                    "of": 12 * len(failed_months),
                    "members_affected": int(sum(1 for f in failed_months if f)),
                    "note": (
                        "calendar months whose Pearson III fit failed "
                        "(L-scale <= 0 or |L-skew| >= 1) and fell back to "
                        "degenerate zero parameters. 0 means every SPEI value "
                        "here came from a real fit."
                    ),
                },
                "ensemble_size": int(fraction_per_gcm.size),
                "percentiles": (
                    self.config.ensemble.percentiles.low,
                    self.config.ensemble.percentiles.median,
                    self.config.ensemble.percentiles.high,
                ),
            }
            if any(failed_months):
                log.warning(
                    "facility=%s horizon=%s: Pearson III failed for %d of %d "
                    "calendar-month fits across %d member(s); those SPEI values "
                    "come from degenerate zero parameters, not a fit (#196)",
                    facility.bldg_id,
                    horizon.id,
                    sum(failed_months),
                    12 * len(failed_months),
                    sum(1 for f in failed_months if f),
                )
            log.info(
                "facility=%s horizon=%s drought_fraction run-median=%.3f n_runs=%d",
                facility.bldg_id,
                horizon.id,
                (
                    float(np.nanpercentile(fraction_per_gcm, 50))
                    if fraction_per_gcm.size
                    else float("nan")
                ),
                fraction_per_gcm.size,
            )

            percentiles_triplet = (
                self.config.ensemble.percentiles.low,
                self.config.ensemble.percentiles.median,
                self.config.ensemble.percentiles.high,
            )

            ir = IndicatorResult.from_ensemble(
                indicator_name=INDICATOR_NAME,
                horizon_id=horizon.id,
                values=fraction_per_gcm,
                units="fraction",
                source_metadata=provenance,
                percentiles=percentiles_triplet,
                overlay_percentiles=overlay_pair,
                gcm_labels=gcm_labels,
            )
            indicator_results.append(ir)

            # The companion. Appended so it reaches --indicators-csv and the
            # workbook, and deliberately NOT fed to classify(): the hazard's
            # score stays SPEI-based. See SPI_INDICATOR_NAME.
            indicator_results.append(
                IndicatorResult.from_ensemble(
                    indicator_name=SPI_INDICATOR_NAME,
                    horizon_id=horizon.id,
                    values=spi_per_gcm,
                    units="fraction",
                    source_metadata={
                        **provenance,
                        "indicator": SPI_INDICATOR_NAME,
                        "index": "SPI (precipitation only; no PET term)",
                        "scored": False,
                        "scoring_note": (
                            "Reported, not scored. The drought score remains "
                            "SPEI-based; SPI is the precipitation-only "
                            "companion (#248, #6)."
                        ),
                        "loca2_bias_note": (
                            "Inherits LOCA2's frontal-precipitation low bias "
                            "(Baek 2024) undiluted, precipitation being SPI's "
                            "only term (#247)."
                        ),
                    },
                    percentiles=percentiles_triplet,
                    overlay_percentiles=overlay_pair,
                    gcm_labels=gcm_labels,
                )
            )

            # The second companion: SPEI over an ASCE Penman-Monteith PET.
            # Also unscored, but for a stronger reason than SPI -- it rests on
            # 9 of 15 GCMs at baseline, 8 for the projections.
            # See PM_SPEI_INDICATOR_NAME.
            pm_per_gcm, pm_labels = self._pm_spei_fraction_per_gcm(
                pr_per_member,
                tmin_per_member,
                tmax_per_member,
                lat=lat,
                lon=lon,
                pet_latitude=pet_lat,
                horizon=horizon,
            )
            if pm_per_gcm.size:
                indicator_results.append(
                    IndicatorResult.from_ensemble(
                        indicator_name=PM_SPEI_INDICATOR_NAME,
                        horizon_id=horizon.id,
                        values=pm_per_gcm,
                        units="fraction",
                        source_metadata={
                            **provenance,
                            "indicator": PM_SPEI_INDICATOR_NAME,
                            "index": (
                                "SPEI over ASCE-EWRI (2005) Penman-Monteith "
                                "reference ETo, daily grass surface"
                            ),
                            "pet_method": "penman_monteith_asce",
                            "pet_inputs": ["tasmin", "tasmax", *PM_EXTRA_VARIABLES],
                            "scored": False,
                            "ensemble_members": len(pm_labels),
                            "ensemble_members_scored_indicator": len(gcm_labels or ()),
                            "reduced_ensemble": True,
                            "reduced_ensemble_note": (
                                "Penman-Monteith needs seven LOCA2 variables, whose "
                                "intersection is 9 of 15 GCMs at baseline and 8 "
                                "for the projections -- CESM2-LENS, FGOALS-g3, "
                                "IPSL-CM6A-LR, KACE-1-0-G, MIROC6 and TaiESM1 do not "
                                "publish the full set. This indicator therefore does NOT "
                                "satisfy ensemble_handling.md decision 3, which is why it "
                                "is reported and not scored. Its percentiles are not "
                                "comparable member-for-member with the scored SPEI above."
                            ),
                            "scoring_note": (
                                "Reported, not scored. Promoting it to the score is a memo "
                                "decision trading a better PET against a 40% smaller "
                                "ensemble (#248)."
                            ),
                            "wind_height_note": (
                                "LOCA2 wspeed is a 10 m field adjusted to 2 m by FAO-56 "
                                "eq. 47; least reliable over complex terrain."
                            ),
                            "elevation_note": (
                                "Reference elevation used for pressure and clear-sky "
                                "radiation; not the facility's."
                            ),
                        },
                        percentiles=percentiles_triplet,
                        overlay_percentiles=overlay_pair,
                        gcm_labels=pm_labels,
                    )
                )

            # Scored on SPEI alone (the companions are reported): the shared
            # scorer's n = 1 case. Agreement is over the collapsed per-GCM
            # values, not the runs (#355).
            scored = score_horizon(self, [ir])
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
            notes=(
                f"SPEI-12 drought fraction; calibration "
                f"{CALIBRATION_YEAR_INITIAL}-{CALIBRATION_YEAR_FINAL}; "
                f"Hargreaves-Samani PET; SPEI fit to Pearson Type III "
                f"for NIDIS operational alignment (Vicente-Serrano 2010 "
                f"recommended log-logistic; see docs/methods/drought_spei.md "
                f"§Distribution fitting for justification)."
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
    # Cal-Adapt fetch helper
    # ------------------------------------------------------------------ #
    def _fetch_long_record(
        self, lat: float, lon: float, variable: str, horizon: HorizonDefinition
    ) -> xr.DataArray:
        """Fetch enough daily data to cover 1961 through ``horizon.end_year``.

        For ``historical`` horizons (the baseline case) this is a
        single Cal-Adapt fetch. For projection horizons we splice the
        historical run (1961-2014) with the scenario run
        (2015-horizon.end_year) along the time axis. The cell-level
        cache amortises the historical part across all non-baseline
        horizons of a facility.
        """
        if horizon.scenario == "historical":
            return self._cal_adapt.fetch_point_cached(
                variable=variable,
                lat=lat,
                lon=lon,
                scenario="historical",
                start_year=CALIBRATION_YEAR_INITIAL,
                end_year=horizon.end_year,
                timescale="daily",
                downscaling_method="Statistical",
            )

        historical = self._cal_adapt.fetch_point_cached(
            variable=variable,
            lat=lat,
            lon=lon,
            scenario="historical",
            start_year=CALIBRATION_YEAR_INITIAL,
            end_year=HISTORICAL_END_YEAR,
            timescale="daily",
            downscaling_method="Statistical",
        )
        future = self._cal_adapt.fetch_point_cached(
            variable=variable,
            lat=lat,
            lon=lon,
            scenario=horizon.scenario,
            start_year=HISTORICAL_END_YEAR + 1,
            end_year=horizon.end_year,
            timescale="daily",
            downscaling_method="Statistical",
        )
        return _splice_historical_future(historical, future, horizon.scenario, horizon.end_year)

    # ------------------------------------------------------------------ #
    # Per-GCM SPEI computation
    # ------------------------------------------------------------------ #
    def _spei_fraction_per_gcm(
        self,
        pr_per_member: xr.DataArray,
        tmin_per_member: xr.DataArray,
        tmax_per_member: xr.DataArray,
        *,
        lat: float,
        horizon: HorizonDefinition,
    ) -> tuple[np.ndarray, np.ndarray, tuple[str, ...] | None, list[int]]:
        """Run the SPEI and SPI pipelines for every GCM; return per-GCM fractions.

        Both indices come from one kernel call per run (:func:`drought_run`,
        shared with the per-cell engine): they share the monthly precipitation
        aggregation, which is the expensive part, and SPI needs nothing SPEI
        has not already read.
        """
        cutoff = self._spei_cutoff
        gcm_labels = simulation_labels(pr_per_member)
        n_members = int(pr_per_member.sizes.get("simulation", 1))
        fractions: list[float] = []
        spi_fractions: list[float] = []
        failed_months: list[int] = []

        for i in range(n_members):
            pr_member = self._select_member(pr_per_member, i)
            tmin_member = self._select_member(tmin_per_member, i)
            tmax_member = self._select_member(tmax_per_member, i)

            time_index = self._extract_time_index(pr_member)

            # mm/day: assess() converted pr from the LOCA2 flux (#383).
            daily_precip_mm = np.asarray(pr_member.values, dtype=float)
            tmin_c = self._values_in_celsius(tmin_member)
            tmax_c = self._values_in_celsius(tmax_member)

            run = drought_run(
                daily_precip_mm,
                tmin_c,
                tmax_c,
                time_index,
                latitude=lat,
                data_start_year=CALIBRATION_YEAR_INITIAL,
                horizon_start_year=horizon.start_year,
                horizon_end_year=horizon.end_year,
                cutoff=cutoff,
            )
            fractions.append(run.spei_fraction)
            # SPI: the same monthly precipitation, window and cutoff.
            spi_fractions.append(run.spi_fraction)
            # Whether the fit actually happened, so provenance can report the
            # distribution rather than assert it (#196).
            failed_months.append(run.failed_months)

        return (
            np.asarray(fractions, dtype=float),
            np.asarray(spi_fractions, dtype=float),
            gcm_labels,
            failed_months,
        )

    @property
    def _spei_cutoff(self) -> float:
        """SPEI a month must fall strictly below to count as in drought.

        Read from ``config/hazards.yaml`` ``drought.params.spei_cutoff`` so the
        -1.0 / -1.5 / -2.0 question (#1) can be answered by a run rather than a
        code edit. Falls back to the module default when the key is absent, so
        an older config still loads.

        This is NOT a tuning knob: it changes every drought number the
        framework produces, and it travels in provenance for that reason.
        """
        try:
            params = self.config.hazards.hazards["drought"].params
        except (AttributeError, KeyError):
            return DEFAULT_DROUGHT_CUTOFF
        value = params.get("spei_cutoff", DEFAULT_DROUGHT_CUTOFF)
        if not -3.0 <= float(value) <= 0.0:
            raise ValueError(
                f"drought.params.spei_cutoff must be in [-3.0, 0.0], got {value!r}. "
                "A positive cutoff would classify wet months as drought; below "
                "-3.0 nothing is ever in drought and every fraction is 0.0."
            )
        return float(value)

    def _pm_inputs_cached(self, lat: float, lon: float, horizon: HorizonDefinition) -> bool:
        """Are all four extra Penman-Monteith variables already on disk?

        Mirrors the (scenario, year-range) pairs ``_fetch_long_record`` would
        request, because a partial cache is as bad as an empty one -- a single
        missing spec still triggers the live fetch this exists to prevent.
        """
        from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

        cell_i, cell_j = snap_to_loca2_cell(lat, lon)
        if horizon.scenario == "historical":
            specs = [("historical", CALIBRATION_YEAR_INITIAL, horizon.end_year)]
        else:
            specs = [
                ("historical", CALIBRATION_YEAR_INITIAL, HISTORICAL_END_YEAR),
                (horizon.scenario, HISTORICAL_END_YEAR + 1, horizon.end_year),
            ]
        try:
            return all(
                self._cal_adapt.cell_cache_path(
                    variable,
                    scenario,
                    y0,
                    y1,
                    cell_i,
                    cell_j,
                    timescale="daily",
                    downscaling_method="Statistical",
                ).exists()
                for variable in PM_EXTRA_VARIABLES
                for scenario, y0, y1 in specs
            )
        except (RuntimeError, AttributeError):
            # RuntimeError: cell_cache_path raises when the source runs
            # cache-disabled. AttributeError: a source that does not implement
            # the cache API at all (a test double, or a future adapter).
            # Either way there is nothing cached, so answer no and skip -- an
            # optional companion must never be able to break the hazard.
            return False

    def _pm_spei_fraction_per_gcm(
        self,
        pr_per_member: xr.DataArray,
        tmin_per_member: xr.DataArray,
        tmax_per_member: xr.DataArray,
        *,
        lat: float,
        lon: float,
        pet_latitude: float,
        horizon: HorizonDefinition,
    ) -> tuple[np.ndarray, tuple[str, ...]]:
        """SPEI over an ASCE Penman-Monteith PET, for the members that support it.

        Returns ``(empty, ())`` when the extra variables are unavailable -- the
        companion is a bonus, and a cell without ``rsds``/``wspeed`` in cache
        must still produce a drought score rather than raise.

        **Members are matched by GCM label, never by position.** The seven
        variables publish different member counts (pr/tasmin/tasmax 15,
        rsds 14, hursmin/hursmax 13, wspeed 11), so ``isel(simulation=k)``
        addresses a different model in each array -- and past the end of the
        shortest. Their intersection is 9 models at baseline and 8 for the
        ssp3-7.0 projections; see PM_SPEI_INDICATOR_NAME.
        """
        # Cache-only, and this gate is load-bearing rather than an
        # optimisation. ``fetch_point_cached`` does NOT raise on a miss -- it
        # silently falls back to a live S3 fetch of every simulation over the
        # full record. Without this check an uncached cell would turn an
        # optional companion into a multi-minute fetch per facility, and
        # statewide that is the difference between a warm run and one that
        # never finishes. The absence has to be detected before asking.
        if not self._pm_inputs_cached(lat, lon, horizon):
            log.debug(
                "Penman-Monteith companion skipped at (%.4f, %.4f) %s: inputs not cached",
                lat,
                lon,
                horizon.id,
            )
            return np.asarray([], dtype=float), ()

        try:
            extras = {
                name: per_member_indicator(self._fetch_long_record(lat, lon, name, horizon))
                for name in PM_EXTRA_VARIABLES
            }
        except Exception as exc:
            log.info(
                "Penman-Monteith companion unavailable at (%.4f, %.4f) %s: %s",
                lat,
                lon,
                horizon.id,
                exc,
            )
            return np.asarray([], dtype=float), ()

        arrays = {"pr": pr_per_member, "tasmin": tmin_per_member, "tasmax": tmax_per_member}
        arrays.update(extras)

        def labels_of(da: xr.DataArray) -> list[str]:
            got = simulation_labels(da)
            return list(got) if got else ["single"]

        base = labels_of(pr_per_member)
        common = [g for g in base if all(g in set(labels_of(a)) for a in arrays.values())]
        if not common:
            return np.asarray([], dtype=float), ()

        cutoff = self._spei_cutoff
        fractions: list[float] = []
        for gcm in common:
            member = {k: self._select_member_by_label(v, gcm) for k, v in arrays.items()}
            time_index = self._extract_time_index(member["pr"])

            tmin_c = self._values_in_celsius(member["tasmin"])
            tmax_c = self._values_in_celsius(member["tasmax"])
            daily_pet = daily_eto_penman_monteith(
                tmin_celsius=tmin_c,
                tmax_celsius=tmax_c,
                rh_min_percent=np.asarray(member["hursmin"].values, dtype=float),
                rh_max_percent=np.asarray(member["hursmax"].values, dtype=float),
                wind_speed_ms=np.asarray(member["wspeed"].values, dtype=float),
                solar_radiation_mj=w_per_m2_to_mj_per_m2_day(member["rsds"].values),
                day_of_year=time_index.dayofyear.to_numpy(),
                latitude_degrees=pet_latitude,
            )

            spei_full = compute_spei_series(
                monthly_precip_mm=daily_to_monthly(
                    np.asarray(member["pr"].values, dtype=float), time_index
                ),
                monthly_pet_mm=daily_to_monthly(daily_pet, time_index),
                data_start_year=CALIBRATION_YEAR_INITIAL,
            )
            fractions.append(
                drought_fraction(
                    subset_monthly_to_year_range(
                        spei_full,
                        data_start_year=CALIBRATION_YEAR_INITIAL,
                        horizon_start_year=horizon.start_year,
                        horizon_end_year=horizon.end_year,
                    ),
                    cutoff=cutoff,
                )
            )

        return np.asarray(fractions, dtype=float), tuple(common)

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _select_member(da: xr.DataArray, i: int) -> xr.DataArray:
        if "simulation" in da.dims:
            return da.isel(simulation=i)
        return da

    @staticmethod
    def _select_member_by_label(da: xr.DataArray, gcm: str) -> xr.DataArray:
        """Select a member by GCM label rather than position.

        The positional ``_select_member`` above is safe only across arrays
        sharing one member list. Anything spanning variables with different
        member counts must come through here instead.
        """
        if "simulation" in da.dims:
            return da.sel(simulation=gcm)
        return da

    @staticmethod
    def _extract_time_index(da: xr.DataArray) -> object:
        # Build a pandas DatetimeIndex from the DataArray's time coord.
        # daily_to_monthly needs this for calendar-aware resampling.
        import pandas as pd

        time_values = np.asarray(da["time"].values)
        return pd.DatetimeIndex(time_values)

    @staticmethod
    def _pr_in_mm_per_day(da: xr.DataArray) -> xr.DataArray:
        """``pr`` with its values in mm/day and ``units`` set to match.

        Applied to the fetched record, before ``per_member_indicator``: the
        spatial mean in ``reduce_to_point`` drops attributes, so after it the
        units can no longer be read (#383).
        """
        values = precip_to_mm_per_day(da.values, da.attrs.get("units"))
        return da.copy(data=values).assign_attrs(units="mm/day")

    @staticmethod
    def _values_in_celsius(da: xr.DataArray) -> np.ndarray:
        units = str(da.attrs.get("units", "K")).strip().lower()
        values = np.asarray(da.values, dtype=float)
        if units in {"c", "degc", "celsius"}:
            return values
        if units in {"f", "degf", "fahrenheit"}:
            return (values - 32.0) * 5.0 / 9.0
        return kelvin_to_celsius(values)
