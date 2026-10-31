#!/usr/bin/env python3
"""Top-N facility ranking + county roll-up from a run-007b summary CSV.

Builds the executive-view artefacts that the per-(facility, hazard) CSV
cannot answer on its own:

* A composite risk score per facility (sum of LEED-bucket weights across
  every hazard the framework scored).
* A top-N table ranked by that composite, with the per-hazard bucket
  printed so a reader can see which hazards drove the rank.
* A county roll-up: average composite, count of facilities, count of
  facilities with >=1 high-risk hazard.

The composite weighting (low=0, medium=1, high=3) is intentional and
matches Arup's reporting convention for Class 1 portfolio screening:
medium is informative, high is decision-driving. Edit ``BUCKET_WEIGHT``
to override.

Usage:

    python scripts/portfolio_top_n.py \\
        --input  data/processed/full_portfolio_run_007b_no_drought_v0_1.csv \\
        --top-n  20 \\
        --output data/processed/full_portfolio_run_007b_top_n.csv

Outputs three files at the same stem as ``--output``:

    *.csv           top-N facilities table
    *_county.csv    county roll-up
    *.md            human-readable summary (markdown)
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("portfolio_top_n")

BUCKET_WEIGHT: dict[str, int] = {"low": 0, "medium": 1, "high": 3}


def _bucket_weight(value: object) -> int:
    if not isinstance(value, str):
        return 0
    return BUCKET_WEIGHT.get(value.strip().lower(), 0)


def build_top_n(df: pd.DataFrame, top_n: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = df.copy()
    df["weight"] = df["service_life"].map(_bucket_weight)
    df["is_high"] = df["service_life"].str.lower() == "high"

    facility_keys = ["bldg_id", "bldg_name", "county", "property_type"]
    per_facility = (
        df.groupby(facility_keys)
        .agg(
            composite=("weight", "sum"),
            n_high=("is_high", "sum"),
            n_hazards=("hazard_id", "nunique"),
        )
        .reset_index()
    )
    # Pivot each hazard's service_life bucket onto its own column so the
    # top-N table is "facility × hazard buckets" rather than rows-per-hazard.
    pivot = df.pivot_table(
        index=facility_keys,
        columns="hazard_id",
        values="service_life",
        aggfunc="first",
    ).reset_index()
    merged = per_facility.merge(pivot, on=facility_keys)
    merged = merged.sort_values(
        ["composite", "n_high", "bldg_id"], ascending=[False, False, True]
    ).reset_index(drop=True)
    top = merged.head(top_n)

    by_county = (
        merged.groupby("county")
        .agg(
            n_facilities=("bldg_id", "nunique"),
            mean_composite=("composite", "mean"),
            max_composite=("composite", "max"),
            n_with_any_high=("n_high", lambda s: int((s > 0).sum())),
        )
        .reset_index()
        .sort_values("mean_composite", ascending=False)
        .reset_index(drop=True)
    )
    return top, by_county


def render_markdown(
    top: pd.DataFrame,
    by_county: pd.DataFrame,
    hazards: list[str],
    *,
    source_csv: Path,
    top_n: int,
) -> str:
    lines: list[str] = []
    lines.append(f"# Portfolio top-{top_n} composite risk")
    lines.append("")
    lines.append(f"Source: `{source_csv}`")
    lines.append("")
    lines.append(
        "Composite = sum across all scored hazards of "
        f"`{BUCKET_WEIGHT}`-weighted service-life buckets. "
        "Higher = more hazards rated high/medium at end-of-service-life."
    )
    lines.append("")
    lines.append(f"## Top {top_n} facilities")
    lines.append("")
    cols = ["bldg_id", "bldg_name", "county", "composite", "n_high", *hazards]
    cols = [c for c in cols if c in top.columns]
    lines.append("| " + " | ".join(cols) + " |")
    lines.append("|" + "|".join("---" for _ in cols) + "|")
    for _, r in top.iterrows():
        lines.append("| " + " | ".join(str(r[c]) for c in cols) + " |")
    lines.append("")
    lines.append("## County roll-up (sorted by mean composite)")
    lines.append("")
    cc = ["county", "n_facilities", "n_with_any_high", "mean_composite", "max_composite"]
    lines.append("| " + " | ".join(cc) + " |")
    lines.append("|" + "|".join("---" for _ in cc) + "|")
    for _, r in by_county.iterrows():
        lines.append(
            f"| {r['county']} | {int(r['n_facilities'])} | {int(r['n_with_any_high'])} | "
            f"{r['mean_composite']:.2f} | {int(r['max_composite'])} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True, help="Run-007b summary CSV")
    p.add_argument("--top-n", type=int, default=20)
    p.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Top-N CSV; companion files share the stem (*_county.csv, *.md)",
    )
    args = p.parse_args()

    df = pd.read_csv(args.input)
    hazards = sorted(df["hazard_id"].unique().tolist())
    log.info("loaded %d rows, %d hazards, %d facilities", len(df), len(hazards), df["bldg_id"].nunique())

    top, by_county = build_top_n(df, args.top_n)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    top.to_csv(args.output, index=False)
    county_path = args.output.with_name(args.output.stem + "_county.csv")
    by_county.to_csv(county_path, index=False)
    md_path = args.output.with_suffix(".md")
    md_path.write_text(render_markdown(top, by_county, hazards, source_csv=args.input, top_n=args.top_n))

    log.info("wrote %s", args.output)
    log.info("wrote %s", county_path)
    log.info("wrote %s", md_path)


if __name__ == "__main__":
    main()
