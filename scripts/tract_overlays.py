#!/usr/bin/env python
"""Hazard-zone shares per tract (proposal 0012 PR 7a; ``areas/overlay.py``).

    python scripts/tract_overlays.py <out_dir> --run-id tract-run-001
    python scripts/tract_overlays.py <out_dir> --county 067 --overlay fhsz

Writes ``tract_shares.csv`` into ``out_dir``: per tract, the share of its
residents and land in each class of CAL FIRE FHSZ and the CGS tsunami layer.
Run it before ``scripts/aggregate_tracts.py`` on the same ``out_dir`` and the
README lists it. Prints the residents in each class.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from cal_resilience.areas.census import BLOCKS_PATH, load_blocks
from cal_resilience.areas.overlay import OVERLAYS, overlay_shares
from cal_resilience.areas.writers import Stamp, framework_commit, write_shares
from cal_resilience.data_sources.calfire_fhsz import DEFAULT_LAYER_PATH as FHSZ_PATH
from cal_resilience.data_sources.cgs_tsunami import DEFAULT_LAYER_PATH as TSUNAMI_PATH


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--overlay", choices=sorted(OVERLAYS), action="append")
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067")
    ap.add_argument("--blocks", type=Path, default=BLOCKS_PATH)
    ap.add_argument("--fhsz", type=Path, default=FHSZ_PATH)
    ap.add_argument("--tsunami", type=Path, default=TSUNAMI_PATH)
    ap.add_argument("--run-id", default="local")
    args = ap.parse_args()

    import geopandas as gpd
    import pandas as pd

    paths = {"fhsz": args.fhsz, "tsunami": args.tsunami}
    blocks = load_blocks(
        args.blocks, columns=["GEOID20", "tract_geoid", "POP20", "ALAND20", "geometry"]
    )
    if args.county:
        blocks = blocks[blocks.tract_geoid.str[2:5] == args.county.zfill(3)]
    frames, sources = [], {}
    for oid in args.overlay or sorted(OVERLAYS):
        layer = gpd.read_parquet(paths[oid])
        if args.county:
            layer = layer[layer.intersects(blocks.to_crs(layer.crs).union_all().envelope)]
        s = overlay_shares(blocks, layer, OVERLAYS[oid])
        frames.append(s)
        sources[oid] = _sha256(paths[oid])
        pop = blocks.groupby("tract_geoid").POP20.sum()
        residents = (s.pop_share * s.tract_geoid.map(pop)).groupby(s["class"]).sum()
        print(
            f"{oid}: {s.tract_geoid.nunique()} tracts; residents {residents.round().astype(int).to_dict()}"
        )

    stamp = Stamp(run_id=args.run_id, framework_commit=framework_commit(), inputs=sources)
    path = write_shares(args.out_dir, pd.concat(frames, ignore_index=True), stamp, sources)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
