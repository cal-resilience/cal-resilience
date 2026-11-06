#!/usr/bin/env python
"""Hazard-zone shares per tract (proposal 0012 PR 7a; ``areas/overlay.py``).

    python scripts/tract_overlays.py <out_dir> --run-id tract-run-001
    python scripts/tract_overlays.py <out_dir> --county 067 --overlay fhsz

Writes ``tract_shares.csv`` into ``out_dir``: per tract, the share of its
residents and land in each class of CAL FIRE FHSZ, the CGS tsunami layer, the
FEMA NFHL (SFHA, zone D and FIRM panels), NOAA's ocean-connected extents at
0-10 ft (``areas/slr.py``) and the USGS 2018 NSHM PGA bands
(``areas/earthquake.py``). The earthquake overlay also writes
``tract_earthquake.csv``, the weighted 2%-in-50-years PGA per tract, from the
hazard curves at ``--nshm-curves``. Vector layers are read from their
``config/sources.yaml`` processed paths; ``--layer SOURCE_ID=PATH`` points one
elsewhere (a pinned snapshot, say). The NOAA rasters are read from
``--slr-dir``; their ``source_sha256`` hashes the sorted ``name sha256`` lines
of the files each source lists.
Run it before ``scripts/aggregate_tracts.py`` on the same ``out_dir`` and the
README lists it. Prints the residents in each class.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from cal_resilience.areas import earthquake
from cal_resilience.areas.census import BLOCKS_PATH, load_blocks
from cal_resilience.areas.overlay import OVERLAYS, overlay_shares
from cal_resilience.areas.slr import DEFAULT_LAYER_DIR, SLR, slr_shares
from cal_resilience.areas.writers import Stamp, framework_commit, write_earthquake, write_shares

SOURCES_YAML = Path("config/sources.yaml")
EARTHQUAKE_ID = "nshm_pga"
ALL_OVERLAYS = sorted([*OVERLAYS, SLR.overlay_id, EARTHQUAKE_ID])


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


def raster_sha256(source_id: str, layer_dir: Path, sources_yaml: Path = SOURCES_YAML) -> str:
    """One hash for a many-file source: sha256 of its sorted ``name sha256`` lines."""
    import yaml

    reg = yaml.safe_load(sources_yaml.read_text())["sources"]
    names = sorted(Path(f["target"]).name for f in reg[source_id]["download"]["files"])
    lines = "".join(f"{n} {_sha256(Path(layer_dir) / n)}\n" for n in names)
    return hashlib.sha256(lines.encode()).hexdigest()


def _print_residents(oid: str, shares, blocks) -> None:
    pop = blocks.groupby("tract_geoid").POP20.sum()
    residents = (shares.pop_share * shares.tract_geoid.map(pop)).groupby(shares["class"]).sum()
    print(
        f"{oid}: {shares.tract_geoid.nunique()} tracts; "
        f"residents {residents.round().astype(int).to_dict()}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--overlay", choices=ALL_OVERLAYS, action="append")
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067")
    ap.add_argument("--blocks", type=Path, default=BLOCKS_PATH)
    ap.add_argument("--layer", action="append", default=[], metavar="SOURCE_ID=PATH")
    ap.add_argument("--slr-dir", type=Path, default=DEFAULT_LAYER_DIR)
    ap.add_argument("--nshm-curves", type=Path, default=earthquake.CURVES_PATH)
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
    frames, sources, eq_values = [], {}, None
    for oid in args.overlay or ALL_OVERLAYS:
        if oid == EARTHQUAKE_ID:
            from cal_resilience.config import load_config

            band = load_config().thresholds.thresholds["earthquake"]["pga_2pct_50yr"]
            bands = (band["medium_lower_bound"], band["high_lower_bound"])
            s, eq_values = earthquake.earthquake_tracts(blocks, args.nshm_curves, bands)
            sources[oid] = _sha256(args.nshm_curves)
            _print_residents(oid, s, blocks)
            print(f"{oid}: pgauh_g {eq_values.pgauh_g.describe().round(3).to_dict()}")
            frames.append(s)
            continue
        if oid == SLR.overlay_id:
            s = slr_shares(blocks, args.slr_dir)
            sources[oid] = ";".join(
                f"{sid}:{raster_sha256(sid, args.slr_dir)}" for sid in SLR.source_ids
            )
            _print_residents(oid, s, blocks)
            frames.append(s)
            continue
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
        _print_residents(oid, s, blocks)

    stamp = Stamp(run_id=args.run_id, framework_commit=framework_commit(), inputs=sources)
    path = write_shares(args.out_dir, pd.concat(frames, ignore_index=True), stamp, sources)
    print(f"wrote {path}")
    if eq_values is not None:
        path = write_earthquake(args.out_dir, eq_values, stamp, sources[EARTHQUAKE_ID])
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
