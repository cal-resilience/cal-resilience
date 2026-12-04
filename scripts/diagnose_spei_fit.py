#!/usr/bin/env python
"""Find which real series make the Pearson Type III SPEI fit fail (#196).

A CDCR run emits 388 warnings, every one reporting 12/12 monthly fits failed.
The framework then computes SPEI from ``loc = scale = skew = 0`` -- a degenerate
distribution, not an alternative one -- and the resulting values look entirely
ordinary in the workbook. Nothing distinguishes them from a proper fit.

Two things are known and one is not.

**Known.** The raise condition, from ``climate_indices/lmoments.py``::

    if (lmoments[1] <= 0.0) or (abs(lmoments[2]) >= 1.0):
        raise ValueError("Unable to calculate Pearson Type III parameters ...")

so it is L-scale <= 0 (no dispersion among a calendar month's 30 calibration
values) or |L-skew| >= 1. It is NOT the "extensive zero precipitation" the
warning text suggests -- that is a separate ``InsufficientDataError`` path with
a threshold of 4 non-zero values, which 30 years rarely trips.

**Known.** All-NaN input is *not* the cause. An all-NaN series returns all-NaN
SPEI without attempting a fit and emits nothing, so the off-grid cells of #199
explain the 6 NaN drought fractions but not the 388 warnings.

**Not known.** Which real series actually fail. Synthetic arid series -- zero
precipitation April-October, always-negative P-PET -- fit without complaint, so
the trigger is a distributional property of specific cells and has to be read
off the real data rather than constructed.

This reads the fitted parameters directly rather than listening for the library's
warning, because ``climate_indices`` logs through structlog and its warnings are
invisible to a stdlib handler (verified: zero records captured). The all-zero
parameter tuple is the degenerate signature.

Usage::

    python scripts/diagnose_spei_fit.py --portfolio data/interim/validation_cdcr.parquet
    python scripts/diagnose_spei_fit.py --portfolio spi --agency CDCR --limit 40

Writes a per-(cell, month) CSV and prints a summary of what the failures have in
common.
"""

from __future__ import annotations

import argparse
import logging
import pathlib

import numpy as np
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("diagnose_spei")

CALIBRATION_START = 1961
CALIBRATION_END = 1990
#: The extended historical record drought.py feeds the SPEI pipeline.
HIST_START, HIST_END = 1961, 2014
SCALE = 12


def _fit_one_month(values: np.ndarray) -> dict:
    """Fit one calendar month's calibration values; describe success or failure.

    Mirrors ``climate_indices.compute.calculate_time_step_params`` closely enough
    to attribute the failure, while recording the diagnostics that function
    discards.
    """
    from climate_indices import lmoments

    finite = values[np.isfinite(values)]
    out: dict = {
        "n": int(values.size),
        "n_finite": int(finite.size),
        "variance": float(np.var(finite)) if finite.size else np.nan,
        "n_unique": int(np.unique(np.round(finite, 10)).size) if finite.size else 0,
        "min": float(finite.min()) if finite.size else np.nan,
        "max": float(finite.max()) if finite.size else np.nan,
    }
    try:
        lm = lmoments._estimate_lmoments(finite)
        out["l_location"], out["l_scale"], out["l_skew"] = (
            float(lm[0]),
            float(lm[1]),
            float(lm[2]),
        )
    except Exception as exc:
        out["l_location"] = out["l_scale"] = out["l_skew"] = np.nan
        out["failed"] = True
        out["cause"] = f"lmoment estimation raised: {type(exc).__name__}"
        return out

    if out["l_scale"] <= 0.0:
        out["failed"], out["cause"] = True, "L-scale <= 0 (no dispersion)"
    elif abs(out["l_skew"]) >= 1.0:
        out["failed"], out["cause"] = True, "|L-skew| >= 1 (out of range)"
    else:
        out["failed"], out["cause"] = False, ""
    return out


def _accumulate(monthly: np.ndarray, scale: int = SCALE) -> np.ndarray:
    """Rolling ``scale``-month sum, the SPEI-12 aggregation. First
    ``scale - 1`` entries are NaN, exactly as climate_indices produces."""
    out = np.full(monthly.shape, np.nan, dtype=float)
    csum = np.cumsum(np.nan_to_num(monthly, nan=0.0))
    valid = ~np.isnan(monthly)
    vsum = np.cumsum(valid.astype(int))
    for i in range(scale - 1, monthly.size):
        lo = i - scale
        total = csum[i] - (csum[lo] if lo >= 0 else 0.0)
        n_valid = vsum[i] - (vsum[lo] if lo >= 0 else 0)
        out[i] = total if n_valid == scale else np.nan
    return out


def diagnose_cell(lat: float, lon: float) -> list[dict]:
    """Per-calendar-month fit diagnostics for one LOCA2 cell."""
    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.cal_adapt import loca2_cell_center, snap_to_loca2_cell
    from cal_resilience.data_sources.registry import get_source

    # _drought_utils, not _climate_utils -- these are the helpers drought.py
    # itself imports, and the point of this script is to reproduce exactly what
    # the assessment computes, not something adjacent to it.
    from cal_resilience.hazards._drought_utils import (
        daily_pet_hargreaves,
        daily_to_monthly,
        kelvin_to_celsius,
        precip_to_mm_per_day,
    )

    load_builtin_data_sources()
    src = get_source("cal_adapt")
    cell = snap_to_loca2_cell(lat, lon)

    def fetch(var: str):
        return src.fetch_point_cached(
            var,
            lat,
            lon,
            "historical",
            HIST_START,
            HIST_END,
            timescale="daily",
            downscaling_method="Statistical",
        )

    pr, tmin, tmax = fetch("pr"), fetch("tasmin"), fetch("tasmax")
    # pr arrives as a flux (kg m-2 s-1); SPEI needs mm/day. PET at the cell
    # centre. Both as drought.py computes them (#383).
    pr = pr.copy(data=precip_to_mm_per_day(pr.values, pr.attrs.get("units")))
    pet_lat, _ = loca2_cell_center(lat, lon)
    n_members = int(pr.sizes.get("simulation", 1))
    rows: list[dict] = []

    for m in range(n_members):

        def member(da, _m=m):
            # _m bound at definition: the closure is called inside this
            # iteration, but a late-binding read of `m` would be a real bug the
            # moment anyone defers the call.
            return da.isel(simulation=_m) if "simulation" in da.dims else da

        pr_m, tmin_m, tmax_m = member(pr), member(tmin), member(tmax)
        time_index = pd.to_datetime(pr_m["time"].values)
        gcm = str(pr.coords["simulation"].values[m]) if "simulation" in pr.dims else "single"

        # Same conversion drought.py uses, rather than a hand-rolled -273.15.
        tmin_c = kelvin_to_celsius(np.asarray(tmin_m.values, dtype=float))
        tmax_c = kelvin_to_celsius(np.asarray(tmax_m.values, dtype=float))
        pet = daily_pet_hargreaves(
            daily_tmin_celsius=tmin_c,
            daily_tmax_celsius=tmax_c,
            latitude_degrees=pet_lat,
            day_of_year=time_index.dayofyear.to_numpy(),
        )
        monthly_p = daily_to_monthly(np.asarray(pr_m.values, dtype=float), time_index)
        monthly_pet = daily_to_monthly(pet, time_index)
        balance = _accumulate(monthly_p - monthly_pet)

        # Slice the calibration window, reshape to (year, calendar month).
        start = (CALIBRATION_START - HIST_START) * 12
        stop = start + (CALIBRATION_END - CALIBRATION_START + 1) * 12
        window = balance[start:stop]
        if window.size % 12:
            continue
        grid = window.reshape(-1, 12)

        for month in range(12):
            r = _fit_one_month(grid[:, month])
            r.update(
                {
                    "cell_i": cell[0],
                    "cell_j": cell[1],
                    "lat": lat,
                    "lon": lon,
                    "gcm": gcm,
                    "month": month + 1,
                }
            )
            rows.append(r)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--portfolio", required=True, help="Parquet path, or 'spi' with --agency.")
    ap.add_argument("--agency")
    ap.add_argument("--limit", type=int, default=0, help="Cap distinct cells (0 = all).")
    ap.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("reports/spei_fit_diagnosis.csv")
    )
    args = ap.parse_args()

    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    if args.portfolio == "spi":
        from cal_resilience.portfolio.spi_loader import load_dgs_spi_portfolio

        pf = load_dgs_spi_portfolio(agency=args.agency)
        pts = [(f.latitude, f.longitude) for f in pf if f.has_coordinates]
    else:
        df = pd.read_parquet(args.portfolio).dropna(subset=["latitude", "longitude"])
        pts = list(zip(df.latitude.astype(float), df.longitude.astype(float), strict=True))

    seen: dict[tuple[int, int], tuple[float, float]] = {}
    for lat, lon in pts:
        seen.setdefault(snap_to_loca2_cell(lat, lon), (lat, lon))
    cells = list(seen.values())
    if args.limit:
        cells = cells[: args.limit]
    log.info("diagnosing %d distinct cell(s)", len(cells))

    rows: list[dict] = []
    for n, (lat, lon) in enumerate(cells, 1):
        try:
            rows.extend(diagnose_cell(lat, lon))
        except Exception as exc:
            log.warning("cell %d/%d (%.4f, %.4f) failed: %r", n, len(cells), lat, lon, exc)
            continue
        log.info("cell %d/%d done (%d rows)", n, len(cells), len(rows))

    if not rows:
        log.error("no rows produced; nothing to report")
        return 1

    df = pd.DataFrame(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out, index=False)

    failed = df[df.failed]
    print(f"\n{'=' * 68}\nSPEI Pearson III fit diagnosis\n{'=' * 68}")
    print(f"  (cell, gcm, month) fits ....... {len(df)}")
    print(f"  failures ...................... {len(failed)}  ({len(failed) / len(df) * 100:.1f}%)")
    if not failed.empty:
        print("\n  cause:")
        for cause, n in failed.cause.value_counts().items():
            print(f"    {n:6d}  {cause}")
        print(
            "\n  cells with >=1 failure ........ "
            f"{failed.groupby(['cell_i', 'cell_j']).ngroups} of {df.groupby(['cell_i', 'cell_j']).ngroups}"
        )
        allfail = df.groupby(["cell_i", "cell_j", "gcm"]).failed.all()
        print(
            f"  (cell, gcm) failing ALL 12 .... {int(allfail.sum())}"
            "   <- the '12/12' the run reports"
        )
        print("\n  failing series look like:")
        for col in ("variance", "n_unique", "l_scale", "l_skew"):
            if col in failed:
                s = failed[col].replace([np.inf, -np.inf], np.nan).dropna()
                if not s.empty:
                    print(
                        f"    {col:10s} min={s.min():.6g}  median={s.median():.6g}  max={s.max():.6g}"
                    )
        print("\n  month distribution:", failed.month.value_counts().sort_index().to_dict())
    print(f"\n  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
