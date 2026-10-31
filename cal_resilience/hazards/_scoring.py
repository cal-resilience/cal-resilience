"""Horizon scoring shared by the Pattern A hazards and the tract engine.

A hazard's category at each ensemble percentile is the worst of its scored
indicators' categories at that percentile. Its ensemble agreement is the share
of GCMs whose own worst-indicator category equals the median's
(``ensemble_handling.md``). The same logic was written into each Pattern A
hazard; it lives here once so the facility path and the per-cell / per-tract
engine (proposal 0012) cannot drift apart. Every Pattern A hazard uses it
(extreme heat since PR 2a; cold, wind, drought and compound fire weather since
PR 2b).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import xarray as xr

from cal_resilience.hazards.base import IndicatorResult, ScoreLevel

if TYPE_CHECKING:
    from cal_resilience.hazards.base import HazardAssessor


def simulation_labels(da: xr.DataArray) -> tuple[str, ...] | None:
    """The run labels on ``da``'s ``simulation`` dimension, if it has one."""
    if "simulation" not in da.dims:
        return None
    coord = da.coords.get("simulation")
    if coord is None:
        return None
    return tuple(str(x) for x in coord.values)


@dataclass(frozen=True)
class HorizonScore:
    """One horizon's category at each percentile, and the ensemble agreement."""

    p17: ScoreLevel
    p50: ScoreLevel
    p83: ScoreLevel
    p5: ScoreLevel
    p95: ScoreLevel
    agreement: str


def agreement_for_horizon(
    assessor: HazardAssessor,
    indicators: Sequence[IndicatorResult],
    median_category: ScoreLevel,
) -> str:
    """The ensemble-agreement flag for one horizon.

    Per GCM, the worst category across the indicators' ensemble values is
    compared with the horizon's median category. Indicators are aligned by
    position over the shortest ensemble; an indicator without an ensemble is
    skipped.
    """
    matrices: list[np.ndarray] = []
    for ind in indicators:
        if ind.ensemble is None:
            continue
        matrices.append(np.asarray(ind.ensemble, dtype=float))
    if not matrices:
        return "na"
    n_members = min(m.size for m in matrices)
    if n_members == 0:
        return "na"

    per_gcm_categories: list[ScoreLevel] = []
    for i in range(n_members):
        categories: list[ScoreLevel] = []
        for ind, arr in zip(indicators, matrices, strict=False):
            categories.append(assessor.classify(ind.indicator_name, float(arr[i])))
        per_gcm_categories.append(assessor.worst(categories))

    n_in_median = sum(1 for c in per_gcm_categories if c == median_category)
    return assessor.config.ensemble.classify_agreement(n_in_median, n_members)


def score_horizon(assessor: HazardAssessor, indicators: Sequence[IndicatorResult]) -> HorizonScore:
    """Worst-indicator category at each percentile, and the agreement flag."""

    def worst_at(attr: str) -> ScoreLevel:
        return assessor.worst(
            [assessor.classify(ir.indicator_name, getattr(ir, attr)) for ir in indicators]
        )

    p50 = worst_at("p50")
    return HorizonScore(
        p17=worst_at("p17"),
        p50=p50,
        p83=worst_at("p83"),
        p5=worst_at("p5"),
        p95=worst_at("p95"),
        agreement=agreement_for_horizon(assessor, indicators, p50),
    )
