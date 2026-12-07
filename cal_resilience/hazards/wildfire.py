"""Wildfire hazard — second reference implementation, **categorical** pattern.

Read this module after ``extreme_heat.py``. It is the canonical example of
the *other* shape a hazard module can take in this framework: a
deterministic, point-in-polygon classification with no climate-model
ensemble underneath. The framework is designed for both shapes, and the
two reference modules show how each one looks.

Scientific summary
------------------
LEED v5 lists two wildfire indicators in ``config/hazards.yaml``:

1. **fhsz_class** — Fire Hazard Severity Zone of the polygon containing
   the facility, looked up against the CAL FIRE FHSZ layer published by
   the Office of the State Fire Marshal. Four classes:
   ``non_classified``, ``moderate``, ``high``, ``very_high``. Mapped to
   LEED low/medium/high by the categorical lookup in
   ``config/thresholds.yaml::wildfire.fhsz_class``. *(implemented in v1)*

2. **hectares_burned** — mean annual modelled hectares burned within a
   ~10 km buffer, derived from a Cal-Adapt wildfire dataset (Williams /
   Westerling fire-area projections, or similar). This indicator carries
   a real climate ensemble and would follow the extreme_heat ensemble
   pattern (per_member_indicator → from_ensemble → per-percentile
   categorisation). *(deferred to a follow-up PR; see Methodological
   notes below)*

This module now implements ``fhsz_class`` **plus** a Pattern-A
``compound_fire_weather_days`` indicator (issue: wildfire v0.2 commitment) —
making wildfire a **hybrid**: the deterministic FHSZ + near-field layers are
horizon-invariant, while the compound fire-weather-day count is a projecting
ensemble indicator (see the ``_compound_triggering`` method and
``docs/methods/wildfire_methodology.md`` "Commitment 1"). The two are combined
worst-of at every percentile. ``hectares_burned`` remains deferred (it needs a
Cal-Adapt fire-area variable that does not yet exist).

Methodological notes
--------------------
**FHSZ is current-state, not a climate projection.** The CAL FIRE map is
a hazard surface based on fuel, slope, weather, and historical fire
frequency. It is updated on a multi-year cadence (2007 SRA → 2024 SRA,
2011 LRA → 2025 LRA) but it does *not* publish horizon-specific
projections. The framework therefore returns the same FHSZ class for
baseline, mid-century, and end-century — this is the central
distinction between a categorical-no-ensemble hazard like wildfire
(today) and a continuous-ensemble hazard like extreme_heat. Service-
life ratings here reflect today's FHSZ, which understates climate-
driven changes in fire regime; the future ``hectares_burned`` indicator
is what brings horizon variation back in. This trade-off is explicit
in the indicator design.

**Categorical indicators do not use the ensemble propagation
machinery.** Where extreme_heat builds an ``IndicatorResult`` with a
62-member tuple in ``ensemble`` and computes p17/p50/p83 percentiles,
wildfire's IndicatorResult has ``ensemble=None`` and just carries the
class string in ``value``. The HazardResult's per-percentile category
fields are still populated — all three set to the same deterministic
category — so the LEED writer's "Ensemble Range" column renders as
e.g. ``[high, high, high]`` and a downstream consumer can tell the
classification was unambiguous. ``ensemble_agreement`` is set to
``"robust"`` for every horizon; the LEED writer detects the
``deterministic_categorical=True`` flag on the IndicatorResult's
``source_metadata`` and renders the column as ``robust (deterministic)``
to distinguish from a 100%-of-GCMs-agreed ensemble run.

**Future work — hectares_burned.** When a Cal-Adapt fire-area
projection variable is wired into ``CalAdaptSource``, this module will
add a per-horizon ensemble computation alongside the deterministic
``fhsz_class`` indicator. The aggregation rule will then become
"worst of (categorical FHSZ, ensemble hectares)", with separate
LEED columns showing each. The module is deliberately written so
that addition is a small extension, not a restructuring.

References
----------
* ``docs/hazards/wildfire.md`` — domain background on FHSZ
* ``docs/methods/ensemble_handling.md`` — ensemble convention used by
  extreme_heat (and by ``hectares_burned`` once it lands)
* ``cal_resilience/data_sources/calfire_fhsz.py`` — the source adapter
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

import numpy as np

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source

# IndicatorResult and HazardResult are the same shape regardless of whether
# the underlying data is an ensemble (extreme_heat) or a deterministic
# polygon lookup (wildfire). The fields we populate differ — see notes
# inline below.
from cal_resilience.hazards._climate_utils import per_member_indicator
from cal_resilience.hazards._kernels import (
    compound_days_per_run,
    compound_inputs,
    compound_thresholds,
)
from cal_resilience.hazards._scoring import (
    agreement_from_categories,
    score_horizon,
    simulation_labels,
)
from cal_resilience.hazards.base import (
    HazardAssessor,
    HazardResult,
    HorizonScore,
    IndicatorResult,
    ScoreLevel,
    invariant_horizon_scores,
)
from cal_resilience.hazards.registry import register
from cal_resilience.portfolio.detail import FacilityDetail
from cal_resilience.portfolio.schema import Facility

log = logging.getLogger(__name__)

# Indicator name strings come straight out of config/hazards.yaml so the
# threshold lookup `self.classify("fhsz_class", value)` resolves to the
# categorical mapping in config/thresholds.yaml::wildfire.fhsz_class.
FHSZ_INDICATOR_NAME = "fhsz_class"
#: Near-field (0-500 m) exposure, which replaced the 0-20 km multi-ring score
#: (#375; docs/methods/wildfire_methodology.md, Indicator 2).
NEAR_FIELD_INDICATOR_NAME = "near_field_exposure_500m"

#: Relative-humidity variable feeding vapour-pressure deficit.
#:
#: `hursmin`, NOT `hurs`. Two reasons, and the second is the methodological one:
#:
#: 1. LOCA2 does not publish a mean. The cadcat catalog has ZERO rows for
#:    `hurs`; daily carries `hursmax` and `hursmin`. Asking for `hurs` matched
#:    no stores, so compound triggering silently fell back to the FHSZ polygon
#:    path on every run and had never actually executed (#227).
#: 2. Minimum RH is the right variable regardless. VPD peaks in the afternoon
#:    when humidity bottoms out, and that is when fire weather is dangerous;
#:    a daily mean understates the driving condition. Fire-weather indices
#:    conventionally use minimum RH for exactly this reason.
RH_VARIABLE = "hursmin"

# Pattern-A climate indicator: mean annual count of compound fire-weather days
# (>= n_required of {tasmax, VPD, wind, fuel-dryness} concurrently exceed their
# baseline percentile). See docs/methods/wildfire_methodology.md "Commitment 1".
COMPOUND_INDICATOR_NAME = "compound_fire_weather_days"

# Indicators acknowledged in config/hazards.yaml but not yet implemented
# here. Listed so a curious reader (or `pytest`) can confirm we haven't
# silently dropped them. ``hectares_burned`` is the deliberate v1 deferral
# documented in the module docstring above.
NOT_YET_IMPLEMENTED_INDICATORS: tuple[str, ...] = ("hectares_burned",)


#: Why the compound indicator rests on fewer models (ensemble_handling.md
#: decision 3, #355). It needs tasmax, hursmin, wspeed and pr together.
COMPOUND_REDUCED_ENSEMBLE_NOTE = (
    "Scored on a reduced ensemble: the compound test needs tasmax, hursmin, "
    "wspeed and pr together, which LOCA2 publishes for 9 GCMs historical and 8 "
    "under SSP3-7.0 (CESM2-LENS, FGOALS-g3, IPSL-CM6A-LR, KACE-1-0-G, MIROC6 and "
    "TaiESM1 lack the set; HadGEM3-GC31-LL has no SSP3-7.0). Several of the "
    "missing models are high climate-sensitivity, so the projection may "
    "understate future fire weather. Compound triggering has no all-model "
    "alternative, so it is scored and the reduction is disclosed "
    "(ensemble_handling.md decision 3)."
)


@register("wildfire")
class WildfireHazard(HazardAssessor):
    """LEED v5 Wildfire hazard — categorical FHSZ classification.

    The ``hectares_burned`` indicator from ``config/hazards.yaml`` is
    intentionally not computed in v1; see the module docstring for the
    rationale and the migration path.
    """

    # The framework's hazard-source dependency check reads this list. CAL
    # FIRE is the only source we touch in v1; ``cal_adapt`` is listed
    # because the hectares_burned follow-up will need it, and we'd rather
    # have the dependency declared up-front than discovered when a future
    # contributor wires in the ensemble code.
    required_sources: ClassVar[list[str]] = ["calfire_fhsz", "cal_adapt"]
    # The fire hazard zones are read at the building even when its LOCA2
    # cell is off-grid; only compound fire weather moves to the substitute.
    reads_point_overlays: ClassVar[bool] = True

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        # Source instances are memoised in the data-source registry — the
        # GeoParquet load happens lazily on the first .classify() call,
        # so constructing the hazard is cheap.
        self._calfire = get_source("calfire_fhsz")
        self._cal_adapt = get_source("cal_adapt")  # for compound-triggering

    # ------------------------------------------------------------------ #
    # HazardAssessor contract
    # ------------------------------------------------------------------ #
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
        # Every hazard must defend against ungeocoded facilities — the
        # framework will skip them at the pipeline level too, but raising
        # here gives a clearer error than a hidden None-coordinate later.
        if not facility.has_coordinates:
            raise ValueError(f"facility {facility.bldg_id!r} has no coordinates; geocode first")
        if not horizons:
            raise ValueError("at least one horizon is required")

        lat = float(facility.latitude)  # type: ignore[arg-type]
        lon = float(facility.longitude)  # type: ignore[arg-type]

        # FHSZ is a single deterministic lookup per facility — the
        # classification depends on geography, not on the horizon. We do
        # the lookup *once* and reuse the result for every horizon. Compare
        # extreme_heat, which fetches a fresh Cal-Adapt slice per horizon.
        fhsz_class = self._calfire.classify(lat, lon)
        log.info(
            "facility=%s FHSZ=%s @ (%.4f, %.4f)",
            facility.bldg_id,
            fhsz_class,
            lat,
            lon,
        )

        # `self.classify(indicator_name, value)` reads the categorical map
        # from config/thresholds.yaml::wildfire.fhsz_class and returns one
        # of {"NA", "low", "medium", "high"}. Threshold edits go in YAML;
        # nothing in this module needs to change.
        fhsz_score: ScoreLevel = self.classify(FHSZ_INDICATOR_NAME, fhsz_class)

        # ----- Near-field (0-500 m) exposure indicator -------------------- #
        # The tiers, class weights and bands live in one threshold block
        # (wildfire.near_field_exposure_500m). CalFireFhszSource's generic
        # concentric-ring routine does the geometry in EPSG:3310; the score
        # is classified through the usual bands.
        near_cfg = (
            self.config.thresholds.thresholds.get("wildfire", {}).get(NEAR_FIELD_INDICATOR_NAME)
            or {}
        )
        near_result: dict | None = None
        near_score_value: float | None = None
        near_category: ScoreLevel = "NA"
        if near_cfg.get("rings") and near_cfg.get("class_weights"):
            near_result = self._calfire.multi_ring_exposure(
                lat=lat,
                lon=lon,
                rings=near_cfg["rings"],
                class_weights=near_cfg["class_weights"],
                max_search_km=float(near_cfg.get("max_search_km", 0.5)),
            )
            near_score_value = float(near_result["score"])
            near_category = self.classify(NEAR_FIELD_INDICATOR_NAME, near_score_value)
            log.info(
                "facility=%s near_field_score=%.3f → %s",
                facility.bldg_id,
                near_score_value,
                near_category,
            )

        # Deterministic wildfire rating: worst of the at-point category and
        # the near-field category. Both apply at every horizon.
        score: ScoreLevel = self.worst([fhsz_score, near_category])

        # Per-horizon provenance dict. The `deterministic_categorical`
        # flag is the load-bearing one — the LEED writer checks it to
        # decide whether to render the agreement column as
        # "robust (deterministic)" rather than just "robust".
        base_provenance = {
            **self._calfire.describe(),
            "fhsz_class": fhsz_class,
            "deterministic_categorical": True,
            "horizon_invariant": True,  # same value at every horizon
            "ensemble_propagation": "not applicable (categorical lookup)",
        }

        indicator_results: list[IndicatorResult] = []
        ensemble_agreement: dict[str, str] = {}

        for horizon in horizons:
            # One IndicatorResult per (indicator, horizon) — same shape as
            # extreme_heat, but ``ensemble=None`` (no GCM tuple), and the
            # ``value`` carries the FHSZ class string instead of a number.
            # p17/p50/p83 stay None at the IndicatorResult level — those
            # fields are reserved for ensemble percentiles and do not
            # apply to a deterministic lookup. The HazardResult below
            # carries the per-percentile *category* fields, which is what
            # the LEED writer actually reads.
            indicator_results.append(
                IndicatorResult(
                    indicator_name=FHSZ_INDICATOR_NAME,
                    horizon_id=horizon.id,
                    value=fhsz_class,
                    units="class",
                    source_metadata={
                        **base_provenance,
                        "indicator": FHSZ_INDICATOR_NAME,
                        "scenario": horizon.scenario,
                        "years": (horizon.start_year, horizon.end_year),
                    },
                    ensemble=None,
                )
            )
            if near_result is not None:
                indicator_results.append(
                    IndicatorResult(
                        indicator_name=NEAR_FIELD_INDICATOR_NAME,
                        horizon_id=horizon.id,
                        value=near_score_value,
                        units="dimensionless",
                        source_metadata={
                            **base_provenance,
                            "indicator": NEAR_FIELD_INDICATOR_NAME,
                            "scenario": horizon.scenario,
                            "years": (horizon.start_year, horizon.end_year),
                            "near_field_per_tier": near_result["per_ring"],
                            "near_field_params": near_result["params"],
                            "near_field_excluded_ocean_km2": near_result["excluded_ocean_km2"],
                        },
                        ensemble=None,
                    )
                )
            # Agreement is "robust" for every horizon: the lookup is
            # deterministic, so 100% of "members" (one) agree. The
            # source_metadata flag above carries the additional context
            # that this is *trivially* robust, not robust because of
            # cross-GCM consensus. Categorical-no-ensemble is exactly
            # the case the AgreementFlag's "deterministic" sub-state is
            # for, but we keep the typed enum at "robust" and rely on
            # the writer to render the distinction.
            ensemble_agreement[horizon.id] = "robust"

        notes = (
            f"FHSZ={fhsz_class} (CAL FIRE; deterministic, horizon-invariant). "
            f"hectares_burned indicator deferred to a follow-up PR."
        )
        if near_result is not None:
            notes += (
                f" near_field_score={near_score_value:.3f} → {near_category}; combined={score}."
            )

        # ---- Compound-triggering: the Pattern-A climate indicator -------- #
        # FHSZ + near-field are deterministic and horizon-invariant; the
        # compound fire-weather-day count *projects* over horizons. Combine
        # worst-of at every percentile. When Cal-Adapt data is unavailable or
        # the indicator is not configured, fall back to the deterministic-only
        # result (the v1 behaviour) so wildfire never hard-fails on climate.
        static_score: ScoreLevel = score  # worst(fhsz, near_field)
        # Climate from the substitute cell when the pipeline set one; the
        # overlays above stay at the building (off_grid_facilities.md).
        clat, clon = facility.climate_sampling_point or (lat, lon)
        compound = self._compound_triggering(clat, clon, horizons)

        if compound is None:
            # Deterministic categorical: every percentile field collapses to the
            # same category (the LEED "Ensemble Range" renders "[high, …]").
            #
            # SAY SO. This is the FHSZ-polygon fallback, not the compound
            # multi-variable triggering the methodology describes -- and for
            # every run before #227 it was the path actually taken, because
            # wildfire asked for `hurs` and LOCA2 publishes no such variable.
            # Nothing in the output distinguished the two, so a documented
            # method appeared to be running when it never had.
            notes = (
                f"{notes} SCORING PATH: deterministic FHSZ/near-field overlay "
                f"only — compound multi-variable triggering did not run "
                f"(see docs/methods/wildfire_methodology.md)."
            ).strip()
            log.warning(
                "facility=%s wildfire scored by the FHSZ fallback, NOT compound "
                "triggering — the climate path was unavailable",
                facility.bldg_id,
            )
            return HazardResult(
                hazard_id=self.hazard_id,
                facility_bldg_id=facility.bldg_id,
                current_score=static_score,
                service_life_score=static_score,
                indicator_results=indicator_results,
                risk_class=1,
                notes=notes,
                current_score_p17=static_score,
                current_score_p83=static_score,
                service_life_score_p17=static_score,
                service_life_score_p83=static_score,
                ensemble_agreement=ensemble_agreement,  # type: ignore[arg-type]
                horizon_scores=invariant_horizon_scores(horizons, static_score),
            )

        # Hybrid: fold the projecting compound ensemble into the static score at
        # every percentile. The result is no longer horizon-invariant.
        indicator_results.extend(compound["indicators"].values())
        notes = (
            f"{notes} SCORING PATH: compound multi-variable triggering "
            f"(tasmax + VPD from {RH_VARIABLE} + wspeed + antecedent pr) "
            f"combined worst-of with the FHSZ/near-field overlay."
        ).strip()

        def combined(hid: str, pctl: str) -> ScoreLevel:
            return self.worst([static_score, compound["categories"][hid][pctl]])

        # Agreement of the combined category, not of compound fire weather
        # alone: a fire hazard zone that sets `high` at every percentile is
        # robust however the fire-weather models spread (ensemble_handling.md).
        for hid in compound["categories"]:
            ensemble_agreement[hid] = agreement_from_categories(
                combined(hid, "p17"), combined(hid, "p50"), combined(hid, "p83")
            )

        # Every horizon's combined category; mid-century is read from here.
        horizon_scores = {
            hid: HorizonScore(
                p17=combined(hid, "p17"),
                p50=combined(hid, "p50"),
                p83=combined(hid, "p83"),
                p5=combined(hid, "p5"),
                p95=combined(hid, "p95"),
                agreement=ensemble_agreement[hid],
            )
            for hid in compound["categories"]
        }
        current_id = horizons[0].id
        service_id = horizons[-1].id
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score=combined(current_id, "p50"),
            service_life_score=combined(service_id, "p50"),
            indicator_results=indicator_results,
            risk_class=1,  # Arup Class 1 portfolio screening, like every hazard here
            notes=f"{notes} {compound['notes']}",
            current_score_p17=combined(current_id, "p17"),
            current_score_p83=combined(current_id, "p83"),
            service_life_score_p17=combined(service_id, "p17"),
            service_life_score_p83=combined(service_id, "p83"),
            current_score_p5=combined(current_id, "p5"),
            current_score_p95=combined(current_id, "p95"),
            service_life_score_p5=combined(service_id, "p5"),
            service_life_score_p95=combined(service_id, "p95"),
            ensemble_agreement=ensemble_agreement,  # type: ignore[arg-type]
            horizon_scores=horizon_scores,
        )

    # ------------------------------------------------------------------ #
    # Compound-triggering (Pattern-A climate) helpers
    # ------------------------------------------------------------------ #
    def _fetch(self, lat: float, lon: float, variable: str, horizon: HorizonDefinition) -> Any:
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
    def _pick_baseline(horizons: list[HorizonDefinition]) -> HorizonDefinition | None:
        for h in horizons:
            if h.scenario == "historical":
                return h
        return None

    def _compound_triggering(
        self, lat: float, lon: float, horizons: list[HorizonDefinition]
    ) -> dict | None:
        """Compute the compound fire-weather-day indicator per horizon.

        Returns ``None`` (deterministic-only fall-back) when the indicator is
        not configured, there is no historical baseline horizon, or the
        Cal-Adapt fetch fails. Otherwise returns per-horizon
        ``IndicatorResult`` objects, per-percentile categories, and agreement.
        A day counts when at least ``n_required`` of {tasmax, VPD, wind,
        fuel-dryness} exceed their baseline percentile; the annual count is
        computed per GCM, then the 17/50/83 (+ 5/95) bracket is reported.
        """
        block = self.config.thresholds.thresholds.get("wildfire", {}).get(COMPOUND_INDICATOR_NAME)
        if not block:
            return None
        baseline = self._pick_baseline(horizons)
        if baseline is None:
            return None
        pct = float(block.get("percentile", 85))
        n_req = int(block.get("n_required", 3))
        ante = int(block.get("antecedent_precip_days", 180))
        deficit_pct = float(block.get("precip_deficit_percentile", 15))

        def inputs_for(horizon: HorizonDefinition):
            return compound_inputs(
                *(
                    per_member_indicator(self._fetch(lat, lon, variable, horizon))
                    for variable in ("tasmax", RH_VARIABLE, "wspeed", "pr")
                ),
                antecedent_days=ante,
            )

        try:
            # Baseline (historical) per-member fields for the four variables,
            # and the pooled per-cell thresholds (one scalar each, like the EHT).
            # The kernels are the ones the per-cell engine uses (proposal 0012).
            baseline_inputs = inputs_for(baseline)
            thr = compound_thresholds(
                baseline_inputs, percentile=pct, deficit_percentile=deficit_pct
            )
        except Exception as exc:
            log.warning("wildfire compound-triggering baseline unavailable: %s", exc)
            return None

        low_p = self.config.ensemble.percentiles.low
        med_p = self.config.ensemble.percentiles.median
        high_p = self.config.ensemble.percentiles.high
        overlay = (
            self.config.ensemble.overlay_percentiles.low,
            self.config.ensemble.overlay_percentiles.high,
        )

        indicators: dict[str, IndicatorResult] = {}
        categories: dict[str, dict[str, ScoreLevel]] = {}
        agreement: dict[str, str] = {}
        for horizon in horizons:
            try:
                # The antecedent precipitation is rolled within each horizon's
                # own window (compound_inputs). tasmax carries the validity of
                # the whole test, so a masked cell is NaN, not 0 days (#199).
                inputs = baseline_inputs if horizon is baseline else inputs_for(horizon)
                per_gcm = compound_days_per_run(inputs, thr, n_required=n_req)
                values = np.asarray(per_gcm.values, dtype=float).ravel()
                labels = simulation_labels(per_gcm)
            except Exception as exc:
                log.warning("wildfire compound-triggering horizon %s failed: %s", horizon.id, exc)
                return None

            provenance = {
                **self._cal_adapt.describe(),
                "indicator": COMPOUND_INDICATOR_NAME,
                "scenario": horizon.scenario,
                "years": (horizon.start_year, horizon.end_year),
                "n_required": n_req,
                "percentile": pct,
                "baseline_thresholds": {
                    "tasmax": thr.tasmax,
                    "vpd_kpa": thr.vpd_kpa,
                    "wspeed": thr.wspeed,
                    "precip_ante_low": thr.precip_ante_low,
                    "antecedent_precip_days": ante,
                },
                "deterministic_categorical": False,
                "horizon_invariant": False,  # the compound signal projects
                # Disclosed reduced ensemble (ensemble_handling.md decision 3,
                # #355): the four-variable test needs wspeed and hursmin.
                "reduced_ensemble": True,
                "reduced_ensemble_variable": "wspeed, hursmin",
                "reduced_ensemble_note": COMPOUND_REDUCED_ENSEMBLE_NOTE,
            }
            ir = IndicatorResult.from_ensemble(
                indicator_name=COMPOUND_INDICATOR_NAME,
                horizon_id=horizon.id,
                values=values,
                units="days_per_year",
                source_metadata=provenance,
                percentiles=(low_p, med_p, high_p),
                overlay_percentiles=overlay,
                gcm_labels=labels,  # one vote per GCM (#355)
            )
            indicators[horizon.id] = ir
            # One indicator: the shared scorer's n = 1 case. Agreement is the
            # share of GCMs whose own count classifies to the median category.
            scored = score_horizon(self, [ir])
            categories[horizon.id] = {
                "p17": scored.p17,
                "p50": scored.p50,
                "p83": scored.p83,
                "p5": scored.p5,
                "p95": scored.p95,
            }
            agreement[horizon.id] = scored.agreement

        svc = horizons[-1].id
        # A masked cell (no LOCA2 data) has no median; the per-cell engine
        # reaches this, the facility path substitutes a land cell first.
        p50 = indicators[svc].p50
        p50_text = "NA" if p50 is None else f"{p50:.1f}/yr"
        notes = (
            f"compound_fire_weather_days(service-life p50)={p50_text} → "
            f"{categories[svc]['p50']} (>= {n_req} of tasmax/VPD/wind/fuel-dryness above "
            f"p{pct:.0f}; Pattern A, projects)."
        )
        return {
            "indicators": indicators,
            "categories": categories,
            "agreement": agreement,
            "notes": notes,
        }
