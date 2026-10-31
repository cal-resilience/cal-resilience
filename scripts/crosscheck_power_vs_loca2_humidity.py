"""Cross-check the LOCA2 humidity inputs against NASA POWER, regionally.

The third and last driver of the #247 input cross-check (memo use 1), and the
softest. LOCA2 publishes `hursmax`/`hursmin` (daily max/min relative humidity),
not a mean; POWER carries mean `RH2M` only, no bounds. So this compares LOCA2
mean-RH ~ (hursmax + hursmin)/2 against POWER `RH2M`, both in percent.

Two caveats travel with this one. (hursmax + hursmin)/2 is a proxy for the daily
mean RH, not the true mean. And RH is *not* the quantity Penman-Monteith consumes
-- that is actual vapour pressure e_a, which is temperature-dependent -- so a
clean-agreeing RH does not by itself clear the e_a term. This slice is the
interpretable first look; an e_a comparison is the follow-on.

LOCA2 humidity is not cached, so this pulls hursmax + hursmin from S3 for a small,
facility-weighted sample; POWER `RH2M` is merra2 (~55 km). Overlap 2005-2014. A
cross-check between two independent estimates (POWER/MERRA-2 is a reanalysis, not
station observation), not a validation.

Run (LOCA2 hursmax+hursmin from S3, cache-first; keep --cells small):
    python scripts/crosscheck_power_vs_loca2_humidity.py --cells 6
"""

from __future__ import annotations

import argparse

import numpy as np

from cal_resilience.data_sources._nasa_power import NasaPowerSource
from cal_resilience.data_sources.cal_adapt import CalAdaptSource

POWER_LAT_STEP, POWER_LON_STEP = 0.5, 0.625
SPI_STRUCTURES = "data/interim/dgs_spi/structures.geoparquet"
OVERLAP_START, OVERLAP_END = 2005, 2014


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


def _loca2_annual_mean(ca: CalAdaptSource, var: str, lat: float, lon: float) -> float:
    da = ca.fetch_point_cached(
        variable=var,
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
    return float(np.nanmean(da.values))


def loca2_mean_rh(ca: CalAdaptSource, lat: float, lon: float) -> float | None:
    hi = _loca2_annual_mean(ca, "hursmax", lat, lon)
    lo = _loca2_annual_mean(ca, "hursmin", lat, lon)
    m = 0.5 * (hi + lo)  # proxy for daily-mean RH, percent
    return None if np.isnan(m) else m


def power_rh(p: NasaPowerSource, lat: float, lon: float) -> float:
    ds = p.daily_point(["RH2M"], lat, lon, OVERLAP_START, OVERLAP_END)
    return float(np.nanmean(ds["RH2M"].values))  # percent


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cells", type=int, default=6)
    args = ap.parse_args()

    ca = CalAdaptSource()
    p = NasaPowerSource(allow_live_query=True)
    print(f"POWER RH2M vs LOCA2 mean-RH ((hursmax+hursmin)/2), {OVERLAP_START}-{OVERLAP_END}, %.\n")

    rows = []
    for _, c in spi_cells(args.cells).iterrows():
        try:
            loca = loca2_mean_rh(ca, float(c.lat), float(c.lon))
            powr = power_rh(p, float(c.lat), float(c.lon))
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
            }
        )

    if not rows:
        print("no comparable cells")
        return

    w = np.array([r["n_fac"] for r in rows], dtype=float)
    d = np.array([r["d"] for r in rows])  # RH points (LOCA2 - POWER)
    hdr = f"{'cell':>16s} {'nfac':>5s} {'LOCArh':>7s} {'POWrh':>7s} {'diff':>6s}"
    print(hdr + "\n" + "-" * len(hdr))
    for r in sorted(rows, key=lambda x: -x["n_fac"]):
        print(
            f"({r['clat']:.1f},{r['clon']:.3f}) {r['n_fac']:5d} "
            f"{r['loca']:7.1f} {r['powr']:7.1f} {r['d']:+6.1f}"
        )
    print(f"\n{len(rows)} cells ({int(w.sum()):,} facilities), {OVERLAP_START}-{OVERLAP_END}, %RH.")
    print(
        f"LOCA2 - POWER mean-RH: facility-weighted {np.average(d, weights=w):+.1f} RH points "
        f"(cell range {d.min():+.1f}..{d.max():+.1f})."
    )
    print(
        "  (LOCA2 mean-RH is (hursmax+hursmin)/2, a proxy; RH is not the e_a term "
        "Penman-Monteith consumes. POWER/MERRA-2 is a reanalysis, not station obs -- "
        "a cross-check, not a validation.)"
    )


if __name__ == "__main__":
    main()
