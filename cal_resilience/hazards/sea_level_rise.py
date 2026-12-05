"""Sea Level Rise and Storm Surge hazard — deterministic-spatial pattern.

Read this after ``wildfire.py``. SLR is the framework's third reference
shape — a *deterministic spatial* indicator: a function of (facility
ground elevation, year, scenario) that returns a yes/no exposure
boolean. Like wildfire's at-point FHSZ it has no GCM ensemble, but
unlike wildfire its value *does* change across horizons because
projected mean sea level is horizon-specific.

Scientific summary
------------------
For each horizon the hazard:

0. **Coastal-connectivity gate.** Short-circuits to ``not_exposed``
   for facilities whose county is not in ``CA_TIDAL_COUNTIES`` — the
   set of California counties touching the Pacific shoreline, San
   Francisco Bay, or the Sacramento-San Joaquin Delta. Run 007b
   (2026-05-18) flagged Imperial Valley and Coachella facilities as
   SLR-exposed because they sit below sea level in the Salton Sink
   but are hydrologically disconnected from the Pacific; the gate
   prevents that class of false positive. The remaining steps only
   run for facilities inside one of the 22 tidal counties.

1. Picks an evaluation year. Baseline (1961-1990) uses 2000 (the OPC
   reference epoch — projected SLR is 0 by definition); mid-century
   (2031-2060) uses 2050; end-century (2070-2099) uses 2100. This is
   how the OPC publishes its scenario tracks.

2. Looks up the OPC 2024 projection for that year in feet above
   year-2000 MSL. Default scenario is the OPC "High" track,
   recommended for very-long-design-life critical civic
   infrastructure (configurable via
   ``config/thresholds.yaml::sea_level_rise.opc_scenario``).

3. Adds a storm-surge buffer (default 6 ft, configurable in
   ``config/thresholds.yaml::sea_level_rise.storm_surge_buffer_ft``)
   to capture the height of a design-event surge riding on top of
   mean SLR.

4. Compares the facility's exposure datum against
   ``projected_msl + storm_surge_buffer``. The datum defaults to the
   facility's ground elevation (from a USGS DEM if present, else a
   per-point EPQS lookup). When a Tier 2 ``FacilityDetail`` supplies
   ``flood.finish_floor_elevation_navd88_feet``, the finished-floor
   elevation replaces bare ground elevation as the datum — building
   flood/SLR exposure depends on the finished-floor height, not the
   ground. This is *detail-driven, not inferred*
   (``docs/methods/tier2_leed_columns.md``): it only applies when the
   number is present, can only refine (a raised finished floor makes a
   building less exposed; a low one keeps/creates exposure), and never
   touches the coastal-connectivity gate. See ``_exposure_datum``.

5. Reports ``"exposed_over_design_life"`` if elevation is at or below
   the buffered threshold, else ``"not_exposed"``. The categorical
   threshold mapping in
   ``config/thresholds.yaml::sea_level_rise`` resolves those strings
   to LEED low/high (no medium for SLR — exposure is binary in this
   model).

Two indicators per horizon — ``exposure_at_2050`` and
``exposure_at_2100`` — are populated as in the LEED template, but the
indicator that "applies" to each horizon depends on the horizon's
end year:

* baseline → both indicators report ``not_exposed`` (projected SLR
  is 0 at year 2000).
* mid-century → ``exposure_at_2050`` carries the live result;
  ``exposure_at_2100`` is reported but not used for the mid-century
  category.
* end-century → ``exposure_at_2100`` carries the live result.

The combined hazard rating is the worst of the two indicators across
the service-life horizon.

Methodological notes
--------------------
**Storm-surge buffer is a calibration choice.** A facility above
mean sea level can still be vulnerable to surge events that ride on
top of SLR. The 3 ft default is a reasonable starting point for the
California coast (NOAA storm surge atlas exceedance probabilities at
the ~1-2% annual level). It is a calibration parameter requiring
climate-scientist + coastal-engineering review; the walkthrough
notebook has an exercise that tries 0 ft and 6 ft.

**No GCM ensemble.** OPC's own scenarios are themselves percentiles
of an expert-elicited distribution (Low / Intermediate /
Intermediate-High / High). The framework reports the OPC scenario
directly and treats the result as deterministic; per-percentile
fields collapse to the same category and ``ensemble_agreement`` is
``"robust"`` with the ``deterministic_categorical`` flag set.

References
----------
* OPC (2024). State of California Sea-Level Rise Guidance: 2024
  Science and Policy Update.
* ``docs/hazards/sea_level_rise.md`` — domain background.
* ``cal_resilience/data_sources/opc_slr.py`` — projections + DEM /
  EPQS adapter.
"""

from __future__ import annotations

import logging
from typing import ClassVar, Literal

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import get_source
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

INDICATOR_2050 = "exposure_at_2050"
INDICATOR_2100 = "exposure_at_2100"

# Coastal-connectivity gate. Without this, the elevation-vs-projected-MSL
# logic returns "exposed" for any low-elevation point — including Imperial
# Valley and Coachella facilities that sit below sea level but are
# hydrologically disconnected from the Pacific. Run 007b no-drought (2026-05-18)
# flagged El Centro / Indio facilities as SLR-high; they are 50-120 mi
# inland in the Salton Sink. This allowlist restricts SLR exposure to
# California counties that touch the Pacific, San Francisco Bay, or the
# Sacramento-San Joaquin Delta (tidally influenced). Facilities in any
# other county short-circuit to "not_exposed" regardless of elevation.
#
# v0.2 should replace this with a proper distance-to-tidal-water layer
# (NOAA mean-higher-high-water coastal mask + Delta tidal-zone polygon)
# so partial-coastal counties resolve per-facility instead of per-county.
CA_TIDAL_COUNTIES: frozenset[str] = frozenset(
    {
        # Pacific shoreline
        "Del Norte",
        "Humboldt",
        "Mendocino",
        "Sonoma",
        "Marin",
        "San Francisco",
        "San Mateo",
        "Santa Cruz",
        "Monterey",
        "San Luis Obispo",
        "Santa Barbara",
        "Ventura",
        "Los Angeles",
        "Orange",
        "San Diego",
        # SF Bay (no direct Pacific frontage but tidally connected)
        "Alameda",
        "Contra Costa",
        "Napa",
        "Solano",
        # Sacramento-San Joaquin Delta (tidally influenced)
        "Sacramento",
        "San Joaquin",
        "Yolo",
    }
)

# Map a horizon's end year to the indicator that "carries" the live
# result. Other indicators at the same horizon are still populated
# (the LEED template expects both columns) but report against their
# nominal year regardless.
EVALUATION_YEAR_PER_INDICATOR: dict[str, int] = {
    INDICATOR_2050: 2050,
    INDICATOR_2100: 2100,
}

# OPC's projection table starts at year 2030; before that, projected SLR
# is 0 by construction (the table's reference epoch is year-2000 MSL).
# Year-2050 SLR is small but non-zero; we still evaluate baselines as
# year 2000 → projected_slr = 0 to keep baseline horizons unambiguous.
BASELINE_FALLBACK_YEAR = 2000
DEFAULT_OPC_SCENARIO = "high"  # as config/thresholds.yaml


@register("sea_level_rise")
class SeaLevelRiseHazard(HazardAssessor):
    """LEED v5 Sea Level Rise + Storm Surge hazard — deterministic spatial."""

    required_sources: ClassVar[list[str]] = ["opc_slr"]

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self._opc = get_source("opc_slr")
        # Optional: the assessment must still run without the layer, so a
        # missing registration degrades to the county allowlist rather than
        # failing the hazard. required_sources deliberately does not list it.
        try:
            self._tidal = get_source("tidal_connectivity")
        except KeyError:
            log.info("tidal_connectivity source not registered; using the county allowlist")
            self._tidal = None
        # Pull the storm-surge buffer + scenario out of the SLR threshold
        # block so YAML edits don't require code changes. ThresholdsConfig
        # only types the medium/high bounds; the surge buffer rides as a
        # sibling key.
        slr_block = self.config.thresholds.thresholds.get("sea_level_rise") or {}
        self._storm_surge_buffer_ft = float(slr_block.get("storm_surge_buffer_ft", 6.0))
        self._opc_scenario = str(slr_block.get("opc_scenario", DEFAULT_OPC_SCENARIO))

    # ------------------------------------------------------------------ #
    # HazardAssessor contract
    # ------------------------------------------------------------------ #
    def assess(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        # Tier 2 refinement: when a FacilityDetail supplies a finished-floor
        # elevation, it replaces bare ground elevation as the exposure datum
        # below (see _exposure_datum) — the finished-floor height, not the
        # ground, governs building flood/SLR exposure. LEED columns 5-7
        # (Sensitivity / Adaptive Capacity / Potential Impact) are derived
        # generically in the pipeline, not here; see
        # docs/methods/tier2_leed_columns.md and docs/architecture/tier_2_schema.md.
        if not facility.has_coordinates:
            raise ValueError(f"facility {facility.bldg_id!r} has no coordinates; geocode first")
        if not horizons:
            raise ValueError("at least one horizon is required")

        lat = float(facility.latitude)  # type: ignore[arg-type]
        lon = float(facility.longitude)  # type: ignore[arg-type]

        # Coastal-connectivity gate. Per-facility against NOAA's ocean-connected
        # extent when the layer is present; the county allowlist is the
        # documented fallback so an assessment without the layer still runs.
        county = (facility.county or "").strip()
        connected, gate_provenance = self._coastal_gate(lat, lon, county)
        if not connected:
            return self._build_not_tidal_result(facility, horizons, county, gate_provenance)

        # Ground elevation at the facility — DEM if configured, else EPQS.
        # Single fetch per facility; both indicators reuse the value.
        elevation_ft = self._opc.elevation_feet(lat, lon)

        # Exposure datum: bare ground elevation by default, or the Tier 2
        # finished-floor elevation when a FacilityDetail supplies one.
        # Computed once per facility and threaded through both indicators.
        datum_ft, datum_provenance = self._exposure_datum(elevation_ft, detail)

        # Second gate, per-facility this time: above the highest water level the
        # framework can project under any horizon, exposure is impossible. The
        # full path already returns not_exposed for these, so this changes no
        # verdict — it replaces "your county is not on a list" with the facility's
        # own elevation as the reason. Measured on the statewide portfolio, 96.4%
        # of tidal-county facilities land here (median elevation 98 ft), so this
        # is the answer most readers of the SLR column are actually looking at.
        #
        # Tested against ``datum_ft``, NOT the raw ground elevation. A Tier 2
        # finished-floor elevation can sit BELOW grade (see _exposure_datum: "a
        # low one keeps/creates exposure"), so short-circuiting on ground height
        # would silently drop a below-grade facility that the full path would
        # have flagged. The gate must test the number the comparison actually
        # uses.
        ceiling_ft = self._opc.max_projection_feet(self._opc_scenario) + (
            self._storm_surge_buffer_ft
        )
        if datum_ft > ceiling_ft:
            return self._build_above_ceiling_result(
                facility,
                horizons,
                elevation_ft,
                datum_ft,
                ceiling_ft,
                {**datum_provenance, **gate_provenance},
            )

        provenance_base = {
            **self._opc.describe(),
            "deterministic_categorical": True,
            "horizon_invariant": False,  # value differs between horizons
            "ensemble_propagation": "not applicable (deterministic spatial)",
            # Affirmative, not omitted. Before this the key appeared only on the
            # short-circuit paths, so it was missing precisely when a facility
            # PASSED both gates — and an analyst reading the column could not
            # tell "gate passed" from "gate never ran". Same reasoning as the
            # `n/a` climate_sampling value in off_grid_facilities.md.
            "coastal_connectivity": (
                "tidally_connected"
                if gate_provenance.get("coastal_gate") == "noaa_connected_extent"
                else "tidal_county_below_ceiling"
            ),
            **gate_provenance,
            "ground_elevation_ft": elevation_ft,
            "exposure_datum_ft": datum_ft,
            "max_projected_water_level_ft": ceiling_ft,
            "storm_surge_buffer_ft": self._storm_surge_buffer_ft,
            "opc_scenario": self._opc_scenario,
            **datum_provenance,
        }
        log.info(
            "facility=%s elevation_ft=%.1f surge_buffer_ft=%.1f scenario=%s",
            facility.bldg_id,
            elevation_ft,
            self._storm_surge_buffer_ft,
            self._opc_scenario,
        )

        indicator_results: list[IndicatorResult] = []
        ensemble_agreement: dict[str, str] = {}

        for horizon in horizons:
            # Each horizon carries both indicators (as the LEED template
            # asks). The "applicable" indicator for this horizon — the
            # one whose result drives the per-horizon category — is
            # picked by horizon end year.
            applicable_indicator = self._applicable_indicator_for_horizon(horizon)
            for indicator_name in (INDICATOR_2050, INDICATOR_2100):
                value = self._evaluate_indicator(
                    indicator_name=indicator_name,
                    horizon=horizon,
                    datum_ft=datum_ft,
                    bldg_id=facility.bldg_id,
                )
                indicator_results.append(
                    IndicatorResult(
                        indicator_name=indicator_name,
                        horizon_id=horizon.id,
                        value=value,
                        units="class",
                        source_metadata={
                            **provenance_base,
                            "indicator": indicator_name,
                            "scenario": horizon.scenario,
                            "years": (horizon.start_year, horizon.end_year),
                            "evaluation_year": (
                                EVALUATION_YEAR_PER_INDICATOR[indicator_name]
                                if horizon.scenario != "historical"
                                else BASELINE_FALLBACK_YEAR
                            ),
                            "applicable_for_horizon": indicator_name == applicable_indicator,
                        },
                        ensemble=None,
                    )
                )
            ensemble_agreement[horizon.id] = "robust"

        # Combined hazard rating per horizon = worst of the indicators
        # whose source_metadata.applicable_for_horizon is True. Across
        # the full set of horizons we headline the mid- vs end-century
        # split: current = first horizon's worst, service-life = last.
        per_horizon = {h.id: self._worst_for_horizon(indicator_results, h.id) for h in horizons}
        current = per_horizon[horizons[0].id]
        service_life = per_horizon[horizons[-1].id]

        notes = (
            f"elevation={elevation_ft:.1f} ft, surge_buffer={self._storm_surge_buffer_ft:.1f} ft, "
            f"OPC {self._opc_scenario}; current={current}, service_life={service_life}."
        )
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score=current,
            service_life_score=service_life,
            indicator_results=indicator_results,
            risk_class=1,
            notes=notes,
            current_score_p17=current,
            current_score_p83=current,
            service_life_score_p17=service_life,
            service_life_score_p83=service_life,
            ensemble_agreement=ensemble_agreement,  # type: ignore[arg-type]
            # Per horizon from its own evaluation year: mid-century (2031-2060)
            # reads the OPC 2050 value, end-century the 2100 value
            # (sea_level_rise.md).
            horizon_scores={
                hid: HorizonScore(p17=c, p50=c, p83=c, agreement="robust")
                for hid, c in per_horizon.items()
            },
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _applicable_indicator_for_horizon(self, horizon: HorizonDefinition) -> str:
        """Return the indicator whose evaluation year is closest to the horizon's end year.

        Baseline horizons (year ≤ 2014) collapse to ``exposure_at_2050``
        in the indicator slot but always evaluate to ``not_exposed``
        because projected SLR at year 2000 is 0.
        """
        if horizon.scenario == "historical":
            return INDICATOR_2050
        # Pick the indicator whose evaluation year is nearest the horizon's
        # end year. The default horizons in config/scenarios.yaml are
        # designed so mid_century → 2050 and end_century → 2100.
        return min(
            EVALUATION_YEAR_PER_INDICATOR.items(),
            key=lambda kv: abs(kv[1] - int(horizon.end_year)),
        )[0]

    def _exposure_datum(
        self,
        elevation_ft: float,
        detail: FacilityDetail | None,
    ) -> tuple[float, dict]:
        """Pick the vertical datum used in the exposure comparison.

        Default is bare ground elevation (DEM / EPQS). When a Tier 2
        ``FacilityDetail`` supplies
        ``flood.finish_floor_elevation_navd88_feet``, the finished-floor
        elevation replaces the ground datum — building flood/SLR exposure
        depends on the finished-floor height, not the ground
        (``docs/methods/tier2_leed_columns.md``, "detail-driven, not
        inferred"). This can only *refine*: a raised finished floor makes
        a building less exposed; a low one keeps/creates exposure. It is
        applied only when the number is present and never touches the
        coastal-connectivity gate. Returns ``(datum_ft, provenance)`` where
        ``provenance`` records the ``elevation_datum`` used.
        """
        ffe = detail.flood.finish_floor_elevation_navd88_feet if detail is not None else None
        if ffe is not None:
            return float(ffe.value), {
                "elevation_datum": "finish_floor_navd88_ft (Tier 2)",
                "finish_floor_elevation_navd88_ft": float(ffe.value),
                "finish_floor_source": ffe.source,
                "finish_floor_confidence": str(ffe.confidence),
            }
        return elevation_ft, {"elevation_datum": "ground_dem_or_epqs_ft"}

    def _evaluate_indicator(
        self,
        *,
        indicator_name: str,
        horizon: HorizonDefinition,
        datum_ft: float,
        bldg_id: str = "?",
    ) -> Literal["not_exposed", "exposed_over_design_life"]:
        # Baseline horizons report not_exposed by definition (year-2000 MSL
        # is the OPC reference epoch, projected SLR = 0). Storm-surge buffer
        # alone does not flag exposure for this hazard's purposes — that
        # would be a separate "current-day surge" indicator a future PR can
        # add.
        if horizon.scenario == "historical":
            return "not_exposed"
        evaluation_year = EVALUATION_YEAR_PER_INDICATOR[indicator_name]
        projected_slr_ft = self._opc.slr_feet(evaluation_year, self._opc_scenario)
        threshold_ft = projected_slr_ft + self._storm_surge_buffer_ft
        # ``datum_ft`` is the finished-floor elevation when a Tier 2 detail
        # supplied one, else bare ground elevation (see _exposure_datum).
        verdict = "exposed_over_design_life" if datum_ft <= threshold_ft else "not_exposed"
        # Log the VERDICT with the numbers behind it. Only the county-gate
        # short-circuit was logged before, so a run recorded 178 "not_exposed"
        # lines -- all of them gate skips -- and NOTHING for the ~242 facilities
        # that actually went through the elevation test. Their outcome was
        # unrecoverable from a 134 MB log, which made "did anything score
        # exposed?" unanswerable without the workbook.
        log.info(
            "facility=%s %s datum=%.1f ft vs threshold=%.1f ft "
            "(projected_slr=%.1f + surge=%.1f) year=%d scenario=%s → %s",
            bldg_id,
            indicator_name,
            datum_ft,
            threshold_ft,
            projected_slr_ft,
            self._storm_surge_buffer_ft,
            evaluation_year,
            self._opc_scenario,
            verdict,
        )
        return verdict

    def _worst_for_horizon(
        self, indicator_results: list[IndicatorResult], horizon_id: str
    ) -> ScoreLevel:
        """Return the worst LEED category across this horizon's *applicable* indicators."""
        applicable = [
            ir
            for ir in indicator_results
            if ir.horizon_id == horizon_id and ir.source_metadata.get("applicable_for_horizon")
        ]
        if not applicable:
            return "NA"
        return self.worst([self.classify(ir.indicator_name, ir.value) for ir in applicable])

    def _coastal_gate(self, lat: float, lon: float, county: str) -> tuple[bool, dict]:
        """Is this point reachable by the ocean? Returns ``(connected, provenance)``.

        Two tiers, and which one answered is always recorded:

        1. **NOAA ocean-connected extent**, per facility. NOAA runs the
           hydrologic connectivity analysis itself, which is the question the
           county allowlist only proxied.
        2. **The county allowlist**, when the layer is absent. Coarse — Los
           Angeles County qualifies because it touches the Pacific at San Pedro,
           so facilities 41 km inland pass — but it keeps the Salton Sink out,
           which is what the gate exists for.

        A layer failure falls back rather than raising. Refusing to score is
        worse than scoring with the coarser gate that shipped for months, and
        the fallback is named in provenance so it cannot pass for the real
        thing.
        """
        source = self._tidal
        # hasattr, not just is_available: get_source may hand back something
        # that answers is_available() but cannot answer the connectivity
        # question. Letting the AttributeError escape would abort the whole
        # assessment over a gate that has a perfectly good fallback.
        if source is not None and hasattr(source, "is_tidally_connected"):
            try:
                if not source.is_available():
                    raise FileNotFoundError("connectivity layer not available")
                connected = source.is_tidally_connected(lat, lon)
                return connected, {
                    "coastal_gate": "noaa_connected_extent",
                    **source.describe(),
                }
            except (FileNotFoundError, OSError, ValueError, AttributeError) as exc:
                log.warning(
                    "tidal-connectivity layer failed at (%.5f, %.5f): %r; "
                    "falling back to the county allowlist",
                    lat,
                    lon,
                    exc,
                )
        return county in CA_TIDAL_COUNTIES, {
            "coastal_gate": "county_allowlist_fallback",
            "facility_county": county,
        }

    def _build_not_tidal_result(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        county: str,
        gate_provenance: dict | None = None,
    ) -> HazardResult:
        """Return a fully-populated ``not_exposed`` result for a disconnected facility."""
        gate_provenance = gate_provenance or {
            "coastal_gate": "county_allowlist_fallback",
            "facility_county": county,
        }
        by_layer = gate_provenance.get("coastal_gate") == "noaa_connected_extent"
        notes = (
            (
                "not inside NOAA's ocean-connected inundation extent "
                "(10 ft above MHHW); SLR=not_exposed across all horizons "
                "(coastal-connectivity gate)."
            )
            if by_layer
            else (
                f"county={county!r} not in CA tidal-connected allowlist; SLR=not_exposed "
                f"across all horizons (coastal-connectivity gate)."
            )
        )
        return self._build_short_circuit_result(
            facility,
            horizons,
            connectivity="not_tidally_connected" if by_layer else "not_tidal_county",
            extra_provenance={"facility_county": county, **gate_provenance},
            notes=notes,
        )

    def _build_above_ceiling_result(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        elevation_ft: float,
        datum_ft: float,
        ceiling_ft: float,
        datum_provenance: dict,
    ) -> HazardResult:
        """``not_exposed`` for a facility above every water level the framework can project.

        This changes no verdict — the full path computes ``not_exposed`` for these
        facilities too — but it replaces a per-county reason with a per-facility
        one. A reader asking why an Oakland building 240 ft up is not exposed gets
        its elevation and the ceiling, rather than an answer about its county.
        """
        return self._build_short_circuit_result(
            facility,
            horizons,
            connectivity="above_max_projected_level",
            extra_provenance={
                "ground_elevation_ft": elevation_ft,
                "exposure_datum_ft": datum_ft,
                "max_projected_water_level_ft": ceiling_ft,
                **datum_provenance,
            },
            notes=(
                f"exposure datum {datum_ft:.1f} ft exceeds the highest water level "
                f"this framework projects ({ceiling_ft:.1f} ft = OPC {self._opc_scenario} "
                f"maximum + {self._storm_surge_buffer_ft:.1f} ft storm-surge buffer); "
                f"SLR=not_exposed across all horizons."
            ),
        )

    def _build_short_circuit_result(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        *,
        connectivity: str,
        extra_provenance: dict,
        notes: str,
    ) -> HazardResult:
        """Shared builder for every path that resolves to ``not_exposed`` without
        evaluating the per-horizon comparison.

        The gates differ only in *why* they fired; the result shape — both
        indicators at every horizon, ``robust`` agreement, risk class 1 — is
        identical, and duplicating it once per gate is how the two drift apart.
        """
        indicator_results: list[IndicatorResult] = []
        ensemble_agreement: dict[str, str] = {}
        provenance_base = {
            **self._opc.describe(),
            "deterministic_categorical": True,
            "horizon_invariant": True,
            "ensemble_propagation": "not applicable (deterministic spatial)",
            "coastal_connectivity": connectivity,
            "storm_surge_buffer_ft": self._storm_surge_buffer_ft,
            "opc_scenario": self._opc_scenario,
            **extra_provenance,
        }
        log.info(
            "facility=%s SLR short-circuit (%s); not_exposed across all horizons",
            facility.bldg_id,
            connectivity,
        )
        for horizon in horizons:
            applicable = self._applicable_indicator_for_horizon(horizon)
            for indicator_name in (INDICATOR_2050, INDICATOR_2100):
                indicator_results.append(
                    IndicatorResult(
                        indicator_name=indicator_name,
                        horizon_id=horizon.id,
                        value="not_exposed",
                        units="class",
                        source_metadata={
                            **provenance_base,
                            "indicator": indicator_name,
                            "scenario": horizon.scenario,
                            "years": (horizon.start_year, horizon.end_year),
                            "applicable_for_horizon": indicator_name == applicable,
                        },
                        ensemble=None,
                    )
                )
            ensemble_agreement[horizon.id] = "robust"
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score="low",
            service_life_score="low",
            indicator_results=indicator_results,
            risk_class=1,
            notes=notes,
            current_score_p17="low",
            current_score_p83="low",
            service_life_score_p17="low",
            service_life_score_p83="low",
            ensemble_agreement=ensemble_agreement,  # type: ignore[arg-type]
            horizon_scores=invariant_horizon_scores(horizons, "low"),
        )
