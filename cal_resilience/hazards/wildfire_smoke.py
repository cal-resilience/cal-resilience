"""Wildfire Smoke hazard — STUB.

Indicators (from ``config/hazards.yaml``):
    * ``smoke_days`` — annual count of days with PM2.5 above 35 µg/m³

Primary data source: ``cal_adapt`` (derived smoke-day variable, or
LANDFIRE / EPA AirNow aggregates).

Ensemble propagation: **yes** — climate-driven. Use
``per_member_indicator`` and ``IndicatorResult.from_ensemble`` per
``docs/methods/ensemble_handling.md``.
"""

from __future__ import annotations

from typing import ClassVar

from cal_resilience.hazards._stub import StubHazard
from cal_resilience.hazards.registry import register


@register("wildfire_smoke")
class WildfireSmokeHazard(StubHazard):
    """LEED v5 Wildfire Smoke hazard — to be implemented."""

    required_sources: ClassVar[list[str]] = ["cal_adapt"]
