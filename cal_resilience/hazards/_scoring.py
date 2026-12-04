"""Horizon scoring shared by the Pattern A hazards and the tract engine.

A hazard's category at each ensemble percentile is the worst of its scored
indicators' categories at that percentile. Its ensemble agreement is the span
of the p17 / p50 / p83 categories (``ensemble_handling.md``). The same logic was written into each Pattern A
hazard; it lives here once so the facility path and the per-cell / per-tract
engine (proposal 0012) cannot drift apart. Every Pattern A hazard uses it
(extreme heat since PR 2a; cold, wind, drought and compound fire weather since
PR 2b).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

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


_RANK = {"low": 1, "medium": 2, "high": 3}


def agreement_from_categories(p17: ScoreLevel, p50: ScoreLevel, p83: ScoreLevel) -> str:
    """The ensemble-agreement flag from the likely-range categories.

    ``ensemble_handling.md``: ``robust`` when p17, p50 and p83 fall in one
    category, ``likely`` when they span one category boundary, ``contested``
    when they span two (low to high). ``na`` when the median has no category.
    It always agrees with the Ensemble Range beside it. Until 2026-12-03 the
    code used the share of GCMs in the median's category (0.80 / 0.50), so a
    range of ``[low, medium, high]`` could read ``likely``.
    """
    if p50 not in _RANK:
        return "na"
    ranks = [_RANK[c] for c in (p17, p50, p83) if c in _RANK]
    span = max(ranks) - min(ranks)
    return ("robust", "likely", "contested")[span]


def score_horizon(assessor: HazardAssessor, indicators: Sequence[IndicatorResult]) -> HorizonScore:
    """Worst-indicator category at each percentile, and the agreement flag."""

    def worst_at(attr: str) -> ScoreLevel:
        return assessor.worst(
            [assessor.classify(ir.indicator_name, getattr(ir, attr)) for ir in indicators]
        )

    p17, p50, p83 = worst_at("p17"), worst_at("p50"), worst_at("p83")
    return HorizonScore(
        p17=p17,
        p50=p50,
        p83=p83,
        p5=worst_at("p5"),
        p95=worst_at("p95"),
        agreement=agreement_from_categories(p17, p50, p83),
    )
