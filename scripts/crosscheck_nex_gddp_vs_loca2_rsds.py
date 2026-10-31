"""Projected-rsds cross-check: NEX-GDDP-CMIP6 vs LOCA2 (#334 / #319).

The first *independent projected* solar cross-check. LOCA2's projected `rsds`
constrains the Penman-Monteith ensemble and had no independent projected check;
NASA POWER's future product is NEX-GDDP-CMIP6, public/anonymous on AWS Open Data.
NEX (NASA Earth Exchange, BCSD downscaling) and LOCA2 (LOCA downscaling) are two
independent downscalings of CMIP6, so comparing their projected `rsds` at a future
horizon is a genuine cross-check.

Both `rsds` fields are downwelling shortwave in W m-2 (probe-confirmed). NEX-GDDP
is 0.25 deg (~25 km) vs LOCA2 1/32 deg (~3 km), so this is regional -- a
cross-check, not a scoring input -- and the coastal point-vs-areal caveat from
#325 applies. Scenario `ssp370` matches LOCA2 `ssp3-7.0`; horizon 2045-2054.

First cut: ONE NEX model (ACCESS-CM2) vs the LOCA2 ensemble median. A single model
carries internal variability the LOCA2 median does not; a multi-model NEX mean is
the obvious extension. Read NEX direct from anon S3; LOCA2 via the framework.

Run (LOCA2 projected rsds from S3 + NEX from anon S3; keep --cells small):
    python scripts/crosscheck_nex_gddp_vs_loca2_rsds.py --cells 4
"""

from __future__ import annotations

import argparse

import numpy as np

from cal_resilience.data_sources.cal_adapt import CalAdaptSource

POWER_LAT_STEP, POWER_LON_STEP = 0.5, 0.625
SPI_STRUCTURES = "data/interim/dgs_spi/structures.geoparquet"
START, END = 2045, 2054
SCENARIO_LOCA2 = "ssp3-7.0"
NEX_MODEL, NEX_SCENARIO, NEX_VARIANT = "ACCESS-CM2", "ssp370", "r1i1p1f1"
NEX_ROOT = f"nex-gddp-cmip6/NEX-GDDP-CMIP6/{NEX_MODEL}/{NEX_SCENARIO}/{NEX_VARIANT}/rsds"


def spi_cells(n_cells: int):
    import geopandas as gpd

    gdf = gpd.read_parquet(SPI_STRUCTURES)
    df = gdf[["Latitude", "Longitude"]].dropna()
    df = df[df.Latitude.between(32, 42.2) & df.Longitude.between(-125, -114)].copy()
    df["clat"] = (np.round(df.Latitude / POWER_LAT_STEP) * POWER_LAT_STEP).round(4)
    df["clon"] = (np.round(df.Longitude / POWER_LON_STEP) * POWER_LON_STEP).round(4)
    g = df.groupby(["clat", "clon"])
    cells = g.agg(n=("Latitude", "size"), lat=("Latitude", "mean"), lon=("Longitude", "mean"))
    return cells.sort_values("n", ascending=False).head(n_cells).reset_index()


def loca2_rsds(ca: CalAdaptSource, lat: float, lon: float) -> float | None:
    da = ca.fetch_point_cached(
        variable="rsds",
        lat=lat,
        lon=lon,
        scenario=SCENARIO_LOCA2,
        start_year=START,
        end_year=END,
        timescale="daily",
        downscaling_method="Statistical",
    )
    if "simulation" in da.dims:
        da = da.median("simulation")
    m = float(np.nanmean(da.values))
    return None if np.isnan(m) else m


def nex_rsds(cells) -> dict:
    """Open each NEX year-file once; return {(clat,clon): mean rsds W/m2}."""
    import fsspec
    import xarray as xr

    fs = fsspec.filesystem("s3", anon=True)
    files = {}
    for path in fs.ls(NEX_ROOT):
        name = path.split("/")[-1]
        for y in range(START, END + 1):
            if f"_gn_{y}" in name:
                files[y] = f"s3://{path}"
    acc = {(r.clat, r.clon): [] for _, r in cells.iterrows()}
    for y in sorted(files):
        ds = xr.open_dataset(fs.open(files[y]), engine="h5netcdf")
        for _, r in cells.iterrows():
            v = float(ds["rsds"].sel(lat=r.lat, lon=r.lon % 360, method="nearest").mean().values)
            acc[(r.clat, r.clon)].append(v)
        ds.close()
    return {k: float(np.mean(vs)) for k, vs in acc.items() if vs}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cells", type=int, default=4)
    args = ap.parse_args()

    cells = spi_cells(args.cells)
    ca = CalAdaptSource()
    print(
        f"NEX-GDDP-CMIP6 ({NEX_MODEL}, {NEX_SCENARIO}) vs LOCA2 ({SCENARIO_LOCA2}) "
        f"projected rsds, {START}-{END}, W/m2, regional.\n"
    )
    nex = nex_rsds(cells)

    rows = []
    for _, c in cells.iterrows():
        loca = loca2_rsds(ca, float(c.lat), float(c.lon))
        n = nex.get((c.clat, c.clon))
        if loca is None or n is None:
            continue
        rows.append(
            {
                "clat": c.clat,
                "clon": c.clon,
                "n_fac": int(c.n),
                "loca": loca,
                "nex": n,
                "d": loca - n,
                "pct": 100.0 * (loca - n) / n,
            }
        )

    if not rows:
        print("no comparable cells")
        return
    w = np.array([r["n_fac"] for r in rows], dtype=float)
    d = np.array([r["d"] for r in rows])
    pct = np.array([r["pct"] for r in rows])
    hdr = f"{'cell':>16s} {'nfac':>5s} {'LOCA2':>7s} {'NEX':>7s} {'diff':>6s} {'%diff':>6s}"
    print(hdr + "\n" + "-" * len(hdr))
    for r in sorted(rows, key=lambda x: -x["n_fac"]):
        print(
            f"({r['clat']:.1f},{r['clon']:.3f}) {r['n_fac']:5d} "
            f"{r['loca']:7.1f} {r['nex']:7.1f} {r['d']:+6.1f} {r['pct']:+5.1f}%"
        )
    print(f"\n{len(rows)} cells ({int(w.sum()):,} facilities), {START}-{END}, W/m2.")
    print(
        f"LOCA2 - NEX projected rsds: facility-weighted {np.average(d, weights=w):+.1f} W/m2 "
        f"({np.average(pct, weights=w):+.1f}%), cell range {d.min():+.1f}..{d.max():+.1f}."
    )
    print(
        f"  (First independent *projected* solar cross-check. {NEX_MODEL} is one model vs the "
        "LOCA2 ensemble median; a multi-model NEX mean is the extension. Two CMIP6 "
        "downscalings, ~25 km vs ~3 km -- a cross-check, not a scoring input.)"
    )


if __name__ == "__main__":
    main()
