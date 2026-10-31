#!/usr/bin/env python
"""Build the offline DWR InSAR per-basin subsidence cache (R8 #105).

The groundwater corroboration layer escalates the SGMA sustainability band when
observed land subsidence is high. DWR publishes InSAR vertical-displacement
(TRE ALTAMIRA) as monthly annual-rate ArcGIS ImageServers. This one-shot prefetch
samples the most recent annual-rate raster at each Bulletin 118 basin's
representative point and writes ``basin_number -> rate_ft_per_yr`` to the
adapter's offline cache, so the corroboration is deterministic and
endpoint-independent (the InSAR analog of the other prefetch caches).

    conda run -n cal-resilience python scripts/prefetch_dwr_insar.py

Reads the offline SGMA basin layer (``data/interim/dwr_sgma/sgma_basins.geoparquet``,
built by prefetch_dwr_sgma.py) for the basin geometries. The cache lands under
``data/interim/`` (gitignored). Negative rate = subsiding (downward).
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from cal_resilience.data_sources._dwr_sgma import DEFAULT_INSAR_PATH, DEFAULT_LAYER_PATH

SAR_SERVICE_ROOT = "https://gis.water.ca.gov/arcgisimg/rest/services/SAR"


def _get_json(url: str, *, timeout: int) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.4"})
    with urllib.request.urlopen(req, timeout=timeout) as fh:
        return json.load(fh)


def _latest_annual_rate_service(*, timeout: int) -> str:
    """The most recent 'Vertical_Displacement_..._Annual_Rate_<start>_<end>'
    ImageServer in the SAR service directory (sorted by the trailing end date)."""
    payload = _get_json(f"{SAR_SERVICE_ROOT}?f=json", timeout=timeout)
    names = [
        s["name"]
        for s in payload.get("services", [])
        if s.get("type") == "ImageServer" and "Annual_Rate" in s.get("name", "")
    ]
    if not names:
        raise RuntimeError("no Annual_Rate ImageServer found in the SAR service directory")
    # names look like "SAR/..._Annual_Rate_20150101_20160101"; sort by the end date.
    names.sort(key=lambda n: n.rsplit("_", 1)[-1])
    return names[-1]


def _identify(service: str, lon: float, lat: float, *, timeout: int) -> float | None:
    params = {
        "geometry": f"{lon},{lat}",
        "geometryType": "esriGeometryPoint",
        "sr": 4326,
        "returnGeometry": "false",
        "f": "json",
    }
    url = f"https://gis.water.ca.gov/arcgisimg/rest/services/{service}/ImageServer/identify?{urlencode(params)}"
    try:
        payload = _get_json(url, timeout=timeout)
    except OSError:
        return None
    val = payload.get("value")
    if val in (None, "", "NoData"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sgma", default=str(DEFAULT_LAYER_PATH))
    p.add_argument("--out", default=str(DEFAULT_INSAR_PATH))
    p.add_argument("--timeout", type=int, default=60)
    args = p.parse_args()

    import geopandas as gpd
    import pandas as pd

    basins = gpd.read_parquet(args.sgma)
    if basins.crs is not None and basins.crs.to_epsg() != 4326:
        basins = basins.to_crs(4326)

    service = _latest_annual_rate_service(timeout=args.timeout)
    print(f"sampling InSAR service: {service}", flush=True)

    rows = []
    for i, (_, b) in enumerate(basins.iterrows()):
        number = str(b["Basin_Subbasin_Number"])
        pt = b.geometry.representative_point()
        rate = _identify(service, pt.x, pt.y, timeout=args.timeout)
        rows.append({"basin_number": number, "rate_ft_per_yr": rate})
        if (i + 1) % 25 == 0:
            print(f"  {i + 1}/{len(basins)} basins sampled", flush=True)
        time.sleep(0.1)  # be gentle on the image service

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_parquet(out)
    n_valid = int(df["rate_ft_per_yr"].notna().sum())
    print(
        f"\nwrote {len(df)} basin subsidence rows ({n_valid} with a value) to {out}.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
