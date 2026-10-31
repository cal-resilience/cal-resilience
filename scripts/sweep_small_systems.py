#!/usr/bin/env python
"""Sweep the non-UWMP small water systems via the eAR (eAR/A4 expansion).

Enumerates the PWSIDs that exist in the SABL offline cache but do **not** file a
UWMP (~4,467), runs `resolve_shares` over each — which, on a UWMP miss, falls back
to `derive_shares` reading the bulk eAR cache — and writes:

  * <working>/small_system_draft.yaml    — review-ready B2 entries (groundwater
    sources carry the generic `groundwater` label, to be B118-enriched next)
  * <working>/small_system_coverage.csv  — per-PWSID dominant category

    conda run -n cal-resilience python scripts/sweep_small_systems.py

Requires the SABL + eAR offline caches (scripts/prefetch_swrcb_sabl.py,
prefetch_swrcb_ear.py). Read-only against the network when both caches exist.
"""

from __future__ import annotations

import argparse
import collections
import csv
from pathlib import Path

import yaml

from cal_resilience.data_sources import get_source, load_builtin_data_sources
from cal_resilience.water_supply.share_resolution import resolve_shares

WORKING = Path("../working")  # maintainer working dir (outside the repo, not tracked)


def _dominant(sources: list) -> str:
    by_kind: dict[str, float] = collections.defaultdict(float)
    for s in sources:
        modelled_surface = s.modelled and s.kind in ("surface", "wholesale->surface")
        key = "modelled_surface" if modelled_surface else s.kind
        by_kind[key] += s.share
    return max(by_kind, key=by_kind.get) if by_kind else "empty"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default=str(WORKING))
    args = p.parse_args()
    out = Path(args.out)

    import geopandas as gpd

    load_builtin_data_sources()
    sabl = gpd.read_parquet("data/interim/swrcb_sabl/sabl_polygons.geoparquet")
    sabl_pw = set(sabl["SABL_PWSID"].astype(str))
    # Human-readable system name from SABL (the eAR cache drops names).
    name_by_pw = dict(zip(sabl["SABL_PWSID"].astype(str), sabl["WATER_SYSTEM_NAME"], strict=False))
    uwmp = set(get_source("cnra_uwmp")._load_pwsid_org_map().keys())
    small = sorted(sabl_pw - uwmp)
    print(f"small systems (SABL - UWMP): {len(small)}", flush=True)

    draft: dict[str, dict] = {}
    cat: collections.Counter = collections.Counter()
    rows: list[dict] = []
    errors = 0
    for i, pw in enumerate(small, 1):
        try:
            d = resolve_shares(pw)  # UWMP miss -> derive_shares(eAR bulk cache)
        except Exception:
            errors += 1
            d = None
        if d is None or not d.sources:
            cat["no_ear_data"] += 1
            rows.append({"pwsid": pw, "dominant": "no_ear_data", "utility": ""})
            continue
        dom = _dominant(list(d.sources))
        cat[dom] += 1
        name = str(name_by_pw.get(pw) or d.utility_name or pw)
        rows.append({"pwsid": pw, "dominant": dom, "utility": name})
        draft[pw] = {
            "utility_name": name,
            "source_mix_caveat": (
                "eAR-derived small system (proposal eAR/A4): SWRCB eAR produced-water "
                "split + SGMA-B118; provisional, R3 #93."
            ),
            "sources": [
                {
                    "basin": s.basin,
                    "share": round(s.share, 4),
                    "modelled": s.modelled,
                    "kind": s.kind,
                }
                for s in d.sources
            ],
        }
        if i % 500 == 0:
            print(f"  {i}/{len(small)} ({errors} errors)", flush=True)

    (out / "small_system_draft.yaml").write_text(
        yaml.safe_dump(draft, sort_keys=True, allow_unicode=True)
    )
    with (out / "small_system_coverage.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["pwsid", "dominant", "utility"])
        w.writeheader()
        w.writerows(rows)

    print("\n==== SMALL-SYSTEM COVERAGE (dominant component) ====", flush=True)
    for k, v in cat.most_common():
        print(f"  {v:5d}  {k}", flush=True)
    print(f"\nerrors: {errors}; draft: {len(draft)} entries", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
