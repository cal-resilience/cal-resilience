"""Compare EPW files on a sanity-check metric set.

Two modes:

* **Horizon delta** — baseline vs mid- vs end-century for a location
  (internal, needs no external reference).
* **Reference** — a generated baseline vs an independent observation-based
  TMYx EPW (e.g. from climate.onebuilding.org) for the same station.

Loader is ``pvlib.iotools.read_epw`` (BSD); metrics are computed with
vectorized pandas. See ``docs/weather_library_validation.md`` for the
methodology, the reference source, and the (open) acceptance tolerances.

``--batch`` with ``--fields-csv`` adds the field check: wind speed, dew
point, relative humidity, daily temperature range and global horizontal
radiation against the same stations, summarised by station group
(``--groups-csv``). Each baseline is
compared twice: with the station year as observed, and with the station
year after the library's own ensemble step (``median_of_shifted_copies``),
which shows how much of a difference that step accounts for.

This script is report-only: it prints deltas and does NOT gate pass/fail
(the tolerances are proposal 0003 v2 Q3, still open).
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from pvlib.iotools import read_epw

CDD_HDD_BASE_F = 65.0

# Field check (wind, humidity, daily temperature range). Station groups are
# sets of Title 24 climate zones; coastal, valley and mountain are the sets
# the bias statements in docs/methods/weather_library_methodology.md name.
STATION_GROUPS: dict[str, tuple[int, ...]] = {
    "coastal": (1, 3, 4, 5, 6, 7),
    "north_coast_valleys": (2,),
    "inland_south": (8, 9, 10),
    "central_valley": (11, 12, 13),
    "desert": (14, 15),
    "mountain": (16,),
}
SEASONS: dict[str, tuple[int, ...]] = {
    "djf": (12, 1, 2),
    "mam": (3, 4, 5),
    "jja": (6, 7, 8),
    "son": (9, 10, 11),
}
WARM_SEASON = (6, 7, 8, 9)  # June to September, the irrigation season
LIGHT_WIND_MS = 2.0  # between the 3 kt and 4 kt steps airport records use
# EPW hour N is the hour ending N:00 local standard time.
AFTERNOON_HOUR = 15
EARLY_HOUR = 5
# Metrics also summarised as a ratio (baseline / station): a spread or a
# tail is easier to read as a fraction of the station's than as a difference.
RATIO_METRICS = (
    "ws_mean",
    "ws_p95",
    "ws_p99",
    "ws_sd_weather",
    "tdb_sd_weather",
    "ghi_annual",
    "ghi_jja",
)
# Day offsets of the four copies in ``median_of_shifted_copies``: at least
# a week apart, and symmetric about zero so a seasonal trend is left alone.
MEDIAN_SHIFT_DAYS = (-11, -4, 4, 11)
# EPW missing-value codes (EnergyPlus Auxiliary Programs, weather format).
_MISSING_AT = {
    "temp_air": 99.9,
    "temp_dew": 99.9,
    "relative_humidity": 999.0,
    "wind_speed": 999.0,
}
_GHI_MISSING = 9999.0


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


def station_group(slug: str) -> str:
    """Station group of a ``czNN_<town>`` slug (``STATION_GROUPS``)."""
    zone = int(slug.split("_")[0][2:])
    for group, zones in STATION_GROUPS.items():
        if zone in zones:
            return group
    raise ValueError(f"no station group for zone {zone} ({slug})")


def _weather_sd(series: pd.Series, month: pd.Series, hour: pd.Series) -> float:
    """Spread of the hourly values about their (month, hour of day) mean.

    The seasonal and daily cycles are removed, so what is left is the
    hour-to-hour and day-to-day weather. The library takes the median of
    four simulations hour by hour; their weather is not synchronised, so
    this is the part of the signal the median flattens.
    """
    return float((series - series.groupby([month, hour]).transform("mean")).std())


def _read_fields(path: str | Path) -> pd.DataFrame:
    """An EPW's hourly table with the field-check columns' missing codes as NaN."""
    df, _ = read_epw(str(path))
    for column, code in _MISSING_AT.items():
        df[column] = df[column].where(df[column] < code)
    return df


def median_of_shifted_copies(
    df: pd.DataFrame, shifts: tuple[int, ...] = MEDIAN_SHIFT_DAYS
) -> pd.DataFrame:
    """The library's ensemble step applied to one station year.

    The library takes the median of four simulations hour by hour
    (docs/methods/tmy_methodology.md, "Ensemble handling"), and each
    simulation's typical month comes from its own year, so the four carry
    different weather. This builds four copies of ``df`` moved along the
    calendar by ``shifts`` days (wrapping at the year end, hour of day kept)
    and takes the same hour-by-hour median, variable by variable. Comparing
    a baseline with the result separates what the median does from what the
    simulations do. Days a week apart are not fully independent, so this
    slightly understates the flattening.
    """
    month = df.index.month.to_numpy()
    if len(df) != 8760 or (np.diff(month) < 0).any():
        raise ValueError("expected 8760 hourly rows in calendar order")
    out = df.copy()
    for column in _MISSING_AT:
        values = df[column].to_numpy(dtype=float)
        copies = [np.roll(values, -24 * shift) for shift in shifts]
        out[column] = np.nanmedian(np.column_stack(copies), axis=1)
    return out


def field_metrics(path: str | Path, median_of_four: bool = False) -> dict[str, float]:
    """Wind, humidity and daily-range metrics of one EPW, by metric name.

    Wind speed (m/s): annual and seasonal mean, share of hours below
    ``LIGHT_WIND_MS``, share of calm hours, 95th and 99th percentile. Dew
    point (deg C) and relative humidity (%): annual, monthly and warm-season
    mean, and the warm-season mean at ``AFTERNOON_HOUR`` and ``EARLY_HOUR``.
    Daily temperature range (deg C): annual, seasonal and monthly mean, and
    the seasonal mean daily maximum and minimum. Dry bulb: winter (December
    to February) mean, 1st and 99th percentile, and the warm-season mean at
    the two humidity hours. ``*_sd_weather``: see ``_weather_sd``. Global
    horizontal radiation (kWh/m2): annual and June to August total.

    ``median_of_four`` first passes the year through
    ``median_of_shifted_copies``.
    """
    df = _read_fields(path)
    if median_of_four:
        df = median_of_shifted_copies(df)
    month = pd.Series(df.index.month, index=df.index)
    hour = df["hour"]
    ws, td, rh, t = df["wind_speed"], df["temp_dew"], df["relative_humidity"], df["temp_air"]
    warm = month.isin(WARM_SEASON)

    out: dict[str, float] = {"ws_mean": ws.mean()}
    for season, months in SEASONS.items():
        out[f"ws_{season}"] = ws[month.isin(months)].mean()
    out["ws_share_lt2"] = (ws < LIGHT_WIND_MS).mean()
    out["ws_share_calm"] = (ws == 0).mean()
    out["ws_p95"] = ws.quantile(0.95)
    out["ws_p99"] = ws.quantile(0.99)
    out["ws_sd_weather"] = _weather_sd(ws, month, hour)

    for name, series in (("td", td), ("rh", rh)):
        out[f"{name}_mean"] = series.mean()
        out[f"{name}_jjas"] = series[warm].mean()
        out[f"{name}_jjas_15h"] = series[warm & (hour == AFTERNOON_HOUR)].mean()
        out[f"{name}_jjas_05h"] = series[warm & (hour == EARLY_HOUR)].mean()
        monthly = series.groupby(month).mean()
        for m in range(1, 13):
            out[f"{name}_m{m:02d}"] = monthly.get(m, float("nan"))

    # Daily maximum, minimum and range by calendar day, then averaged; the
    # day's month labels it. The maximum and minimum show which end of the
    # day a range difference comes from.
    day_key = [t.index.month, t.index.day]
    tmax, tmin = t.groupby(day_key).max(), t.groupby(day_key).min()
    dtr = tmax - tmin
    dtr_month = dtr.index.get_level_values(0)
    out["dtr_mean"] = dtr.mean()
    for season, months in SEASONS.items():
        in_season = dtr_month.isin(months)
        out[f"dtr_{season}"] = dtr[in_season].mean()
        out[f"tmax_{season}"] = tmax[in_season].mean()
        out[f"tmin_{season}"] = tmin[in_season].mean()
    for m in range(1, 13):
        out[f"dtr_m{m:02d}"] = dtr[dtr_month == m].mean()
    out["tdb_djf"] = t[month.isin(SEASONS["djf"])].mean()
    # Dry bulb at the two humidity hours, to read a relative-humidity
    # difference against the temperature difference at the same hour.
    out["tdb_jjas_15h"] = t[warm & (hour == AFTERNOON_HOUR)].mean()
    out["tdb_jjas_05h"] = t[warm & (hour == EARLY_HOUR)].mean()
    out["tdb_p01"] = t.quantile(0.01)
    out["tdb_p99"] = t.quantile(0.99)
    out["tdb_sd_weather"] = _weather_sd(t, month, hour)
    # Global horizontal radiation, kWh/m2. The station column is reanalysis
    # (ERA5), not a measurement, so its difference is reported, not judged.
    ghi = df["ghi"].where(df["ghi"] < _GHI_MISSING)
    out["ghi_annual"] = ghi.sum() / 1000.0
    out["ghi_jja"] = ghi[month.isin(SEASONS["jja"])].sum() / 1000.0
    return {k: float(v) for k, v in out.items()}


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
        with csv_out.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print(f"  wrote {csv_out}")


def summarise_fields(pairs: list[dict]) -> list[dict]:
    """Per station group and metric: median, range and sign count of the
    baseline-minus-station difference over ``pairs`` (``batch_fields`` rows).

    Every pair also counts in the group ``all``. The ``*_median4`` columns
    are the same statistics against the station year after
    ``median_of_shifted_copies``. A difference that rounds to zero at the
    CSV's precision counts for neither sign. The ratio columns (baseline /
    station) are filled for ``RATIO_METRICS`` only.
    """
    keyed: dict[tuple[str, str], list[dict]] = {}
    for row in pairs:
        if np.isfinite(row["diff"]) and np.isfinite(row["diff_median4"]):
            for group in (row["group"], "all"):
                keyed.setdefault((group, row["metric"]), []).append(row)
    group_order = [*STATION_GROUPS, "all"]
    out = []
    for group, metric in sorted(keyed, key=lambda k: group_order.index(k[0])):
        members = keyed[(group, metric)]
        entry: dict = {
            "group": group,
            "metric": metric,
            "n": len(members),
            "median_wrf": round(statistics.median(m["wrf"] for m in members), 3),
        }
        for ref, suffix in (("tmyx", ""), ("tmyx_median4", "_median4")):
            diffs = [m[f"diff{suffix}"] for m in members]
            ratios = [m["wrf"] / m[ref] for m in members if m[ref] > 0]
            entry[f"median_{ref}"] = round(statistics.median(m[ref] for m in members), 3)
            entry[f"median_diff{suffix}"] = round(statistics.median(diffs), 3)
            entry[f"min_diff{suffix}"] = min(diffs)
            entry[f"max_diff{suffix}"] = max(diffs)
            entry[f"n_positive{suffix}"] = sum(1 for d in diffs if d > 0)
            entry[f"n_negative{suffix}"] = sum(1 for d in diffs if d < 0)
            entry[f"median_ratio{suffix}"] = (
                round(statistics.median(ratios), 3) if metric in RATIO_METRICS and ratios else None
            )
        out.append(entry)
    return out


def batch_fields(
    root: Path,
    manifest_path: Path,
    tmyx_dir: Path,
    csv_out: Path,
    groups_out: Path | None = None,
) -> None:
    """Field check: every baseline in the manifest against its station.

    Writes one row per (location, metric) to ``csv_out``: the baseline
    value, the station value and their difference, then the station value
    after ``median_of_shifted_copies`` and the difference from that. The
    station-group summary (``summarise_fields``) goes to ``groups_out``.
    Locations that share both a WRF sampling point and a station give the
    same numbers twice; the summary keeps one of each such set
    (``distinct`` in ``csv_out``).
    """
    manifest: dict[str, str] = json.loads(manifest_path.read_text())
    pairs: list[dict] = []
    seen: dict[tuple, str] = {}
    for slug, epw_name in manifest.items():
        base = root / "baseline" / f"{slug}_baseline.epw"
        ref = tmyx_dir / epw_name
        if not base.exists() or not ref.exists():
            print(f"  ! skip {slug}: missing {'baseline' if not base.exists() else 'reference'}")
            continue
        b, r = field_metrics(base), field_metrics(ref)
        r4 = field_metrics(ref, median_of_four=True)
        fingerprint = (epw_name, *(round(v, 6) for v in b.values()))
        distinct = seen.setdefault(fingerprint, slug) == slug
        for metric, wrf in b.items():
            pairs.append(
                {
                    "slug": slug,
                    "zone": slug.split("_")[0].upper(),
                    "group": station_group(slug),
                    "station": Path(epw_name).stem,
                    "distinct": distinct,
                    "metric": metric,
                    "wrf": round(wrf, 3),
                    "tmyx": round(r[metric], 3),
                    "diff": round(wrf - r[metric], 3),
                    "tmyx_median4": round(r4[metric], 3),
                    "diff_median4": round(wrf - r4[metric], 3),
                }
            )
    with csv_out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(pairs[0].keys()))
        w.writeheader()
        w.writerows(pairs)
    n_all = len({p["slug"] for p in pairs})
    kept = [p for p in pairs if p["distinct"]]
    n_kept = len({p["slug"] for p in kept})
    print(f"\n=== Field check — {n_all} locations, {n_kept} distinct pairs ===")
    print(f"  wrote {csv_out}")

    summary = summarise_fields(kept)
    shown = (
        "ws_mean",
        "ws_share_lt2",
        "ws_p99",
        "ws_sd_weather",
        "td_jjas_15h",
        "rh_jjas_15h",
        "dtr_mean",
        "tdb_djf",
    )
    print("  medΔ = median of WRF minus station; (4) = station after the median-of-four step")
    print(
        f"{'group':<21}{'metric':<15}{'n':>3}{'medΔ':>8}{'+':>4}{'-':>4}"
        f"{'medΔ(4)':>9}{'+':>4}{'-':>4}"
    )
    for x in summary:
        if x["metric"] in shown:
            print(
                f"{x['group']:<21}{x['metric']:<15}{x['n']:>3}{x['median_diff']:>+8.2f}"
                f"{x['n_positive']:>4}{x['n_negative']:>4}{x['median_diff_median4']:>+9.2f}"
                f"{x['n_positive_median4']:>4}{x['n_negative_median4']:>4}"
            )
    if groups_out is not None:
        with groups_out.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(summary[0].keys()))
            w.writeheader()
            w.writerows(summary)
        print(f"  wrote {groups_out}")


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
    ap.add_argument(
        "--fields-csv",
        type=Path,
        default=None,
        help="With --batch: also run the field check (wind, humidity, daily "
        "temperature range) and write one row per location and metric here.",
    )
    ap.add_argument(
        "--groups-csv",
        type=Path,
        default=None,
        help="With --fields-csv: write the station-group summary here.",
    )
    args = ap.parse_args()

    if args.groups_csv is not None and args.fields_csv is None:
        ap.error("--groups-csv requires --fields-csv")
    if args.fields_csv is not None and args.batch is None:
        ap.error("--fields-csv requires --batch")
    if args.batch is not None:
        if args.tmyx_dir is None:
            ap.error("--batch requires --tmyx-dir")
        batch_reference(args.root, args.batch, args.tmyx_dir, args.csv)
        if args.fields_csv is not None:
            batch_fields(args.root, args.batch, args.tmyx_dir, args.fields_csv, args.groups_csv)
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
