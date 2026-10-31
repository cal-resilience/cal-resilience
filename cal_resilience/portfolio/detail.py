"""Tier 2 building-detail re-export.

The full :class:`FacilityDetail` model lives in
:mod:`cal_resilience.tier2.models` (the Tier 2 framework foundation
package). This module re-exports the symbol so existing hazard
signatures that import ``cal_resilience.portfolio.detail.FacilityDetail``
continue to work.

The hazard ``assess()`` signatures already accept ``detail:
FacilityDetail | None = None``; v0.2 will read from ``detail`` to
populate LEED workbook columns 5-7. See
``docs/architecture/tier_2_schema.md`` and
``docs/architecture/tier_2_implementation.md``.
"""

from __future__ import annotations

from cal_resilience.tier2.models import FacilityDetail

__all__ = ["FacilityDetail"]
