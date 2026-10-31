#!/usr/bin/env python
"""Enrich a water-supply draft's groundwater sources with DWR B118 basin numbers.

The combined resolver (``resolve_shares``) aggregates a utility's groundwater
supply into a single source with the generic ``basin: groundwater`` label. That
label does not resolve to an SGMA sustainability band, so a groundwater-primary
utility would degrade. This script fills in the real Bulletin 118 basin number by
resolving each utility's SABL service-area **centroid** (an interior point, by
PWSID identity -> memo-safe) and looking up the DWR SGMA basin at that point.

    conda run -n cal-resilience python scripts/enrich_groundwater_basins.py \
        --in  working/statewide_draft.yaml \
        --out working/statewide_draft.enriched.yaml \
        --report working/groundwater_enrichment_report.csv

A groundwater source whose centroid falls outside all B118 basins (a surface /
hard-rock utility mis-aggregated as groundwater, or a genuinely un-delineated
area) is left as ``groundwater`` and reported ``no_b118_basin`` — it degrades
cleanly rather than inventing a basin. A human reviews the report before any
enriched entry is promoted into ``config/water_supply_sources.yaml``.
"""

from __future__ import annotations

import argparse
import csv
import sys

import yaml

from cal_resilience.data_sources import get_source, load_builtin_data_sources


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--in", dest="inp", required=True, help="Draft YAML to enrich.")
    p.add_argument("--out", required=True, help="Enriched YAML output path.")
    p.add_argument("--report", required=True, help="Per-utility enrichment report CSV.")
    p.add_argument(
        "--max-distance-m",
        type=float,
        default=0.0,
        help="OFF by default. When > 0, a centroid that falls outside every B118 "
        "basin falls back to the NEAREST basin within this many metres, reported "
        "as status 'nearest_b118' with the distance. This is a CURATION AID "
        "REQUIRING PER-ROW REVIEW, not an automatic resolution: a SABL centroid "
        "can sit just outside its own basin as an artefact (Cal Poly Pomona is "
        "29 m from San Gabriel Valley), but past ~2 km the misses stop being "
        "artefacts and become real hard-rock systems next to an alluvial basin "
        "they do not pump. 2000 is the reviewed default in #279; 5000 buys ~600 "
        "more facilities at materially higher risk of a wrong band.",
    )
    args = p.parse_args()

    load_builtin_data_sources()
    sabl = get_source("swrcb_sabl")
    sgma = get_source("dwr_sgma")

    with open(args.inp) as fh:
        draft = yaml.safe_load(fh) or {}

    rows = []
    resolved = no_centroid = no_basin = nearest = 0
    total_gw = 0
    for i, (pwsid, entry) in enumerate(sorted(draft.items()), 1):
        gw = [s for s in entry.get("sources", []) if s.get("kind") == "groundwater"]
        if not gw:
            continue
        total_gw += 1
        util = entry.get("utility_name", "")
        centroid = None
        try:
            centroid = sabl.centroid_for(pwsid)
        except Exception as exc:  # a live SABL miss must not sink the sweep
            rows.append([pwsid, util, "", "", "", "", "", f"sabl_error:{type(exc).__name__}"])
            continue
        if centroid is None:
            no_centroid += 1
            rows.append([pwsid, util, "", "", "", "", "", "no_sabl_centroid"])
            continue
        lat, lon = centroid
        basin = None
        try:
            basin = sgma.basin_at(lat, lon)
        except Exception as exc:
            rows.append([pwsid, util, lat, lon, "", "", "", f"sgma_error:{type(exc).__name__}"])
            continue
        if basin is None and args.max_distance_m > 0:
            # Nearest-basin fallback. Recorded with its distance and a DISTINCT
            # status so a reviewer can see exactly what was assumed; it must not
            # be indistinguishable from a clean point-in-polygon resolution.
            near = sgma.nearest_basin(lat, lon, args.max_distance_m)
            if near is not None:
                basin, distance_m = near
                for s_ in gw:
                    s_["basin"] = basin.basin_number
                nearest += 1
                rows.append(
                    [
                        pwsid,
                        util,
                        lat,
                        lon,
                        basin.basin_number,
                        basin.basin_name,
                        basin.priority,
                        f"nearest_b118:{distance_m:.0f}m",
                    ]
                )
                continue
        if basin is None:
            no_basin += 1
            rows.append([pwsid, util, lat, lon, "", "", "", "no_b118_basin"])
            continue
        # Rewrite the groundwater source(s) to carry the real B118 number.
        for s in gw:
            s["basin"] = basin.basin_number
        resolved += 1
        rows.append(
            [
                pwsid,
                util,
                lat,
                lon,
                basin.basin_number,
                basin.basin_name,
                basin.priority,
                "resolved",
            ]
        )
        if i % 50 == 0:
            print(f"  {i}/{len(draft)} scanned ({resolved} resolved)", file=sys.stderr, flush=True)

    with open(args.out, "w") as fh:
        yaml.safe_dump(draft, fh, sort_keys=True, allow_unicode=True)
    with open(args.report, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["pwsid", "utility", "lat", "lon", "b118", "basin_name", "priority", "status"])
        w.writerows(rows)

    print(
        f"\ngroundwater utilities: {total_gw}\n"
        f"  resolved to B118:  {resolved}\n"
        f"  nearest within {args.max_distance_m:.0f}m: {nearest}"
        f"{'  <-- REVIEW EACH BEFORE PROMOTING' if nearest else ''}\n"
        f"  no SABL centroid:  {no_centroid}\n"
        f"  no B118 basin:     {no_basin} (surface/hard-rock or undelineated -> left generic)\n"
        f"wrote {args.out} + {args.report}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
