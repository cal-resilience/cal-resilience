#!/usr/bin/env python
"""Gather LOCA2-Hybrid land cells into a local store (proposal 0012 PR 3).

    # statewide, all five variables (EC2, us-west-2). Each worker holds one run
    # in memory, about 9-13 GB statewide: 8 workers ran out of memory on a 64 GB
    # machine, 3 fit (~65 min). Allow ~13 GB per worker.
    python scripts/gather_loca2_land.py /mnt/nvme/land_store --workers 3

    # one county (Sacramento) or one variable, for a slice
    python scripts/gather_loca2_land.py /mnt/nvme/sac --county 067 --variables tasmax

    # local development: a store from the facility cell cache, no S3
    python scripts/gather_loca2_land.py data/interim/land_store_cache --from-cache data/interim/cal_adapt_cache

Re-running resumes: runs with a receipt under ``<root>/_done/`` are skipped.
Cells come from PR 1's ``cells.parquet``; ``--county`` keeps the cells of that
county's tracts (``weights_tract_cell.parquet``), and ``--cells-file`` takes any
table with ``cell_i`` and ``cell_j``.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import pandas as pd

from cal_resilience.data_sources._cal_adapt_zarr import DEFAULT_CAE_ZARR_CSV_URL

DEFAULT_CELLS = Path("data/interim/tract_surface/cells.parquet")
DEFAULT_WEIGHTS = Path("data/interim/tract_surface/weights_tract_cell.parquet")
#: Penman-Monteith is out of scope (proposal 0012, D5): rsds and hursmax are not gathered.
DEFAULT_VARIABLES = ("tasmax", "tasmin", "pr", "wspeed", "hursmin")


def select_cells(args: argparse.Namespace) -> pd.DataFrame:
    cells = pd.read_parquet(args.cells, columns=["cell_i", "cell_j"])
    if args.county:
        w = pd.read_parquet(args.weights, columns=["tract_geoid", "cell_i", "cell_j"])
        keep = w[w.tract_geoid.str[2:5] == args.county.zfill(3)][
            ["cell_i", "cell_j"]
        ].drop_duplicates()
        if keep.empty:
            raise SystemExit(f"no tracts for county {args.county}")
        cells = cells.merge(keep, on=["cell_i", "cell_j"])
    if args.cells_file:
        f = Path(args.cells_file)
        extra = pd.read_parquet(f) if f.suffix == ".parquet" else pd.read_csv(f)
        cells = cells.merge(extra[["cell_i", "cell_j"]].drop_duplicates(), on=["cell_i", "cell_j"])
    return cells


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("root", type=Path)
    ap.add_argument("--cells", type=Path, default=DEFAULT_CELLS)
    ap.add_argument("--weights", type=Path, default=DEFAULT_WEIGHTS)
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067 (Sacramento)")
    ap.add_argument("--cells-file")
    ap.add_argument("--variables", nargs="+", default=list(DEFAULT_VARIABLES))
    ap.add_argument("--experiments", nargs="+", default=["historical", "ssp370"])
    ap.add_argument("--catalog", default=DEFAULT_CAE_ZARR_CSV_URL)
    ap.add_argument(
        "--workers",
        type=int,
        default=8,
        help="parallel runs (default 8, sized for a county). Each holds one run in memory: "
        "statewide about 9-13 GB per worker, so use about RAM / 13 GB.",
    )
    ap.add_argument(
        "--from-cache", type=Path, help="build from the facility cell cache instead of S3"
    )
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(message)s")

    cells = select_cells(args)
    print(f"{len(cells):,} cells -> {args.root}", flush=True)
    if args.from_cache:
        from cal_resilience.gridded.cache_store import build_store_from_cell_cache

        store = build_store_from_cell_cache(
            args.from_cache,
            cells,
            args.root,
            variables=args.variables,
            experiments=args.experiments,
        )
        print(json.dumps(store.manifest["arrays"], indent=1)[:2000])
        return 0

    from cal_resilience.gridded.gather import gather

    summary = gather(
        args.root,
        cells,
        catalog_source=args.catalog,
        variables=args.variables,
        experiments=args.experiments,
        workers=args.workers,
    )
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
