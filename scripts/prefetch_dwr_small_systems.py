#!/usr/bin/env python
"""Build the offline DWR i07 small-water-systems cache (GeoParquet).

The water-supply hazard falls through to :class:`DwrSmallSystemsSource`
point-in-polygon when SABL cannot place a facility (small mutual, mobile-home
park, unincorporated area — the systems below SABL's verified-boundary
threshold). Without a cache it hits the live DWR i07 ArcGIS endpoint per distinct
facility location. This one-shot prefetch downloads all ~4,993 i07 small-system
polygons (geometry + PWSID / name / county / population / connections / SAFER
status) to the adapter's offline GeoParquet path, making the SABL-miss fallback
deterministic and endpoint-independent — the i07 analog of
scripts/prefetch_swrcb_sabl.py.

    conda run -n cal-resilience python scripts/prefetch_dwr_small_systems.py

The cache lands under data/interim/ (gitignored) — a local build artifact, like
the SABL, Noah-MP and SGMA caches.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from cal_resilience.data_sources._dwr_small_systems import (
    DEFAULT_LAYER_PATH,
    I07_LAYER_URL,
)
from cal_resilience.data_sources._input_layers import write_geoparquet_atomic

PAGE = 500  # keep the geometry payload well under the server's limit
# Simplify geometry to ~11 m (0.0001 deg) — point-in-polygon service-area
# matching does not need sub-metre precision, and this keeps the payload small.
GEOM_OFFSET = 0.0001
OUTFIELDS = "PWSID,WATER_SYSTEM_NAME,COUNTY,POPULATION,SERVICE_CONNECTIONS,FINAL_SAFER_STATUS"


def _esri_rings_to_shapely(rings: list):
    """Convert an Esri polygon's rings to a shapely geometry, honouring the Esri
    convention (clockwise = exterior, counterclockwise = hole) so holes are cut
    out — otherwise a point inside a hole would false-match."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    exteriors, holes = [], []
    for r in rings:
        if len(r) < 4:
            continue
        (holes if Polygon(r).exterior.is_ccw else exteriors).append(r)
    if not exteriors:  # all rings read as CCW — treat each as its own polygon
        exteriors = rings
        holes = []
    polys = []
    for er in exteriors:
        ext = Polygon(er)
        my_holes = [h for h in holes if ext.contains(Polygon(h).representative_point())]
        poly = Polygon(er, my_holes)
        polys.append(poly if poly.is_valid else poly.buffer(0))
    if not polys:
        return None
    return polys[0] if len(polys) == 1 else unary_union(polys)


def _fetch_page(offset: int, *, timeout: int) -> list[dict]:
    params = {
        "where": "1=1",
        "outFields": OUTFIELDS,
        "returnGeometry": "true",
        "outSR": 4326,
        "f": "json",
        "resultOffset": offset,
        "resultRecordCount": PAGE,
        "maxAllowableOffset": GEOM_OFFSET,
    }
    url = f"{I07_LAYER_URL}?{urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
    with urllib.request.urlopen(req, timeout=timeout) as fh:
        payload = json.load(fh)
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(f"service error: {payload['error']}")
    return payload.get("features", [])


def _fetch_count(*, timeout: int) -> int:
    """The number of features the endpoint holds, so a short download is caught."""
    url = f"{I07_LAYER_URL}?{urlencode({'where': '1=1', 'returnCountOnly': 'true', 'f': 'json'})}"
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
    with urllib.request.urlopen(req, timeout=timeout) as fh:
        payload = json.load(fh)
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(f"service error: {payload['error']}")
    return int(payload["count"])


def _with_retries(fn, label: str, *, retries: int):
    last: Exception | None = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as exc:
            last = exc
            print(f"  {label} try {attempt + 1}: {exc}", flush=True)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"i07 {label} failed after {retries} tries: {last}")


def _fetch_all(*, timeout: int, retries: int) -> list[dict]:
    """Every feature, checked against the endpoint's own count (#277)."""
    expected = _with_retries(lambda: _fetch_count(timeout=timeout), "count", retries=retries)
    feats: list[dict] = []
    offset = 0
    while True:
        page = _with_retries(
            lambda o=offset: _fetch_page(o, timeout=timeout), f"page@{offset}", retries=retries
        )
        feats.extend(page)
        print(f"  fetched {len(page)} (total {len(feats)} of {expected})", flush=True)
        if len(page) < PAGE:
            break
        offset += PAGE
    if len(feats) != expected:
        raise RuntimeError(
            f"i07 returned {len(feats)} features but counts {expected}; no cache written"
        )
    return feats


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default=str(DEFAULT_LAYER_PATH))
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--retries", type=int, default=8)
    args = p.parse_args()

    import geopandas as gpd

    feats = _fetch_all(timeout=args.timeout, retries=args.retries)
    records, geoms = [], []
    for f in feats:
        attrs = f.get("attributes") or {}
        rings = (f.get("geometry") or {}).get("rings")
        if not rings or not attrs.get("PWSID"):
            continue
        geom = _esri_rings_to_shapely(rings)
        if geom is None or geom.is_empty:
            continue
        records.append(attrs)
        geoms.append(geom)

    gdf = gpd.GeoDataFrame(records, geometry=geoms, crs="EPSG:4326")
    out = Path(args.out)
    write_geoparquet_atomic(
        gdf,
        out,
        {"host": I07_LAYER_URL.split("/")[2], "server_count": len(feats), "kept_count": len(gdf)},
    )
    print(
        f"\nwrote {len(gdf)} DWR i07 small-water-systems to {out}. "
        f"the SABL-miss facility->PWSID fallback is now offline/deterministic.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
