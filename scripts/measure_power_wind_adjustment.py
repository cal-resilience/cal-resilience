"""Measure the FAO-56 eq. 47 10 m -> 2 m wind adjustment against NASA POWER.

LOCA2 publishes 10 m wind only, and ``hazards/_penman_monteith.py`` converts it to
the 2 m height ASCE/Penman-Monteith needs with FAO-56 eq. 47 -- a fixed log-profile
factor the memo flags as "least reliable over complex terrain -- much of California".
NASA POWER carries **both** ``WS2M`` and ``WS10M``, so the factor's error can be
*measured* rather than assumed (docs/methods/nasa_power_assessment.md, use 2).

This is a cross-check, never an adoption of POWER wind (documented unsuitable for ETo):
it asks only "how wrong is the height adjustment we already apply?"

FAO-56 eq. 47:  u2 = uz * 4.87 / ln(67.8 * z - 5.42),  z in metres.
At z = 10 m that is a constant multiplier FAO56_FACTOR applied to u10.

Run (fetches POWER daily wind from S3 Zarr; cache-first under data/interim):
    python scripts/measure_power_wind_adjustment.py
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from cal_resilience.data_sources._nasa_power import NasaPowerSource

# FAO-56 eq. 47 log-profile factor at 10 m -> 2 m.
FAO56_FACTOR = 4.87 / math.log(67.8 * 10.0 - 5.42)  # ~= 0.7479

START_YEAR, END_YEAR = 2010, 2019  # 10 years of POWER daily wind (six-site check)

# NASA POWER merra2 grid (~55 km). Used to collapse a portfolio to unique cells:
# LOCA2 gives each facility its own ~3 km cell, but one POWER cell holds many, so
# the sensitivity sweep must sample per unique cell (facility-weighted), never
# per facility -- otherwise it is the same POWER data pulled hundreds of times.
POWER_LAT_STEP, POWER_LON_STEP = 0.5, 0.625
SPI_STRUCTURES = Path("data/interim/dgs_spi/structures.geoparquet")


# Terrain-spread California sample: the memo's concern is complex terrain, so the
# sample deliberately spans coast, bay, valley, mountains and desert.
@dataclass(frozen=True)
class Site:
    name: str
    terrain: str
    lat: float
    lon: float


SITES = [
    Site("Point Reyes", "coast", 38.06, -122.88),
    Site("Oakland", "bay/urban", 37.80, -122.27),
    Site("Davis", "valley", 38.54, -121.74),
    Site("South Lake Tahoe", "mountain", 38.93, -119.98),
    Site("Palm Springs", "desert", 33.83, -116.54),
    Site("San Diego", "coast (S)", 32.72, -117.16),
]


FEET_TO_M = 0.3048


def _measure_at(src: NasaPowerSource, lat: float, lon: float, start: int, end: int) -> dict:
    """Fetch POWER daily wind at one point and score the FAO-56 height adjustment."""
    ds = src.daily_point(["WS2M", "WS10M"], lat, lon, start, end)
    u2 = np.asarray(ds["WS2M"].values, dtype=float)
    u10 = np.asarray(ds["WS10M"].values, dtype=float)
    ok = np.isfinite(u2) & np.isfinite(u10) & (u10 > 0)
    u2, u10 = u2[ok], u10[ok]
    err = FAO56_FACTOR * u10 - u2  # + = FAO-56 over-predicts the 2 m wind
    return {
        "cell": (round(float(ds.attrs["cell_lat"]), 3), round(float(ds.attrs["cell_lon"]), 3)),
        "n_days": int(u2.size),
        "mean_u10": float(u10.mean()),
        "mean_u2_obs": float(u2.mean()),
        "mean_ratio_obs": float((u2 / u10).mean()),
        "rmse_m_s": float(np.sqrt(np.mean(err**2))),
        "pct_bias": float(100.0 * err.mean() / u2.mean()),
    }


def run_sites(src: NasaPowerSource) -> None:
    """Six hand-picked terrain-spread sites -- the original sanity check."""
    print(f"Six-site check, {START_YEAR}-{END_YEAR} daily, POWER merra2 (~55 km)\n")
    hdr = f"{'site':16s} {'terrain':11s} {'ratio':>6s} {'%bias':>7s} {'rmse':>6s}"
    print(hdr + "\n" + "-" * len(hdr))
    for site in SITES:
        r = _measure_at(src, site.lat, site.lon, START_YEAR, END_YEAR)
        print(
            f"{site.name:16s} {site.terrain:11s} {r['mean_ratio_obs']:6.3f} "
            f"{r['pct_bias']:+6.1f}% {r['rmse_m_s']:6.3f}"
        )


def spi_power_cells(path: Path, n_cells: int):
    """Collapse the SPI structure layer to its unique POWER cells, top-N by count.

    Returns (DataFrame[clat, clon, n, elev_m], total_facilities). Elevation is the
    per-cell median of SPI ``Elevation`` (feet -> m), clipped to drop bad outliers.
    """
    import geopandas as gpd

    gdf = gpd.read_parquet(path)
    df = gdf[["Latitude", "Longitude", "Elevation"]].dropna(subset=["Latitude", "Longitude"])
    df = df[df.Latitude.between(32, 42.2) & df.Longitude.between(-125, -114)].copy()
    df["clat"] = (np.round(df.Latitude / POWER_LAT_STEP) * POWER_LAT_STEP).round(4)
    df["clon"] = (np.round(df.Longitude / POWER_LON_STEP) * POWER_LON_STEP).round(4)
    df["elev_m"] = df["Elevation"].clip(-300, 15000) * FEET_TO_M
    cells = (
        df.groupby(["clat", "clon"])
        .agg(n=("Latitude", "size"), elev_m=("elev_m", "median"))
        .reset_index()
        .sort_values("n", ascending=False)
    )
    return cells.head(n_cells), len(df)


def _weighted_pct(pct: np.ndarray, w: np.ndarray, q: float) -> float:
    order = np.argsort(pct)
    cum = w[order].cumsum()
    return float(np.interp(q / 100 * cum[-1], cum, pct[order]))


def run_spi(src: NasaPowerSource, n_cells: int, start: int, end: int, out: Path) -> None:
    """Portfolio-weighted sweep over the SPI structure layer's POWER cells."""
    top, total = spi_power_cells(SPI_STRUCTURES, n_cells)
    rows = []
    for _, c in top.iterrows():
        try:
            r = _measure_at(src, float(c.clat), float(c.clon), start, end)
            r.update(n_fac=int(c.n), elev_m=float(c.elev_m))
            rows.append(r)
        except Exception as exc:  # report and continue the sweep
            print(f"  cell ({c.clat}, {c.clon}): FAILED ({exc!r})")
    if not rows:
        print("no cells measured")
        return

    pct = np.array([r["pct_bias"] for r in rows])
    w = np.array([r["n_fac"] for r in rows], dtype=float)
    elev = np.array([r["elev_m"] for r in rows])
    ratio = np.array([r["mean_ratio_obs"] for r in rows])
    covered = int(w.sum())

    print(
        f"\nSPI portfolio sweep: {len(rows)} unique POWER cells covering "
        f"{covered:,} of {total:,} facilities ({100 * covered / total:.0f}%), "
        f"{start}-{end} daily."
    )
    print(
        f"Empirical u2/u10 ratio {np.average(ratio, weights=w):.3f} (facility-weighted) "
        f"vs FAO-56 {FAO56_FACTOR:.3f}."
    )
    print(
        f"FAO-56 %bias (facility-weighted): mean {np.average(pct, weights=w):+.1f}%, "
        f"median {_weighted_pct(pct, w, 50):+.1f}%, "
        f"p10 {_weighted_pct(pct, w, 10):+.1f}%, p90 {_weighted_pct(pct, w, 90):+.1f}%, "
        f"range {pct.min():+.1f}%..{pct.max():+.1f}%."
    )
    print("  by elevation band (facility-weighted mean %bias):")
    for lo, hi in [(-100, 50), (50, 200), (200, 500), (500, 1000), (1000, 3000)]:
        m = (elev >= lo) & (elev < hi)
        if m.any():
            print(
                f"    {lo:>5}-{hi:<4} m: {np.average(pct[m], weights=w[m]):+5.1f}%  "
                f"({int(w[m].sum()):>6,} fac, {int(m.sum())} cells)"
            )
    print(f"  corr(%bias, elevation) = {np.corrcoef(pct, elev)[0, 1]:+.2f}")
    _figure(pct, elev, w, float(np.average(pct, weights=w)), out)


def _figure(pct, elev, w, wmean, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.parent.mkdir(parents=True, exist_ok=True)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))
    ax1.scatter(
        elev,
        pct,
        s=20 + 380 * (w / w.max()),
        c=pct,
        cmap="coolwarm",
        vmin=-20,
        vmax=60,
        edgecolor="#333",
        linewidth=0.3,
        alpha=0.85,
    )
    ax1.axhline(0, color="#888", lw=1)
    ax1.set_xlabel("cell elevation (m, SPI median)")
    ax1.set_ylabel("FAO-56 %bias in 2 m wind  (+ = over-predict)")
    ax1.set_title("Error vs elevation (dot = POWER cell, size = SPI facilities)")
    ax1.grid(alpha=0.3)
    ax2.hist(pct, bins=24, weights=w, color="#55aa77", edgecolor="#333")
    ax2.axvline(wmean, color="#cc3333", lw=2, label=f"facility-weighted mean {wmean:+.1f}%")
    ax2.axvline(0, color="#888", lw=1)
    ax2.set_xlabel("FAO-56 %bias")
    ax2.set_ylabel("facilities")
    ax2.set_title("Portfolio exposure (facility-weighted)")
    ax2.legend()
    fig.suptitle(
        "NASA POWER cross-check: FAO-56 10 m->2 m wind adjustment over the SPI portfolio",
        fontsize=12,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(out, dpi=150)
    plt.close(fig)
    print(f"  figure -> {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=["spi", "sites"], default="spi")
    ap.add_argument("--cells", type=int, default=100, help="top-N POWER cells by facility count")
    ap.add_argument("--start", type=int, default=2015)
    ap.add_argument("--end", type=int, default=2019)
    ap.add_argument("--out", default="reports/power_wind_sensitivity/fao56_bias_vs_elevation.png")
    args = ap.parse_args()

    src = NasaPowerSource(allow_live_query=True)  # cache-first under data/interim
    print(f"FAO-56 eq. 47 factor (10 m -> 2 m): {FAO56_FACTOR:.4f}")
    if args.mode == "sites":
        run_sites(src)
    else:
        run_spi(src, args.cells, args.start, args.end, Path(args.out))


if __name__ == "__main__":
    main()
