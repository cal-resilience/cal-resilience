"""Shared scaffolding for hazard stub modules.

A stub module is a placeholder for a hazard whose ``assess`` method hasn't
been implemented yet. It registers itself with the hazard registry so the
pipeline can enumerate it, but :meth:`HazardAssessor.assess` raises
``NotImplementedError`` to make the unfinished state loud and obvious.

Student collaborators should pick a stub, rename the class, copy the
extreme-heat reference pattern, and delete the ``StubHazard`` import line.

**Ensemble propagation (v0.1).** Every new climate-driven hazard must
follow the ensemble convention in ``docs/methods/ensemble_handling.md``:

1. Call ``per_member_indicator(da)`` on climakitae output so the
   ``simulation`` dimension is preserved, not averaged away.
2. Compute one value per GCM for each indicator.
3. Build ``IndicatorResult`` instances with the
   ``IndicatorResult.from_ensemble(...)`` classmethod so p17, p50, p83
   and the derived summary fields are populated automatically.
4. Populate the per-percentile category fields on ``HazardResult``
   (``current_score_p17``, ``_p83``, service-life equivalents) and the
   ``ensemble_agreement`` dict per horizon using
   ``_scoring.agreement_from_categories`` (or ``score_horizon``).

Categorical point-in-polygon hazards (FHSZ, FEMA flood zone, CGS
tsunami) do not have an ensemble dimension; they skip steps 1-3 and
leave the new fields at their defaults (``None`` / ``"na"``).
"""

from __future__ import annotations

from typing import ClassVar

from cal_resilience.config import HorizonDefinition
from cal_resilience.hazards.base import HazardAssessor, HazardResult
from cal_resilience.portfolio.detail import FacilityDetail
from cal_resilience.portfolio.schema import Facility


class StubHazard(HazardAssessor):
    """Base class for not-yet-implemented hazards.

    Subclasses set :attr:`hazard_id` via the ``@register(...)`` decorator
    and :attr:`required_sources` as a ClassVar list. They inherit the
    NotImplementedError behaviour until somebody fills in :meth:`assess`.
    """

    required_sources: ClassVar[list[str]] = []

    def assess(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        raise NotImplementedError(
            f"{type(self).__name__} has not been implemented yet. "
            f"See cal_resilience/hazards/extreme_heat.py for the reference "
            f"pattern (including ensemble propagation per "
            f"docs/methods/ensemble_handling.md) and docs/contributing.md "
            f"for the PR checklist."
        )
