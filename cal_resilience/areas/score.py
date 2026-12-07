"""Score an area (a cell or a tract) from per-run indicator values.

The same scoring a facility gets, from values computed elsewhere: per run ->
one vote per GCM -> 17/50/83 and 5/95 percentiles (``IndicatorResult.from_ensemble``)
-> the worst indicator at each percentile and the ensemble agreement
(``hazards/_scoring.score_horizon``). A cell's values in, a cell's
``HazardResult`` out; with weighted tract values (PR 5), a tract's.

A tract ``HazardResult`` carries the area id in ``facility_bldg_id``
(proposal 0012, decided by convention) and its indicators in horizon order, so
``scoring/metric.py`` reads it unchanged.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from typing import ClassVar

import numpy as np

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.hazards._scoring import score_horizon
from cal_resilience.hazards.base import HazardAssessor, HazardResult, IndicatorResult


class _AreaScorer(HazardAssessor):
    """A hazard's classify / worst / agreement rules, with no data source."""

    required_sources: ClassVar[list[str]] = []

    def __init__(self, config: AppConfig, hazard_id: str) -> None:
        super().__init__(config)
        self.hazard_id = hazard_id  # type: ignore[misc]

    def assess(self, facility, horizons, detail=None):  # pragma: no cover - not a facility hazard
        raise NotImplementedError("an area scorer scores values; it does not assess facilities")


def area_hazard_results(
    area_ids: Sequence[str],
    values: Mapping[tuple[str, str], tuple[np.ndarray, Sequence[str]]],
    hazard_id: str,
    cfg: AppConfig,
    *,
    horizons: Sequence[HorizonDefinition],
    indicators: Sequence[tuple[str, str]],
    reported: Sequence[tuple[str, str]] = (),
    provenance: Mapping[str, object] | None = None,
    area_provenance: Mapping[str, Sequence[Mapping[str, object]]] | None = None,
    horizon_scores: bool = False,
) -> list[HazardResult]:
    """One ``HazardResult`` per area.

    ``values[(indicator, horizon_id)]`` is ``(array[run, area], run_labels)``.
    ``indicators`` gives ``(name, units)`` in reporting order. ``reported``
    indicators (drought's SPI companion) follow them in each horizon and are
    never scored, as at a facility. The first horizon
    is "current" and the last "service life", as at a facility.
    ``area_provenance[key]`` adds per-area source metadata (for example a
    cell's extreme-heat threshold), aligned with ``area_ids``.
    ``horizon_scores`` also records every horizon's categories and agreement in
    ``metadata["horizon_scores"]`` (a tract reports all three horizons, D10).
    """
    scorer = _AreaScorer(cfg, hazard_id)
    pct = (
        cfg.ensemble.percentiles.low,
        cfg.ensemble.percentiles.median,
        cfg.ensemble.percentiles.high,
    )
    overlay = (cfg.ensemble.overlay_percentiles.low, cfg.ensemble.overlay_percentiles.high)
    out: list[HazardResult] = []
    for a, area in enumerate(area_ids):
        extra = {k: v[a] for k, v in (area_provenance or {}).items()}
        irs: list[IndicatorResult] = []
        scores = {}
        for h in horizons:
            horizon_irs = []
            for name, units in (*indicators, *reported):
                arr, labels = values[(name, h.id)]
                horizon_irs.append(
                    IndicatorResult.from_ensemble(
                        indicator_name=name,
                        horizon_id=h.id,
                        values=np.asarray(arr[:, a], dtype=float),
                        units=units,
                        source_metadata={
                            **(provenance or {}),
                            **extra,
                            "scenario": h.scenario,
                            "years": (h.start_year, h.end_year),
                            **({"scored": False} if (name, units) in reported else {}),
                        },
                        percentiles=pct,
                        overlay_percentiles=overlay,
                        gcm_labels=tuple(labels),
                    )
                )
            irs.extend(horizon_irs)
            scores[h.id] = score_horizon(scorer, horizon_irs[: len(indicators)])
        cur, svc = scores[horizons[0].id], scores[horizons[-1].id]
        out.append(
            HazardResult(
                hazard_id=hazard_id,
                facility_bldg_id=str(area),
                current_score=cur.p50,
                service_life_score=svc.p50,
                indicator_results=irs,
                risk_class=1,
                current_score_p17=cur.p17,
                current_score_p83=cur.p83,
                service_life_score_p17=svc.p17,
                service_life_score_p83=svc.p83,
                current_score_p5=cur.p5,
                current_score_p95=cur.p95,
                service_life_score_p5=svc.p5,
                service_life_score_p95=svc.p95,
                ensemble_agreement={h.id: scores[h.id].agreement for h in horizons},  # type: ignore[misc]
                horizon_scores={h.id: scores[h.id] for h in horizons},
                metadata=(
                    {"horizon_scores": {h.id: dataclasses.asdict(scores[h.id]) for h in horizons}}
                    if horizon_scores
                    else {}
                ),
            )
        )
    return out


def not_assessed_result(
    area_id: str,
    hazard_id: str,
    horizons: Sequence[HorizonDefinition],
    note: str,
    metadata: Mapping[str, object] | None = None,
) -> HazardResult:
    """An area the method does not score: every category ``NA``, the reason in
    ``notes``, and no indicators."""
    return HazardResult(
        hazard_id=hazard_id,
        facility_bldg_id=str(area_id),
        current_score="NA",
        service_life_score="NA",
        indicator_results=[],
        risk_class=1,
        notes=note,
        current_score_p17="NA",
        current_score_p83="NA",
        service_life_score_p17="NA",
        service_life_score_p83="NA",
        current_score_p5="NA",
        current_score_p95="NA",
        service_life_score_p5="NA",
        service_life_score_p95="NA",
        ensemble_agreement={h.id: "na" for h in horizons},  # type: ignore[misc]
        metadata=dict(metadata or {}),
    )
