#!/usr/bin/env python
"""Write a small N-distinct-cell portfolio for running a diagnostic cheaply.

A diagnostic asks a question about the *method*, not about the portfolio, so it
does not need every facility -- it needs enough distinct LOCA2 cells to span the
climate. The Penman-Monteith comparison (#248) needs about 40. Statewide would
be 1,514 cells and roughly 104 GB of additional cache for the ASCE variables;
40 cells is about 3 GB and answers the same question.

Deduplicating on the cell is the point. Picking the first 40 *facilities* would
land several in the same cell -- a campus is many buildings at one address --
and quietly narrow the sample.

Usage::

    python scripts/make_diagnostic_subset.py --cells 40
    python scripts/make_diagnostic_subset.py --portfolio <in.parquet> -o <out.parquet> --cells 25

Exists because pasting the equivalent one-liner into a terminal kept failing:
indented blocks break on leading whitespace, and long lines wrap. A script in
the repo is pasteable in every terminal.
"""

from __future__ import annotations

import argparse
import pathlib
import sys


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--portfolio",
        type=pathlib.Path,
        default=pathlib.Path("data/interim/full_spi_statewide.parquet"),
        help="Source portfolio parquet.",
    )
    ap.add_argument(
        "-o",
        "--out",
        type=pathlib.Path,
        default=pathlib.Path("data/interim/pm_diagnostic_40.parquet"),
    )
    ap.add_argument("--cells", type=int, default=40, help="Distinct LOCA2 cells to keep.")
    ap.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Shuffle before selecting, for a geographically spread sample "
        "rather than the source file's order. Omit for deterministic head-of-file.",
    )
    args = ap.parse_args()

    import pandas as pd

    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    if not args.portfolio.exists():
        print(f"ERROR: {args.portfolio} not found.")
        print("       The statewide parquet is built by the runner at step 6.")
        return 2

    df = pd.read_parquet(args.portfolio).dropna(subset=["latitude", "longitude"])
    if args.seed is not None:
        df = df.sample(frac=1.0, random_state=args.seed)

    cells = [
        snap_to_loca2_cell(float(a), float(b))
        for a, b in zip(df.latitude, df.longitude, strict=True)
    ]
    subset = df.assign(_cell=cells).drop_duplicates("_cell").head(args.cells)
    n_distinct = subset["_cell"].nunique()
    subset = subset.drop(columns="_cell")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    subset.to_parquet(args.out)

    print(f"  source ............ {args.portfolio}  ({len(df):,} geocoded facilities)")
    print(f"  distinct cells .... {len(set(cells)):,} available")
    print(f"  written ........... {len(subset)} facilities / {n_distinct} distinct cells")
    print(f"  to ................ {args.out}")
    if n_distinct < args.cells:
        print(
            f"\n  NOTE: only {n_distinct} distinct cells available, fewer than the {args.cells} asked for."
        )
    print("\n  Next:")
    print(f"    python scripts/prefetch_cal_adapt.py --portfolio {args.out} \\")
    print("        --scope all --hazards drought --resume")
    print(
        f"    python scripts/diagnose_pm_vs_hargreaves.py --portfolio {args.out} --cells {args.cells}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
