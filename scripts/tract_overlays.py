#!/usr/bin/env python
"""Hazard-zone shares per tract (proposal 0012 PR 7a; ``areas/overlay.py``).

    python scripts/tract_overlays.py <out_dir> --run-id tract-run-001
    python scripts/tract_overlays.py <out_dir> --county 067 --overlay fhsz

Writes ``tract_shares.csv`` into ``out_dir``: per tract, the share of its
residents and land in each class of CAL FIRE FHSZ, the CGS tsunami layer and
the FEMA NFHL (SFHA, zone D and FIRM panels). Layers are read from their
``config/sources.yaml`` processed paths; ``--layer SOURCE_ID=PATH`` points one
elsewhere (a pinned snapshot, say).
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

SOURCES_YAML = Path("config/sources.yaml")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def layer_paths(sources_yaml: Path = SOURCES_YAML) -> dict[str, Path]:
    """``{source id: processed path}`` for every overlay source."""
    import yaml

    reg = yaml.safe_load(sources_yaml.read_text())["sources"]
    ids = {s for o in OVERLAYS.values() for s in o.source_ids}
    return {s: Path(reg[s]["download"]["processed"]["path"]) for s in sorted(ids)}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--overlay", choices=sorted(OVERLAYS), action="append")
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067")
    ap.add_argument("--blocks", type=Path, default=BLOCKS_PATH)
    ap.add_argument("--layer", action="append", default=[], metavar="SOURCE_ID=PATH")
    ap.add_argument("--run-id", default="local")
    args = ap.parse_args()

    import geopandas as gpd
    import pandas as pd

    paths = layer_paths()
    for item in args.layer:
        sid, path = item.split("=", 1)
        if sid not in paths:
            ap.error(f"--layer: unknown source {sid!r}; one of {sorted(paths)}")
        paths[sid] = Path(path)
    blocks = load_blocks(
        args.blocks, columns=["GEOID20", "tract_geoid", "POP20", "ALAND20", "geometry"]
    )
    if args.county:
        blocks = blocks[blocks.tract_geoid.str[2:5] == args.county.zfill(3)]
    frames, sources = [], {}
    for oid in args.overlay or sorted(OVERLAYS):
        overlay = OVERLAYS[oid]
        layers = {}
        for sid in overlay.source_ids:
            layer = gpd.read_parquet(paths[sid])
            if args.county:
                layer = layer[layer.intersects(blocks.to_crs(layer.crs).union_all().envelope)]
            layers[sid] = layer
        s = overlay_shares(blocks, layers, overlay)
        frames.append(s)
        # one source: its sha256; several: "source:sha256" joined by ";"
        shas = {sid: _sha256(paths[sid]) for sid in overlay.source_ids}
        sources[oid] = (
            next(iter(shas.values()))
            if len(shas) == 1
            else ";".join(f"{k}:{v}" for k, v in shas.items())
        )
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
