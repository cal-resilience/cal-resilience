#!/usr/bin/env python
"""Build the tract-surface geography: LOCA2 cells and block / tract weights.

PR 1 of proposal 0012 (``docs/methods/tract_surface.md`` section 3). Reads the
2020 tract and block layers (``scripts/acquire_data.py census_tracts_2020`` and
``census_blocks_2020``) and writes, under ``data/interim/tract_surface/``:

* ``cells.parquet``: every LOCA2 cell holding California land (lat/lon boxes);
* ``weights_block_cell.parquet``: each land block's share of each cell;
* ``weights_tract_cell.parquet``: population and land weights per tract and cell.

It fails loudly if the weights do not reconcile: the block population must sum
to California's 2020 count, block land must sum to tract land, and weights must
sum to 1 per tract.

    python scripts/build_tract_weights.py
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np

from cal_resilience.areas.census import CA_POP_2020, load_blocks, load_tracts
from cal_resilience.areas.grid import cell_polygons
from cal_resilience.areas.weights import block_cell_weights, tract_cell_weights

OUT_DIR = Path("data/interim/tract_surface")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    ap.add_argument("--county", help="limit to one county FIPS (e.g. 067 Sacramento) for a quick run")
    args = ap.parse_args()

    t0 = time.time()
    tracts = load_tracts()
    blocks = load_blocks(columns=["GEOID20", "tract_geoid", "COUNTYFP20", "POP20", "ALAND20", "geometry"])
    if args.county:
        tracts = tracts[tracts["COUNTYFP"] == args.county]
        blocks = blocks[blocks["COUNTYFP20"] == args.county]
    print(f"loaded {len(tracts):,} tracts, {len(blocks):,} blocks with land or residents ({time.time() - t0:.0f}s)")

    bc = block_cell_weights(blocks)
    print(f"block x cell rows: {len(bc):,} ({time.time() - t0:.0f}s)")
    tc = tract_cell_weights(bc)
    cells = cell_polygons(
        map(tuple, tc[["cell_i", "cell_j"]].drop_duplicates().to_numpy()), crs=str(blocks.crs)
    )

    # --- reconcile ---------------------------------------------------------
    problems: list[str] = []
    pop = bc["pop"].sum()
    want_pop = CA_POP_2020 if not args.county else blocks["POP20"].sum()
    if abs(pop - want_pop) > 0.5:
        problems.append(f"population {pop:,.1f} != {want_pop:,}")
    land = bc["land_m2"].sum()
    tract_land = tracts.loc[tracts["ALAND"] > 0, "ALAND"].sum()
    if abs(land - tract_land) / tract_land > 1e-9:
        problems.append(f"block land {land:,.0f} m2 != tract ALAND {tract_land:,.0f}")
    per_block = bc.groupby("GEOID20")["frac"].sum()
    if not np.allclose(per_block, 1.0, atol=1e-9):
        problems.append(f"block fractions off 1 by up to {abs(per_block - 1).max():.2e}")
    s_area = tc.groupby("tract_geoid")["area_weight"].sum(min_count=1).dropna()
    s_pop = tc.groupby("tract_geoid")["pop_weight"].sum(min_count=1).dropna()
    if not (np.allclose(s_area, 1.0, atol=1e-9) and np.allclose(s_pop, 1.0, atol=1e-9)):
        problems.append("tract weights do not sum to 1")
    missing = set(tracts.loc[tracts["ALAND"] > 0, "GEOID"]) - set(tc["tract_geoid"])
    if missing:
        problems.append(f"{len(missing)} land tracts have no weights, e.g. {sorted(missing)[:3]}")

    n_cells = tc.groupby("tract_geoid").size()
    no_pop = (tc.groupby("tract_geoid")["pop"].sum() == 0).sum()
    print(f"population {pop:,.0f}  | land {land / 1e6:,.0f} km2  | LOCA2 cells holding land: {len(cells):,}")
    print(
        f"cells per tract: median {int(n_cells.median())}, p90 {int(n_cells.quantile(0.9))}, "
        f"max {int(n_cells.max())}; single-cell tracts {int((n_cells == 1).sum()):,}"
    )
    print(
        f"tracts without residents (area weights only): {int(no_pop)}; "
        f"water-only tracts (no land, no weights): {int((tracts['ALAND'] == 0).sum())}"
    )
    if problems:
        print("RECONCILIATION FAILED:\n  " + "\n  ".join(problems))
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    cells.to_parquet(args.out_dir / "cells.parquet", index=False)
    bc.to_parquet(args.out_dir / "weights_block_cell.parquet", index=False)
    tc.to_parquet(args.out_dir / "weights_tract_cell.parquet", index=False)
    print(f"wrote {args.out_dir}/{{cells,weights_block_cell,weights_tract_cell}}.parquet "
          f"({time.time() - t0:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
