"""Water-supply drought hazard — Pattern A, source-basin attributed (v0.3).

Scores drought at a facility's **water source** rather than at the facility
coordinate. Where ``drought.py`` (SPEI-12) captures the local atmospheric
moisture balance, this hazard captures water availability in the Sierra
watershed(s) the facility's utility actually draws from — the signal SPEI-12
structurally misses for coastal-California supply systems (proposal 0007).

Attribution chain, per facility:

1. ``swrcb_sabl.find_water_system(lat, lon)`` -> PWSID (point-in-polygon); when
   SABL cannot place the facility, fall through to
   ``dwr_small_systems.find_small_system(lat, lon)`` for the small systems below
   SABL coverage (precedence SABL verified > i07 > nearest).
2. ``water_supply_sources.lookup(pwsid)`` -> modelled source basins + shares +
   the unassessed (imported) fraction.
3. ``noah_mp_basins.fetch_basin_members(...)`` -> per-GCM runoff series per basin.

Indicator (v0.3 skeleton): **annual runoff deficit** — the fractional drop in
mean runoff vs the 1961-1990 baseline, combined across the utility's modelled
source basins by the **expected-impact "B2"** rule:

    expected_deficit_total = sum over modelled basins ( share_b * deficit_b )

using *raw* allocation shares (NOT renormalized within the modelled fraction),
so the score is a fraction of *total* supply and a lower bound on true risk;
imported/unmodellable supply (Colorado, SWP) is surfaced as an explicit
``unassessed_fraction`` and excluded from scoring. See
``docs/methods/water_supply_drought.md`` and issue R5 (#95) for the rationale and
the A/B1/C/D alternatives. Per-basin sub-scores are carried in provenance
(option D) so a diversified utility's tail stays visible behind the headline.

Thresholds are a **project convention, literature-informed** — not agency-derived.
Block 9 (Q9.5) surveyed 34 sources and found no codified California threshold
for SWE or runoff drought exists, so there is no pending external answer; the
earlier "provisional pending research" wording implied one was coming. See
``docs/methods/water_supply_drought_calibration.md``.

**Groundwater (parallel branch).** A utility source flagged ``kind: groundwater``
is assessed by the DWR SGMA basin-prioritization band (``dwr_sgma``) and surfaced
as a separate ``groundwater_*`` provenance block — a static current-sustainability
signal, NOT an ensemble projection and NOT folded into the B2 runoff sum. Aquifer
storage is structurally distinct from surface runoff, so the two are reported side
by side rather than blended (calibration memo Q9.6). Utilities whose supply is
*entirely* groundwater + imports (no modelled surface basin) are still reported as
degraded on the surface indicator — a groundwater-primary output row is the next
increment.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import ClassVar

import numpy as np

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source
from cal_resilience.data_sources._water_supply_sources import (
    SourceMapping,
    WaterSupplySources,
)
from cal_resilience.hazards._ensemble import collapse_da_to_gcm, select_gcm_runs
from cal_resilience.hazards._scoring import agreement_from_categories
from cal_resilience.hazards.base import (
    HazardAssessor,
    HazardResult,
    HorizonScore,
    IndicatorResult,
    ScoreLevel,
)
from cal_resilience.hazards.registry import register
from cal_resilience.portfolio.detail import FacilityDetail
from cal_resilience.portfolio.schema import Facility
from cal_resilience.water_supply import na_reasons

log = logging.getLogger(__name__)

INDICATOR_NAME = "annual_runoff_deficit"
GROUNDWATER_INDICATOR = "groundwater_sustainability"
#: What the groundwater record says about the corroboration step, by status.
#: Through statewide-run-018 every record claimed corroboration that never ran.
_CORROBORATION_TEXT = {
    "off": (
        "Not corroborated: the observed-decline / InSAR escalation is switched off "
        "(water_supply_drought.groundwater_corroboration)."
    ),
    "ran": (
        "Corroborated by observed GW-level decline + InSAR subsidence (Pattern-C; "
        "either escalates the band one step, never lowers it)."
    ),
    "caches_absent": (
        "Not corroborated: the escalation is switched on but its observed-decline "
        "and InSAR caches are absent, so the raw SGMA band stands."
    ),
}
RUNOFF_VARIABLE = "RNFRATE"
BASELINE_START_YEAR = 1961
BASELINE_END_YEAR = 1990
DEFAULT_FORCING = "LOCA2"

# ---------------------------------------------------------------------------
# April-1 SWE percentile — diagnostic secondary (#161, proposal 0007 "thicken")
# ---------------------------------------------------------------------------
# April-1 snowpack is the conventional California water-supply measure (DWR snow
# surveys, USGS Cooperative Snow Surveys, the CDCR/DSH sustainability roadmaps).
# It answers a question the runoff deficit cannot: whether the *timing* store
# that carries the state through the dry season is still there.
#
# Reported ALONGSIDE the B2 runoff-deficit headline and deliberately NOT folded
# into it, and it does not set the hazard score. Promoting a second indicator to
# scoring is a change that needs its own decision (#152 lists this as a
# "diagnostic secondary").
SWE_INDICATOR_NAME = "april1_swe_percentile"
SWE_VARIABLE = "SNEQV"  # Noah-MP snow water equivalent, mm (verified on disk)
# Proposal 0007 ranks against the historical record, which the Summarized_Basins
# historical file covers as 1953-10-01..2014-12-31 -> 61 April-1 samples.
SWE_BASELINE_START_YEAR = 1953
SWE_BASELINE_END_YEAR = 2014

# Snow-fed gate. 70 of the 142 Noah-MP basins have a median April-1 SWE of ~0 mm,
# where a percentile is degenerate: the historical distribution is almost all
# zeros, every rank collapses onto ties, and the resulting number moves on
# rounding noise rather than climate. Those basins report NA for this indicator
# instead of a spurious percentile.
#
# 25 mm sits in a natural gap in the basin distribution (~0: 70 basins | 1-10 mm:
# 5 | 10-50: 10 | 50-200: 18 | >200: 39), so the cut does not slice through a
# dense cluster. A screening convention, like every other cutoff here.
SNOW_FED_MIN_MEDIAN_APRIL1_SWE_MM = 25.0

# ---------------------------------------------------------------------------
# Soil-moisture deficit — diagnostic secondary (#162, proposal 0007 "thicken")
# ---------------------------------------------------------------------------
# Top-layer volumetric soil moisture (a fraction, ~0.01-0.56 in the cached
# stores). Proposal 0007 motivates it for soil-moisture-dependent exposure:
# landscaping infrastructure, agriculture-adjacent sites, and supply that leans
# on local recharge.
#
# Unlike the April-1 SWE percentile, this IS additive -- it is a fractional
# deficit in the same form as the runoff headline -- so it combines with the
# plain B2 share-weighted sum and needs no renormalization.
#
# UNBANDED, deliberately. Proposal 0007 line 317 records the thresholds as "TBD
# pending Block 9 review", and Block 9 did not cover them: Q9.5 surveyed SWE and
# runoff only. Rather than invent cutoffs, the deficit is reported as a value
# with full provenance and no low/medium/high classification. Two candidate
# bandings exist when someone decides -- reuse the runoff 10%/25% edges (same
# units, same algebra) or derive soil-specific ones -- and neither is a code
# change beyond adding the threshold block.
SOIL_MOISTURE_INDICATOR_NAME = "soil_moisture_deficit"
SOIL_MOISTURE_VARIABLE = "SOIL_M_Top_Layer"  # verified on disk; units: fraction

# Future-recharge proxy for groundwater (the future analog of the surface runoff
# deficit). No future groundwater-LEVEL projection exists (pumping decouples
# aquifer levels from climate — calibration memo Q9.6), so we surface the projected
# change in the *climate that drives recharge*: LOCA2 precipitation at the utility's
# service-area centroid, service-life horizon vs the 1961-1990 baseline. A
# precipitation-based SCREENING proxy — a warming-driven P-PET (aridity) refinement
# is the documented next increment. Reported ALONGSIDE, never blended with, the
# current SGMA sustainability band.
RECHARGE_VARIABLE = "pr"
# Provisional band cutoffs on the ensemble-median precipitation change (fraction;
# negative = drier future = higher recharge concern). Screening conventions.
RECHARGE_HIGH_DECLINE = 0.10  # >=10% drier -> high
RECHARGE_MEDIUM_DECLINE = 0.03  # 3-10% drier -> medium

# Sierra reservoir-inflow gauges with a documented ~40% runoff HIGH bias. Block 9
# (Q9.4, water_supply_drought_calibration.md) characterises this as within the
# uncalibrated Noah-MP Sierra envelope (24-61%) and largely calibration-
# remediable — NOT a LOCA2-specific artifact. Surfaced as a provenance flag (an
# annotation), never a numeric correction; the per-basin KGE already quantifies
# residual skill.
SIERRA_HIGH_BIAS_GAGES: frozenset[str] = frozenset({"SHA", "ORO"})

# Imported-water context map (R9 #106) — named import -> delivering-system pointer.
IMPORT_CONTEXT_PATH = "config/import_context.yaml"
_IMPORT_CONTEXT_CACHE: dict | None = None


def _import_context_config() -> dict:
    """Load ``config/import_context.yaml`` once (empty dict when absent, so the
    import-context layer degrades cleanly)."""
    global _IMPORT_CONTEXT_CACHE
    if _IMPORT_CONTEXT_CACHE is None:
        from pathlib import Path

        import yaml

        p = Path(IMPORT_CONTEXT_PATH)
        _IMPORT_CONTEXT_CACHE = (yaml.safe_load(p.read_text()) or {}) if p.exists() else {}
    return _IMPORT_CONTEXT_CACHE


def _is_named_import(name: str) -> bool:
    """True when ``name`` is a recognised named import (SWP / CVP / Colorado ...)
    per ``config/import_context.yaml`` -- used to tell imported water apart from
    water bought from an untraced local seller when classifying an NA."""
    cfg = _import_context_config()
    specs = cfg.get("imports") or {}
    aliases = cfg.get("aliases") or {}
    return bool(specs) and _resolve_import_key(name, specs, aliases) is not None


def _resolve_import_key(name: str, specs: dict, aliases: dict) -> str | None:
    """Map an unassessed source name to a canonical import key (case-insensitive,
    direct key or alias), or ``None`` if it is not a recognised named import."""
    n = name.strip().lower()
    for key in specs:
        if n == str(key).strip().lower():
            return key
    hit = aliases.get(n)
    return hit if hit in specs else None


# KGE band edges — the fallback when config/thresholds.yaml omits them. These are
# the published western-US Noah-MP/VIC edges (Su et al. 2024, HESS 28:3079); no CA
# agency KGE cutoff exists (Block 9 Q9.2). The band is a display annotation, NEVER
# a scoring gate (Q9.3) — a rigid >= 0.5 cutoff would drop ~half of all Noah-MP
# basins and systematically disadvantage arid/managed southern-interior supply.
KGE_BAND_DEFAULTS: dict[str, float] = {"good": 0.5, "marginal": 0.3, "weak": -0.41}
KGE_BAND_BASIS = (
    "Su et al. 2024 (HESS 28:3079) western-US Noah-MP/VIC edges; "
    "no CA agency KGE cutoff exists (Block 9 Q9.2). Display annotation, not a scoring gate."
)
# Carried in provenance whenever a non-calibrated basin is in the mix (Q9.3).
KGE_NON_CALIBRATED_CAVEAT = (
    "non-calibrated basins are retained and flagged, never suppressed (Block 9 Q9.3); "
    "Molin et al. 2023 quantify ~+38% predictive uncertainty / -17% NSE vs calibrated, "
    "still preferable to exclusion"
)


@register("water_supply_drought")
class WaterSupplyDroughtHazard(HazardAssessor):
    """LEED water-supply drought — source-basin attributed, expected-impact (B2)."""

    hazard_id: ClassVar[str] = "water_supply_drought"
    required_sources: ClassVar[list[str]] = ["swrcb_sabl", "noah_mp_basins"]

    def __init__(
        self,
        config: AppConfig,
        sources: WaterSupplySources | None = None,
        *,
        sabl: object | None = None,
        noah: object | None = None,
        sgma: object | None = None,
        cal_adapt: object | None = None,
        small_systems: object | None = None,
        cdec: object | None = None,
    ) -> None:
        super().__init__(config)
        self._sabl = sabl if sabl is not None else get_source("swrcb_sabl")
        self._noah = noah if noah is not None else get_source("noah_mp_basins")
        self._sources = sources if sources is not None else WaterSupplySources()
        # Lazily resolved: only utilities with a groundwater source touch SGMA /
        # the cal_adapt future-recharge proxy; the DWR i07 sub-SABL fallback is
        # only consulted when SABL cannot place a facility; CDEC is only touched
        # by utilities that carry a named import (SWP/CVP context).
        self._sgma = sgma
        self._cal_adapt = cal_adapt
        self._small_systems = small_systems
        self._cdec = cdec

    # ------------------------------------------------------------------ #
    # Memoization: facilities on the same PWSID + modelled basin-mix score
    # identically, so assess once per mix (coarser than the LOCA2 cell —
    # whole utilities collapse to one assess). None disables memo on any
    # unresolved facility.
    # ------------------------------------------------------------------ #
    def memo_key(self, facility: Facility, detail: FacilityDetail | None = None) -> tuple | None:
        try:
            mapping = self._resolve(facility)[1]
        except Exception as exc:
            # silent-ok: no memo key just means no memoization -- correctness is
            # unaffected. Logged at debug because a run-wide _resolve failure
            # would otherwise cost ~100x wall-clock with nothing in the log,
            # which is the #178 shape.
            log.debug("memo_key: _resolve failed for %s: %r", facility.bldg_id, exc)
            return None
        if mapping is None:
            return None
        if mapping.modelled_sources:
            mix = tuple(sorted((s.basin, s.share) for s in mapping.modelled_sources))
            return (mapping.pwsid, "surface", mix)
        # Groundwater-primary: no surface but a groundwater basin — memoize on the
        # groundwater mix (band is resolved by basin number, so utility-scoped).
        if mapping.groundwater_sources:
            mix = tuple(sorted((s.basin, s.share) for s in mapping.groundwater_sources))
            return (mapping.pwsid, "groundwater", mix)
        return None

    # ------------------------------------------------------------------ #
    # HazardAssessor contract
    # ------------------------------------------------------------------ #
    def assess(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        if not facility.has_coordinates:
            raise ValueError(f"facility {facility.bldg_id!r} has no coordinates; geocode first")
        sabl, mapping, reason = self._resolve_with_reason(facility)
        return self._assess_resolved(facility.bldg_id, sabl, mapping, reason, horizons)

    def assess_utility(
        self, sabl: object, horizons: list[HorizonDefinition], subject_id: str | None = None
    ) -> HazardResult:
        """Assess the utility behind a service-area match, with no facility.

        ``sabl`` is a :class:`SablFeature` (from SABL or the i07 fallback). Every
        step after the point lookup is the facility path's, so a facility's
        result equals ``assess_utility`` on its own match; the tract surface
        assesses each utility once this way (``areas/water.py``). The result is
        keyed by ``subject_id``, the PWSID when not given.
        """
        mapping, reason = self._map(sabl)
        return self._assess_resolved(subject_id or sabl.pwsid, sabl, mapping, reason, horizons)

    def _assess_resolved(
        self,
        subject_id: str,
        sabl: object | None,
        mapping: SourceMapping | None,
        reason: tuple[str, str] | None,
        horizons: list[HorizonDefinition],
    ) -> HazardResult:
        if not horizons:
            raise ValueError("at least one horizon is required")
        if reason is not None:
            return self._degraded(subject_id, reason, sabl)

        # Groundwater-primary: no modelled surface basin, but the utility draws
        # groundwater. Score on the SGMA sustainability band (Pattern-B) rather
        # than degrading the facility (the sweep found ~half of California's UWMP
        # utilities are groundwater-dominant). The two indicators are mutually
        # exclusive as the *headline* — never blended (Q9.6).
        if not mapping.modelled_sources:
            return self._assess_groundwater_primary(subject_id, mapping, sabl, horizons)

        indicator_results: list[IndicatorResult] = []
        scores: dict[str, dict[str, ScoreLevel]] = {
            "p17": {},
            "p50": {},
            "p83": {},
            "p5": {},
            "p95": {},
        }
        agreement: dict[str, str] = {}

        overlay_pair = (
            self.config.ensemble.overlay_percentiles.low,
            self.config.ensemble.overlay_percentiles.high,
        )
        pct = (
            self.config.ensemble.percentiles.low,
            self.config.ensemble.percentiles.median,
            self.config.ensemble.percentiles.high,
        )
        kge_summary = self._kge_summary(mapping)
        # Parallel groundwater signal (SGMA/B118) — the band is a static
        # current-sustainability signal (Q9.6); the future-recharge proxy uses the
        # service-life horizon. None when the utility draws no groundwater.
        gw_block = self._groundwater_block(mapping, horizons[-1])

        for horizon in horizons:
            values, gcm_labels, per_basin = self._expected_deficit_members(mapping, horizon)

            # B1 companion (surfaced alongside the B2 headline, proposal 0008
            # decision / R5 #95): the *conditional* deficit — B2 renormalized
            # within the modelled fraction, i.e. "of the supply we can model, how
            # much is at risk". Unlike B2 it is NOT capped by modelled_fraction,
            # so a low-coverage utility can read higher on B1 than B2 — label it
            # clearly as conditional to avoid misreading it as a whole-utility
            # number (the exact failure mode B2 was chosen to avoid).
            b1 = self._b1_conditional(values, mapping.modelled_fraction)

            # Sierra reservoir-inflow high-bias flag (Q9.4): which modelled basins
            # are documented ~40%-high-bias Sierra gauges (annotation, not a
            # correction).
            sierra_high_bias = sorted(
                SIERRA_HIGH_BIAS_GAGES.intersection(s.basin for s in mapping.modelled_sources)
            )

            provenance = {
                **self._noah.describe(),
                "indicator": INDICATOR_NAME,
                "attribution_method": (
                    "B2 expected-impact: sum(share x deficit) over modelled basins, "
                    "raw shares (not renormalized); fraction of TOTAL supply; "
                    "imported supply unassessed; a lower bound on true risk. "
                    "Treats basins as independent (ignores inter-source correlation "
                    "/ diversification per portfolio theory) — a documented "
                    "screening simplification, not a validated method (Q9.1)"
                ),
                "pwsid": mapping.pwsid,
                "utility_name": mapping.utility_name,
                "scenario": horizon.scenario,
                "years": (horizon.start_year, horizon.end_year),
                "baseline_years": (BASELINE_START_YEAR, BASELINE_END_YEAR),
                "modelled_fraction": round(mapping.modelled_fraction, 4),
                "unassessed_fraction": round(mapping.unassessed_fraction, 4),
                "modelled_basins": [
                    {"basin": s.basin, "share": s.share} for s in mapping.modelled_sources
                ],
                "unassessed_sources": [
                    {"source": s.basin, "share": s.share} for s in mapping.unassessed_sources
                ],
                "import_context": self._import_context(mapping),
                "per_basin_median_deficit": per_basin,
                "source_mix_caveat": mapping.source_mix_caveat,
                "uwmp_reference": mapping.uwmp_reference,
                "sabl_verified": sabl.is_verified,
                "sabl_matched_by": sabl.matched_by,
                "kge_band": kge_summary["band"],
                "kge_per_basin": kge_summary["per_basin"],
                "kge_worst_basin": kge_summary["worst_basin"],
                "kge_band_basis": kge_summary["band_basis"],
                "attribution_caveats": kge_summary["caveats"],
                "sierra_high_bias_gauges": sierra_high_bias,
                "ensemble_size": int(values.size),
                "percentiles": pct,
                "thresholds_status": (
                    "screening convention — Block 9 found no codified CA agency "
                    "threshold exists (R4 #94; calibration memo Q9.5)"
                ),
                "b1_conditional_method": (
                    "B2 renormalized within the modelled fraction (deficit of "
                    "MODELLED supply; conditional, NOT capped by modelled_fraction)"
                ),
                "b1_conditional_median_deficit": b1["median"],
                "b1_conditional_band": b1["band"],
                "b1_conditional_bracket": b1["bracket"],
            }
            if gw_block is not None:
                provenance.update(gw_block)

            ir = IndicatorResult.from_ensemble(
                indicator_name=INDICATOR_NAME,
                horizon_id=horizon.id,
                values=values,
                units="fraction_of_total_supply",
                source_metadata=provenance,
                percentiles=pct,
                overlay_percentiles=overlay_pair,
                gcm_labels=gcm_labels,
            )
            indicator_results.append(ir)

            scores["p17"][horizon.id] = self.classify(INDICATOR_NAME, ir.p17)
            scores["p50"][horizon.id] = self.classify(INDICATOR_NAME, ir.p50)
            scores["p83"][horizon.id] = self.classify(INDICATOR_NAME, ir.p83)
            scores["p5"][horizon.id] = self.classify(INDICATOR_NAME, ir.p5)
            scores["p95"][horizon.id] = self.classify(INDICATOR_NAME, ir.p95)
            agreement[horizon.id] = agreement_from_categories(
                scores["p17"][horizon.id], scores["p50"][horizon.id], scores["p83"][horizon.id]
            )

            # April-1 SWE percentile — diagnostic secondary (#161). Emitted
            # alongside the headline and deliberately NOT allowed to move the
            # hazard score: `scores` above is already final for this horizon.
            swe_ir = self._swe_indicator(mapping, horizon, pct, overlay_pair)
            if swe_ir is not None:
                indicator_results.append(swe_ir)

            # Soil-moisture deficit — diagnostic secondary (#162). Also does not
            # move the hazard score; `scores` is already final for this horizon.
            sm_ir = self._soil_moisture_indicator(mapping, horizon, pct, overlay_pair)
            if sm_ir is not None:
                indicator_results.append(sm_ir)

        current_id, service_id = horizons[0].id, horizons[-1].id
        caveat = mapping.source_mix_caveat or ""
        gw_note = (
            f" Groundwater ({gw_block['groundwater_fraction']:.2f} of supply): "
            f"SGMA band {gw_block['groundwater_band']} (parallel, not in B2)."
            if gw_block is not None
            else ""
        )
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=subject_id,
            current_score=scores["p50"][current_id],
            service_life_score=scores["p50"][service_id],
            indicator_results=indicator_results,
            risk_class=1,
            notes=(
                f"Water-supply drought (B2 expected-impact) for {mapping.utility_name} "
                f"[{mapping.pwsid}]; annual runoff deficit vs {BASELINE_START_YEAR}-"
                f"{BASELINE_END_YEAR}; modelled_fraction={mapping.modelled_fraction:.2f}. "
                f"{caveat}{gw_note} Thresholds provisional (R4 #94); shares provisional (R3 #93)."
            ),
            current_score_p17=scores["p17"][current_id],
            current_score_p83=scores["p83"][current_id],
            service_life_score_p17=scores["p17"][service_id],
            service_life_score_p83=scores["p83"][service_id],
            current_score_p5=scores["p5"][current_id],
            current_score_p95=scores["p95"][current_id],
            service_life_score_p5=scores["p5"][service_id],
            service_life_score_p95=scores["p95"][service_id],
            ensemble_agreement={h.id: agreement[h.id] for h in horizons},  # type: ignore[arg-type]
            horizon_scores={
                h.id: HorizonScore(
                    p17=scores["p17"][h.id],
                    p50=scores["p50"][h.id],
                    p83=scores["p83"][h.id],
                    p5=scores["p5"][h.id],
                    p95=scores["p95"][h.id],
                    agreement=agreement[h.id],
                )
                for h in horizons
            },
        )

    # ------------------------------------------------------------------ #
    # Attribution resolution
    # ------------------------------------------------------------------ #
    def _resolve(self, facility: Facility) -> tuple[object | None, SourceMapping | None]:
        sabl, mapping, _ = self._resolve_with_reason(facility)
        return sabl, mapping

    def _resolve_with_reason(
        self, facility: Facility
    ) -> tuple[object | None, SourceMapping | None, tuple[str, str] | None]:
        lat = float(facility.latitude)  # type: ignore[arg-type]
        lon = float(facility.longitude)  # type: ignore[arg-type]
        sabl = self._sabl.find_water_system(lat, lon)
        if sabl is None:
            # Fall through to the DWR i07 small-water-systems layer for the
            # systems below SABL coverage (precedence SABL verified > i07 >
            # nearest) before degrading to "no match".
            sabl = self._i07_fallback(lat, lon)
        if sabl is None:
            return (
                None,
                None,
                (
                    "no_service_area_match",
                    "no SABL or DWR i07 service-area match "
                    "(new construction / unincorporated / below i07 coverage)",
                ),
            )
        mapping, reason = self._map(sabl)
        return sabl, mapping, reason

    def _map(self, sabl: object) -> tuple[SourceMapping | None, tuple[str, str] | None]:
        """The curated source mix for a matched utility, or why it has none."""
        mapping = self._sources.lookup(sabl.pwsid)
        if mapping is None:
            code, note = na_reasons.classify_uncurated(sabl.pwsid, sabl)
            detail = f"PWSID {sabl.pwsid} not in water_supply_sources.yaml (R3 #93)"
            if note:
                detail += f"; {note}"
            return None, (code, detail)
        # Assessable if there is modelled surface (B2) OR groundwater (SGMA
        # primary). Only truly-unassessable (imports-only) supply is degraded.
        if not mapping.modelled_sources and not mapping.groundwater_sources:
            return (
                mapping,
                (
                    na_reasons.classify_unassessed_mix(
                        mapping.unassessed_sources, _is_named_import
                    ),
                    f"all supply for {mapping.utility_name} is unassessed imports "
                    f"(unassessed_fraction={mapping.unassessed_fraction:.2f})",
                ),
            )
        return mapping, None

    # ------------------------------------------------------------------ #
    # Indicator computation
    # ------------------------------------------------------------------ #
    def _expected_deficit_members(
        self, mapping: SourceMapping, horizon: HorizonDefinition
    ) -> tuple[np.ndarray, tuple[str, ...] | None, dict[str, float]]:
        """Per-GCM B2-combined runoff-deficit values across modelled basins.

        Returns the ensemble array (one value per GCM shared across all modelled
        basins), the GCM labels, and the per-basin median deficit (option D).
        """
        basin_defs: dict[str, dict[str, float]] = {}
        for s in mapping.modelled_sources:
            basin_defs[s.basin] = self._basin_deficit_members(s.basin, horizon)

        common: set[str] | None = None
        for d in basin_defs.values():
            common = set(d) if common is None else (common & set(d))
        gcms = sorted(common or set())

        values: list[float] = []
        for g in gcms:
            total = sum(s.share * basin_defs[s.basin][g] for s in mapping.modelled_sources)
            values.append(float(total))

        per_basin_median = {
            s.basin: (
                float(np.nanmedian(list(basin_defs[s.basin].values())))
                if basin_defs[s.basin]
                else float("nan")
            )
            for s in mapping.modelled_sources
        }
        return np.asarray(values, dtype=float), (tuple(gcms) or None), per_basin_median

    def _basin_deficit_members(self, basin: str, horizon: HorizonDefinition) -> dict[str, float]:
        """Per-GCM fractional runoff deficit vs the 1961-1990 baseline."""
        baseline = self._noah.fetch_basin_members(
            basin,
            RUNOFF_VARIABLE,
            scenario="historical",
            start_year=BASELINE_START_YEAR,
            end_year=BASELINE_END_YEAR,
            forcing=DEFAULT_FORCING,
        )
        horizon_members = self._noah.fetch_basin_members(
            basin,
            RUNOFF_VARIABLE,
            scenario=horizon.scenario,
            start_year=horizon.start_year,
            end_year=horizon.end_year,
            forcing=DEFAULT_FORCING,
        )
        out: dict[str, float] = {}
        for gcm in set(baseline) & set(horizon_members):
            base_mean = float(np.nanmean(np.asarray(baseline[gcm].values, dtype=float)))
            hor_mean = float(np.nanmean(np.asarray(horizon_members[gcm].values, dtype=float)))
            if not np.isfinite(base_mean) or base_mean <= 0:
                continue
            out[gcm] = (base_mean - hor_mean) / base_mean
        return out

    # ------------------------------------------------------------------ #
    # April-1 SWE percentile — diagnostic secondary (#161)
    # ------------------------------------------------------------------ #
    def _swe_indicator(
        self,
        mapping: SourceMapping,
        horizon: HorizonDefinition,
        pct: tuple[float, float, float],
        overlay_pair: tuple[float, float],
    ) -> IndicatorResult | None:
        """Build the April-1 SWE percentile indicator, or ``None``.

        ``None`` when the utility draws from no snow-fed modelled basin — the
        common case for a coastal or groundwater-primary system, and not a
        failure. A never-snowy basin has no meaningful percentile, so omitting
        the indicator says that more honestly than emitting NA against a
        threshold table.
        """
        try:
            values, gcms, per_basin, snow_fed = self._swe_percentile_members(mapping, horizon)
        except Exception as exc:  # a diagnostic must never sink the headline
            log.warning(
                "april1 SWE percentile unavailable for %s (%s): %r",
                mapping.pwsid,
                horizon.id,
                exc,
            )
            return None
        if values.size == 0:
            return None

        participating = sum(s.share for s in mapping.modelled_sources if s.basin in per_basin)
        provenance = {
            **self._noah.describe(),
            "indicator": SWE_INDICATOR_NAME,
            "variable": SWE_VARIABLE,
            "attribution_method": (
                "share-weighted MEAN of per-basin April-1 SWE percentiles, "
                "renormalized over the snow-fed modelled basins. Percentiles are "
                "NOT additive, so unlike the B2 runoff sum this is an average, "
                "not an expected impact: read it as 'the percentile this "
                "utility's snow-fed supply typically sits at', never as a "
                "combined probability or a fraction of supply at risk"
            ),
            # Never sets the score: the governing-metric output (and any
            # other reader) skips it, as it skips the drought companions.
            "scored": False,
            "role": (
                "diagnostic secondary — reported alongside the B2 runoff-deficit "
                "headline and NOT folded into it; does not set the hazard score"
            ),
            "pwsid": mapping.pwsid,
            "utility_name": mapping.utility_name,
            "scenario": horizon.scenario,
            "years": (horizon.start_year, horizon.end_year),
            "baseline_years": (SWE_BASELINE_START_YEAR, SWE_BASELINE_END_YEAR),
            "snow_fed_basins": snow_fed,
            "snow_fed_gate_mm": SNOW_FED_MIN_MEDIAN_APRIL1_SWE_MM,
            "snow_fed_share_of_supply": round(participating, 4),
            "per_basin_median_percentile": per_basin,
            "excluded_not_snow_fed": sorted(
                s.basin for s in mapping.modelled_sources if s.basin not in per_basin
            ),
            "ensemble_size": int(values.size),
            "percentiles": pct,
            "thresholds_status": (
                "screening convention — Block 9 (Q9.5) found no codified CA "
                "agency April-1 SWE threshold exists; the CDCR/DSH roadmap "
                "crosswalk that would ground it (Q9.7) is a deferred "
                "document-review task"
            ),
        }
        return IndicatorResult.from_ensemble(
            indicator_name=SWE_INDICATOR_NAME,
            horizon_id=horizon.id,
            values=values,
            units="percentile_of_1953_2014_april1_swe",
            source_metadata=provenance,
            percentiles=pct,
            overlay_percentiles=overlay_pair,
            gcm_labels=gcms,
        )

    @staticmethod
    def _april1_values(series: object) -> np.ndarray:
        """The April-1 sample from a daily basin series, one value per year."""
        da = series.sel(  # type: ignore[attr-defined]
            Time=(series.Time.dt.month == 4) & (series.Time.dt.day == 1)  # type: ignore[attr-defined]
        )
        return np.asarray(da.values, dtype=float)

    def _basin_swe_percentile_members(
        self, basin: str, horizon: HorizonDefinition
    ) -> dict[str, float]:
        """Per-GCM April-1 SWE percentile against that GCM's own history.

        Each member is ranked against **its own** historical distribution rather
        than a pooled one, so a GCM that simply runs snowier than its peers is
        not read as a wet future — the same per-member logic the runoff deficit
        uses. Returns an empty map for a basin that fails the snow-fed gate.
        """
        baseline = self._noah.fetch_basin_members(
            basin,
            SWE_VARIABLE,
            scenario="historical",
            start_year=SWE_BASELINE_START_YEAR,
            end_year=SWE_BASELINE_END_YEAR,
            forcing=DEFAULT_FORCING,
        )
        horizon_members = self._noah.fetch_basin_members(
            basin,
            SWE_VARIABLE,
            scenario=horizon.scenario,
            start_year=horizon.start_year,
            end_year=horizon.end_year,
            forcing=DEFAULT_FORCING,
        )
        out: dict[str, float] = {}
        for gcm in set(baseline) & set(horizon_members):
            hist = self._april1_values(baseline[gcm])
            fut = self._april1_values(horizon_members[gcm])
            hist = hist[np.isfinite(hist)]
            fut = fut[np.isfinite(fut)]
            if hist.size == 0 or fut.size == 0:
                continue
            if float(np.median(hist)) < SNOW_FED_MIN_MEDIAN_APRIL1_SWE_MM:
                continue  # not snow-fed: a percentile here is noise, not signal
            out[gcm] = float((hist < float(np.median(fut))).mean() * 100.0)
        return out

    def _swe_percentile_members(
        self, mapping: SourceMapping, horizon: HorizonDefinition
    ) -> tuple[np.ndarray, tuple[str, ...] | None, dict[str, float], list[str]]:
        """Share-weighted April-1 SWE percentile across the snow-fed basins.

        Unlike the B2 runoff sum this **renormalizes** over the snow-fed subset.
        A percentile is not additive — share-weighting a sum of them would drive
        the score toward zero as snow-free share grows, which would read as
        "severely dry" when it actually means "not a snowpack-dependent
        utility". Dividing by the participating share keeps the number on the
        percentile scale it claims to be on.

        The averaging is still the weak point and is labelled as such in
        provenance: a mean of percentiles has no physical additivity, so this is
        "the percentile your snow-fed supply typically sits at", not a combined
        probability. Returns empty when no modelled basin is snow-fed.
        """
        basin_pcts: dict[str, dict[str, float]] = {}
        snow_fed: list[str] = []
        for s in mapping.modelled_sources:
            members = self._basin_swe_percentile_members(s.basin, horizon)
            if members:
                basin_pcts[s.basin] = members
                snow_fed.append(s.basin)
        if not basin_pcts:
            return np.asarray([], dtype=float), None, {}, []

        common: set[str] | None = None
        for d in basin_pcts.values():
            common = set(d) if common is None else (common & set(d))
        gcms = sorted(common or set())

        weight = sum(s.share for s in mapping.modelled_sources if s.basin in basin_pcts)
        values: list[float] = []
        for g in gcms:
            if weight <= 0:
                break
            total = sum(
                s.share * basin_pcts[s.basin][g]
                for s in mapping.modelled_sources
                if s.basin in basin_pcts
            )
            values.append(float(total / weight))

        per_basin_median = {
            b: float(np.nanmedian(list(d.values()))) for b, d in basin_pcts.items() if d
        }
        return (
            np.asarray(values, dtype=float),
            (tuple(gcms) or None),
            per_basin_median,
            sorted(snow_fed),
        )

    # ------------------------------------------------------------------ #
    # Soil-moisture deficit — diagnostic secondary (#162)
    # ------------------------------------------------------------------ #
    def _basin_soil_moisture_deficit_members(
        self, basin: str, horizon: HorizonDefinition
    ) -> dict[str, float]:
        """Per-GCM fractional top-layer soil-moisture deficit vs 1961-1990.

        Identical algebra to :meth:`_basin_deficit_members` -- a drop relative
        to the member's own baseline mean -- so the two combine the same way.
        """
        baseline = self._noah.fetch_basin_members(
            basin,
            SOIL_MOISTURE_VARIABLE,
            scenario="historical",
            start_year=BASELINE_START_YEAR,
            end_year=BASELINE_END_YEAR,
            forcing=DEFAULT_FORCING,
        )
        horizon_members = self._noah.fetch_basin_members(
            basin,
            SOIL_MOISTURE_VARIABLE,
            scenario=horizon.scenario,
            start_year=horizon.start_year,
            end_year=horizon.end_year,
            forcing=DEFAULT_FORCING,
        )
        out: dict[str, float] = {}
        for gcm in set(baseline) & set(horizon_members):
            base_mean = float(np.nanmean(np.asarray(baseline[gcm].values, dtype=float)))
            hor_mean = float(np.nanmean(np.asarray(horizon_members[gcm].values, dtype=float)))
            if not np.isfinite(base_mean) or base_mean <= 0:
                continue
            out[gcm] = (base_mean - hor_mean) / base_mean
        return out

    def _soil_moisture_indicator(
        self,
        mapping: SourceMapping,
        horizon: HorizonDefinition,
        pct: tuple[float, float, float],
        overlay_pair: tuple[float, float],
    ) -> IndicatorResult | None:
        """Build the soil-moisture deficit indicator, or ``None``.

        Combined with the plain B2 share-weighted sum: a fractional deficit is
        additive, so unlike the SWE percentile this needs no renormalization
        and carries the same "fraction of total supply" reading as the runoff
        headline.
        """
        try:
            basin_defs: dict[str, dict[str, float]] = {}
            for src in mapping.modelled_sources:
                members = self._basin_soil_moisture_deficit_members(src.basin, horizon)
                if members:
                    basin_defs[src.basin] = members
        except Exception as exc:  # a diagnostic must never sink the headline
            log.warning(
                "soil-moisture deficit unavailable for %s (%s): %r",
                mapping.pwsid,
                horizon.id,
                exc,
            )
            return None
        if not basin_defs:
            return None

        common: set[str] | None = None
        for d in basin_defs.values():
            common = set(d) if common is None else (common & set(d))
        gcms = sorted(common or set())
        values = [
            float(
                sum(
                    s.share * basin_defs[s.basin][g]
                    for s in mapping.modelled_sources
                    if s.basin in basin_defs
                )
            )
            for g in gcms
        ]
        if not values:
            return None

        provenance = {
            **self._noah.describe(),
            "indicator": SOIL_MOISTURE_INDICATOR_NAME,
            "variable": SOIL_MOISTURE_VARIABLE,
            "attribution_method": (
                "B2 expected-impact: sum(share x deficit) over modelled basins, "
                "same additive form as the runoff headline"
            ),
            # Never sets the score: the governing-metric output (and any
            # other reader) skips it, as it skips the drought companions.
            "scored": False,
            "role": (
                "diagnostic secondary — reported alongside the B2 runoff-deficit "
                "headline and NOT folded into it; does not set the hazard score"
            ),
            "banding_status": (
                "UNBANDED BY DECISION (2026-08-18, proposal 0007) — not a "
                "pending state. Block 9 did not cover soil moisture (Q9.5 "
                "surveyed SWE and runoff only, and found no codified California "
                "agency threshold even for those). Reusing the runoff cutoffs "
                "was rejected: it would assert that a 20% soil-moisture deficit "
                "means what a 20% runoff deficit means, which nobody has "
                "checked. Banding on the indicator's own statewide distribution "
                "remains the only route worth revisiting, and wants its own "
                "calibration memo. Reported as a fraction with the standard "
                "brackets and no low/medium/high classification"
            ),
            "pwsid": mapping.pwsid,
            "utility_name": mapping.utility_name,
            "scenario": horizon.scenario,
            "years": (horizon.start_year, horizon.end_year),
            "baseline_years": (BASELINE_START_YEAR, BASELINE_END_YEAR),
            "per_basin_median_deficit": {
                b: float(np.nanmedian(list(d.values()))) for b, d in basin_defs.items() if d
            },
            "ensemble_size": len(values),
            "percentiles": pct,
        }
        return IndicatorResult.from_ensemble(
            indicator_name=SOIL_MOISTURE_INDICATOR_NAME,
            horizon_id=horizon.id,
            values=np.asarray(values, dtype=float),
            units="fraction_of_total_supply",
            source_metadata=provenance,
            percentiles=pct,
            overlay_percentiles=overlay_pair,
            gcm_labels=(tuple(gcms) or None),
        )

    # ------------------------------------------------------------------ #
    # Model-skill summary
    # ------------------------------------------------------------------ #
    def _gw_corroboration_enabled(self) -> bool:
        """``water_supply_drought.groundwater_corroboration`` (default off)."""
        block = self.config.thresholds.thresholds.get("water_supply_drought", {})
        return block.get("groundwater_corroboration") is True

    def _kge_bands_config(self) -> dict[str, float]:
        """KGE band edges from ``config/thresholds.yaml``
        (``water_supply_drought.kge_bands``), falling back to
        :data:`KGE_BAND_DEFAULTS` for any edge the config omits."""
        raw: dict = {}
        try:
            raw = self.config.thresholds.thresholds.get("water_supply_drought", {}).get(
                "kge_bands", {}
            )
        except Exception as exc:
            # NOT silent-ok. A malformed thresholds.yaml silently swaps in the
            # KGE_BAND_DEFAULTS, so every model-skill label in the run would be
            # computed against edges nobody chose. Degrading is right; doing it
            # quietly is not.
            log.warning(
                "water_supply_drought.kge_bands unreadable in thresholds config "
                "(%r) -- falling back to KGE_BAND_DEFAULTS %r",
                exc,
                KGE_BAND_DEFAULTS,
            )
            raw = {}
        return {
            "good": float(raw.get("good_lower_bound", KGE_BAND_DEFAULTS["good"])),
            "marginal": float(raw.get("marginal_lower_bound", KGE_BAND_DEFAULTS["marginal"])),
            "weak": float(raw.get("weak_lower_bound", KGE_BAND_DEFAULTS["weak"])),
        }

    def _kge_summary(self, mapping: SourceMapping) -> dict:
        edges = self._kge_bands_config()
        per_basin: dict[str, float | None] = {}
        for s in mapping.modelled_sources:
            try:
                per_basin[s.basin] = self._noah.get_basin_kge(s.basin)
            except Exception as exc:
                # silent-ok: a non-calibrated basin is a supported state -- it is
                # treated as weakest skill and flagged, never gated (Q9.3).
                log.debug("KGE lookup failed for basin %s: %r", s.basin, exc)
                per_basin[s.basin] = None
        # Worst basin drives the conservative band; a non-calibrated (None) basin
        # is treated as the weakest skill. The band NEVER gates scoring — a
        # non-calibrated basin still scores, only flagged (Q9.3).
        worst_basin = None
        worst_val = float("inf")
        for basin, kge in per_basin.items():
            v = -float("inf") if kge is None else kge
            if v < worst_val:
                worst_val = v
                worst_basin = basin
        has_non_calibrated = any(v is None for v in per_basin.values())
        return {
            "band": _kge_band(None if worst_val == -float("inf") else worst_val, edges),
            "per_basin": per_basin,
            "worst_basin": worst_basin,
            "band_basis": KGE_BAND_BASIS,
            "caveats": [KGE_NON_CALIBRATED_CAVEAT] if has_non_calibrated else [],
        }

    # ------------------------------------------------------------------ #
    # Groundwater — parallel Pattern-B signal (never folded into B2, Q9.6)
    # ------------------------------------------------------------------ #
    def _sgma_source(self) -> object:
        if self._sgma is None:
            self._sgma = get_source("dwr_sgma")
        return self._sgma

    def _cal_adapt_source(self) -> object | None:
        if self._cal_adapt is None:
            try:
                self._cal_adapt = get_source("cal_adapt")
            except Exception as exc:
                # silent-ok: an unconfigured optional source is a supported
                # state; the recharge proxy reports NA and says so in provenance.
                log.debug("cal_adapt unavailable, recharge proxy -> NA: %r", exc)
                self._cal_adapt = False  # sentinel: tried and unavailable
        return self._cal_adapt or None

    def _small_systems_source(self) -> object | None:
        if self._small_systems is None:
            try:
                self._small_systems = get_source("dwr_small_systems")
            except Exception as exc:
                # silent-ok: optional; without it there is simply no sub-SABL
                # fallback for facilities outside every mapped service area.
                log.debug("dwr_small_systems unavailable, no sub-SABL fallback: %r", exc)
                self._small_systems = False  # sentinel: tried and unavailable
        return self._small_systems or None

    def _cdec_source(self) -> object | None:
        if self._cdec is None:
            try:
                self._cdec = get_source("cdec")
            except Exception as exc:
                # silent-ok: optional; import context degrades to label-only,
                # which is already how unassessed imports are reported.
                log.debug("cdec unavailable, import context is label-only: %r", exc)
                self._cdec = False  # sentinel: tried and unavailable
        return self._cdec or None

    def _import_context(self, mapping: SourceMapping) -> list[dict]:
        """Operational-context pointers for the utility's NAMED imports (SWP/CVP/
        Colorado). For each unassessed import that matches
        ``config/import_context.yaml``, attach the delivering system's current
        reservoir storage (CDEC, for the CA systems) so the `unassessed` caveat is
        substantiated. This is context metadata — never folded into the B2 sum
        (R9 #106). Degrades to a labelled pointer (no number) when CDEC is
        unreachable or the import has no automated feed (Colorado)."""
        cfg = _import_context_config()
        specs = cfg.get("imports") or {}
        aliases = cfg.get("aliases") or {}
        if not specs:
            return []
        out: list[dict] = []
        for s in mapping.unassessed_sources:
            key = _resolve_import_key(str(s.basin), specs, aliases)
            if key is None:
                continue
            spec = specs[key]
            ctx: dict = {
                "source_name": s.basin,
                "share": s.share,
                "system": spec.get("system"),
                "indicator": spec.get("indicator"),
            }
            if spec.get("source") == "cdec" and spec.get("station"):
                reading = self._cdec_latest_storage(str(spec["station"]))
                if reading is not None:
                    ctx["storage_af"] = reading["value"]
                    ctx["as_of"] = reading["date"]
                    ctx["source"] = f"cdec:{spec['station']}"
                    cap = spec.get("capacity_af")
                    if cap:
                        ctx["pct_of_capacity"] = round(reading["value"] / float(cap), 3)
                else:
                    ctx["note"] = "no current CDEC storage reading"
            else:
                ctx["note"] = spec.get("note")
            out.append(ctx)
        return out

    def _cdec_latest_storage(self, station: str) -> dict | None:
        """The most recent VALID monthly reservoir-storage reading for a CDEC
        station (filtering the -9999 missing sentinel), or ``None``."""
        src = self._cdec_source()
        if src is None:
            return None
        import datetime

        today = datetime.date.today()
        start = today.replace(year=today.year - 2).isoformat()
        try:
            rows = src.timeseries(station, dur_code="M", start=start, end=today.isoformat())
        except Exception as exc:
            # silent-ok: CDEC is live-network operational colour, not an input to
            # any score. Losing it changes nothing a reader relies on.
            log.debug("CDEC timeseries failed for station %s: %r", station, exc)
            return None
        valid = [r for r in rows if r.value is not None and r.value > -9000]
        if not valid:
            return None
        return {"value": valid[-1].value, "date": valid[-1].date}

    def _i07_fallback(self, lat: float, lon: float) -> object | None:
        """Resolve a facility SABL could not place via the DWR i07 small-water-
        systems layer, adapted to a :class:`SablFeature` so the rest of the
        provenance path is unchanged. ``matched_by="i07"`` marks the reduced-
        confidence sub-SABL tier (precedence SABL verified > i07 > nearest); i07
        systems are not SABL-verified, so ``is_verified`` is False by
        construction. Returns ``None`` when i07 is unavailable or has no match."""
        src = self._small_systems_source()
        if src is None:
            return None
        feat = src.find_small_system(lat, lon)
        if feat is None:
            return None
        return small_system_as_sabl(feat)

    def recharge_source(self) -> object | None:
        """The Cal-Adapt source the future-recharge proxy reads, or ``None``
        when it is unavailable (the proxy then reports NA)."""
        return self._cal_adapt_source()

    def recharge_fetches(self, sabl: object, horizons: list[HorizonDefinition]) -> list[dict]:
        """The Cal-Adapt fetches ``assess_utility(sabl, horizons)`` makes for the
        future-recharge proxy, as ``fetch_point_cached`` keyword arguments.

        It follows the assessment's own path: a utility with groundwater
        sources that is not degraded first (no mapping, imports only, or the
        groundwater-minority guard) gets the proxy for the service-life horizon
        at its SABL centroid, one baseline and one future fetch. Empty when the
        proxy would not run, including when cal_adapt is unavailable. The tract
        surface uses it to fetch these in batches before the
        assessment (``areas/water.py``); the assessment itself is unchanged and
        reads them back from the cell cache."""
        if not horizons:
            return []
        mapping, reason = self._map(sabl)
        if reason is not None or not mapping.groundwater_sources:
            return []
        if not mapping.modelled_sources and _groundwater_minority(mapping):
            return []
        horizon = horizons[-1]
        if horizon.scenario == "historical" or self._cal_adapt_source() is None:
            return []
        try:
            centroid = self._sabl.centroid_for(mapping.pwsid)
        except Exception as exc:
            # silent-ok: the assessment makes the same lookup and reports NA.
            log.debug("SABL centroid lookup failed for %s: %r", mapping.pwsid, exc)
            return []
        if centroid is None:
            return []
        return list(_recharge_requests(centroid[0], centroid[1], horizon))

    def _future_recharge(self, lat: float, lon: float, horizon: HorizonDefinition) -> dict:
        """Future-recharge climate proxy at a utility's service-area centroid:
        the ensemble-median change in LOCA2 precipitation over the horizon vs the
        1961-1990 baseline. A precipitation-based SCREENING signal (a P-PET
        refinement is the next increment), reported alongside — never blended
        with — the current SGMA band. Degrades to NA if cal_adapt is unreachable,
        so groundwater-primary still scores on the SGMA band offline."""
        ca = self._cal_adapt_source()
        if ca is None or horizon.scenario == "historical":
            return {"future_recharge_band": "NA", "future_recharge_pr_change": None}
        base_request, future_request = _recharge_requests(lat, lon, horizon)
        try:
            base = ca.fetch_point_cached(**base_request)
            fut = ca.fetch_point_cached(**future_request)
            change = _ensemble_change(base, fut)  # negative = drier future
            if change is None:
                return {"future_recharge_band": "NA", "future_recharge_pr_change": None}
        except Exception as exc:
            # silent-ok: NA is a reported value here, not a hidden one -- the
            # provenance block carries future_recharge_band="NA".
            log.debug("future-recharge proxy failed at (%.4f, %.4f): %r", lat, lon, exc)
            return {"future_recharge_band": "NA", "future_recharge_pr_change": None}
        decline = -change  # positive = drier
        if decline >= RECHARGE_HIGH_DECLINE:
            band = "high"
        elif decline >= RECHARGE_MEDIUM_DECLINE:
            band = "medium"
        else:
            band = "low"
        return {"future_recharge_band": band, "future_recharge_pr_change": round(change, 4)}

    def _groundwater_block(
        self, mapping: SourceMapping, horizon: HorizonDefinition | None = None
    ) -> dict | None:
        """A parallel groundwater-sustainability block for utilities that draw
        groundwater, resolved from the DWR SGMA 2019 basin prioritization by
        **B118 basin number** (memo-safe — see ``priority_for_basin``).

        When ``horizon`` is given, also attaches the **future-recharge proxy**
        (LOCA2 precipitation change at the utility's SABL centroid) — the future
        analog of the surface runoff deficit, reported alongside the current SGMA
        band, NA when cal_adapt/centroid are unavailable.

        Returns ``None`` when the utility has no groundwater source. The block is
        surfaced in provenance alongside — and is deliberately NOT combined with —
        the B2 runoff-deficit headline: aquifer sustainability is a storage
        quantity structurally distinct from surface runoff (calibration memo
        Q9.6). The utility-level band is the worst-of across its groundwater
        sources (conservative screening posture)."""
        gw_sources = mapping.groundwater_sources
        if not gw_sources:
            return None
        rank = {"NA": 0, "low": 1, "medium": 2, "high": 3}
        src = self._sgma_source()
        corroborate = self._gw_corroboration_enabled()
        if not corroborate:
            corroboration = "off"
        elif getattr(src, "corroboration_caches_present", lambda: True)():
            corroboration = "ran"
        else:
            corroboration = "caches_absent"
        per_source: list[dict] = []
        worst = "NA"
        any_escalated = False
        for s in gw_sources:
            basin = None
            try:
                basin = src.priority_for_basin(s.basin)
            except Exception as exc:
                # silent-ok: an unresolvable B118 basin scores NA in the parallel
                # groundwater band, which is surfaced as its own provenance block.
                log.debug("SGMA priority lookup failed for basin %s: %r", s.basin, exc)
                basin = None
            # Corroborate the SGMA band with observed decline + InSAR subsidence
            # (Pattern-C) when the switch is on. Either signal escalates the band
            # one step (high ceiling), never lowers it (R8 #105); degrades to the
            # raw band when the corroboration caches are absent.
            band = "NA"
            corr: dict = {}
            if basin is not None and not corroborate:
                band = basin.band
                corr = {"gw_band_precorroboration": band, "gw_corroboration_escalated": False}
            elif basin is not None:
                try:
                    band, corr = src.corroborated_band(basin)
                except Exception as exc:
                    # silent-ok: corroboration only ever escalates (R8 #105), so
                    # falling back to the raw SGMA band is the conservative
                    # direction and matches the documented degradation above.
                    log.debug("GW corroboration failed for basin %s: %r", s.basin, exc)
                    band = basin.band
            any_escalated = any_escalated or bool(corr.get("gw_corroboration_escalated"))
            per_source.append(
                {
                    "basin_number": s.basin,
                    "share": s.share,
                    "basin_name": getattr(basin, "basin_name", None),
                    "priority": getattr(basin, "priority", None),
                    "band": band,
                    **corr,
                }
            )
            if rank.get(band, 0) > rank.get(worst, 0):
                worst = band
        block = {
            "groundwater_fraction": round(mapping.groundwater_fraction, 4),
            "groundwater_band": worst,
            "groundwater_sources": per_source,
            "gw_corroboration_escalated": any_escalated,
            "gw_corroboration": corroboration,
            "groundwater_method": (
                "Parallel Pattern-B signal — DWR SGMA 2019 basin prioritization "
                "(current sustainability), resolved by B118 basin number. "
                + _CORROBORATION_TEXT[corroboration]
                + " NOT folded into the B2 runoff-deficit sum: aquifer storage is "
                "structurally distinct from surface runoff (calibration memo "
                "Q9.6). Utility band = worst-of across groundwater sources."
            ),
            "future_recharge_band": "NA",
            "future_recharge_pr_change": None,
        }
        # Future-recharge proxy (a FUTURE signal, unlike the current SGMA band):
        # LOCA2 precipitation change at the utility's SABL service-area centroid.
        if horizon is not None:
            try:
                centroid = self._sabl.centroid_for(mapping.pwsid)
            except Exception as exc:
                # silent-ok: no centroid -> the future-recharge proxy is simply
                # not added to the block, which already defaults to NA.
                log.debug("SABL centroid lookup failed for %s: %r", mapping.pwsid, exc)
                centroid = None
            if centroid is not None:
                block.update(self._future_recharge(centroid[0], centroid[1], horizon))
        return block

    def _assess_groundwater_primary(
        self,
        subject_id: str,
        mapping: SourceMapping,
        sabl: object,
        horizons: list[HorizonDefinition],
    ) -> HazardResult:
        """Score a utility with no modelled surface basin on its groundwater
        sustainability band (Pattern-B, current sustainability).

        The headline is the SGMA band — a *categorical* signal, not an ensemble
        projection (no future groundwater-level projection exists; pumping
        decouples aquifer levels from climate). It is the source-appropriate
        answer to the water-supply-drought question for a groundwater-dependent
        utility, used *instead of* — never blended with — the surface B2 headline
        (there is no surface here). A utility whose groundwater basin does not
        resolve (band ``NA``) still degrades."""
        # Plurality guard: the groundwater band is the headline only when
        # groundwater is the LARGEST single supply component. Otherwise the
        # utility is dominated by unmodelled surface / wholesale / imports, and a
        # confident groundwater headline would overstate coverage in the LEED grid
        # (where the groundwater_fraction is not visible) — so it degrades with a
        # coverage reason instead. This aligns "groundwater-primary" with the
        # "groundwater-dominant" utility class.
        gw_frac = mapping.groundwater_fraction
        largest_other = _largest_unassessed_share(mapping)
        if _groundwater_minority(mapping):
            return self._degraded(
                subject_id,
                (
                    "groundwater_minority",
                    f"under-assessed: no modelled surface basin and groundwater "
                    f"({gw_frac:.0%}) is not the largest supply component for "
                    f"{mapping.utility_name} ({largest_other:.0%} is unmodelled "
                    f"surface/wholesale/imports)",
                ),
                sabl,
            )

        gw_block = self._groundwater_block(mapping, horizons[-1])
        band: ScoreLevel = "NA" if gw_block is None else gw_block["groundwater_band"]
        if gw_block is None or band == "NA":
            return self._degraded(
                subject_id,
                (
                    "no_b118_basin",
                    f"groundwater-dependent supply for {mapping.utility_name} but its "
                    f"SGMA/B118 basin did not resolve to a priority band",
                ),
                sabl,
            )

        meta = {
            **self._sgma_source().describe(),
            "indicator": GROUNDWATER_INDICATOR,
            "water_supply_signal": "groundwater_primary",
            "pwsid": mapping.pwsid,
            "utility_name": mapping.utility_name,
            "modelled_fraction": 0.0,
            "unassessed_fraction": round(mapping.unassessed_fraction, 4),
            "unassessed_sources": [
                {"source": s.basin, "share": s.share} for s in mapping.unassessed_sources
            ],
            "import_context": self._import_context(mapping),
            "sabl_verified": sabl.is_verified,
            "sabl_matched_by": sabl.matched_by,
            "source_mix_caveat": mapping.source_mix_caveat,
            "uwmp_reference": mapping.uwmp_reference,
            **gw_block,
        }

        # One categorical IndicatorResult per horizon (the band is static —
        # groundwater sustainability is a current-condition signal — so it repeats
        # across horizons; this keeps the per-horizon output shape uniform).
        indicator_results = [
            IndicatorResult(
                indicator_name=GROUNDWATER_INDICATOR,
                horizon_id=h.id,
                value=band,
                units="sgma_priority_band",
                source_metadata=meta,
            )
            for h in horizons
        ]
        caveat = mapping.source_mix_caveat or ""
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=subject_id,
            current_score=band,
            service_life_score=band,
            indicator_results=indicator_results,
            # The SGMA band is a current-condition signal: the same at every
            # horizon, with no likely range (as current / service life above).
            horizon_scores={h.id: HorizonScore(p17=None, p50=band, p83=None) for h in horizons},
            risk_class=1,
            notes=(
                f"Water-supply drought (GROUNDWATER-primary) for {mapping.utility_name} "
                f"[{mapping.pwsid}]: no modelled surface basin; scored on the DWR SGMA "
                f"sustainability band ({band}) over groundwater_fraction="
                f"{mapping.groundwater_fraction:.2f}. {caveat} A current-sustainability "
                f"signal, not a projection; imports unassessed (R3 #93; R8 #105)."
            ),
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _b1_conditional(self, values: np.ndarray, modelled_fraction: float) -> dict:
        """B1 companion: the B2 per-member values renormalized within the
        modelled fraction (conditional deficit of the modelled supply), reduced
        to a 17/50/83 band bracket. Returns NA when the ensemble is empty."""
        b1_values = values / modelled_fraction if modelled_fraction > 0 else values
        valid = b1_values[~np.isnan(b1_values)]
        if valid.size == 0:
            return {"median": None, "band": "NA", "bracket": ["NA", "NA", "NA"]}
        low, med, high = (
            self.config.ensemble.percentiles.low,
            self.config.ensemble.percentiles.median,
            self.config.ensemble.percentiles.high,
        )
        p_lo, p_md, p_hi = (float(np.nanpercentile(b1_values, p)) for p in (low, med, high))
        return {
            "median": round(p_md, 4),
            "band": self.classify(INDICATOR_NAME, p_md),
            "bracket": [
                self.classify(INDICATOR_NAME, p_lo),
                self.classify(INDICATOR_NAME, p_md),
                self.classify(INDICATOR_NAME, p_hi),
            ],
        }

    def rebind_to_facility(self, result: HazardResult, facility: Facility) -> HazardResult:
        """Re-resolve this facility's own SABL match on a memo hit (#293).

        The memo key is the utility, which is right for the score: a source mix,
        B2 fractions and the groundwater band are all utility properties. But
        ``sabl_verified`` and ``sabl_matched_by`` describe how a FACILITY matched
        a service-area polygon, and those varied within a utility -- a facility
        8 km outside a boundary inherited a sibling's ``contains`` label.

        Only those two fields are rewritten. Everything else in the payload
        belongs to the utility and must keep coming from the memo, or this would
        defeat the memo it is meant to correct. One point-in-polygon against a
        cached spatial index is cheap next to the B2 computation being reused.
        """
        try:
            sabl = self._sabl.find_water_system(
                float(facility.latitude),  # type: ignore[arg-type]
                float(facility.longitude),  # type: ignore[arg-type]
            )
        except Exception as exc:
            # silent-ok: a lookup failure leaves the memoized labels in place,
            # which is what the caller had before this hook existed. Logged
            # because a run-wide failure would silently restore the old wrong
            # behaviour rather than announcing itself.
            log.debug("rebind_to_facility: SABL lookup failed for %s: %r", facility.bldg_id, exc)
            return result
        if sabl is None:
            return result
        patch = {
            "sabl_verified": sabl.is_verified,
            "sabl_matched_by": sabl.matched_by,
        }
        indicators = [
            (
                replace(ir, source_metadata={**ir.source_metadata, **patch})
                if ir.source_metadata
                else ir
            )
            for ir in result.indicator_results
        ]
        metadata = {**result.metadata, **patch} if result.metadata else result.metadata
        return replace(result, indicator_results=indicators, metadata=metadata)

    def _degraded(
        self, subject_id: str, reason: tuple[str, str], sabl: object | None = None
    ) -> HazardResult:
        """A resolvable-but-unscoreable facility: NA scores + the reason.

        Not an exception — the workbook should show 'water supply not assessed'
        with the cause (no SABL match, unmapped PWSID, all-imported supply)
        rather than a pipeline failure.

        ``sabl`` carries the match into ``metadata`` when there was one. It is
        optional because the "no service-area match" case genuinely has none,
        but it should be passed everywhere else: without it the 14,734
        unassessed facilities were the only population whose match quality was
        unknown, while the 11,472 scored ones recorded it on every indicator
        (#277). Curating a utility onto facilities matched by nearest-polygon
        guess propagates a wrong utility, so the batch work in #279 needs this
        measurable before it starts.
        """
        code, detail = reason
        # The code is the structured answer to "why NA" (see na_reasons); the
        # prose detail stays in `notes` unchanged for anything that reads it.
        grp = na_reasons.group(code)
        metadata: dict[str, object] = {
            "na_reason": code,
            "na_reason_label": na_reasons.label(code),
            "na_group": grp,
            "na_group_label": na_reasons.NA_GROUPS[grp],
        }
        if sabl is not None:
            metadata.update(
                {
                    "pwsid": getattr(sabl, "pwsid", None),
                    "sabl_verified": getattr(sabl, "is_verified", None),
                    "sabl_matched_by": getattr(sabl, "matched_by", None),
                }
            )
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=subject_id,
            current_score="NA",
            service_life_score="NA",
            indicator_results=[],
            risk_class=1,
            notes=f"Water-supply drought not assessed: {detail}.",
            metadata=metadata,
        )


def small_system_as_sabl(feat: object) -> object:
    """An i07 small-system match as a :class:`SablFeature`, so the provenance
    path is the same for both tiers. Not SABL-verified by construction."""
    from cal_resilience.data_sources._swrcb_sabl import SablFeature

    return SablFeature(
        pwsid=feat.pwsid,
        water_system_name=feat.water_system_name,
        owner_type=None,
        boundary_type=None,
        verified_status=None,  # i07 is a fallback tier, not SABL-verified
        county=feat.county,
        matched_by="i07" if feat.matched_by == "contains" else "i07_nearest",
    )


_ENSEMBLE_DIMS = ("simulation", "sim", "gcm")


def _recharge_requests(lat: float, lon: float, horizon: HorizonDefinition) -> tuple[dict, dict]:
    """The baseline and future ``fetch_point_cached`` arguments of the
    future-recharge proxy at one point (shared by the assessment and
    :meth:`WaterSupplyDroughtHazard.recharge_fetches`, so the two cannot drift)."""
    point = {"variable": RECHARGE_VARIABLE, "lat": lat, "lon": lon}
    base = {
        **point,
        "scenario": "historical",
        "start_year": BASELINE_START_YEAR,
        "end_year": BASELINE_END_YEAR,
    }
    future = {
        **point,
        "scenario": horizon.scenario,
        "start_year": horizon.start_year,
        "end_year": horizon.end_year,
    }
    return base, future


def _largest_unassessed_share(mapping: SourceMapping) -> float:
    return max((s.share for s in mapping.unassessed_sources), default=0.0)


def _groundwater_minority(mapping: SourceMapping) -> bool:
    """The groundwater-primary plurality guard: groundwater is not the largest
    single supply component, so the utility degrades instead."""
    return mapping.groundwater_fraction < _largest_unassessed_share(mapping)


def _ensemble_change(base: object, fut: object) -> float | None:
    """Ensemble-median fractional precipitation change, future vs baseline.

    The change signal is computed PER GCM MEMBER (each future run against its
    OWN historical baseline), then the median is taken across members. The
    historical and scenario ensembles carry DIFFERENT member sets (e.g. 70 vs
    62 runs) with non-identical ``simulation`` coordinates, so the two arrays
    are aligned on the intersection of their members before differencing — a
    ratio of the two ensembles' medians would compare non-corresponding runs
    and bias the signal (Fresno: +1.56% ratio-of-medians vs +1.38% correct).

    Falls back to a plain scalar ratio when there is no ensemble dimension
    (e.g. the stubbed DataArrays used in unit tests)."""
    try:
        ens = next(
            (d for d in getattr(base, "dims", ()) if str(d).lower() in _ENSEMBLE_DIMS),
            None,
        )
        if ens is not None and ens in getattr(fut, "dims", ()):
            bt = base.mean(dim=[d for d in base.dims if d != ens])
            ft = fut.mean(dim=[d for d in fut.dims if d != ens])
            # xarray aligns on the shared `simulation` coordinate (inner join),
            # so only members present in BOTH runs contribute to the change.
            per = (ft - bt) / bt.where(bt > 0)
            # One vote per GCM before the median (ensemble_handling.md
            # decision 2, #355): r1i1p1f1, else the median of its runs.
            per = collapse_da_to_gcm(select_gcm_runs(per, dim=ens), dim=ens)
            vals = np.asarray(per.values, dtype=float).ravel()
            vals = vals[np.isfinite(vals)]
            return float(np.median(vals)) if vals.size else None
        # No ensemble dim (stub/tests): plain mean-over-all then scalar ratio.
        bvals = np.asarray(base.values, dtype=float).ravel()
        fvals = np.asarray(fut.values, dtype=float).ravel()
        bvals, fvals = bvals[np.isfinite(bvals)], fvals[np.isfinite(fvals)]
        if not bvals.size or not fvals.size:
            return None
        b = float(bvals.mean())
        return (float(fvals.mean()) - b) / b if b > 0 else None
    except Exception as exc:
        # silent-ok: a shape this function cannot interpret means "no change
        # signal", which every caller already handles as NA.
        log.debug("_ensemble_change could not interpret the arrays: %r", exc)
        return None


def _kge_band(kge: float | None, edges: dict[str, float] | None = None) -> str:
    """KGE band — a DESCRIPTIVE model-skill label, NEVER an accept/reject gate.

    Block 9 (Q9.2/Q9.3, water_supply_drought_calibration.md) found no CA agency
    KGE cutoff exists; the only published western-US Noah-MP/VIC edges are Su et
    al. (2024). The four-way ladder is good / marginal / weak / poor plus
    non-calibrated (NaN). No band excludes a basin from the B2 sum, and a
    non-calibrated basin is retained and flagged, never suppressed (Q9.3) — the
    band is surfaced only as skill context (Q9.8 option b). Edges come from
    ``config/thresholds.yaml`` (``water_supply_drought.kge_bands``);
    :data:`KGE_BAND_DEFAULTS` is the fallback when config is absent."""
    if kge is None:
        return "non-calibrated"
    e = edges or KGE_BAND_DEFAULTS
    if kge >= e["good"]:
        return "good"
    if kge >= e["marginal"]:
        return "marginal"
    if kge >= e["weak"]:
        return "weak"
    return "poor"
