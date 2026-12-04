#!/usr/bin/env python
"""Does a Penman-Monteith PET reduce the SPEI saturation? (#248)

The statewide run returns drought `high` for all 26,205 scored facilities. The
SPI diagnostic (``diagnose_spi_vs_spei.py``) showed the driver is the PET term:
remove it and the drift goes from +0.779 to +0.001.

That leaves the question this script answers. The framework computes PET by
**Hargreaves-Samani**, which sees only temperature. Temperature-only PET treats
warming as pure evaporative demand, and the literature says that overstates
drying badly:

* Sheffield, Wood & Roderick (2012, *Nature*) -- temperature-based PET
  (Thornthwaite) vastly overstated global drought trends relative to
  Penman-Monteith.
* Milly & Dunne (2016, *Nature Climate Change*) -- offline PET methods
  systematically overestimate continental drying relative to GCM-simulated ET.

ASCE Penman-Monteith accounts for humidity rising alongside temperature (so the
vapour-pressure deficit grows by less than temperature alone implies) and for
radiation bounding the available energy. LOCA2 publishes everything it needs --
``rsds``, ``hursmax``/``hursmin``, ``wspeed`` -- so this is a fair comparison on
identical data rather than a change of source.

If PM materially cuts the drift, the fix is the **primary** indicator rather
than a companion column, and SPEI becomes defensible again.

Holds everything else fixed: same cells, same GCMs, same 1961-1990 calibration,
same 12-month scale, same Pearson Type III, same cutoff (``--cutoff``, default
the module ``DEFAULT_DROUGHT_CUTOFF``). One variable changes -- the PET method.

**Cache-only by default**, for the reason recorded in the SPI diagnostic: a
silent live-fetch fallback presents as a hang. ``--allow-fetch`` opts in.

Usage::

    python scripts/diagnose_pm_vs_hargreaves.py --cells 8
    python scripts/diagnose_pm_vs_hargreaves.py --portfolio data/interim/full_spi_statewide.parquet --cells 40
"""

from __future__ import annotations

import argparse
import logging
import pathlib
import sys

import numpy as np
import pandas as pd

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("pm_vs_hargreaves")

HORIZONS = [("baseline", 1961, 1990), ("mid_century", 2031, 2060), ("end_century", 2070, 2099)]

#: Everything ASCE PM needs, beyond what drought already fetches.
PM_VARIABLES = ("pr", "tasmin", "tasmax", "rsds", "hursmin", "hursmax", "wspeed")


def _cached(src, variable, scenario, y0, y1, lat, lon) -> bool:
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    i, j = snap_to_loca2_cell(lat, lon)
    return src.cell_cache_path(
        variable, scenario, y0, y1, i, j, timescale="daily", downscaling_method="Statistical"
    ).exists()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--portfolio", help="Parquet to draw cells from; omit for built-in points.")
    ap.add_argument("--cells", type=int, default=8)
    ap.add_argument("--allow-fetch", action="store_true")
    ap.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("reports/pm_vs_hargreaves_diagnostic.csv")
    )
    ap.add_argument(
        "--cutoff",
        type=float,
        default=None,
        help="SPEI drought cutoff (default: the module DEFAULT_DROUGHT_CUTOFF)",
    )
    ap.add_argument(
        "--thresholds",
        type=float,
        nargs=2,
        action="append",
        metavar=("MEDIUM", "HIGH"),
        help="horizon-fraction band edges to tabulate (repeatable; default "
        "0.20 0.30 and 0.50 0.85, the original and the adopted pairs)",
    )
    args = ap.parse_args()
    if not args.thresholds:
        args.thresholds = [(0.20, 0.30), (0.50, 0.85)]

    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.cal_adapt import loca2_cell_center, snap_to_loca2_cell
    from cal_resilience.data_sources.registry import get_source
    from cal_resilience.hazards._drought_utils import (
        CALIBRATION_YEAR_INITIAL,
        DEFAULT_DROUGHT_CUTOFF,
        compute_spei_series,
        daily_pet_hargreaves,
        daily_to_monthly,
        drought_fraction,
        kelvin_to_celsius,
        precip_to_mm_per_day,
        subset_monthly_to_year_range,
    )
    from cal_resilience.hazards._penman_monteith import (
        daily_eto_penman_monteith,
        w_per_m2_to_mj_per_m2_day,
    )

    cutoff = DEFAULT_DROUGHT_CUTOFF if args.cutoff is None else args.cutoff

    load_builtin_data_sources()
    src = get_source("cal_adapt")
    start = CALIBRATION_YEAR_INITIAL
    specs = [("historical", start, 2014), ("ssp3-7.0", 2015, 2099)]

    if args.portfolio:
        df = pd.read_parquet(args.portfolio).dropna(subset=["latitude", "longitude"])
        seen: dict[tuple[int, int], tuple[str, float, float]] = {}
        for r in df.itertuples():
            seen.setdefault(
                snap_to_loca2_cell(float(r.latitude), float(r.longitude)),
                (str(getattr(r, "county", "?")), float(r.latitude), float(r.longitude)),
            )
        points = [(f"{c}_{k}", la, lo) for k, (c, la, lo) in enumerate(seen.values())]
    else:
        points = [
            ("Sacramento", 38.58, -121.49),
            ("Los Angeles", 34.05, -118.25),
            ("San Diego", 32.72, -117.16),
            ("Fresno", 36.75, -119.77),
            ("Redding", 40.59, -122.39),
            ("Bakersfield", 35.37, -119.02),
            ("San Francisco", 37.77, -122.42),
            ("Blythe", 33.61, -114.60),
        ]

    if not args.allow_fetch:
        usable = [
            p
            for p in points
            if all(
                _cached(src, v, sc, y0, y1, p[1], p[2])
                for v in PM_VARIABLES
                for sc, y0, y1 in specs
            )
        ]
        missing = len(points) - len(usable)
        if missing:
            print(f"  {missing} point(s) missing one or more of {PM_VARIABLES} — skipped")
        points = usable
        if not points:
            print(
                "\nNo point has all seven PM variables cached for both scenarios.\n"
                "rsds / hursmin / hursmax are NOT in the current prefetch set — that is\n"
                "the finding, not a failure. Prefetch them first:\n\n"
                "  python scripts/prefetch_cal_adapt.py --portfolio <pf> \\\n"
                "      --variables rsds,hursmin,hursmax,wspeed\n\n"
                "or pass --allow-fetch and expect a long wait."
            )
            return 2

    points = points[: args.cells]
    print(f"  computing over {len(points)} cell(s)...", flush=True)

    rows: list[dict] = []
    for n, (name, lat, lon) in enumerate(points, 1):
        data = {
            (v, sc): src.fetch_point_cached(
                v, lat, lon, sc, y0, y1, timescale="daily", downscaling_method="Statistical"
            )
            for v in PM_VARIABLES
            for sc, y0, y1 in specs
        }

        # pr arrives as a flux (kg m-2 s-1); SPEI needs mm/day (#383).
        for _sc in [k for k in data if k[0] == "pr"]:
            _da = data[_sc]
            data[_sc] = _da.copy(
                data=precip_to_mm_per_day(_da.values, _da.attrs.get("units"))
            ).assign_attrs(units="mm/day")
        # PET at the cell centre, as drought.py computes it (#383).
        pet_lat, _ = loca2_cell_center(lat, lon)

        def lab(da):
            return (
                [str(x) for x in da.coords["simulation"].values]
                if "simulation" in da.dims
                else ["single"]
            )

        # Intersect across EVERY (variable, scenario), not just pr. LOCA2 daily
        # publishes different member counts per variable -- pr/tasmin/tasmax 15
        # models, rsds 14, hursmin/hursmax 13, wspeed 11 -- so a label present
        # in pr is not necessarily present in wspeed, and selecting it raises
        # KeyError. Intersecting on pr alone is the bug this replaces.
        #
        # THE CONSEQUENCE IS METHODOLOGICAL, NOT JUST MECHANICAL. Penman-Monteith
        # is computable only for the models that publish all seven variables --
        # 11, not 15. ensemble_handling.md decision 3 commits the framework to
        # all 15 LOCA2-Hybrid GCMs, so adopting PM as the PET method would
        # violate that commitment. That is a decision for the memo, not
        # something to discover from a smaller ensemble in the output.
        common = sorted(
            set.intersection(*(set(lab(arr)) for arr in data.values())),
            key=lambda g: lab(data[("pr", "historical")]).index(g),
        )

        for gcm in common:

            def series(var, _g=gcm, _d=data):
                def m(da):
                    return da.sel(simulation=_g) if "simulation" in da.dims else da

                return np.concatenate(
                    [m(_d[(var, "historical")]).values, m(_d[(var, "ssp3-7.0")]).values]
                ).astype(float)

            time = pd.to_datetime(
                np.concatenate(
                    [
                        data[("pr", "historical")]["time"].values,
                        data[("pr", "ssp3-7.0")]["time"].values,
                    ]
                )
            )
            tmin_c = kelvin_to_celsius(series("tasmin"))
            tmax_c = kelvin_to_celsius(series("tasmax"))
            monthly_p = daily_to_monthly(series("pr"), time)

            pet_hs = daily_pet_hargreaves(
                daily_tmin_celsius=tmin_c,
                daily_tmax_celsius=tmax_c,
                latitude_degrees=pet_lat,
                day_of_year=time.dayofyear.to_numpy(),
            )
            eto_pm = daily_eto_penman_monteith(
                tmin_celsius=tmin_c,
                tmax_celsius=tmax_c,
                rh_min_percent=series("hursmin"),
                rh_max_percent=series("hursmax"),
                wind_speed_ms=series("wspeed"),
                solar_radiation_mj=w_per_m2_to_mj_per_m2_day(series("rsds")),
                day_of_year=time.dayofyear.to_numpy().astype(float),
                latitude_degrees=pet_lat,
            )

            spei_hs = compute_spei_series(
                monthly_precip_mm=monthly_p,
                monthly_pet_mm=daily_to_monthly(pet_hs, time),
                data_start_year=start,
            )
            spei_pm = compute_spei_series(
                monthly_precip_mm=monthly_p,
                monthly_pet_mm=daily_to_monthly(eto_pm, time),
                data_start_year=start,
            )

            for hname, y0, y1 in HORIZONS:
                kw = dict(data_start_year=start, horizon_start_year=y0, horizon_end_year=y1)
                mask = (time.year >= y0) & (time.year <= y1)
                rows.append(
                    {
                        "site": name,
                        "gcm": gcm,
                        "horizon": hname,
                        "spei_hargreaves": drought_fraction(
                            subset_monthly_to_year_range(spei_hs, **kw), cutoff=cutoff
                        ),
                        "spei_penman": drought_fraction(
                            subset_monthly_to_year_range(spei_pm, **kw), cutoff=cutoff
                        ),
                        "pet_hs_mean_mm_day": float(np.nanmean(pet_hs[mask])),
                        "eto_pm_mean_mm_day": float(np.nanmean(eto_pm[mask])),
                    }
                )
        print(
            f"    [{n}/{len(points)}] {name}: {len(common)} run(s) common to all "
            f"{len(PM_VARIABLES)} variables",
            flush=True,
        )

    if not rows:
        print("nothing computed")
        return 1

    out = pd.DataFrame(rows)
    print(
        f"\n{'=' * 78}\nSPEI under Hargreaves-Samani vs Penman-Monteith PET "
        f"(cutoff {cutoff})\n{'=' * 78}"
    )
    print(f"  {len(out)} (cell, run, horizon) rows from {out.site.nunique()} cells\n")

    for h, _, _ in HORIZONS:
        sub = out[out.horizon == h]
        if sub.empty:
            continue
        print(f"  {h}")
        for col, label in (("spei_hargreaves", "Hargreaves"), ("spei_penman", "Penman-M. ")):
            v = sub[col].dropna()
            print(
                f"    {label}  min={v.min():.3f}  p25={v.quantile(.25):.3f}  med={v.median():.3f}"
                f"  p75={v.quantile(.75):.3f}  max={v.max():.3f}   >=0.90: {(v >= 0.90).mean() * 100:5.1f}%"
            )
        for col, label in (
            ("pet_hs_mean_mm_day", "  PET HS  "),
            ("eto_pm_mean_mm_day", "  ETo PM  "),
        ):
            print(f"    {label}  mean={sub[col].mean():.2f} mm/day")
        print()

    n_runs = out.gcm.nunique()
    n_gcms = out.gcm.map(_gcm_of).nunique()
    print(
        f"  ENSEMBLE: {n_runs} run(s) from {n_gcms} GCM(s) -- the models publishing all of "
        f"{', '.join(PM_VARIABLES)}.\n"
        f"  Both columns use the SAME runs, so the comparison is like-for-like.\n"
        f"  But note the framework commits to all 15 LOCA2-Hybrid GCMs\n"
        f"  (ensemble_handling.md decision 3), and PM cannot reach 15 -- wspeed\n"
        f"  publishes 11. Adopting PM is therefore a memo decision, not only a\n"
        f"  code change.\n"
    )
    print("  THE TEST — median SPEI drought fraction, baseline -> end-century:")
    for col, label in (("spei_hargreaves", "Hargreaves"), ("spei_penman", "Penman-M. ")):
        b = out[out.horizon == "baseline"][col].median()
        e = out[out.horizon == "end_century"][col].median()
        print(f"    {label}  {b:.3f} -> {e:.3f}   (drift {e - b:+.3f})")

    hs = out[out.horizon == "end_century"]["spei_hargreaves"].median()
    pm = out[out.horizon == "end_century"]["spei_penman"].median()
    print(
        f"\n  A materially lower PM drift means the saturation is largely a\n"
        f"  Hargreaves artefact and the PRIMARY indicator can be fixed.\n"
        f"  end-century median: {hs:.3f} (HS) vs {pm:.3f} (PM)"
    )
    _print_category_table(out, args.thresholds)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(args.out, index=False)
    print(f"\n  wrote {args.out}")
    return 0


def _gcm_of(run: str) -> str:
    """``LOCA2_MPI-ESM1-2-HR_r2i1p1f1`` -> ``MPI-ESM1-2-HR``."""
    parts = str(run).split("_")
    return parts[1] if len(parts) >= 3 else str(run)


def _band_shares(values: pd.Series, medium: float, high: float) -> str:
    n = max(len(values), 1)
    low = (values < medium).sum() / n
    hi = (values >= high).sum() / n
    return f"{low * 100:5.1f} / {(1 - low - hi) * 100:5.1f} / {hi * 100:5.1f}"


def _print_category_table(out: pd.DataFrame, thresholds) -> None:
    """Low / medium / high share of cells, per PET method and horizon.

    The decision question is whether a method *ranks* -- a spread of bands --
    not where its median sits. Each cell's ensemble median is banded two ways:
    over runs (every member one vote) and over GCMs (members averaged first,
    one vote per model: ensemble_handling.md decision 2).
    """
    cols = ["spei_hargreaves", "spei_penman"]
    per_run = out.groupby(["site", "horizon"])[cols].median()
    per_gcm = (
        out.assign(_gcm=out.gcm.map(_gcm_of))
        .groupby(["site", "horizon", "_gcm"])[cols]
        .mean()
        .groupby(["site", "horizon"])
        .median()
    )
    print("\n  BANDS — share of cells low / medium / high (%), cell = ensemble median")
    for medium, high in thresholds:
        print(f"\n  thresholds {medium:.2f} / {high:.2f}")
        for label, med in (("per run", per_run), ("per GCM", per_gcm)):
            for h, _, _ in HORIZONS:
                if h not in med.index.get_level_values("horizon"):
                    continue
                x = med.xs(h, level="horizon")
                print(
                    f"    {label:8s} {h:12s} HS {_band_shares(x.spei_hargreaves, medium, high)}"
                    f"   PM {_band_shares(x.spei_penman, medium, high)}"
                )


if __name__ == "__main__":
    sys.exit(main())
