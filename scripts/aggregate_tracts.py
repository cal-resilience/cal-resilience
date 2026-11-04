#!/usr/bin/env python
"""The tract surface from the per-cell layer (proposal 0012 PR 5b).

    python scripts/aggregate_tracts.py <store_root> <layer_root> <out_dir> --county 067
    python scripts/aggregate_tracts.py <store_root> <layer_root> <out_dir> --hazard drought \\
        --run-id tract-run-001

Every Pattern A hazard by default (``--hazard`` to choose), both weightings
(population, the primary, and area). Writes into ``out_dir``
(``areas/writers.py``):

- ``tract_summary.csv``, ``tract_indicators.parquet``;
- ``tracts.parquet`` and one ``tracts_<hazard>.geojson`` per hazard;
- the per-cell layer (``cell_indicators.zarr``) and the tract-surface geography
  and weights, copied through unless ``--no-copy``;
- ``README_tract_surface.md``.

Prints, per hazard and weighting, the categories at the end-century horizon and
the number of tracts whose two weightings diverge.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

import pandas as pd

from cal_resilience import load_config
from cal_resilience.areas.aggregate import WEIGHTINGS, tract_hazard_results, tract_horizon_id
from cal_resilience.areas.writers import SUMMARY_FILE, Stamp, framework_commit, write_tract_surface
from cal_resilience.gridded.engine import HAZARDS
from cal_resilience.gridded.store import LandStore

DEFAULT_SURFACE = Path("data/interim/tract_surface")
DEFAULT_TRACTS = Path("data/interim/census_tracts_2020/tracts.geoparquet")


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("store_root", type=Path)
    ap.add_argument("layer_root", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--surface-dir", type=Path, default=DEFAULT_SURFACE)
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067")
    ap.add_argument("--hazard", choices=HAZARDS, action="append", help="repeatable; default all")
    ap.add_argument("--tracts-geo", type=Path, default=DEFAULT_TRACTS)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--doi")
    ap.add_argument("--no-copy", action="store_true", help="skip the per-cell layer and weights")
    args = ap.parse_args()

    import geopandas as gpd

    cfg = load_config()
    horizons = cfg.default_horizon_specs()
    store = LandStore.open(args.store_root)
    weights = pd.read_parquet(args.surface_dir / "weights_tract_cell.parquet")
    tracts = None
    if args.county:
        tracts = sorted(
            weights.tract_geoid[weights.tract_geoid.str[2:5] == args.county.zfill(3)].unique()
        )
    layer_meta = json.loads((args.layer_root / "layer.json").read_text())
    stamp = Stamp(
        run_id=args.run_id,
        framework_commit=framework_commit(),
        doi=args.doi,
        inputs={"store_manifest": layer_meta["store_manifest"], "params": layer_meta["params"]},
    )

    hazards = args.hazard or list(HAZARDS)
    results = {
        hz: {
            w: tract_hazard_results(
                args.layer_root,
                store,
                weights,
                cfg,
                horizons,
                hazard=hz,
                weighting=w,
                tracts=tracts,
            )
            for w in WEIGHTINGS
        }
        for hz in hazards
    }
    written = write_tract_surface(
        args.out_dir,
        results,
        horizons,
        cfg,
        stamp,
        tracts_geo=gpd.read_parquet(args.tracts_geo),
        weights=weights,
        surface_dir=None if args.no_copy else args.surface_dir,
        layer_root=None if args.no_copy else args.layer_root,
    )

    summary = pd.read_csv(written[SUMMARY_FILE], keep_default_na=False)
    end = tract_horizon_id(horizons[-1])
    for hz in hazards:
        s = summary[summary.hazard_id == hz]
        print(
            f"{hz}: {len(s)} tracts; {end} pop {dict(collections.Counter(s[end]))}, "
            f"area {dict(collections.Counter(s[f'{end}_area']))}; "
            f"weighting_divergence {int(s.weighting_divergence.sum())}"
        )
    print(f"wrote {len(written)} artifacts to {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
