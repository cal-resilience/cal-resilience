"""Resolve full B2 allocation shares by wiring A1 + A2 + a curated basin map.

Sub-sprint A5 of proposal 0008 (#112, R3 #93). The orchestration that turns the
per-source adapters into a finished ``water_supply_sources.yaml`` entry:

1. **UWMP (A2, primary):** ``CnraUwmpSource.supply_mix`` gives the utility's
   supply composition by volume with seller detail — surface / groundwater /
   import / wholesale. This is richer than eAR for the ~450 urban suppliers that
   file a UWMP (it names the source), so it anchors the resolution.
2. **Curated basin map (A3 stand-in):** ``config/water_supply_curated_basins.yaml``
   resolves a utility's surface fraction and its *wholesale* seller names to
   Noah-MP GageIDs — the human-reviewed crosswalk the NLDI site-number match
   cannot produce (A3 #110).
3. **eAR (A1, fallback):** for a PWSID not in the UWMP tables, fall back to
   :func:`share_derivation.derive_shares` (eAR volume split + the curated surface
   resolver).

Imports (Colorado / SWP / CVP), unmapped wholesale, groundwater, and recycled
supply stay ``modelled: false`` and become the surfaced ``unassessed_fraction``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import yaml

from cal_resilience.water_supply.share_derivation import (
    DerivedShareSet,
    DerivedSource,
    derive_shares,
)

DEFAULT_CURATED_PATH = Path("config/water_supply_curated_basins.yaml")


@dataclass(frozen=True)
class CuratedBasins:
    """The human-reviewed PWSID/seller -> Noah-MP GageID crosswalk."""

    surface: dict[str, list[str]]
    sellers: dict[str, str]  # lower-cased seller substring -> GageID

    @classmethod
    def load(cls, path: str | Path = DEFAULT_CURATED_PATH) -> CuratedBasins:
        with open(path) as fh:
            raw = yaml.safe_load(fh) or {}
        surface = {str(k): list(v) for k, v in (raw.get("surface_basins") or {}).items()}
        sellers = {str(k).lower(): str(v) for k, v in (raw.get("wholesale_sellers") or {}).items()}
        return cls(surface=surface, sellers=sellers)

    def surface_for(self, pwsid: str) -> list[str]:
        return list(self.surface.get(pwsid, []))

    def seller_basin(self, detail: str | None) -> str | None:
        if not detail:
            return None
        text = detail.lower()
        for substr, gage in self.sellers.items():
            if substr in text:
                return gage
        return None


def resolve_shares(
    pwsid: str,
    *,
    utility_name: str | None = None,
    ear=None,
    uwmp=None,
    curated: CuratedBasins | None = None,
    derived_on: str | None = None,
) -> DerivedShareSet | None:
    """Resolve a PWSID's full B2 source set (UWMP-primary, eAR fallback)."""
    if uwmp is None:
        from cal_resilience.data_sources import get_source, load_builtin_data_sources

        load_builtin_data_sources()
        uwmp = get_source("cnra_uwmp")
    if curated is None:
        curated = CuratedBasins.load()

    mix = uwmp.supply_mix(pwsid)
    if mix is None:
        # Not in the UWMP tables -> eAR-only fallback with the curated surface map.
        return derive_shares(
            pwsid,
            utility_name=utility_name,
            ear=ear,
            # Pass every curated gage; derive_shares splits the surface share
            # across them (previously only the first gage was passed).
            surface_basin_resolver=lambda p: curated.surface_for(p) or None,
            derived_on=derived_on,
        )

    total = mix.total_af
    if total <= 0:
        return None

    # Aggregate UWMP volume by resolved basin/label.
    agg: dict[str, float] = defaultdict(float)
    meta: dict[str, tuple[bool, str]] = {}  # label -> (modelled, kind)
    notes: list[str] = []

    for s in mix.sources:
        if s.classification == "surface":
            basins = curated.surface_for(pwsid)
            if basins:
                per = s.volume_af / len(basins)
                for b in basins:
                    agg[b] += per
                    meta[b] = (True, "surface")
            else:
                agg["surface_unresolved"] += s.volume_af
                meta["surface_unresolved"] = (False, "surface")
                notes.append(f"{pwsid}: surface supply present but no curated basin (add to map)")
        elif s.classification == "groundwater":
            agg["groundwater"] += s.volume_af
            meta["groundwater"] = (False, "groundwater")
        elif s.classification == "import":
            label = s.detail or "import"
            agg[label] += s.volume_af
            meta[label] = (False, "import")
        elif s.classification == "wholesale":
            # A UWMP quirk: recycled water sold to serve a specific area is
            # sometimes filed under "Purchased or Imported Water". Re-classify by
            # detail so it doesn't masquerade as an unmapped wholesale seller.
            if s.detail and "recycled" in s.detail.lower():
                agg["recycled"] += s.volume_af
                meta["recycled"] = (False, "recycled")
                continue
            gage = curated.seller_basin(s.detail)
            if gage:
                agg[gage] += s.volume_af
                meta[gage] = (True, "wholesale->surface")
            else:
                label = s.detail or "wholesale"
                agg[label] += s.volume_af
                meta[label] = (False, "wholesale_unresolved")
                notes.append(f"{pwsid}: wholesale seller {s.detail!r} unmapped (add to sellers)")
        else:
            agg[s.classification] += s.volume_af
            meta[s.classification] = (False, "other")

    stamp = derived_on or _today()
    sources: list[DerivedSource] = []
    for label, vol in sorted(agg.items(), key=lambda kv: -kv[1]):
        modelled, kind = meta[label]
        sources.append(
            DerivedSource(
                basin=label,
                share=vol / total,
                modelled=modelled,
                kind=kind,
                provenance={
                    "derived_from": ["UWMP:2020 Table 6-8", "curated_basins"],
                    "method": "UWMP supply composition; purchased disambiguated + basin-resolved",
                    "derived_on": stamp,
                    "confidence": "uwmp-inferred",
                },
            )
        )

    return DerivedShareSet(
        pwsid=pwsid,
        utility_name=utility_name or mix.utility_name or pwsid,
        sources=tuple(sources),
        ear_years=(),
        notes=tuple(notes),
    )


def _today() -> str:
    import datetime

    return datetime.date.today().isoformat()
