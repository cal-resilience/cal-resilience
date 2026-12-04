#!/usr/bin/env python
"""Does SPI saturate the way SPEI does? (#248, #6)

The statewide run returns drought `high` for all 26,206 facilities, `low` today
and `high` over service life, with no `medium` anywhere in California. The
hypothesis is that the saturation comes from the PET term:

    SPEI = f(precipitation - PET),   PET = g(temperature)

Under SSP3-7.0 temperature rises everywhere, so PET rises everywhere, so SPEI
falls everywhere. SPI drops the PET term entirely.

* If SPI does **not** saturate, the mechanism is confirmed and reporting the
  pair separates "getting hotter" from "getting drier".
* If SPI **does** saturate, the hypothesis is wrong -- the saturation is a
  precipitation signal or an artefact of the baseline choice -- and the drought
  reframing has to go somewhere else entirely.

This mirrors ``hazards/drought.py`` exactly: same calibration window, same
12-month scale, same Pearson Type III distribution, same -1.0 cutoff, same
horizons. It changes ONE thing, the index, so any difference is attributable.

**Cache-only by default.** ``fetch_point_cached`` silently falls back to a live
S3 fetch on a miss, and 62 GCMs x 85 years per site over a slow link presents
as a hang with no output -- a first attempt at this sat at 0% CPU for 34
minutes before that was diagnosed. ``--allow-fetch`` opts in; the default
refuses and names the missing spec.

Usage::

    # on a box with a warm cache (the EC2 statewide box)
    python scripts/diagnose_spi_vs_spei.py --portfolio data/interim/full_spi_statewide.parquet --cells 40

    # or against explicit points
    python scripts/diagnose_spi_vs_spei.py --cells 12
"""

from __future__ import annotations

import argparse
import logging
import pathlib
import sys

import numpy as np
import pandas as pd

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("spi_vs_spei")

HORIZONS = [("baseline", 1961, 1990), ("mid_century", 2031, 2060), ("end_century", 2070, 2099)]


def _spi_series(monthly_precip_mm, *, data_start_year: int, scale: int, cal0: int, cal1: int):
    """SPI with the framework's SPEI settings, minus the PET term."""
    from climate_indices import compute, indices

    return indices.spi(
        values=np.asarray(monthly_precip_mm, dtype=float),
        scale=scale,
        distribution=indices.Distribution.pearson,
        data_start_year=data_start_year,
        calibration_year_initial=cal0,
        calibration_year_final=cal1,
        periodicity=compute.Periodicity.monthly,
    )


def _cached_path_exists(src, variable, scenario, y0, y1, lat, lon) -> bool:
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    i, j = snap_to_loca2_cell(lat, lon)
    return src.cell_cache_path(
        variable, scenario, y0, y1, i, j, timescale="daily", downscaling_method="Statistical"
    ).exists()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--portfolio", help="Parquet to draw cells from; omit for built-in points.")
    ap.add_argument("--cells", type=int, default=12, help="Distinct cells to sample.")
    ap.add_argument("--allow-fetch", action="store_true", help="Permit live S3 fetches on a miss.")
    ap.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("reports/spi_vs_spei_diagnostic.csv")
    )
    args = ap.parse_args()

    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.cal_adapt import loca2_cell_center, snap_to_loca2_cell
    from cal_resilience.data_sources.registry import get_source
    from cal_resilience.hazards._drought_utils import (
        CALIBRATION_YEAR_FINAL,
        CALIBRATION_YEAR_INITIAL,
        DEFAULT_DROUGHT_CUTOFF,
        DEFAULT_SPEI_SCALE,
        compute_spei_series,
        daily_pet_hargreaves,
        daily_to_monthly,
        drought_fraction,
        kelvin_to_celsius,
        precip_to_mm_per_day,
        subset_monthly_to_year_range,
    )

    load_builtin_data_sources()
    src = get_source("cal_adapt")
    start = CALIBRATION_YEAR_INITIAL

    if args.portfolio:
        df = pd.read_parquet(args.portfolio).dropna(subset=["latitude", "longitude"])
        seen: dict[tuple[int, int], tuple[str, float, float]] = {}
        for r in df.itertuples():
            cell = snap_to_loca2_cell(float(r.latitude), float(r.longitude))
            seen.setdefault(
                cell, (str(getattr(r, "county", "?")), float(r.latitude), float(r.longitude))
            )
        points = [(f"{c}_{i}", la, lo) for i, (c, la, lo) in enumerate(seen.values())]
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

    specs = [("historical", start, 2014), ("ssp3-7.0", 2015, 2099)]
    if not args.allow_fetch:
        usable = []
        for name, lat, lon in points:
            if all(
                _cached_path_exists(src, v, sc, y0, y1, lat, lon)
                for v in ("pr", "tasmin", "tasmax")
                for sc, y0, y1 in specs
            ):
                usable.append((name, lat, lon))
        skipped = len(points) - len(usable)
        if skipped:
            print(f"  {skipped} point(s) not fully cached — skipped (use --allow-fetch to fetch)")
        points = usable
        if not points:
            print(
                "\nNo point has all six specs cached (pr/tasmin/tasmax x historical+ssp3-7.0).\n"
                "Run this on a box with a warm Cal-Adapt cache, or pass --allow-fetch and\n"
                "expect a long wait: 62 GCMs x 85 years per point, per variable."
            )
            return 2

    points = points[: args.cells]
    print(f"  computing over {len(points)} cell(s)...", flush=True)

    rows: list[dict] = []
    for n, (name, lat, lon) in enumerate(points, 1):
        data = {}
        for var in ("pr", "tasmin", "tasmax"):
            for scenario, y0, y1 in specs:
                data[(var, scenario)] = src.fetch_point_cached(
                    var,
                    lat,
                    lon,
                    scenario,
                    y0,
                    y1,
                    timescale="daily",
                    downscaling_method="Statistical",
                )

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

        # By LABEL, not position: the historical and ssp3-7.0 stores carry
        # different member counts, so isel(simulation=k) indexes a different
        # model in each -- and past the end of the shorter one.
        # Across EVERY (variable, scenario), not just pr. LOCA2 daily publishes
        # different member counts per variable; pr/tasmin/tasmax happen to agree
        # at 15 today, but nothing enforces that, and the PM diagnostic hit a
        # KeyError from exactly this assumption once rsds/wspeed joined the set.
        common = sorted(
            set.intersection(*(set(lab(arr)) for arr in data.values())),
            key=lambda g: lab(data[("pr", "historical")]).index(g),
        )

        for gcm in common:

            def member(da, _g=gcm):
                return da.sel(simulation=_g) if "simulation" in da.dims else da

            def joined(var, _m=member, _d=data):
                # _d bound at definition alongside _m: both are loop variables,
                # and a late-binding read of either would silently use the last
                # cell's arrays for every member.
                return np.concatenate(
                    [_m(_d[(var, "historical")]).values, _m(_d[(var, "ssp3-7.0")]).values]
                ).astype(float)

            time = pd.to_datetime(
                np.concatenate(
                    [
                        data[("pr", "historical")]["time"].values,
                        data[("pr", "ssp3-7.0")]["time"].values,
                    ]
                )
            )
            monthly_p = daily_to_monthly(joined("pr"), time)
            monthly_pet = daily_to_monthly(
                daily_pet_hargreaves(
                    daily_tmin_celsius=kelvin_to_celsius(joined("tasmin")),
                    daily_tmax_celsius=kelvin_to_celsius(joined("tasmax")),
                    latitude_degrees=pet_lat,
                    day_of_year=time.dayofyear.to_numpy(),
                ),
                time,
            )

            spei = compute_spei_series(
                monthly_precip_mm=monthly_p, monthly_pet_mm=monthly_pet, data_start_year=start
            )
            spi = _spi_series(
                monthly_p,
                data_start_year=start,
                scale=DEFAULT_SPEI_SCALE,
                cal0=CALIBRATION_YEAR_INITIAL,
                cal1=CALIBRATION_YEAR_FINAL,
            )
            for hname, y0, y1 in HORIZONS:
                kw = dict(data_start_year=start, horizon_start_year=y0, horizon_end_year=y1)
                rows.append(
                    {
                        "site": name,
                        "gcm": gcm,
                        "horizon": hname,
                        "spei_fraction": drought_fraction(subset_monthly_to_year_range(spei, **kw)),
                        "spi_fraction": drought_fraction(subset_monthly_to_year_range(spi, **kw)),
                    }
                )
        print(f"    [{n}/{len(points)}] {name}: {len(common)} GCM(s)", flush=True)

    if not rows:
        print("nothing computed")
        return 1

    out = pd.DataFrame(rows)
    print(
        f"\n{'=' * 76}\nSPI vs SPEI drought fraction (cutoff {DEFAULT_DROUGHT_CUTOFF})\n{'=' * 76}"
    )
    print(f"  {len(out)} (cell, GCM, horizon) rows from {out.site.nunique()} cells\n")
    for h, _, _ in HORIZONS:
        sub = out[out.horizon == h]
        if sub.empty:
            continue
        print(f"  {h}")
        for col, label in (("spei_fraction", "SPEI"), ("spi_fraction", "SPI ")):
            v = sub[col].dropna()
            print(
                f"    {label}  min={v.min():.3f}  p25={v.quantile(.25):.3f}  med={v.median():.3f}"
                f"  p75={v.quantile(.75):.3f}  max={v.max():.3f}   >=0.90: {(v >= 0.90).mean() * 100:5.1f}%"
            )
        print()

    print("  THE TEST — median fraction, baseline -> end-century:")
    for col, label in (("spei_fraction", "SPEI"), ("spi_fraction", "SPI ")):
        b = out[out.horizon == "baseline"][col].median()
        e = out[out.horizon == "end_century"][col].median()
        print(f"    {label}  {b:.3f} -> {e:.3f}   (drift {e - b:+.3f})")
    print(
        "\n  A large SPEI drift with a small SPI drift confirms the PET mechanism.\n"
        "  Both drifting means the saturation is not PET-driven and the drought\n"
        "  reframing needs a different basis."
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(args.out, index=False)
    print(f"\n  wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
