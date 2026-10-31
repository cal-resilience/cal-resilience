#!/usr/bin/env python
"""Analyse a drought cutoff sweep: distributions, candidate bands, PET methods.

Reads the ``*_indicators.csv`` of each rung written by
``scripts/run_cutoff_sweep_ec2.sh`` (one statewide assessment per SPEI cutoff)
and reports, per cutoff:

1. the facility distribution of the SPEI-12 drought fraction (ensemble median,
   the value the category is taken from) at each horizon;
2. the band pairs (medium / high lower bounds) that keep the 1961-1990
   baseline 100% ``low`` -- the criterion the framework has used since run 013
   (``docs/methods/drought_spei.md``) -- ranked by how much they spread BOTH
   future horizons, measured as ranking information (Shannon entropy of the
   low / medium / high shares, in bits; 1.58 is an even three-way split);
3. the Penman-Monteith companion against Hargreaves at the same cutoff: its
   distribution, its shares under the best Hargreaves pair, and the Spearman
   rank correlation of the two medians across facilities (the M1 question).

It decides nothing. The bands are a fitting criterion, chosen by the
maintainer from this report and recorded in the methods memo (#383).

    python scripts/analyze_drought_sweep.py reports/sweep_c383/*_indicators.csv \\
        --out docs/validation/drought_sweep_c383.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SPEI = "spei_drought_fraction_12mo"
SPEI_PM = "spei_pm_drought_fraction_12mo"
HORIZONS = ("baseline", "mid_century", "end_century")
GRID = np.round(np.arange(0.02, 0.96, 0.01), 2)


def load_rung(path: Path) -> tuple[float, pd.DataFrame]:
    """One rung's drought medians, and the cutoff it was computed at.

    The cutoff is read from the rows' own provenance, not the file name: a
    sweep whose rungs silently shared one cutoff must not be analysed as five.
    """
    cols = ["bldg_id", "hazard_id", "indicator_name", "horizon_id", "p50", "source_metadata"]
    parts, cutoff = [], None
    for chunk in pd.read_csv(path, usecols=cols, chunksize=500_000, low_memory=False):
        chunk = chunk[
            (chunk["hazard_id"] == "drought") & chunk["indicator_name"].isin([SPEI, SPEI_PM])
        ]
        if chunk.empty:
            continue
        if cutoff is None:
            first = chunk[chunk["indicator_name"] == SPEI].head(1)
            if not first.empty:
                cutoff = float(json.loads(first["source_metadata"].iloc[0])["spei_cutoff"])
        parts.append(chunk.drop(columns=["source_metadata", "hazard_id"]))
    if cutoff is None or not parts:
        raise ValueError(f"{path}: no SPEI drought rows")
    df = pd.concat(parts, ignore_index=True)
    df["p50"] = pd.to_numeric(df["p50"], errors="coerce")
    return cutoff, df


def wide(df: pd.DataFrame, indicator: str) -> pd.DataFrame:
    """bldg_id x horizon medians for one indicator."""
    sub = df[df["indicator_name"] == indicator]
    return sub.pivot_table(index="bldg_id", columns="horizon_id", values="p50", aggfunc="first")


def shares(values: np.ndarray, medium: float, high: float) -> tuple[float, float, float]:
    """low / medium / high shares under ``low < medium <= medium < high <= high``."""
    v = values[np.isfinite(values)]
    if v.size == 0:
        return (np.nan, np.nan, np.nan)
    hi = float((v >= high).mean())
    med = float(((v >= medium) & (v < high)).mean())
    return (1.0 - hi - med, med, hi)


def bits(s: tuple[float, float, float]) -> float:
    p = np.asarray([x for x in s if x and x > 0], dtype=float)
    return float(-(p * np.log2(p)).sum()) if p.size else 0.0


def band_candidates(w: pd.DataFrame, grid: np.ndarray = GRID) -> pd.DataFrame:
    """Every (medium, high) pair that keeps the baseline 100% low, scored."""
    base = w["baseline"].to_numpy(dtype=float)
    base_max = float(np.nanmax(base)) if np.isfinite(base).any() else np.inf
    mid = w["mid_century"].to_numpy(dtype=float)
    end = w["end_century"].to_numpy(dtype=float)
    rows = []
    for m in grid:
        if m <= base_max:  # a baseline facility would read medium
            continue
        for h in grid[grid > m]:
            sm, se = shares(mid, m, h), shares(end, m, h)
            rows.append(
                {
                    "medium": m,
                    "high": h,
                    "mid_low": sm[0],
                    "mid_medium": sm[1],
                    "mid_high": sm[2],
                    "end_low": se[0],
                    "end_medium": se[1],
                    "end_high": se[2],
                    "bits_mid": bits(sm),
                    "bits_end": bits(se),
                }
            )
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out["bits_min"] = out[["bits_mid", "bits_end"]].min(axis=1)
    return out.sort_values(["bits_min", "bits_end"], ascending=False).reset_index(drop=True)


def describe(values: pd.Series) -> dict[str, float]:
    v = values.dropna().to_numpy(dtype=float)
    if v.size == 0:
        return {}
    q = np.quantile(v, [0.1, 0.25, 0.5, 0.75, 0.9])
    return {
        "n": int(v.size),
        "p10": q[0],
        "p25": q[1],
        "median": q[2],
        "p75": q[3],
        "p90": q[4],
        "max": float(v.max()),
        "at_zero": float((v == 0).mean()),
        "at_ceiling": float((v >= 0.999).mean()),
        "distinct": int(np.unique(np.round(v, 6)).size),
    }


def _pct(x: float) -> str:
    return "—" if x is None or not np.isfinite(x) else f"{100 * x:.1f}%"


def report(rungs: dict[float, pd.DataFrame], top: int = 5) -> str:
    out = ["# Drought cutoff sweep on corrected precipitation (#383)", ""]
    out.append(
        "Ensemble-median SPEI-12 drought fraction per facility. Candidate bands keep "
        "the 1961–1990 baseline 100% `low`; ranked by the lower of the mid- and "
        "end-century ranking information (bits; an even three-way split is 1.58)."
    )
    best_pairs: dict[float, tuple[float, float]] = {}
    ends: dict[float, pd.Series] = {}
    for cutoff in sorted(rungs, reverse=True):
        df = rungs[cutoff]
        w = wide(df, SPEI)
        ends[cutoff] = w["end_century"]
        out += ["", f"## Cutoff {cutoff:+.2f}", "", "### Distribution (Hargreaves)", ""]
        out += ["| horizon | n | p10 | p25 | median | p75 | p90 | max | at 0 | at ceiling | distinct |"]
        out += ["|---|---|---|---|---|---|---|---|---|---|---|"]
        for h in HORIZONS:
            d = describe(w[h])
            if d:
                out.append(
                    f"| {h} | {d['n']:,} | {d['p10']:.3f} | {d['p25']:.3f} | {d['median']:.3f} | "
                    f"{d['p75']:.3f} | {d['p90']:.3f} | {d['max']:.3f} | {_pct(d['at_zero'])} | "
                    f"{_pct(d['at_ceiling'])} | {d['distinct']:,} |"
                )
        cand = band_candidates(w)
        out += ["", f"### Top {top} band pairs (baseline max {np.nanmax(w['baseline']):.3f})", ""]
        if cand.empty:
            out.append("No pair keeps the baseline 100% `low` on this grid.")
            continue
        best_pairs[cutoff] = (float(cand.at[0, "medium"]), float(cand.at[0, "high"]))
        out += ["| medium | high | mid L / M / H | end L / M / H | bits mid | bits end |"]
        out += ["|---|---|---|---|---|---|"]
        for r in cand.head(top).itertuples():
            out.append(
                f"| {r.medium:.2f} | {r.high:.2f} | "
                f"{_pct(r.mid_low)} / {_pct(r.mid_medium)} / {_pct(r.mid_high)} | "
                f"{_pct(r.end_low)} / {_pct(r.end_medium)} / {_pct(r.end_high)} | "
                f"{r.bits_mid:.2f} | {r.bits_end:.2f} |"
            )

        pm = wide(df, SPEI_PM)
        if not pm.empty:
            m, hgh = best_pairs[cutoff]
            joined = w.join(pm, rsuffix="_pm", how="inner")
            out += ["", "### Penman-Monteith companion (8–9 GCMs, reported, not scored)", ""]
            out += [f"Facilities with both: {len(joined):,}.", ""]
            out += ["| horizon | PM median | PM L / M / H at the best Hargreaves pair | Spearman HS vs PM |"]
            out += ["|---|---|---|---|"]
            for h in HORIZONS:
                a, b = joined[h], joined[f"{h}_pm"]
                ok = a.notna() & b.notna()
                rho = a[ok].rank().corr(b[ok].rank()) if ok.sum() > 2 else np.nan
                s = shares(b.to_numpy(dtype=float), m, hgh)
                out.append(
                    f"| {h} | {np.nanmedian(b):.3f} | {_pct(s[0])} / {_pct(s[1])} / {_pct(s[2])} | "
                    f"{rho:.2f} |"
                )

    if len(ends) > 1:
        out += ["", "## Rank stability across cutoffs (end-century medians, Spearman)", ""]
        keys = sorted(ends, reverse=True)
        out += ["| | " + " | ".join(f"{k:+.2f}" for k in keys) + " |"]
        out += ["|---|" + "---|" * len(keys)]
        frame = pd.DataFrame(ends)
        rho = frame.rank().corr()
        for a in keys:
            out.append(f"| {a:+.2f} | " + " | ".join(f"{rho.at[a, b]:.2f}" for b in keys) + " |")
    out.append("")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("indicators", nargs="+", type=Path, help="rung *_indicators.csv files")
    ap.add_argument("--out", type=Path, help="write the markdown report here")
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()

    rungs: dict[float, pd.DataFrame] = {}
    for path in args.indicators:
        cutoff, df = load_rung(path)
        if cutoff in rungs:
            print(f"ERROR: two rungs report cutoff {cutoff} ({path})", file=sys.stderr)
            return 1
        rungs[cutoff] = df
        print(f"  {path.name}: cutoff {cutoff:+.2f}, {df['bldg_id'].nunique():,} facilities")

    text = report(rungs, top=args.top)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text)
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
