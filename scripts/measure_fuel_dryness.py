#!/usr/bin/env python
"""Measure wildfire compound fire-weather days under candidate fuel-dryness windows.

The fuel-dryness test (wildfire_methodology.md) asks whether the trailing
antecedent precipitation is below its baseline 15th percentile. On a 30-day
window that percentile is exactly 0 in most California cells, so the test as
coded was decided by the moving sum's rounding residue. Corrected 2026-12-03 to
an exact sum over 180 days, from this script's statewide measurement.
This script measures what each candidate gives, for every cached LOCA2 cell
that has the four variables, through the hazard's own code path:

- ``coded_30``: the code through statewide-run-018 (residue included);
- ``exact_<W>``: an exact sum (a rain-free window is 0) over W days, the
  test unchanged (strictly below the baseline p15);
- ``exact_30_le``: an exact 30-day sum, a day counted dry when its sum is at
  or below the p15 (so a rain-free 30 days counts when the p15 is 0);
- ``exact_180_full``: as ``exact_180``, but only full windows count. Each
  horizon is read on its own, so its first 179 days otherwise sum a partial
  window, which reads drier than it is.

    python scripts/measure_fuel_dryness.py --out fuel_dryness.csv --workers 16

One row per (cell, horizon, variant): the GCM-vote p17 / p50 / p83 of mean
annual compound days, the ensemble size, and the baseline p15 threshold.
Read-only: it reads the Cal-Adapt cell cache and writes only ``--out``.
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "interim" / "cal_adapt_cache"
WINDOWS = (30, 60, 90, 120, 180)
VARIANTS = ("coded_30", *(f"exact_{w}" for w in WINDOWS), "exact_30_le", "exact_180_full")
FILES = {"historical": "1961_1990", "ssp3-7.0": ("2031_2060", "2070_2099")}
VARIABLES = ("tasmax", "hursmin", "wspeed", "pr")


def coded_antecedent_sum(pr, days: int):
    """The kernel through statewide-run-018: a plain moving sum, residue and all."""
    import bottleneck as bn
    import xarray as xr

    out = bn.move_sum(np.asarray(pr.values), window=days, min_count=1, axis=pr.get_axis_num("time"))
    return xr.DataArray(out, dims=pr.dims, coords=pr.coords)


def exact_antecedent_sum(pr, days: int, *, full_only: bool = False):
    """The kernel since 2026-12-03: a rain-free window sums to exactly 0."""
    import bottleneck as bn
    import xarray as xr

    axis = pr.get_axis_num("time")
    values = np.asarray(pr.values, dtype=np.float64)
    out = bn.move_sum(values, window=days, min_count=1, axis=axis)
    wet = np.where(np.isnan(values), np.nan, (values > 0.0).astype(np.float64))
    wet_days = bn.move_sum(wet, window=days, min_count=1, axis=axis)
    out = np.where(wet_days == 0.0, 0.0, out)
    if full_only:
        index = [slice(None)] * out.ndim
        index[axis] = slice(0, days - 1)
        out[tuple(index)] = np.nan
    return xr.DataArray(out, dims=pr.dims, coords=pr.coords)


def exact_full_antecedent_sum(pr, days: int):
    return exact_antecedent_sum(pr, days, full_only=True)


def complete_cells() -> list[str]:
    """Cells with all four variables cached for the three horizons."""
    base = CACHE / "hursmin" / "statistical_daily" / "historical"
    cells = []
    for d in sorted(base.glob("cell_*")):
        ok = all(
            (CACHE / v / "statistical_daily" / "historical" / d.name / "1961_1990.nc").exists()
            and all(
                (CACHE / v / "statistical_daily" / "ssp3-7.0" / d.name / f"{w}.nc").exists()
                for w in FILES["ssp3-7.0"]
            )
            for v in VARIABLES
        )
        if ok:
            cells.append(d.name)
    return cells


def measure_cell(cell: str) -> list[dict]:
    logging.disable(logging.CRITICAL)
    from cal_resilience import load_config
    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.hazards import _kernels
    from cal_resilience.hazards import wildfire as wf

    load_builtin_data_sources()
    cfg = load_config()
    block = cfg.thresholds.thresholds["wildfire"][wf.COMPOUND_INDICATOR_NAME]
    hazard = wf.WildfireHazard(cfg)
    horizons = cfg.default_horizon_specs()
    _, i, j = cell.split("_")
    lat, lon = (int(i) + 0.5) / 32, (int(j) + 0.5) / 32
    real_thresholds = _kernels.compound_thresholds

    def at_or_below(*a, **k):
        thr = real_thresholds(*a, **k)
        nudged = np.nextafter(thr.precip_ante_low, np.inf)
        return type(thr)(thr.tasmax, thr.vpd_kpa, thr.wspeed, nudged)

    rows = []
    for variant in VARIANTS:
        days = 30 if variant in ("coded_30", "exact_30_le") else int(variant.split("_")[1])
        patches = [patch.dict(block, {"antecedent_precip_days": days})]
        if variant == "exact_180_full":
            patches.append(patch.object(_kernels, "antecedent_sum", exact_full_antecedent_sum))
        elif variant == "coded_30":
            patches.append(patch.object(_kernels, "antecedent_sum", coded_antecedent_sum))
        else:
            patches.append(patch.object(_kernels, "antecedent_sum", exact_antecedent_sum))
        if variant == "exact_30_le":
            patches.append(patch.object(wf, "compound_thresholds", at_or_below))
        for p in patches:
            p.start()
        try:
            out = hazard._compound_triggering(lat, lon, horizons)
        finally:
            for p in reversed(patches):
                p.stop()
        if out is None:
            rows.append({"cell": cell, "variant": variant, "horizon": "ALL", "error": "no result"})
            continue
        for hid, ir in out["indicators"].items():
            md = ir.source_metadata
            rows.append(
                {
                    "cell": cell,
                    "lat": round(lat, 5),
                    "lon": round(lon, 5),
                    "variant": variant,
                    "horizon": hid,
                    "p17": ir.p17,
                    "p50": ir.p50,
                    "p83": ir.p83,
                    "n_gcm": len(ir.ensemble or ()),
                    "precip_ante_low": md["baseline_thresholds"]["precip_ante_low"],
                    "error": "",
                }
            )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0, help="first N cells only (a smoke test)")
    args = ap.parse_args()
    cells = complete_cells()
    if args.limit:
        cells = cells[: args.limit]
    print(f"{len(cells)} cells with tasmax, hursmin, wspeed and pr cached", flush=True)
    fields = ["cell", "lat", "lon", "variant", "horizon", "p17", "p50", "p83", "n_gcm"]
    fields += ["precip_ante_low", "error"]
    done = 0
    with args.out.open("w", newline="") as fh, ProcessPoolExecutor(args.workers) as pool:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for rows in pool.map(measure_cell, cells, chunksize=4):
            w.writerows(rows)
            done += 1
            if done % 100 == 0:
                print(f"{done}/{len(cells)} cells", flush=True)
    print(f"wrote {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
