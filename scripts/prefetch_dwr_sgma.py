#!/usr/bin/env python
"""Build the offline DWR SGMA / B118 basin cache (GeoParquet).

The water-supply hazard's groundwater-primary path resolves a utility's B118
basin priority band via :class:`DwrSgmaSource`. Without a cache that hits the
live DWR ArcGIS endpoint at runtime — which is slow and intermittently times out,
so scoring silently under-counts (facilities degrade to "gw basin unresolved"
whenever DWR is down). This one-shot prefetch downloads the full joined
i08 B118 + SGMA-2019 prioritization layer (geometry + Basin_Subbasin_Number /
_Name / Priority) and writes it to the adapter's default offline path, making
groundwater-primary scoring deterministic and endpoint-independent.

    conda run -n cal-resilience python scripts/prefetch_dwr_sgma.py

The cache (~a few MB, ~500 basins) lands under data/interim/ (gitignored) — it is
a local build artifact, not committed, mirroring the SABL / Noah-MP caches.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from cal_resilience.data_sources._dwr_sgma import (
    DEFAULT_LAYER_PATH,
    SGMA_PRIORITIZATION_URL,
    _field,
)
from cal_resilience.data_sources._input_layers import write_geoparquet_atomic

PAGE = 1000


def _fetch_page(offset: int, *, timeout: int, retries: int) -> list[dict]:
    params = {
        "where": "1=1",
        "outFields": "*",
        "returnGeometry": "true",
        "outSR": 4326,
        "f": "geojson",
        "resultOffset": offset,
        "resultRecordCount": PAGE,
    }
    url = f"{SGMA_PRIORITIZATION_URL}?{urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as fh:
                payload = json.load(fh)
            if isinstance(payload, dict) and payload.get("error"):
                raise RuntimeError(f"service error: {payload['error']}")
            return payload.get("features", [])
        except Exception as exc:
            last = exc
            print(f"  page@{offset} attempt {attempt + 1}/{retries} failed: {exc}", flush=True)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"page@{offset} failed after {retries} attempts: {last}")


def _fetch_count(*, timeout: int, retries: int) -> int:
    """The number of features the endpoint holds, so a short download is caught."""
    url = f"{SGMA_PRIORITIZATION_URL}?{urlencode({'where': '1=1', 'returnCountOnly': 'true', 'f': 'json'})}"
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as fh:
                payload = json.load(fh)
            if isinstance(payload, dict) and payload.get("error"):
                raise RuntimeError(f"service error: {payload['error']}")
            return int(payload["count"])
        except Exception as exc:
            last = exc
            print(f"  count attempt {attempt + 1}/{retries} failed: {exc}", flush=True)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"count failed after {retries} attempts: {last}")


def _fetch_all(*, timeout: int, retries: int) -> list[dict]:
    """Every feature, checked against the endpoint's own count (#277).

    A page that comes back short ends the paging loop, so without the count a
    truncated download would be written as if it were the whole layer.
    """
    expected = _fetch_count(timeout=timeout, retries=retries)
    feats: list[dict] = []
    offset = 0
    while True:
        page = _fetch_page(offset, timeout=timeout, retries=retries)
        feats.extend(page)
        print(f"  fetched {len(page)} (total {len(feats)} of {expected})", flush=True)
        if len(page) < PAGE:
            break
        offset += PAGE
    if len(feats) != expected:
        raise RuntimeError(
            f"SGMA returned {len(feats)} features but counts {expected}; no cache written"
        )
    return feats


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default=str(DEFAULT_LAYER_PATH))
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--retries", type=int, default=5)
    args = p.parse_args()

    import geopandas as gpd
    from shapely.geometry import shape

    feats = _fetch_all(timeout=args.timeout, retries=args.retries)

    records, geoms = [], []
    for f in feats:
        props = f.get("properties") or {}
        geom = f.get("geometry")
        number = _field(props, "Basin_Subbasin_Number")
        if geom is None or number is None:
            continue
        records.append(
            {
                "Basin_Subbasin_Number": str(number),
                "Basin_Subbasin_Name": _field(props, "Basin_Subbasin_Name"),
                "Priority": _field(props, "Priority"),
            }
        )
        geoms.append(shape(geom))

    gdf = gpd.GeoDataFrame(records, geometry=geoms, crs="EPSG:4326")
    out = Path(args.out)
    write_geoparquet_atomic(
        gdf,
        out,
        {
            "host": SGMA_PRIORITIZATION_URL.split("/")[2],
            "server_count": len(feats),
            "kept_count": len(gdf),
        },
    )
    n_pri = sum(1 for r in records if r["Priority"])
    print(
        f"\nwrote {len(gdf)} basins to {out} ({n_pri} with a priority). "
        f"groundwater-primary scoring is now offline/deterministic.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
