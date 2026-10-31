#!/usr/bin/env python
"""Spike: pick the tidal-connectivity layer for #226 part 2. NOT shipped.

The county allowlist answers "is this facility's county coastal". We want "is
this facility connected to tidal water". Two candidates, decided against real
facilities rather than in the abstract:

**A — NOAA SLR Viewer ocean-connected extent.** ``connectRaster`` at the 10 ft
level, 7 California regions. NOAA runs the hydrologic connectivity analysis
itself, which is exactly the question the allowlist proxies. Sampled here over
HTTP range requests (they are COGs), so the spike costs no 380 MB download.

**B — CNRA / Pacific Institute MHHW baseline.** 1,480 polygons, the present-day
mean-higher-high-water extent. Tiny and California-hosted, but a water-extent
layer rather than a connectivity surface, so it needs an arbitrary distance
constant to become a gate.

Decision rule, in order:
  1. correctly ADMITS known-coastal facilities  (a miss here is dangerous:
     a genuinely exposed building silently scored not_exposed)
  2. correctly EXCLUDES known-inland ones, above all the Salton Sink cases
     that motivated the allowlist in the first place
  3. avoids an arbitrary distance constant

Usage::

    python scripts/spike_tidal_layer.py --limit 200
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import pathlib
import urllib.request

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("spike_tidal")

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")

NOAA = (
    "/vsicurl/https://coast.noaa.gov/slrdata/Extent_Rasters/CA/CA_{region}_connectRaster_10_0.tif"
)
REGIONS = ("Catalina", "Central", "Delta", "North1", "North2", "SFBay", "South")

CNRA_QUERY = (
    "https://gis.cnra.ca.gov/arcgis/rest/services/Ocean/CSMW_Sea_Level_Rise"
    "/MapServer/6/query?where=1%3D1&outFields=*&outSR=4326&f=geojson"
    "&resultOffset={offset}&resultRecordCount=1000"
)

#: Facilities whose answer we already know, so a candidate that gets these wrong
#: is disqualified regardless of how it scores on the rest.
CONTROLS = [
    # (label, lat, lon, expected_connected)
    ("SF Embarcadero", 37.7955, -122.3937, True),
    ("Alameda waterfront", 37.7799, -122.2822, True),
    ("Oxnard / Channel Islands", 34.1636, -119.2246, True),
    ("Vallejo ferry terminal", 38.0983, -122.2664, True),
    ("Napa River bank", 38.1150, -122.2800, True),
    # Verified against EPQS while building this: the first "Vallejo waterfront"
    # control used here was at 69.7 ft, uphill and nowhere near the water. NOAA
    # called it not-connected and was right; the control was wrong. Kept as a
    # negative control precisely because it caught a bad expectation.
    ("Vallejo uphill (69.7 ft)", 38.1041, -122.2566, False),
    ("Mare Island (18.4 ft)", 38.0930, -122.2760, False),
    ("San Diego Embarcadero", 32.7157, -117.1739, True),
    # The regression the allowlist exists to prevent.
    ("El Centro (Salton Sink)", 32.7920, -115.5631, False),
    ("Indio (Salton Sink)", 33.7206, -116.2156, False),
    # The waste the allowlist causes: LA County, far inland.
    ("El Monte (22.8 km inland)", 34.0686, -118.0276, False),
    ("Norwalk (17.5 km inland)", 33.9022, -118.0817, False),
    ("West Hollywood (41 km)", 34.0900, -118.3617, False),
    ("Twin Peaks SF (280 m up)", 37.7544, -122.4477, False),
]


def _load_noaa():
    """Open every region COG once and return (dataset, bounds) pairs."""
    import rasterio

    out = []
    for r in REGIONS:
        try:
            ds = rasterio.open(NOAA.format(region=r))
            out.append((r, ds))
            log.info("opened %s %s", r, [round(b, 2) for b in ds.bounds])
        except Exception as exc:  # spike: report and continue
            log.warning("could not open region %s: %r", r, exc)
    return out


def noaa_connected(datasets, lat: float, lon: float):
    """True/False/None (no region covers the point) under candidate A."""
    from rasterio.warp import transform as warp_transform

    for name, ds in datasets:
        b = ds.bounds
        if not (b.left <= lon <= b.right and b.bottom <= lat <= b.top):
            continue
        xs, ys = warp_transform("EPSG:4326", ds.crs, [lon], [lat])
        try:
            v = int(next(iter(ds.sample([(xs[0], ys[0])])))[0])
        except Exception:  # spike: skip this region
            continue
        # nodata (255) means "not in the connected extent". Open water reads as
        # connected (verified: mid-SF-Bay returns 1), so a waterfront facility
        # is not accidentally excluded by falling in the water.
        if v != 255:
            return True, name
    return False, None


def _load_cnra(cache: pathlib.Path):
    """Download the 1,480 MHHW polygons once, return a GeoDataFrame."""
    import geopandas as gpd

    if not cache.exists():
        feats: list = []
        while True:
            url = CNRA_QUERY.format(offset=len(feats))
            with urllib.request.urlopen(url, timeout=90) as r:
                page = json.loads(r.read().decode())
            got = page.get("features") or []
            feats.extend(got)
            log.info("CNRA: %d features", len(feats))
            if len(got) < 1000:
                break
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    gdf = gpd.read_file(cache)
    return gdf.set_crs("EPSG:4326", allow_override=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--portfolio", default="data/interim/full_spi_statewide.parquet")
    ap.add_argument("--limit", type=int, default=200, help="cap low-lying facilities sampled")
    ap.add_argument("--km", type=float, default=1.0, help="candidate B distance constant (km)")
    ap.add_argument("--out", type=pathlib.Path, default=pathlib.Path("reports/spike_tidal.csv"))
    args = ap.parse_args()

    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import Point

    from cal_resilience.data_sources.opc_slr import OpcSlrSource, epqs_cache_key
    from cal_resilience.hazards.sea_level_rise import CA_TIDAL_COUNTIES

    src = OpcSlrSource(dem_path=None)
    ceiling = src.max_projection_feet("high") + 6.0
    with open("data/interim/elevations/epqs_cache.json") as fh:
        cache = json.load(fh)

    df = pd.read_parquet(args.portfolio).dropna(subset=["latitude", "longitude"])
    df["county"] = df.county.fillna("").str.strip()
    df["elev"] = [
        cache.get(epqs_cache_key(a, b)) for a, b in zip(df.latitude, df.longitude, strict=True)
    ]

    known = df.dropna(subset=["elev"])
    low = known[(known.elev <= ceiling) & (known.county.isin(CA_TIDAL_COUNTIES))]
    log.info("ceiling=%.1f ft; %d low-lying tidal-county facilities", ceiling, len(low))
    low = low.head(args.limit)

    rows = [
        {
            "label": lbl,
            "bldg_id": "(control)",
            "county": "",
            "elev_ft": "",
            "expected": exp,
            "lat": la,
            "lon": lo,
        }
        for lbl, la, lo, exp in CONTROLS
    ]
    rows += [
        {
            "label": "",
            "bldg_id": r.bldg_id,
            "county": r.county,
            "elev_ft": round(float(r.elev), 1),
            "expected": "",
            "lat": float(r.latitude),
            "lon": float(r.longitude),
        }
        for r in low.itertuples()
    ]

    datasets = _load_noaa()
    cnra = _load_cnra(pathlib.Path("data/interim/cnra_mhhw/mhhw_baseline.geojson"))
    # Project once to a metric CRS so distances are in metres, not degrees.
    cnra_m = cnra.to_crs(3310)  # CA Albers
    log.info("CNRA polygons: %d", len(cnra_m))

    for row in rows:
        a_ok, region = noaa_connected(datasets, row["lat"], row["lon"])
        row["noaa_connected"] = a_ok
        row["noaa_region"] = region or ""
        p = gpd.GeoSeries([Point(row["lon"], row["lat"])], crs=4326).to_crs(3310).iloc[0]
        d_m = float(cnra_m.distance(p).min())
        row["cnra_km"] = round(d_m / 1000.0, 3)
        row["cnra_within"] = d_m <= args.km * 1000.0
        row["county_gate"] = row["county"] in CA_TIDAL_COUNTIES if row["county"] else True

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    print(f"\n{'=' * 74}\nCONTROLS — a candidate that fails these is disqualified\n{'=' * 74}")
    print(f"  {'facility':30s} {'want':>5s} {'NOAA':>6s} {'CNRA':>6s} {'km':>7s}")
    a_fail = b_fail = 0
    for r in rows:
        if r["bldg_id"] != "(control)":
            continue
        want = r["expected"]
        a, b = r["noaa_connected"], r["cnra_within"]
        a_fail += a != want
        b_fail += b != want
        print(
            f"  {r['label']:30s} {want!s:>5s} "
            f"{('OK' if a == want else 'WRONG'):>6s} "
            f"{('OK' if b == want else 'WRONG'):>6s} {r['cnra_km']:7.2f}"
        )
    print(f"\n  control failures:  NOAA={a_fail}   CNRA@{args.km}km={b_fail}")

    fac = [r for r in rows if r["bldg_id"] != "(control)"]
    if fac:
        agree = sum(1 for r in fac if r["noaa_connected"] == r["cnra_within"])
        print(f"\n{'=' * 74}\nLOW-LYING FACILITIES ({len(fac)})\n{'=' * 74}")
        print(f"  county gate admits ....... {sum(1 for r in fac if r['county_gate'])}")
        print(f"  NOAA says connected ...... {sum(1 for r in fac if r['noaa_connected'])}")
        print(f"  CNRA within {args.km} km ....... {sum(1 for r in fac if r['cnra_within'])}")
        print(f"  A and B agree ............ {agree}/{len(fac)}")
        print("\n  facilities the county gate admits but NOAA does not:")
        for r in fac:
            if r["county_gate"] and not r["noaa_connected"]:
                print(f"    {r['bldg_id']:12s} {r['county']:15s} {r['elev_ft']:>7} ft")
    print(f"\n  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
