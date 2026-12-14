"""Earthquake hazard — Pattern B deterministic-categorical (numeric variant).

Read this module after ``landslides.py`` — both share the
deterministic-spatial Pattern B shape, with a single at-point lookup
that is horizon-invariant. The difference is that earthquake's
indicator is a **continuous numeric value** (PGA in g) bucketed into
low/medium/high by a NumericThreshold rather than a categorical
class lookup.

Scientific summary
------------------
LEED v5 lists one earthquake indicator in ``config/hazards.yaml``:

* **pga_2pct_50yr** — Peak Ground Acceleration at 2% probability of
  exceedance in 50 years (~2,475-year return period: the Maximum
  Considered Earthquake ground-motion level that ASCE 7 builds its
  seismic design values on). Reference site class Vs30 = 760 m/s
  (NEHRP B/C boundary). Source: USGS National Seismic Hazard Model
  2018 (the model behind ASCE 7-22), accessed via the ASCE 7-22
  designmaps web service (``earthquake_indicator_choice.md``, "Model
  vintage"). The provenance key stays ``usgs_nshm_2023`` so existing
  outputs keep the same schema.

Methodological notes
--------------------
**Horizon-invariant.** The USGS NSHM (2018, the basis of ASCE 7-22) is a single static hazard map.
All three horizons return the same PGA value. Future earthquake
hazard work could incorporate fault-slip-rate models for time-varying
hazard, but the NSHM is the published authority and uses
time-invariant occurrence rates.

**Site amplification from Tier 2.** The NSHM value is the BC-reference
PGA (Vs30 = 760 m/s). When Tier 2 facility detail supplies
``building.site_class_asce_7``, the reference PGA is multiplied by the
ASCE 7 site coefficient F_PGA before it is classified (``_fpga`` below;
factors in ``config/nehrp_site_amplification.yaml``). Site class F needs
a site-specific study and is flagged, not amplified. Without a site
class the reference PGA passes through unchanged, so deep-basin sites
on soft soil are under-screened unless Tier 2 supplies one.

**No GCM ensemble.** Earthquake hazard is geological, not climate-
driven. ``deterministic_categorical=True`` on the source metadata;
``ensemble_agreement="robust"`` per horizon.

**Three known limitations** documented in ``docs/hazards/earthquake.md``:

1. Site amplification only when Tier 2 supplies a site class (above).
2. Liquefaction — adjacent California seismic hazard, facility-
   specific, not scored in v0.1.
3. Surface fault rupture (Alquist-Priolo fault zones) — not
   scored in v0.1.

References
----------
* Petersen, M.D., et al. (2020), *The 2018 update of the US National
  Seismic Hazard Model: Overview of model and implications*,
  Earthquake Spectra 36(1), 5-41.
* USGS Earthquake Hazard Toolbox —
  https://earthquake.usgs.gov/nshmp/.
* ASCE 7-22, Chapter 11 — Seismic Design Criteria.
* ``docs/hazards/earthquake.md`` — domain background.
* ``docs/methods/earthquake_indicator_choice.md`` — pgam vs pgauh.
* ``cal_resilience/data_sources/usgs_nshm.py`` — the adapter.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import ClassVar

import yaml

from cal_resilience.config import DEFAULT_CONFIG_DIR, AppConfig, HorizonDefinition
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

INDICATOR_NAME = "pga_2pct_50yr"

# NEHRP / ASCE 7 site-class amplification of the BC-reference PGA. Calibratable
# factors live in config; see nehrp_site_amplification.yaml for the basis.
NEHRP_AMP_PATH = DEFAULT_CONFIG_DIR / "nehrp_site_amplification.yaml"


@lru_cache(maxsize=1)
def _load_nehrp_amp() -> dict:
    with NEHRP_AMP_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _fpga(site_class: str, pga_bc_g: float) -> float | None:
    """ASCE 7 site coefficient F_PGA for a site class at a given BC-reference
    PGA, or ``None`` when the class is not table-amplifiable (site class F —
    site-specific study required — or an unmapped class). The PGA is binned to
    the first breakpoint column it does not exceed (last column above the top
    breakpoint)."""
    cfg = _load_nehrp_amp()
    row = cfg["fpga"].get(site_class)
    if row is None:
        return None
    breaks = cfg["pga_breakpoints_g"]
    idx = len(breaks) - 1
    for i, b in enumerate(breaks):
        if pga_bc_g <= b:
            idx = i
            break
    return float(row[idx])


@register("earthquake")
class EarthquakeHazard(HazardAssessor):
    """LEED v5 Earthquake hazard — USGS NSHM 2018 (ASCE 7-22) PGA at 2% in 50 years."""

    hazard_id: ClassVar[str] = "earthquake"
    required_sources: ClassVar[list[str]] = ["usgs_nshm"]

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self._nshm = get_source("usgs_nshm")

    def memo_key(self, facility: Facility, detail: FacilityDetail | None = None) -> tuple | None:
        # The NSHM is a static map, so the BC-reference PGA is a pure function
        # of the point — one designmaps HTTPS call serves every facility at that
        # coordinate. But assess() also site-amplifies from the Tier 2 site
        # class, so the key must carry every field _site_amplify reads (value,
        # and the source/confidence it copies into provenance). Two facilities
        # at one address with different site classes must NOT share a result.
        point = point_memo_key(facility)
        if point is None:
            return None
        fm = detail.building.site_class_asce_7 if detail is not None else None
        if fm is None:
            return (*point, None)
        return (*point, str(fm.value), fm.source, str(fm.confidence))

    def assess(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        # NEHRP site-class amplification. The NSHM adapter returns pgam at
        # siteClass=BC (Vs30=760); when a Tier 2 record supplies
        # building.site_class_asce_7, amplify the BC-reference PGA by the ASCE 7
        # site coefficient F_PGA before classifying, so a facility on softer
        # soil (D/E) is no longer under-screened. Site class F needs a
        # site-specific study and is flagged, not amplified. `detail` is
        # otherwise ignored here; the generic LEED columns 5-7 are derived by the
        # pipeline, never by this method (docs/methods/tier2_leed_columns.md).
        if not facility.has_coordinates:
            raise ValueError(f"facility {facility.bldg_id!r} has no coordinates; geocode first")
        if not horizons:
            raise ValueError("at least one horizon is required")

        lat = float(facility.latitude)  # type: ignore[arg-type]
        lon = float(facility.longitude)  # type: ignore[arg-type]

        record = self._nshm.get_full_record(lat, lon)
        pga_bc = float(record["pgam"])  # BC reference (Vs30 = 760 m/s)
        pga, site_amplification = self._site_amplify(pga_bc, detail)
        score: ScoreLevel = self.classify(INDICATOR_NAME, pga)
        log.info(
            "facility=%s pga_design=%.3f g (bc=%.3f g, site_amp=%s) pgauh=%s pga84th=%s "
            "@ (%.4f, %.4f) → %s",
            facility.bldg_id,
            pga,
            pga_bc,
            (site_amplification or {}).get("fpga"),
            record.get("pgauh"),
            record.get("pga84th"),
            lat,
            lon,
            score,
        )

        base_provenance = {
            **self._nshm.describe(),
            "pga_design_g": pga,
            "pga_bc_g": pga_bc,
            "pgauh_g": record.get("pgauh"),
            "pga84th_g": record.get("pga84th"),
            "site_class_amplification": site_amplification,
            "deterministic_categorical": True,
            "horizon_invariant": True,
            "ensemble_propagation": "not applicable (deterministic seismic hazard map)",
        }

        indicator_results: list[IndicatorResult] = []
        ensemble_agreement: dict[str, str] = {}
        for horizon in horizons:
            indicator_results.append(
                IndicatorResult(
                    indicator_name=INDICATOR_NAME,
                    horizon_id=horizon.id,
                    value=pga,
                    units="g",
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

        if site_amplification and site_amplification.get("fpga"):
            notes = (
                f"PGA(2%/50yr) = {pga:.3f} g at NEHRP site class "
                f"{site_amplification['site_class'].upper()} "
                f"(F_PGA={site_amplification['fpga']} x {pga_bc:.3f} g BC-reference; "
                f"USGS NSHM 2018 via ASCE 7-22, deterministic, horizon-invariant)."
            )
        else:
            notes = (
                f"PGA(2%/50yr, BC site class Vs30=760) = {pga_bc:.3f} g "
                f"(USGS NSHM 2018 via ASCE 7-22, deterministic, horizon-invariant)."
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

    @staticmethod
    def _site_amplify(pga_bc: float, detail: FacilityDetail | None) -> tuple[float, dict | None]:
        """Site-amplify the BC-reference PGA from a Tier 2 site class.

        Returns ``(pga, provenance)``. With no detail (or no
        ``building.site_class_asce_7``) the reference PGA passes through unchanged
        and provenance is ``None`` — the v0.1 behaviour. When a site class is
        present the PGA is multiplied by ``F_PGA`` (softer soil raises it); site
        class F is flagged for a site-specific study and NOT amplified.
        """
        if detail is None or detail.building.site_class_asce_7 is None:
            return pga_bc, None
        fm = detail.building.site_class_asce_7
        site_class = str(fm.value)  # SiteClassASCE7 StrEnum -> "a".."f"
        fpga = _fpga(site_class, pga_bc)
        if fpga is None:
            return pga_bc, {
                "site_class": site_class,
                "fpga": None,
                "pga_bc_g": pga_bc,
                "pga_site_g": pga_bc,
                "datum": (
                    "BC reference (Vs30=760); site class requires a "
                    "site-specific ground-motion study (Class 2)"
                ),
                "site_class_source": fm.source,
                "site_class_confidence": str(fm.confidence),
            }
        pga_site = fpga * pga_bc
        return pga_site, {
            "site_class": site_class,
            "fpga": fpga,
            "pga_bc_g": pga_bc,
            "pga_site_g": pga_site,
            "datum": "NEHRP site-amplified (Tier 2 site_class_asce_7)",
            "site_class_source": fm.source,
            "site_class_confidence": str(fm.confidence),
        }
