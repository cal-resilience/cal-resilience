"""Compare EPW files on a sanity-check metric set.

Two modes:

* **Horizon delta** — baseline vs mid- vs end-century for a location
  (internal, needs no external reference).
* **Reference** — a generated baseline vs an independent observation-based
  TMYx EPW (e.g. from climate.onebuilding.org) for the same station.

Loader is ``pvlib.iotools.read_epw`` (BSD); metrics are computed with
vectorized pandas. See ``docs/weather_library_validation.md`` for the
methodology, the reference source, and the (open) acceptance tolerances.

This script is report-only: it prints deltas and does NOT gate pass/fail
(the tolerances are proposal 0003 v2 Q3, still open).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from pvlib.iotools import read_epw

CDD_HDD_BASE_F = 65.0


def _c_to_f(series: pd.Series) -> pd.Series:
    return series * 9.0 / 5.0 + 32.0


@dataclass(frozen=True)
class EpwMetrics:
    label: str
    annual_mean_c: float
    monthly_mean_c: list[float]  # 12 values, Jan..Dec
    hdd65_f: float
    cdd65_f: float
    p01_c: float
    p50_c: float
    p99_c: float
    diurnal_range_c: float
    elevation_m: float | None = None  # EPW header altitude (metric #8 covariate)


def epw_metrics(path: str | Path, label: str | None = None) -> EpwMetrics:
    """Read an EPW and compute the sanity-check metric set."""
    df, meta = read_epw(str(path))
    t = df["temp_air"]  # hourly dry-bulb, deg C
    elevation = meta.get("altitude") if isinstance(meta, dict) else None
    # Group by calendar day regardless of the (possibly mixed) TMY years.
    day_key = [t.index.month, t.index.day]
    daily_mean_c = t.groupby(day_key).mean()
    daily_mean_f = _c_to_f(daily_mean_c)
    hdd = (CDD_HDD_BASE_F - daily_mean_f).clip(lower=0).sum()
    cdd = (daily_mean_f - CDD_HDD_BASE_F).clip(lower=0).sum()
    daily_max_c = t.groupby(day_key).max()
    daily_min_c = t.groupby(day_key).min()
    monthly = t.groupby(t.index.month).mean()
    return EpwMetrics(
        label=label or Path(path).stem,
        annual_mean_c=float(t.mean()),
        monthly_mean_c=[float(monthly.get(m, float("nan"))) for m in range(1, 13)],
        hdd65_f=float(hdd),
        cdd65_f=float(cdd),
        p01_c=float(t.quantile(0.01)),
        p50_c=float(t.quantile(0.50)),
        p99_c=float(t.quantile(0.99)),
        diurnal_range_c=float((daily_max_c - daily_min_c).mean()),
        elevation_m=(float(elevation) if elevation is not None else None),
    )


def _fmt_row(m: EpwMetrics, ref: EpwMetrics | None = None) -> str:
    def d(cur: float, base: float) -> str:
        return f"{cur - base:+6.2f}" if ref is not None else "      "

    return (
        f"  {m.label:<34} "
        f"mean={m.annual_mean_c:6.2f}C {d(m.annual_mean_c, ref.annual_mean_c) if ref else '':>7} "
        f"HDD={m.hdd65_f:6.0f} CDD={m.cdd65_f:6.0f} "
        f"p99={m.p99_c:5.1f} DTR={m.diurnal_range_c:4.1f}"
    )


def report(metrics: list[EpwMetrics], relative_to_first: bool = True) -> None:
    base = metrics[0] if relative_to_first else None
    print(_fmt_row(metrics[0]))
    for m in metrics[1:]:
        print(_fmt_row(m, base))


def batch_reference(
    root: Path, manifest_path: Path, tmyx_dir: Path, csv_out: Path | None = None
) -> None:
    """Compare every baseline in a slug->TMYx-filename manifest to its reference.

    ``manifest_path`` is JSON mapping ``city_slug -> reference EPW filename``
    (relative to ``tmyx_dir``). Prints an aggregate delta table sorted by
    absolute mean-temperature offset and flags outliers (|Δmean| > 2 °C).
    """
    import json

    manifest: dict[str, str] = json.loads(manifest_path.read_text())
    rows = []
    for slug, epw_name in manifest.items():
        base = root / "baseline" / f"{slug}_baseline.epw"
        ref = tmyx_dir / epw_name
        if not base.exists() or not ref.exists():
            print(f"  ! skip {slug}: missing {'baseline' if not base.exists() else 'reference'}")
            continue
        b = epw_metrics(base)
        r = epw_metrics(ref)
        # Metric #8 (docs/weather_library_validation.md): elevation delta
        # between the WRF baseline EPW and the reference TMYx station, an
        # explanatory covariate for the temperature offset. Header altitudes
        # (may be None for a non-conforming EPW header).
        d_elev = (
            round(b.elevation_m - r.elevation_m, 1)
            if (b.elevation_m is not None and r.elevation_m is not None)
            else None
        )
        rows.append(
            {
                "slug": slug,
                "zone": slug.split("_")[0].upper(),
                "wrf_mean_c": round(b.annual_mean_c, 2),
                "tmyx_mean_c": round(r.annual_mean_c, 2),
                "d_mean_c": round(b.annual_mean_c - r.annual_mean_c, 2),
                "d_hdd65": round(b.hdd65_f - r.hdd65_f),
                "d_cdd65": round(b.cdd65_f - r.cdd65_f),
                "wrf_elev_m": (round(b.elevation_m, 1) if b.elevation_m is not None else None),
                "tmyx_elev_m": (round(r.elevation_m, 1) if r.elevation_m is not None else None),
                "d_elev_m": d_elev,
            }
        )
    rows.sort(key=lambda x: abs(x["d_mean_c"]), reverse=True)

    print(f"\n=== Baseline (WRF) vs TMYx.2009-2023 — {len(rows)} locations ===")
    print(
        f"{'slug':<24}{'zone':<6}{'WRF':>7}{'TMYx':>7}{'Δmean':>7}"
        f"{'ΔHDD':>8}{'ΔCDD':>8}{'Δelev':>8}  flag"
    )
    for x in rows:
        flag = "  <== OUTLIER" if abs(x["d_mean_c"]) > 2.0 else ""
        d_elev_s = f"{x['d_elev_m']:>+8.0f}" if x["d_elev_m"] is not None else f"{'--':>8}"
        print(
            f"{x['slug']:<24}{x['zone']:<6}{x['wrf_mean_c']:>7.2f}{x['tmyx_mean_c']:>7.2f}"
            f"{x['d_mean_c']:>+7.2f}{x['d_hdd65']:>+8}{x['d_cdd65']:>+8}{d_elev_s}{flag}"
        )
    deltas = [x["d_mean_c"] for x in rows]
    absd = [abs(d) for d in deltas]
    within = lambda t: sum(1 for d in absd if d <= t)  # noqa: E731
    print(
        f"\n  n={len(rows)}  mean Δ={sum(deltas) / len(deltas):+.2f}C  "
        f"median|Δ|={sorted(absd)[len(absd) // 2]:.2f}C  "
        f"within 1C: {within(1.0)}  within 1.5C: {within(1.5)}  "
        f"within 2C: {within(2.0)}  outliers(>2C): {sum(1 for d in absd if d > 2.0)}"
    )
    if csv_out is not None:
        import csv

        with csv_out.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print(f"  wrote {csv_out}")


def _horizon_paths(root: Path, city: str) -> dict[str, Path]:
    return {
        "baseline": root / "baseline" / f"{city}_baseline.epw",
        "mid_century (ssp3-7.0)": root / "ssp370" / f"{city}_mid_century.epw",
        "end_century (ssp3-7.0)": root / "ssp370" / f"{city}_end_century.epw",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--root",
        type=Path,
        default=Path("data/processed/weather_files/v0_1_x"),
        help="EPW library root (folders baseline/ ssp370/ ...).",
    )
    ap.add_argument(
        "--cities",
        nargs="+",
        default=["cz12_sacramento", "cz03_san_francisco", "cz16_bishop"],
        help="City slugs (e.g. cz12_sacramento) for the horizon-delta report.",
    )
    ap.add_argument(
        "--reference",
        type=Path,
        default=None,
        help="Optional external TMYx EPW to compare a single --cities[0] baseline against.",
    )
    ap.add_argument(
        "--batch",
        type=Path,
        default=None,
        help="JSON manifest (slug -> TMYx EPW filename) for a full-set baseline-vs-reference run.",
    )
    ap.add_argument(
        "--tmyx-dir",
        type=Path,
        default=None,
        help="Directory holding the TMYx reference EPWs named in --batch.",
    )
    ap.add_argument(
        "--csv",
        type=Path,
        default=None,
        help="Optional path to write the batch results as CSV.",
    )
    args = ap.parse_args()

    if args.batch is not None:
        if args.tmyx_dir is None:
            ap.error("--batch requires --tmyx-dir")
        batch_reference(args.root, args.batch, args.tmyx_dir, args.csv)
        return

    if args.reference is not None:
        city = args.cities[0]
        base = epw_metrics(
            args.root / "baseline" / f"{city}_baseline.epw", f"{city} baseline (WRF)"
        )
        ref = epw_metrics(args.reference, f"{args.reference.stem} (TMYx obs)")
        print(f"\n=== Reference comparison: {city} ===")
        # Show reference first as the anchor, baseline as the delta.
        report([ref, base])
        return

    for city in args.cities:
        paths = _horizon_paths(args.root, city)
        present = {k: p for k, p in paths.items() if p.exists()}
        if "baseline" not in present:
            print(f"\n=== {city}: no baseline on disk, skipping ===")
            continue
        print(f"\n=== Horizon delta (vs baseline): {city} ===")
        report([epw_metrics(p, k) for k, p in present.items()])


if __name__ == "__main__":
    main()
