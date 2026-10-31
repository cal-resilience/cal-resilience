"""Cross-check the LOCA2 solar (rsds) inputs against NASA POWER, regionally.

The second driver of the #247 input cross-check (memo use 1), and the one the
memo flags as most wanted: downwelling shortwave (`rsds`) constrains the
Penman-Monteith ensemble and has no independent projected cross-check today.

Unlike temperature, LOCA2 `rsds` is **not cached** historically, so this pulls it
from S3 for a small, facility-weighted sample of cells; POWER solar lives in the
separate 1-degree `syn1deg` store (CERES, 2001-present, ~100 km -- ~1000x coarser
than LOCA2 by area, so this is a regional check). Both fields are downwelling
shortwave in W m-2, directly comparable. Overlap 2005-2014 (POWER solar from 2001,
LOCA2 historical to 2014). This is a cross-check between two independent estimates
-- POWER/CERES is satellite-derived, not station observation -- not a validation.

Run (LOCA2 rsds + POWER solar both from S3; cache-first; keep --cells small):
    python scripts/crosscheck_power_vs_loca2_solar.py --cells 8
"""

from __future__ import annotations

import argparse

import numpy as np

from cal_resilience.data_sources._nasa_power import NasaPowerSource
from cal_resilience.data_sources.cal_adapt import CalAdaptSource

POWER_LAT_STEP, POWER_LON_STEP = 0.5, 0.625
SPI_STRUCTURES = "data/interim/dgs_spi/structures.geoparquet"
OVERLAP_START, OVERLAP_END = 2005, 2014
POWER_SOLAR = "ALLSKY_SFC_SW_DWN"

# Convert a POWER daily solar value to a mean W m-2, keyed on the store's units.
_TO_WM2 = {"W m-2": 1.0, "W/m^2": 1.0, "MJ/m^2/day": 11.574, "kW-hr/m^2/day": 41.667}


def spi_cells(n_cells: int):
    """Top-N POWER (~55 km) cells by SPI facility count, with a land centroid."""
    import geopandas as gpd

    gdf = gpd.read_parquet(SPI_STRUCTURES)
    df = gdf[["Latitude", "Longitude"]].dropna()
    df = df[df.Latitude.between(32, 42.2) & df.Longitude.between(-125, -114)].copy()
    df["clat"] = (np.round(df.Latitude / POWER_LAT_STEP) * POWER_LAT_STEP).round(4)
    df["clon"] = (np.round(df.Longitude / POWER_LON_STEP) * POWER_LON_STEP).round(4)
    g = df.groupby(["clat", "clon"])
    cells = g.agg(n=("Latitude", "size"), lat=("Latitude", "mean"), lon=("Longitude", "mean"))
    return cells.sort_values("n", ascending=False).head(n_cells).reset_index()


def loca2_rsds_wm2(ca: CalAdaptSource, lat: float, lon: float) -> float | None:
    da = ca.fetch_point_cached(
        variable="rsds",
        lat=lat,
        lon=lon,
        scenario="historical",
        start_year=OVERLAP_START,
        end_year=OVERLAP_END,
        timescale="daily",
        downscaling_method="Statistical",
    )
    if "simulation" in da.dims:
        da = da.median("simulation")
    m = float(np.nanmean(da.values))  # W m-2
    return None if np.isnan(m) else m


def power_solar_wm2(p: NasaPowerSource, lat: float, lon: float) -> float:
    ds = p.daily_point([POWER_SOLAR], lat, lon, OVERLAP_START, OVERLAP_END, collection="syn1deg")
    v = ds[POWER_SOLAR]
    factor = _TO_WM2.get(str(v.attrs.get("units", "W m-2")).strip())
    if factor is None:
        raise ValueError(f"unhandled POWER solar units {v.attrs.get('units')!r}")
    return float(np.nanmean(v.values)) * factor


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cells", type=int, default=8)
    args = ap.parse_args()

    ca = CalAdaptSource()
    p = NasaPowerSource(allow_live_query=True)
    print(
        f"POWER (syn1deg, ~100 km) vs LOCA2 rsds, {OVERLAP_START}-{OVERLAP_END}, W/m2, regional.\n"
    )

    rows = []
    for _, c in spi_cells(args.cells).iterrows():
        try:
            loca = loca2_rsds_wm2(ca, float(c.lat), float(c.lon))
            powr = power_solar_wm2(p, float(c.lat), float(c.lon))
        except Exception as exc:  # report and continue the sweep
            print(f"  cell ({c.clat},{c.clon}): FAILED ({exc!r})")
            continue
        if loca is None:
            continue
        rows.append(
            {
                "clat": c.clat,
                "clon": c.clon,
                "n_fac": int(c.n),
                "loca": loca,
                "powr": powr,
                "d": loca - powr,
                "pct": 100.0 * (loca - powr) / powr,
            }
        )

    if not rows:
        print("no comparable cells")
        return

    w = np.array([r["n_fac"] for r in rows], dtype=float)
    d = np.array([r["d"] for r in rows])
    pct = np.array([r["pct"] for r in rows])
    hdr = f"{'cell':>16s} {'nfac':>5s} {'LOCArsds':>8s} {'POWsolar':>8s} {'diff':>6s} {'%diff':>6s}"
    print(hdr + "\n" + "-" * len(hdr))
    for r in sorted(rows, key=lambda x: -x["n_fac"]):
        print(
            f"({r['clat']:.1f},{r['clon']:.3f}) {r['n_fac']:5d} "
            f"{r['loca']:8.1f} {r['powr']:8.1f} {r['d']:+6.1f} {r['pct']:+5.1f}%"
        )
    print(
        f"\n{len(rows)} cells ({int(w.sum()):,} facilities), {OVERLAP_START}-{OVERLAP_END}, W/m2."
    )
    print(
        f"LOCA2 - POWER solar: facility-weighted mean {np.average(d, weights=w):+.1f} W/m2 "
        f"({np.average(pct, weights=w):+.1f}%), cell range {d.min():+.1f}..{d.max():+.1f}."
    )
    print(
        "  (POWER/CERES is satellite-derived, ~100 km, not station observation -- a "
        "cross-check between independent estimates, not a validation.)"
    )


if __name__ == "__main__":
    main()
