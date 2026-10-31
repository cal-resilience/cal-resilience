#!/usr/bin/env python
"""Per-cell indicators from a land store (proposal 0012 PRs 4a and 4b).

    python scripts/compute_cell_indicators.py <store_root> <out_root> --workers 24
    python scripts/compute_cell_indicators.py <store_root> <out_root> --cells-csv cells.csv
    python scripts/compute_cell_indicators.py <store_root> <out_root> --hazards extreme_heat drought

Reads ``<store_root>`` (``scripts/gather_loca2_land.py``) and writes
``<out_root>/cell_indicators.zarr`` for every Pattern A hazard (or those named).
Re-running resumes: finished 128-cell blocks are skipped. ``--summary`` also
prints the per-cell category counts per hazard. ``--timing`` prints seconds per
cell per hazard and the peak RSS per worker, and extrapolates the wall clock to
``--statewide-cells`` cells (default 43,490) at ``--workers``.
"""

from __future__ import annotations

import argparse
import collections
import json
import logging
import sys
from pathlib import Path

import pandas as pd

from cal_resilience import load_config
from cal_resilience.gridded.engine import HAZARDS, cell_results, run_engine, timing
from cal_resilience.gridded.store import LandStore


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("store_root", type=Path)
    ap.add_argument("out_root", type=Path)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument(
        "--cells-csv", help="cell_i,cell_j to compute (default: every cell in the store)"
    )
    ap.add_argument("--hazards", nargs="+", choices=HAZARDS, default=list(HAZARDS))
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--timing", action="store_true")
    ap.add_argument("--statewide-cells", type=int, default=43_490)
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(message)s")

    cfg = load_config()
    horizons = cfg.default_horizon_specs()
    store = LandStore.open(args.store_root)
    cells = None
    if args.cells_csv:
        want = pd.read_csv(args.cells_csv)[["cell_i", "cell_j"]]
        cells = store.cells.merge(want, on=["cell_i", "cell_j"]).cell_idx.to_numpy()
    print(
        json.dumps(
            run_engine(
                args.store_root,
                args.out_root,
                horizons,
                cells=cells,
                hazards=args.hazards,
                workers=args.workers,
                cfg=cfg,
            )
        )
    )
    if args.summary:
        idx = store.cells.cell_idx.to_numpy() if cells is None else cells
        for hazard in args.hazards:
            res = cell_results(args.out_root, store, cfg, horizons, idx, hazard)
            print(hazard)
            print("  current:", dict(collections.Counter(r.current_score for r in res)))
            print("  service life:", dict(collections.Counter(r.service_life_score for r in res)))
    if args.timing:
        t = timing(args.out_root)
        per_cell = sum(t["seconds_per_cell"].values())
        hours = per_cell * args.statewide_cells / max(args.workers, 1) / 3600
        print(json.dumps(t, indent=2))
        print(
            f"{per_cell:.2f} s per cell (one worker) -> {hours:.1f} h for "
            f"{args.statewide_cells:,} cells at {args.workers} worker(s)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
