"""Derive B2 allocation shares for ``water_supply_sources.yaml`` from the eAR.

Sub-sprint A1 of proposal 0008 (#108). Turns a PWSID's SWRCB eAR produced-water
source split (`SwrcbEarSource.source_mix`) into the provenance-tagged
`sources[].share` rows the B2 water-supply hazard consumes — replacing
hand-estimated pilot shares with measured, auditable, re-derivable ones.

The derivation resolves each eAR source *category* to a B2 source with a
`modelled` flag:

- **surface_water** → `modelled: true`, attached to a Noah-MP basin. The basin
  identity comes from a resolver (A3 / USGS NLDI, #110) or a caller-supplied
  GageID; unresolved surface supply is flagged, not silently modelled.
- **groundwater** → `modelled: false` in v0.3.x (a `kind: groundwater` flag);
  the SGMA branch scores it in v0.4 (R8 #105).
- **purchased** → ambiguous (import vs modellable intra-utility wholesale). A
  UWMP resolver (A2 / `cnra_uwmp`, #109) disambiguates it; until then it is
  `modelled: false` and flagged as needing UWMP tracing.
- **recycled / non_potable** → `modelled: false` (local, drought-insensitive).

Shares are the eAR volume-weighted mean over a multi-year window (default the 5
most-recent eAR years) so a single drought outlier does not dominate; a
`share_range` (driest→wettest year) is recorded per source for R5
share-uncertainty propagation.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cal_resilience.data_sources._swrcb_ear import SwrcbEarSource

# Default derivation window: the 5 most-recent eAR years (2018-2022). Multi-year
# averaging is mandatory — LADWP's own surface share fell ~40%→~15% in the 2022
# drought as purchases rose, so a single year is a poor anchor.
DEFAULT_YEARS: tuple[int, ...] = (2018, 2019, 2020, 2021, 2022)

# eAR category → (B2 kind, modelled-by-default). Surface is the only category
# cal-resilience can model as a source basin today; purchased is resolved by A2.
_CATEGORY_KIND: dict[str, str] = {
    "surface_water": "surface",
    "groundwater": "groundwater",
    "purchased": "purchased",
    "recycled": "recycled",
    "non_potable": "non_potable",
}


@dataclass(frozen=True)
class DerivedSource:
    """One derived B2 source row."""

    basin: str
    share: float
    modelled: bool
    kind: str
    provenance: dict

    def as_yaml(self) -> dict:
        return {
            "basin": self.basin,
            "share": round(self.share, 4),
            "modelled": self.modelled,
            "provenance": self.provenance,
        }


@dataclass(frozen=True)
class DerivedShareSet:
    """The full derived source set for one PWSID."""

    pwsid: str
    utility_name: str
    sources: tuple[DerivedSource, ...]
    ear_years: tuple[int, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def modelled_fraction(self) -> float:
        return float(sum(s.share for s in self.sources if s.modelled))

    @property
    def unassessed_fraction(self) -> float:
        return float(sum(s.share for s in self.sources if not s.modelled))

    def as_yaml_entry(self) -> dict:
        """Render as a ``water_supply_sources.yaml`` entry (for human review)."""
        entry: dict = {
            "utility_name": self.utility_name,
            "sources": [s.as_yaml() for s in self.sources],
        }
        if self.notes:
            entry["derivation_notes"] = list(self.notes)
        return entry


def derive_shares(
    pwsid: str,
    *,
    utility_name: str | None = None,
    ear: SwrcbEarSource | None = None,
    years: tuple[int, ...] = DEFAULT_YEARS,
    surface_basin_resolver: Callable[[str], str | Sequence[str] | None] | None = None,
    uwmp_resolver: Callable[[str], dict | None] | None = None,
    derived_on: str | None = None,
) -> DerivedShareSet | None:
    """Derive provenance-tagged B2 shares for ``pwsid`` from the eAR.

    ``surface_basin_resolver`` maps a PWSID to its Noah-MP surface GageID (A3;
    unresolved → the surface source is flagged, not modelled). ``uwmp_resolver``
    disambiguates the ``purchased`` fraction (A2); absent → purchased stays
    unassessed with a tracing flag. Returns ``None`` if the system reported no
    produced water. ``derived_on`` overrides the stamp for reproducible tests.
    """
    if ear is None:
        from cal_resilience.data_sources import get_source, load_builtin_data_sources

        load_builtin_data_sources()  # idempotent; ensures swrcb_ear is registered
        ear = get_source("swrcb_ear")  # type: ignore[assignment]

    mix = ear.source_mix(pwsid, years=years)
    if mix is None:
        return None
    ranges = _category_ranges(ear, pwsid, years)
    stamp = derived_on or datetime.date.today().isoformat()
    year_span = f"{min(years)}-{max(years)}"

    sources: list[DerivedSource] = []
    notes: list[str] = []
    for category, share in sorted(mix.fractions.items(), key=lambda kv: -kv[1]):
        if share <= 0:
            continue
        kind = _CATEGORY_KIND.get(category, category)
        if category == "surface_water":
            gages = _surface_basins(surface_basin_resolver, pwsid)
            if len(gages) > 1:
                # Split the surface share equally across every curated gage --
                # the same rule the UWMP path applies to surface volume
                # (share_resolution.resolve_shares). Taking only the first gage
                # silently truncated multi-gage systems.
                lo, hi = ranges[category]
                for gage in gages:
                    sources.append(
                        DerivedSource(
                            basin=gage,
                            share=float(share) / len(gages),
                            modelled=True,
                            kind=kind,
                            provenance={
                                "derived_from": ["eAR:" + year_span, "NLDI/GageID"],
                                "method": (
                                    "eAR volume-weighted mean over available years; "
                                    f"surface split equally across {len(gages)} gages"
                                ),
                                "share_range": [
                                    round(lo / len(gages), 4),
                                    round(hi / len(gages), 4),
                                ],
                                "derived_on": stamp,
                                "confidence": "measured",
                            },
                        )
                    )
                continue
            single = gages[0] if gages else None

            def _single_gage(_p: str, _b: str | None = single) -> str | None:
                return _b

            basin, modelled, extra_from, confidence, note = _resolve_category(
                pwsid, category, _single_gage, uwmp_resolver
            )
        else:
            basin, modelled, extra_from, confidence, note = _resolve_category(
                pwsid, category, None, uwmp_resolver
            )
        if note:
            notes.append(note)
        provenance = {
            "derived_from": ["eAR:" + year_span, *extra_from],
            "method": "eAR volume-weighted mean over available years",
            "share_range": [round(ranges[category][0], 4), round(ranges[category][1], 4)],
            "derived_on": stamp,
            "confidence": confidence,
        }
        sources.append(
            DerivedSource(
                basin=basin, share=float(share), modelled=modelled, kind=kind, provenance=provenance
            )
        )

    return DerivedShareSet(
        pwsid=pwsid,
        utility_name=utility_name or pwsid,
        sources=tuple(sources),
        ear_years=tuple(years),
        notes=tuple(notes),
    )


def _surface_basins(
    resolver: Callable[[str], str | Sequence[str] | None] | None, pwsid: str
) -> list[str]:
    """Normalize a surface resolver's answer to a list of GageIDs (possibly empty).

    A resolver may return a single GageID or several (a multi-gage curated entry).
    """
    if resolver is None:
        return []
    got = resolver(pwsid)
    if not got:
        return []
    if isinstance(got, str):
        return [got]
    return [g for g in got if g]


def _resolve_category(
    pwsid: str,
    category: str,
    surface_basin_resolver: Callable[[str], str | None] | None,
    uwmp_resolver: Callable[[str], dict | None] | None,
) -> tuple[str, bool, list[str], str, str | None]:
    """Return (basin, modelled, extra_provenance, confidence, note) for a category."""
    if category == "surface_water":
        basin = surface_basin_resolver(pwsid) if surface_basin_resolver else None
        if basin:
            return basin, True, ["NLDI/GageID"], "measured", None
        return (
            "surface_unresolved",
            False,
            [],
            "measured",
            f"{pwsid}: surface fraction present but basin unresolved "
            f"(A3/NLDI pending #110) — left unassessed",
        )
    if category == "groundwater":
        return (
            "groundwater",
            False,
            [],
            "measured",
            f"{pwsid}: groundwater fraction present — flagged GW-dependent; "
            f"SGMA branch scores it in v0.4 (R8 #105)",
        )
    if category == "purchased":
        resolved = uwmp_resolver(pwsid) if uwmp_resolver else None
        if resolved:
            # A2 (#109) will return a structured split; not yet wired.
            return resolved["basin"], resolved["modelled"], ["UWMP"], "uwmp-inferred", None
        return (
            "purchased",
            False,
            [],
            "measured",
            f"{pwsid}: purchased fraction — UWMP tracing pending (A2 #109); may hide a "
            f"modellable wholesale source, kept unassessed for now",
        )
    # recycled / non_potable: local, drought-insensitive → not modelled.
    return category, False, [], "measured", None


def _category_ranges(
    ear: SwrcbEarSource, pwsid: str, years: tuple[int, ...]
) -> dict[str, tuple[float, float]]:
    """Per-category (min, max) fraction across the individual years — the
    drought→wet swing, recorded as ``share_range`` provenance (R5)."""
    per_year: dict[str, list[float]] = {}
    for year in years:
        mix = ear.source_mix(pwsid, years=year)
        if mix is None:
            continue
        for category, fraction in mix.fractions.items():
            per_year.setdefault(category, []).append(fraction)
    return {cat: (min(vals), max(vals)) for cat, vals in per_year.items() if vals}
