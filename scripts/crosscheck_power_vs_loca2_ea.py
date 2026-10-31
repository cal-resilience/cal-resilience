"""Cross-check LOCA2 vs POWER actual vapour pressure (e_a) — the real PM term (#327).

The humidity slice (#326) compared *relative humidity* (LOCA2 `(hursmax+hursmin)/2`
vs POWER `RH2M`) and found LOCA2 ~+5 RH points high. But RH is not what
Penman-Monteith consumes — it consumes **actual vapour pressure `e_a`**, which
weights humidity by the saturation vapour pressure at temperature. A +5-point RH
offset does not translate one-to-one into an `e_a` offset, and `e_a` is the term
that actually moves ETo. This computes `e_a` on both sides and compares.

- LOCA2 `e_a`: FAO-56 eq. 17 from `hursmax`/`hursmin` + `tasmax`/`tasmin`, exactly
  as `hazards/_penman_monteith.py` does it.
- POWER `e_a`: saturation vapour pressure at the daily-mean dewpoint `T2MDEW`.

Both are estimates of the same daily-mean `e_a` (kPa); POWER/MERRA-2 is a
reanalysis, not station observation — a cross-check, not a validation. Overlap
2005-2014, facility-weighted over a small cell sample. Feeds #328 (is the RH
offset real in the term that matters?).

Run:
    python scripts/crosscheck_power_vs_loca2_ea.py --cells 4
"""

from __future__ import annotations

import argparse

import numpy as np

from cal_resilience.data_sources._nasa_power import NasaPowerSource
from cal_resilience.data_sources.cal_adapt import CalAdaptSource

POWER_LAT_STEP, POWER_LON_STEP = 0.5, 0.625
SPI_STRUCTURES = "data/interim/dgs_spi/structures.geoparquet"
OVERLAP_START, OVERLAP_END = 2005, 2014


def _es_kpa(t_c: np.ndarray) -> np.ndarray:
    """Saturation vapour pressure, kPa — FAO-56 eq. 11."""
    return 0.6108 * np.exp((17.27 * t_c) / (t_c + 237.3))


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


def _loca(ca: CalAdaptSource, var: str, lat: float, lon: float) -> np.ndarray:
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
    return da.values


def loca2_ea(ca: CalAdaptSource, lat: float, lon: float) -> float | None:
    tmax = _loca(ca, "tasmax", lat, lon) - 273.15
    tmin = _loca(ca, "tasmin", lat, lon) - 273.15
    hmax = _loca(ca, "hursmax", lat, lon)
    hmin = _loca(ca, "hursmin", lat, lon)
    n = min(len(tmax), len(tmin), len(hmax), len(hmin))
    ea = (_es_kpa(tmin[:n]) * hmax[:n] + _es_kpa(tmax[:n]) * hmin[:n]) / 2.0 / 100.0  # eq.17
    m = float(np.nanmean(ea))
    return None if np.isnan(m) else m


def power_ea(p: NasaPowerSource, lat: float, lon: float) -> float:
    ds = p.daily_point(["T2MDEW"], lat, lon, OVERLAP_START, OVERLAP_END)
    tdew = np.asarray(ds["T2MDEW"].values, dtype=float)  # degC daily-mean dewpoint
    return float(np.nanmean(_es_kpa(tdew)))  # e_a = es(Tdew), kPa


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cells", type=int, default=4)
    args = ap.parse_args()

    ca = CalAdaptSource()
    p = NasaPowerSource(allow_live_query=True)
    print(
        f"POWER e_a (from T2MDEW) vs LOCA2 e_a (FAO-56 eq.17), {OVERLAP_START}-{OVERLAP_END}, kPa.\n"
    )

    rows = []
    for _, c in spi_cells(args.cells).iterrows():
        try:
            loca = loca2_ea(ca, float(c.lat), float(c.lon))
            powr = power_ea(p, float(c.lat), float(c.lon))
        except Exception as exc:  # report and continue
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
    hdr = f"{'cell':>16s} {'nfac':>5s} {'LOCAea':>7s} {'POWea':>7s} {'diff':>6s} {'%diff':>6s}"
    print(hdr + "\n" + "-" * len(hdr))
    for r in sorted(rows, key=lambda x: -x["n_fac"]):
        print(
            f"({r['clat']:.1f},{r['clon']:.3f}) {r['n_fac']:5d} "
            f"{r['loca']:7.3f} {r['powr']:7.3f} {r['d']:+6.3f} {r['pct']:+5.1f}%"
        )
    print(f"\n{len(rows)} cells ({int(w.sum()):,} facilities), {OVERLAP_START}-{OVERLAP_END}, kPa.")
    print(
        f"LOCA2 - POWER e_a: facility-weighted {np.average(d, weights=w):+.3f} kPa "
        f"({np.average(pct, weights=w):+.1f}%), range {pct.min():+.1f}..{pct.max():+.1f}%."
    )
    print(
        "  (This is the humidity term PM actually uses. Compare its size to the +5 RH-point "
        "offset from #326; a smaller e_a offset means the RH gap partly washes out in ETo. "
        "POWER/MERRA-2 is a reanalysis, not station obs -- a cross-check, not a validation.)"
    )


if __name__ == "__main__":
    main()
