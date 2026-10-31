#!/usr/bin/env python
"""Generate ``water_supply_sources.yaml`` entries by resolving PWSIDs (A5, #112).

Runs the combined resolver (UWMP composition + curated basin map, eAR fallback)
for one or more PWSIDs and prints review-ready YAML entries with provenance. A
human reviews the output — especially any ``surface_unresolved`` /
``wholesale_unresolved`` sources (add them to
``config/water_supply_curated_basins.yaml``) — before promoting entries into the
shipped ``config/water_supply_sources.yaml``.

    conda run -n cal-resilience python scripts/build_water_supply_map.py \
        --pwsid CA3810011 --name SFPUC --pwsid CA1910067 --name LADWP

``--min-share`` drops sub-threshold artifact sources from the emitted entry
(they still count toward the unassessed fraction narrative but clutter the map).
"""

from __future__ import annotations

import argparse
import sys

import yaml

from cal_resilience.water_supply.share_resolution import resolve_shares


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--pwsid", action="append", required=True, help="PWSID (repeatable).")
    p.add_argument("--name", action="append", default=[], help="Utility name per --pwsid.")
    p.add_argument("--min-share", type=float, default=0.005, help="Drop sources below this share.")
    args = p.parse_args()

    names = dict(zip(args.pwsid, args.name, strict=False))
    entries: dict[str, dict] = {}
    for pwsid in args.pwsid:
        d = resolve_shares(pwsid, utility_name=names.get(pwsid))
        if d is None:
            print(f"# {pwsid}: no UWMP/eAR supply record", file=sys.stderr)
            continue
        kept = [s for s in d.sources if s.share >= args.min_share]
        # Renormalise the kept sources so shares sum to 1.0 (loader invariant).
        total = sum(s.share for s in kept) or 1.0
        entry = {
            "utility_name": d.utility_name,
            "sources": [
                {
                    "basin": s.basin,
                    "share": round(s.share / total, 4),
                    "modelled": s.modelled,
                    "kind": s.kind,
                }
                for s in kept
            ],
        }
        if d.notes:
            entry["derivation_notes"] = list(d.notes)
        entries[pwsid] = entry
        print(
            f"# {pwsid} {d.utility_name}: modelled={d.modelled_fraction:.2f} "
            f"unassessed={d.unassessed_fraction:.2f}",
            file=sys.stderr,
        )

    print(yaml.safe_dump(entries, sort_keys=False, default_flow_style=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
