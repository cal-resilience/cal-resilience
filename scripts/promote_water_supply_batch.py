#!/usr/bin/env python
"""Promote a batch of resolved draft entries into config/water_supply_sources.yaml.

Filters an enriched draft (see build_water_supply_map.py + enrich_groundwater_
basins.py) to the entries that will actually SCORE, annotates each with a
provisional-derivation caveat, and merges them into the shipped config —
preserving any hand-curated entries already there.

Selection (``--select groundwater_primary``, the default): utilities with no
modelled surface basin, a groundwater source resolved to a real B118 number, and
groundwater as the largest single supply component (the plurality guard the
hazard also enforces at runtime). These are the groundwater-primary batch.

    conda run -n cal-resilience python scripts/promote_water_supply_batch.py \
        --draft working/statewide_draft.enriched.yaml \
        --config config/water_supply_sources.yaml --apply

Without --apply it prints the count + a sample and writes nothing (dry run).
"""

from __future__ import annotations

import argparse
import sys

import yaml

CAVEAT = (
    "Auto-derived from UWMP 2020 supply composition (CNRA Table 6-8) + the "
    "SGMA-B118 / Noah-MP crosswalk (proposal 0009); provisional, R3 #93."
)


def _configify(entry: dict) -> dict:
    """Make a draft entry loader-valid: normalize each source's ``kind`` to the
    canonical {surface, groundwater, import} the config loader accepts (the
    resolver emits derivation kinds like ``other`` / ``wholesale_unresolved`` /
    ``surface_unresolved`` that are all unassessable -> ``import``), and pin the
    largest share so the set sums to exactly 1.0 (the loader's tolerance is 1e-6,
    tighter than 4-decimal rounding drift)."""
    srcs = []
    for s in entry.get("sources", []):
        modelled = bool(s.get("modelled"))
        if modelled:
            kind = "surface"
        elif s.get("kind") == "groundwater":
            kind = "groundwater"
        else:
            kind = "import"  # imports + any unresolved surface/wholesale/other/recycled
        srcs.append(
            {
                "basin": s["basin"],
                "share": round(float(s["share"]), 4),
                "modelled": modelled,
                "kind": kind,
            }
        )
    srcs.sort(key=lambda s: -s["share"])
    if srcs:
        srcs[0]["share"] = round(1.0 - sum(s["share"] for s in srcs[1:]), 6)
    return {
        "utility_name": entry.get("utility_name", ""),
        "sources": srcs,
        "source_mix_caveat": entry.get("source_mix_caveat", CAVEAT),
    }


def _is_groundwater_primary(entry: dict) -> bool:
    srcs = entry.get("sources", [])
    if any(s.get("modelled") for s in srcs):
        return False  # has modelled surface -> not groundwater-primary
    gw = [s for s in srcs if s.get("kind") == "groundwater"]
    gw_frac = sum(s["share"] for s in gw)
    resolved = any(s["basin"] not in ("groundwater", "surface_unresolved") for s in gw)
    if not resolved or gw_frac <= 0:
        return False
    largest_other = max((s["share"] for s in srcs if s.get("kind") != "groundwater"), default=0.0)
    return gw_frac >= largest_other  # plurality guard


def _is_surface_primary(entry: dict) -> bool:
    """Surface B2 is the headline: a *modelled* surface GageID is the largest
    single supply component (proposal 0009, the surface analog of the
    groundwater-primary plurality guard)."""
    srcs = entry.get("sources", [])
    surf = [
        s for s in srcs if s.get("modelled") and s.get("kind") in ("surface", "wholesale->surface")
    ]
    surf_frac = sum(s["share"] for s in surf)
    if surf_frac <= 0:
        return False
    largest_other = max(
        (
            s["share"]
            for s in srcs
            if not (s.get("modelled") and s.get("kind") in ("surface", "wholesale->surface"))
        ),
        default=0.0,
    )
    return surf_frac >= largest_other


_SELECTORS = {
    "groundwater_primary": _is_groundwater_primary,
    "surface_primary": _is_surface_primary,
}


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--draft", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--select", default="groundwater_primary", choices=sorted(_SELECTORS))
    p.add_argument("--apply", action="store_true", help="Write the config (else dry run).")
    args = p.parse_args()

    with open(args.draft) as fh:
        draft = yaml.safe_load(fh) or {}
    with open(args.config) as fh:
        existing_text = fh.read()
    existing = yaml.safe_load(existing_text) or {}

    selector = _SELECTORS[args.select]
    selected = {pwsid: e for pwsid, e in draft.items() if selector(e)}
    # Never overwrite a hand-curated entry: only add PWSIDs not already present.
    new_entries: dict[str, dict] = {}
    for pwsid, e in sorted(selected.items()):
        if pwsid in existing:
            continue
        e = dict(e)
        e.setdefault("source_mix_caveat", CAVEAT)
        new_entries[pwsid] = _configify(e)

    print(
        f"selected {args.select}: {len(selected)}; already present: "
        f"{len(selected) - len(new_entries)}; new (to add): {len(new_entries)}",
        file=sys.stderr,
    )
    for pwsid in list(new_entries)[:6]:
        print(f"  + {pwsid}  {new_entries[pwsid]['utility_name']}", file=sys.stderr)

    if not args.apply:
        print("dry run — pass --apply to write", file=sys.stderr)
        return 0

    # Append as text so the file header + hand-curated entries stay verbatim
    # (a yaml round-trip would strip the schema-documenting comments).
    block = yaml.safe_dump(new_entries, sort_keys=True, allow_unicode=True)
    sep = "" if existing_text.endswith("\n") else "\n"
    with open(args.config, "a") as fh:
        fh.write(
            f"{sep}\n# --- Auto-promoted {args.select} batch "
            f"({len(new_entries)} utilities; provisional, R3 #93; see "
            f"scripts/promote_water_supply_batch.py) ---\n"
        )
        fh.write(block)
    print(f"appended {len(new_entries)} entries to {args.config}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
