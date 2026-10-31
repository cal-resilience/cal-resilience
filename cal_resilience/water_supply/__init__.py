"""Water-supply share-derivation and analytics (proposal 0008, sub-sprint A)."""

from __future__ import annotations

from cal_resilience.water_supply.share_derivation import (
    DerivedShareSet,
    DerivedSource,
    derive_shares,
)
from cal_resilience.water_supply.share_resolution import CuratedBasins, resolve_shares

__all__ = [
    "CuratedBasins",
    "DerivedShareSet",
    "DerivedSource",
    "derive_shares",
    "resolve_shares",
]
