"""Landslides and Unstable Soils hazard — deterministic-spatial pattern.

Read this module after ``wildfire.py`` and ``tsunami.py``. Like those,
landslides is a categorical, deterministic, point-in-polygon hazard
with no climate-model ensemble underneath; like tsunami, it carries a
single indicator per horizon. It differs from tsunami in two ways
worth flagging:

1. The underlying source is a **raster**, not a vector polygon layer.
   The CgsLandslideSource adapter abstracts that — the hazard module
   only sees a class label.
2. The classification has **four buckets**, not two: ``low`` /
   ``moderate`` / ``high`` / ``very_high``, derived from the
   underlying 11-class susceptibility scale (0-10) via the bucket
   map in :mod:`cal_resilience.data_sources.cgs_landslide`.

Scientific summary
------------------
LEED v5 lists one landslide indicator in ``config/hazards.yaml``:

* **susceptibility_class** — landslide susceptibility class at the
  facility point, derived from CGS Map Sheet 58 (2011) — California's
  statewide deep-seated landslide susceptibility map. The map combines
  rock strength and slope using the Wilson & Keefer (1985) framework
  (as implemented by Ponti et al., 2008) into an 11-class integer
  scale (0 = low, 10 = high). The adapter buckets the integer scale
  into four LEED-aligned classes mapped low / medium / high / high
  by ``config/thresholds.yaml::landslides.susceptibility_class``.

Methodological notes
--------------------
**Deep-seated, not shallow.** MS58 captures *deep-seated* landslide
susceptibility (rotational and translational failures of bedrock on
slope). Shallow earthflows, debris flows triggered by post-fire
rainfall, and rockfall are *not* in this product. A facility with
MS58=low could still be exposed to a debris flow off a freshly burned
slope above it; that is a separate "post-fire debris flow" hazard
that this v1 does not model.

**Horizon-invariant.** Like wildfire and tsunami, the susceptibility
map is geographic and current-state. Climate change will plausibly
alter landslide frequency through wetter atmospheric rivers, longer
wildfire seasons, and changing snowmelt patterns, but CGS does not
publish horizon-specific projections. The framework therefore returns
the same class for baseline, mid-century, and end-century.

**No GCM ensemble.** Same reasoning as wildfire / tsunami — MS58 is
a deterministic geological product. ``deterministic_categorical=True``
on the source metadata; ``ensemble_agreement="robust"`` per horizon.

References
----------
* Wills, C.J., Perez, F.G., and Gutierrez, C.I. (2011), *Susceptibility
  to Deep-Seated Landslides in California*, CGS Map Sheet 58.
* Wilson, R.C. and Keefer, D.K. (1985), *Predicting areal limits of
  earthquake-induced landsliding*, USGS PP 1360.
* Ponti, D.J. et al. (2008), implementation of the Wilson-Keefer model
  used by CGS Map Sheet 58.
* ``docs/hazards/landslides.md`` — domain background.
* ``cal_resilience/data_sources/cgs_landslide.py`` — the adapter.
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

INDICATOR_NAME = "susceptibility_class"


@register("landslides")
class LandslidesHazard(HazardAssessor):
    """LEED v5 Landslides hazard — CGS MS58 categorical susceptibility lookup."""

    required_sources: ClassVar[list[str]] = ["cgs_landslide"]

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self._cgs = get_source("cgs_landslide")

    # ------------------------------------------------------------------ #
    # HazardAssessor contract
    # ------------------------------------------------------------------ #
    def memo_key(
        self, facility: Facility, detail: FacilityDetail | None = None
    ) -> tuple[float, float] | None:
        # MS58 is a static raster sampled at the point, so one identify call
        # per distinct coordinate serves every facility there. This keys at the
        # same 5 dp the adapter's own identify_cache.json uses, so the in-run
        # memo and the on-disk cache collapse the same set of facilities.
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

        # One lookup per facility — both the raw class value (for
        # provenance) and the bucketed label.
        ms58_value = int(self._cgs.class_value(lat, lon))
        susceptibility_class = self._cgs.classify(lat, lon)
        score: ScoreLevel = self.classify(INDICATOR_NAME, susceptibility_class)
        log.info(
            "facility=%s ms58_value=%d susceptibility=%s @ (%.4f, %.4f) → %s",
            facility.bldg_id,
            ms58_value,
            susceptibility_class,
            lat,
            lon,
            score,
        )

        base_provenance = {
            **self._cgs.describe(),
            "ms58_class_value": ms58_value,
            "susceptibility_class": susceptibility_class,
            "deterministic_categorical": True,
            "horizon_invariant": True,
            "ensemble_propagation": "not applicable (categorical raster sample)",
        }

        indicator_results: list[IndicatorResult] = []
        ensemble_agreement: dict[str, str] = {}
        for horizon in horizons:
            indicator_results.append(
                IndicatorResult(
                    indicator_name=INDICATOR_NAME,
                    horizon_id=horizon.id,
                    value=susceptibility_class,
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
            f"MS58 susceptibility={susceptibility_class} (raw class={ms58_value}; "
            f"CGS Map Sheet 58 2011, deterministic, horizon-invariant)."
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
