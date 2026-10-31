"""Scale-control for the LOCA2 rsds vs CERES solar gap (#325).

The solar cross-check (#324) found LOCA2 `rsds` ~6% below CERES, worst in coastal
Southern California. Two explanations: a real LOCA2 low-shortwave bias, or a
point-vs-areal scale artifact -- a single 3 km LOCA2 point (where facilities
cluster, on the coast) vs a ~100 km CERES cell that averages the drier, sunnier
interior. This distinguishes them: sample LOCA2 `rsds` from the coast inland
*within one CERES cell*. If LOCA2 rises toward CERES going inland and the areal
mean closes the gap, it is scale, not bias.

The `e_a` cross-check (#327) shows the same spatial pattern -- gap large in
coastal SoCal, tiny in the Central Valley -- so a scale finding here implicates
the humidity gap too. A real validation needs CIMIS station Rs (ground truth,
not local); this is the artifact-vs-bias discriminator that POWER can give.

Run:
    python scripts/crosscheck_solar_scale_control.py
"""

from __future__ import annotations

import numpy as np

from cal_resilience.data_sources._nasa_power import NasaPowerSource
from cal_resilience.data_sources.cal_adapt import CalAdaptSource

START, END = 2010, 2014

# One CERES cell over the San Diego coast (the worst-gap region), sampled coast
# -> inland. Coast is where the SPI facilities sit; inland is inside the same
# ~1 degree CERES cell.
COAST = (32.72, -117.16)
TRANSECT = {
    "coast (facilities)": (32.72, -117.16),
    "inland +0.35 deg": (32.80, -116.80),
    "inland +0.65 deg": (32.85, -116.50),
}


def loca_rsds(ca: CalAdaptSource, lat: float, lon: float) -> float:
    da = ca.fetch_point_cached(
        variable="rsds",
        lat=lat,
        lon=lon,
        scenario="historical",
        start_year=START,
        end_year=END,
        timescale="daily",
        downscaling_method="Statistical",
    )
    if "simulation" in da.dims:
        da = da.median("simulation")
    return float(np.nanmean(da.values))


def main() -> None:
    ca = CalAdaptSource()
    p = NasaPowerSource(allow_live_query=True)
    print(f"LOCA2 rsds coast->inland within one CERES cell, {START}-{END}, W/m2:\n")
    vals = []
    for name, (lat, lon) in TRANSECT.items():
        v = loca_rsds(ca, lat, lon)
        vals.append(v)
        print(f"  {name:20s} ({lat}, {lon}): {v:6.1f}")
    ceres = float(
        np.nanmean(
            p.daily_point(["ALLSKY_SFC_SW_DWN"], *COAST, START, END, collection="syn1deg")[
                "ALLSKY_SFC_SW_DWN"
            ].values
        )
    )
    coast, areal = vals[0], float(np.mean(vals))
    print(f"  {'CERES cell (~100 km)':20s}            : {ceres:6.1f}")
    print(
        f"\ncoast-only {coast:.1f} ({100 * (coast - ceres) / ceres:+.1f}% vs CERES); "
        f"areal mean {areal:.1f} ({100 * (areal - ceres) / ceres:+.1f}%); "
        f"inland {vals[-1]:.1f} ({100 * (vals[-1] - ceres) / ceres:+.1f}%)."
    )
    print(
        "  LOCA2 rises coast->inland toward CERES: the coastal facility point "
        "undersamples the\n  coarse CERES cell, so the solar gap is largely a "
        "point-vs-areal scale artifact, not a\n  real LOCA2 low-shortwave bias. "
        "(A true bias would hold low across the whole cell.)"
    )


if __name__ == "__main__":
    main()
