"""Cross-check the LOCA2 temperature inputs against NASA POWER, regionally.

The ETo validation to date tests the *implementation* against CIMIS station
inputs and, as ``projected_eto_dataset.md`` says, cannot validate the LOCA2
inputs the framework actually runs on (docs/methods/nasa_power_assessment.md,
use 1; issue #247). NASA POWER -- a different lineage (MERRA-2 reanalysis) -- can
cross-check those inputs at **regional aggregate scale**, which point stations
cannot.

This is the first, cache-friendly slice: **temperature** (daily max/min), the
LOCA2 driver already cached historically, so it runs with no new LOCA2 S3 pull.
Solar (rsds) and humidity are not cached and are left for a follow-on; POWER's
EVPTRNS is actual ET (not reference ETo) and is a separate cross-check.

Method. Collapse the SPI structure layer to POWER (~55 km) cells; for each cell,
read the cached LOCA2 tasmax/tasmin for the facility cells inside it (1/32 deg),
take the ensemble median, and the 1991-2014 mean of daily max/min (K -> degC).
Compare against POWER T2M_MAX / T2M_MIN over the same cell and period. POWER is
~300x coarser by area, so this is a regional check, never a per-building one.

Run (POWER live for T2M_MAX/T2M_MIN, cache-first; LOCA2 read from disk cache):
    python scripts/crosscheck_power_vs_loca2_temp.py --cells 40
"""

from __future__ import annotations

import argparse
import glob
import math
from pathlib import Path

import numpy as np

from cal_resilience.data_sources._nasa_power import NasaPowerSource

POWER_LAT_STEP, POWER_LON_STEP = 0.5, 0.625
LOCA2_CACHE = Path("data/interim/cal_adapt_cache")
SPI_STRUCTURES = Path("data/interim/dgs_spi/structures.geoparquet")
KELVIN = 273.15
OVERLAP_START, OVERLAP_END = 1991, 2014  # LOCA2 historical ends 2014; POWER from 1981


def loca2_cell_path(var: str, lat: float, lon: float) -> Path | None:
    """Cached LOCA2 historical NetCDF for the 1/32-deg cell of (lat, lon), or None."""
    ci, cj = math.floor(lat * 32), math.floor(lon * 32)
    d = LOCA2_CACHE / var / "statistical_daily" / "historical" / f"cell_{ci:+06d}_{cj:+06d}"
    for name in ("1961_2014.nc", "1961_2014.nc4"):
        if (d / name).exists():
            return d / name
    hits = sorted(glob.glob(str(d / "1961_2014*.nc")))
    return Path(hits[0]) if hits else None


def loca2_mean_c(var: str, paths: set[Path]) -> float | None:
    """Ensemble-median, 1991-2014-mean daily value (degC) averaged over cells."""
    import xarray as xr

    vals = []
    for p in paths:
        ds = xr.open_dataset(p)
        da = ds[next(iter(ds.data_vars))]
        da = da.sel(time=slice(f"{OVERLAP_START}-01-01", f"{OVERLAP_END}-12-31"))
        if "simulation" in da.dims:
            da = da.median("simulation")
        m = float(np.nanmean(da.values))  # some LOCA2 cells are ocean -> all NaN
        ds.close()
        if not math.isnan(m):
            vals.append(m - KELVIN)  # K -> degC
    return float(np.mean(vals)) if vals else None


def spi_cells(n_cells: int):
    import geopandas as gpd

    gdf = gpd.read_parquet(SPI_STRUCTURES)
    df = gdf[["Latitude", "Longitude"]].dropna()
    df = df[df.Latitude.between(32, 42.2) & df.Longitude.between(-125, -114)].copy()
    df["clat"] = (np.round(df.Latitude / POWER_LAT_STEP) * POWER_LAT_STEP).round(4)
    df["clon"] = (np.round(df.Longitude / POWER_LON_STEP) * POWER_LON_STEP).round(4)
    order = df.groupby(["clat", "clon"]).size().sort_values(ascending=False)
    out = []
    for (clat, clon), n in order.head(n_cells).items():
        sub = df[(df.clat == clat) & (df.clon == clon)]
        out.append((float(clat), float(clon), int(n), sub))
    return out


def power_mean_c(src: NasaPowerSource, var: str, clat: float, clon: float) -> float:
    ds = src.daily_point([var], clat, clon, OVERLAP_START, OVERLAP_END)
    v = np.asarray(ds[var].values, dtype=float)
    return float(np.nanmean(v))  # POWER T2M_* already in degC


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cells", type=int, default=40)
    args = ap.parse_args()

    src = NasaPowerSource(allow_live_query=True)
    print(f"POWER vs LOCA2 temperature cross-check, {OVERLAP_START}-{OVERLAP_END}, regional.\n")
    rows = []
    for clat, clon, n_fac, sub in spi_cells(args.cells):
        # cached LOCA2 cells inside this POWER cell (facility cells)
        loca_max = {
            p
            for _, r in sub.iterrows()
            if (p := loca2_cell_path("tasmax", r.Latitude, r.Longitude))
        }
        loca_min = {
            p
            for _, r in sub.iterrows()
            if (p := loca2_cell_path("tasmin", r.Latitude, r.Longitude))
        }
        if not loca_max or not loca_min:
            continue
        try:
            l_max = loca2_mean_c("tasmax", loca_max)
            l_min = loca2_mean_c("tasmin", loca_min)
            p_max = power_mean_c(src, "T2M_MAX", clat, clon)
            p_min = power_mean_c(src, "T2M_MIN", clat, clon)
        except Exception as exc:  # report and continue the sweep
            print(f"  cell ({clat},{clon}): FAILED ({exc!r})")
            continue
        if l_max is None or l_min is None:  # every LOCA2 cell here was ocean/NaN
            continue
        rows.append(
            {
                "clat": clat,
                "clon": clon,
                "n_fac": n_fac,
                "n_loca_cells": len(loca_max),
                "l_max": l_max,
                "p_max": p_max,
                "d_max": l_max - p_max,
                "l_min": l_min,
                "p_min": p_min,
                "d_min": l_min - p_min,
            }
        )

    if not rows:
        print("no comparable cells (no cached LOCA2 temperature in the sampled POWER cells)")
        return

    w = np.array([r["n_fac"] for r in rows], dtype=float)
    d_max = np.array([r["d_max"] for r in rows])
    d_min = np.array([r["d_min"] for r in rows])
    covered = int(w.sum())

    hdr = (
        f"{'cell':>16s} {'nfac':>5s} {'LOCAmax':>7s} {'POWmax':>7s} {'dMAX':>6s} "
        f"{'LOCAmin':>7s} {'POWmin':>7s} {'dMIN':>6s}"
    )
    print(hdr + "\n" + "-" * len(hdr))
    for r in sorted(rows, key=lambda x: -x["n_fac"])[:20]:
        print(
            f"({r['clat']:.1f},{r['clon']:.3f}) {r['n_fac']:5d} "
            f"{r['l_max']:7.1f} {r['p_max']:7.1f} {r['d_max']:+6.1f} "
            f"{r['l_min']:7.1f} {r['p_min']:7.1f} {r['d_min']:+6.1f}"
        )
    print(f"\n{len(rows)} POWER cells ({covered:,} facilities), {OVERLAP_START}-{OVERLAP_END}.")
    print(
        f"LOCA2 - POWER daily-max: facility-weighted mean {np.average(d_max, weights=w):+.2f} C "
        f"(cell range {d_max.min():+.1f}..{d_max.max():+.1f}); "
        f"daily-min {np.average(d_min, weights=w):+.2f} C "
        f"(range {d_min.min():+.1f}..{d_min.max():+.1f})."
    )
    print(
        "  (Positive = LOCA2 warmer than POWER/MERRA-2. Regional cross-check at ~55 km; "
        "LOCA2 is ~3 km, so a nonzero mean is expected from scale + lineage, not error.)"
    )


if __name__ == "__main__":
    main()
