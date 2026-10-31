"""Statewide ETo-bias decomposition, facility-weighted, by elevation (#328, EC2).

The single-cell decomposition (`eto_bias_decomposition.py`, Davis) found the FAO-56
10 m->2 m wind adjustment alone accounts for ~all of the +5.5% high ETo. This runs
it across the portfolio -- every top SPI POWER cell, facility-weighted, banded by
elevation -- to confirm it statewide and, in particular, over **mountain** cells,
where the wind over-prediction is largest (+48% in the #321 sample) and so should
inflate ETo the most.

For each cell it propagates each measured offset through the framework's own
Penman-Monteith on real LOCA2 daily inputs and reports how much ETo moves when the
LOCA2 input is replaced by its cross-check value:
  wind  u2  0.748 -> 0.630   (POWER-observed ratio)
  solar rsds  / 0.939        (CERES, +6%)
  RH    hursmax/min - 5.4 pts (POWER)

A driver whose correction *lowers* ETo biases the framework *high*. Wind is the
one expected to dominate, most over complex terrain.

**Runs on EC2** (LOCA2 6 vars x N cells over 24 years -- in-region S3, cache-first;
prefetch or --allow-fetch). Not a whole-new finding, a statewide confirmation.

    python scripts/eto_bias_decomposition_statewide.py --cells 60 --years 1991-2014
"""

from __future__ import annotations

import argparse

import numpy as np
import xarray as xr

from cal_resilience.data_sources.cal_adapt import CalAdaptSource
from cal_resilience.hazards import _penman_monteith as pm

POWER_LAT_STEP, POWER_LON_STEP = 0.5, 0.625
SPI_STRUCTURES = "data/interim/dgs_spi/structures.geoparquet"
FEET_TO_M = 0.3048

FAO56 = 4.87 / np.log(67.8 * 10.0 - 5.42)  # 0.748
WIND_OBS_RATIO = 0.630  # POWER u2/u10 (#321)
SOLAR_LOCA_OVER_CERES = 0.939  # -6.1% (#324)
RH_OFFSET_PTS = 5.4  # +5.4 pts (#326)


def spi_cells(n_cells: int):
    import geopandas as gpd

    gdf = gpd.read_parquet(SPI_STRUCTURES)
    df = gdf[["Latitude", "Longitude", "Elevation"]].dropna(subset=["Latitude", "Longitude"])
    df = df[df.Latitude.between(32, 42.2) & df.Longitude.between(-125, -114)].copy()
    df["clat"] = (np.round(df.Latitude / POWER_LAT_STEP) * POWER_LAT_STEP).round(4)
    df["clon"] = (np.round(df.Longitude / POWER_LON_STEP) * POWER_LON_STEP).round(4)
    df["elev_m"] = df["Elevation"].clip(-300, 15000) * FEET_TO_M
    g = df.groupby(["clat", "clon"])
    cells = g.agg(
        n=("Latitude", "size"),
        lat=("Latitude", "mean"),
        lon=("Longitude", "mean"),
        elev_m=("elev_m", "median"),
    )
    return cells.sort_values("n", ascending=False).head(n_cells).reset_index()


def eto(tmin, tmax, hmax, hmin, u2, rs_wm2, doy, lat, elev_m) -> np.ndarray:
    return pm.daily_eto_penman_monteith(
        tmin_celsius=tmin,
        tmax_celsius=tmax,
        rh_min_percent=hmin,
        rh_max_percent=hmax,
        wind_speed_ms=u2,
        wind_measurement_height_m=2.0,
        solar_radiation_mj=pm.w_per_m2_to_mj_per_m2_day(rs_wm2),
        day_of_year=doy,
        latitude_degrees=lat,
        elevation_m=elev_m,
    )


def cell_decomp(ca, lat, lon, elev_m, y0, y1) -> dict | None:
    def loca(var):
        da = ca.fetch_point_cached(
            variable=var,
            lat=lat,
            lon=lon,
            scenario="historical",
            start_year=1961,
            end_year=2014,
            timescale="daily",
            downscaling_method="Statistical",
        ).sel(time=slice(f"{y0}-01-01", f"{y1}-12-31"))
        return da.median("simulation") if "simulation" in da.dims else da

    das = {v: loca(v) for v in ("tasmax", "tasmin", "rsds", "hursmax", "hursmin", "wspeed")}
    das = dict(zip(list(das), xr.align(*das.values(), join="inner"), strict=True))
    tmax = das["tasmax"].values - 273.15
    tmin = das["tasmin"].values - 273.15
    rs, hmax, hmin = das["rsds"].values, das["hursmax"].values, das["hursmin"].values
    u10 = das["wspeed"].values
    doy = das["tasmax"]["time"].dt.dayofyear.values
    if np.isnan(rs).all() or np.isnan(u10).all():
        return None
    u2 = FAO56 * u10
    base = float(np.mean(eto(tmin, tmax, hmax, hmin, u2, rs, doy, lat, elev_m)))
    d_wind = float(np.mean(eto(tmin, tmax, hmax, hmin, WIND_OBS_RATIO * u10, rs, doy, lat, elev_m)))
    d_sol = float(
        np.mean(eto(tmin, tmax, hmax, hmin, u2, rs / SOLAR_LOCA_OVER_CERES, doy, lat, elev_m))
    )
    d_rh = float(
        np.mean(
            eto(tmin, tmax, hmax - RH_OFFSET_PTS, hmin - RH_OFFSET_PTS, u2, rs, doy, lat, elev_m)
        )
    )
    return {
        "base": base,
        "wind": 100 * (d_wind - base) / base,
        "solar": 100 * (d_sol - base) / base,
        "rh": 100 * (d_rh - base) / base,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cells", type=int, default=60)
    ap.add_argument("--years", default="1991-2014")
    ap.add_argument("--allow-fetch", action="store_true")
    args = ap.parse_args()
    y0, y1 = (int(x) for x in args.years.split("-"))

    ca = CalAdaptSource()
    cells = spi_cells(args.cells)
    print(
        f"Statewide ETo-bias decomposition, {len(cells)} cells, {args.years} (PM offsets applied).\n"
    )
    rows = []
    for _, c in cells.iterrows():
        try:
            r = cell_decomp(ca, float(c.lat), float(c.lon), float(c.elev_m), y0, y1)
        except Exception as exc:
            if not args.allow_fetch:
                print(
                    f"  cell ({c.clat},{c.clon}) skip: {exc.__class__.__name__} (prefetch/--allow-fetch)"
                )
            continue
        if r is None:
            continue
        r.update(n_fac=int(c.n), elev_m=float(c.elev_m))
        rows.append(r)

    if not rows:
        print("no cells decomposed")
        return
    w = np.array([r["n_fac"] for r in rows], float)
    for k in ("wind", "solar", "rh"):
        arr = np.array([r[k] for r in rows])
        print(
            f"{k:6s} dETo (correct->cross-check): facility-weighted {np.average(arr, weights=w):+.1f}%  (range {arr.min():+.1f}..{arr.max():+.1f})"
        )
    covered = int(w.sum())
    print(f"\n{len(rows)} cells, {covered:,} facilities.")
    print(
        "wind dETo by elevation band (facility-weighted; more negative = ETo more inflated by wind):"
    )
    elev = np.array([r["elev_m"] for r in rows])
    wind = np.array([r["wind"] for r in rows])
    for lo, hi in [(-100, 200), (200, 500), (500, 1000), (1000, 3000)]:
        m = (elev >= lo) & (elev < hi)
        if m.any():
            print(
                f"  {lo:>5}-{hi:<4} m: {np.average(wind[m], weights=w[m]):+5.1f}%  ({int(w[m].sum()):>6,} fac, {int(m.sum())} cells)"
            )
    print(
        "\nReading: if 'wind' is the dominant negative term statewide and grows with elevation, "
        "the FAO-56\nadjustment (#317) is the +5.5% high ETo across the portfolio, worst over "
        "complex terrain -- as expected."
    )


if __name__ == "__main__":
    main()
