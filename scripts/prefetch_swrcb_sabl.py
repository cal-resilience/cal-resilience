#!/usr/bin/env python
"""Build the offline SWRCB SABL service-area cache (GeoParquet).

The water-supply hazard resolves a facility -> PWSID via :class:`SwrcbSablSource`
point-in-polygon. Without a cache it hits the live SABL ArcGIS endpoint per
distinct facility location — and that endpoint is slow and intermittently HANGS
(a UC stress re-run stalled 30 min at 0 CPU on a live SABL socket). This one-shot
prefetch downloads all ~4,985 SABL service-area polygons (geometry + PWSID / name
/ owner / boundary / verified / county) to the adapter's offline GeoParquet path,
making facility->PWSID resolution deterministic and endpoint-independent — the
SABL analog of scripts/prefetch_dwr_sgma.py.

    conda run -n cal-resilience python scripts/prefetch_swrcb_sabl.py

The cache lands under data/interim/ (gitignored) — a local build artifact, like
the Noah-MP and SGMA caches.

The whole layer comes from ONE endpoint, and the download must hold every
feature that endpoint counts; otherwise nothing is written and the script exits
non-zero, so an existing cache survives. The Sonoma County mirror is a separate,
older copy of the layer (4,781 service areas against the State Water Board's
4,982 on 2026-10-10), so it is used only with ``--allow-mirror``. Without that
guard, statewide-run-016's re-export silently built its cache from the mirror
while the State server was failing, and about 860 facilities matched different
utilities.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from cal_resilience.data_sources._input_layers import write_geoparquet_atomic
from cal_resilience.data_sources._swrcb_sabl import (
    DEFAULT_LAYER_PATH,
    SABL_FAILOVER_LAYER_URL,
    SABL_FEATURE_LAYER_URL,
)

PAGE = 500  # server 400s ("Unable to complete operation") on large geometry payloads
# Simplify geometry to ~11 m (0.0001 deg) — service-area point-in-polygon matching
# does not need sub-metre precision, and this keeps the payload well under the limit.
GEOM_OFFSET = 0.0001
# All fields (a bad field name 400s the whole query, and the adapter picks the
# columns it needs via its own alias tuples). Attributes are small vs geometry.
OUTFIELDS = "*"


def _esri_rings_to_shapely(rings: list):
    """Convert an Esri polygon's rings to a shapely geometry, honouring the
    Esri convention (clockwise = exterior, counterclockwise = hole) so holes
    are cut out — otherwise a point inside a hole would false-match."""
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
    # unary_union tolerates polys that buffer(0) turned into MultiPolygons and
    # returns a single valid (Multi)Polygon for point-in-polygon matching.
    return polys[0] if len(polys) == 1 else unary_union(polys)


def _get(url: str, *, timeout: int) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
    with urllib.request.urlopen(req, timeout=timeout) as fh:
        payload = json.load(fh)
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(f"service error: {payload['error']}")
    return payload


def _fetch_count(base: str, *, timeout: int) -> int:
    """The number of features the endpoint holds, so a short download is caught."""
    payload = _get(
        f"{base}?{urlencode({'where': '1=1', 'returnCountOnly': 'true', 'f': 'json'})}",
        timeout=timeout,
    )
    return int(payload["count"])


def _fetch_page(base: str, offset: int, *, timeout: int) -> list[dict]:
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
    return _get(f"{base}?{urlencode(params)}", timeout=timeout).get("features", [])


def _retry(fn, label: str, *, retries: int):
    last: Exception | None = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as exc:
            last = exc
            print(f"  {label} try {attempt + 1}: {exc}", flush=True)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{label} failed after {retries} tries: {last}")


def _fetch_layer(base: str, *, timeout: int, retries: int) -> list[dict]:
    """Every feature of one endpoint's layer, checked against its own count."""
    host = base.split("/")[2]
    expected = _retry(lambda: _fetch_count(base, timeout=timeout), f"count {host}", retries=retries)
    feats: list[dict] = []
    offset = 0
    while True:
        page = _retry(
            lambda o=offset: _fetch_page(base, o, timeout=timeout),
            f"page@{offset} {host}",
            retries=retries,
        )
        feats.extend(page)
        print(f"  fetched {len(page)} (total {len(feats)} of {expected})", flush=True)
        if len(page) < PAGE:
            break
        offset += PAGE
    if len(feats) != expected:
        raise RuntimeError(f"{host} returned {len(feats)} features but counts {expected}")
    return feats


def _fetch_all(*, timeout: int, retries: int, allow_mirror: bool = False) -> tuple[str, list[dict]]:
    """The layer from the State Water Board, else (only if allowed) the mirror.

    Never mixes endpoints: a failed endpoint is abandoned whole, so pages from
    two different copies of the layer cannot be stitched together.
    """
    bases = [SABL_FEATURE_LAYER_URL] + ([SABL_FAILOVER_LAYER_URL] if allow_mirror else [])
    errors = []
    for base in bases:
        try:
            return base, _fetch_layer(base, timeout=timeout, retries=retries)
        except Exception as exc:
            errors.append(f"{base.split('/')[2]}: {exc}")
    hint = (
        ""
        if allow_mirror
        else " (the county mirror is an older copy; --allow-mirror to use it anyway)"
    )
    raise RuntimeError(
        "SABL download failed; no cache written" + hint + "\n  " + "\n  ".join(errors)
    )


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default=str(DEFAULT_LAYER_PATH))
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--retries", type=int, default=10)  # SABL 400s intermittently; retry hard
    p.add_argument(
        "--allow-mirror",
        action="store_true",
        help="fall back to the Sonoma County mirror, an older copy of the layer",
    )
    args = p.parse_args()

    import geopandas as gpd

    base, feats = _fetch_all(
        timeout=args.timeout, retries=args.retries, allow_mirror=args.allow_mirror
    )
    records, geoms = [], []
    for f in feats:
        attrs = f.get("attributes") or {}
        rings = (f.get("geometry") or {}).get("rings")
        if not rings or not attrs.get("SABL_PWSID"):
            continue
        geom = _esri_rings_to_shapely(rings)
        if geom is None or geom.is_empty:
            continue
        # Drop date columns (epoch-ms ints ArcGIS returns) to keep the parquet
        # clean; the adapter only reads PWSID/name/owner/boundary/verified/county.
        records.append({k: v for k, v in attrs.items() if not k.endswith(("_DATE", "DT_VERIFIED"))})
        geoms.append(geom)

    gdf = gpd.GeoDataFrame(records, geometry=geoms, crs="EPSG:4326")
    out = Path(args.out)
    host = base.split("/")[2]
    write_geoparquet_atomic(
        gdf, out, {"host": host, "server_count": len(feats), "kept_count": len(gdf)}
    )
    # Both counts: features without a PWSID or geometry are dropped, so the
    # kept count can be lower than what the server holds.
    print(
        f"\nwrote {len(gdf)} SABL service areas ({len(feats)} on the server) from "
        f"{host} to {out}. facility->PWSID resolution is now offline/deterministic.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
