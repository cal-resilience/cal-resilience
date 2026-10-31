#!/usr/bin/env python
"""Build the offline per-basin groundwater-level trend cache (R8 #105).

The groundwater corroboration layer escalates the SGMA sustainability band when
observed groundwater elevation is in sustained decline. This one-shot prefetch
pulls DWR's periodic groundwater-level measurements (CNRA CKAN), spatially
assigns each monitoring well to its Bulletin 118 basin (the published
``basin_code`` is frequently null, so a point-in-polygon join against the offline
SGMA basin layer is the robust path), fits a per-basin linear trend of median
annual groundwater elevation over the window, and writes
``basin_number -> slope_ft_per_yr`` to the adapter's offline cache.

    conda run -n cal-resilience python scripts/prefetch_dwr_gw_levels.py

Reads the offline SGMA basin layer (``data/interim/dwr_sgma/sgma_basins.geoparquet``)
for the basin geometries. The cache lands under ``data/interim/`` (gitignored).
Negative slope = declining groundwater elevation.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from cal_resilience.data_sources._dwr_sgma import DEFAULT_GW_LEVELS_PATH, DEFAULT_LAYER_PATH

CKAN = "https://data.cnra.ca.gov/api/3/action/datastore_search"
STATIONS_RESOURCE = "af157380-fb42-4abf-b72a-6f9f98868077"
MEASUREMENTS_RESOURCE = "bfa9f262-24a1-45bd-8dc8-138bc8107266"


def _fetch_page(url: str, *, timeout: int, attempts: int = 5) -> dict:
    """GET one CKAN page, retrying transient upstream failures.

    The measurements resource is ~3M rows, so a full pass is ~300 sequential
    requests against a public endpoint that intermittently returns 502/503.
    Without a retry a single blip discards the entire pass — observed losing
    2.92M already-paged rows to one `HTTP Error 502: Bad Gateway`. Retries use
    exponential backoff and only cover transient classes; a 4xx is a real error
    and raises immediately.
    """
    transient = {429, 500, 502, 503, 504}
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.4"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as fh:
                return json.load(fh)
        except urllib.error.HTTPError as exc:
            if exc.code not in transient or attempt == attempts:
                raise
            reason = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == attempts:
                raise
            reason = repr(exc)
        backoff = 2.0**attempt
        print(
            f"    retry {attempt}/{attempts - 1} after {reason}; sleeping {backoff:.0f}s",
            flush=True,
        )
        time.sleep(backoff)
    raise RuntimeError("unreachable")  # pragma: no cover


def _datastore(resource_id: str, *, filters: dict | None, fields: str, timeout: int) -> list[dict]:
    """Page the CKAN DataStore for a resource, returning all matching records."""
    out: list[dict] = []
    offset = 0
    page = 10000
    while True:
        params = {"resource_id": resource_id, "limit": page, "offset": offset, "fields": fields}
        if filters:
            params["filters"] = json.dumps(filters)
        url = f"{CKAN}?{urlencode(params)}"
        payload = _fetch_page(url, timeout=timeout)
        recs = payload.get("result", {}).get("records", [])
        out.extend(recs)
        if len(recs) < page:
            return out
        offset += page
        print(f"    ...{len(out)} rows", flush=True)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sgma", default=str(DEFAULT_LAYER_PATH))
    p.add_argument("--out", default=str(DEFAULT_GW_LEVELS_PATH))
    p.add_argument("--since-year", type=int, default=2005)
    p.add_argument("--min-wells", type=int, default=3)
    p.add_argument("--timeout", type=int, default=120)
    args = p.parse_args()

    import geopandas as gpd
    import numpy as np
    import pandas as pd

    print("fetching stations...", flush=True)
    stations = pd.DataFrame(
        _datastore(
            STATIONS_RESOURCE,
            filters=None,
            fields="site_code,latitude,longitude",
            timeout=args.timeout,
        )
    )
    stations = stations.dropna(subset=["latitude", "longitude"])
    stations["latitude"] = pd.to_numeric(stations["latitude"], errors="coerce")
    stations["longitude"] = pd.to_numeric(stations["longitude"], errors="coerce")
    stations = stations.dropna(subset=["latitude", "longitude"])

    print("fetching QA-good measurements...", flush=True)
    meas = pd.DataFrame(
        _datastore(
            MEASUREMENTS_RESOURCE,
            filters={"wlm_qa_desc": "Good"},
            fields="site_code,msmt_date,gwe",
            timeout=args.timeout,
        )
    )
    meas["gwe"] = pd.to_numeric(meas["gwe"], errors="coerce")
    meas = meas.dropna(subset=["gwe"])
    meas["year"] = pd.to_datetime(meas["msmt_date"], errors="coerce").dt.year
    meas = meas[meas["year"] >= args.since_year].dropna(subset=["year"])

    # Spatially assign each station to its B118 basin (basin_code is often null).
    basins = gpd.read_parquet(args.sgma)
    if basins.crs is not None and basins.crs.to_epsg() != 4326:
        basins = basins.to_crs(4326)
    gstations = gpd.GeoDataFrame(
        stations,
        geometry=gpd.points_from_xy(stations["longitude"], stations["latitude"]),
        crs="EPSG:4326",
    )
    joined = gpd.sjoin(
        gstations, basins[["Basin_Subbasin_Number", "geometry"]], how="inner", predicate="within"
    )
    site_basin = joined[["site_code", "Basin_Subbasin_Number"]].rename(
        columns={"Basin_Subbasin_Number": "basin_number"}
    )

    m = meas.merge(site_basin, on="site_code", how="inner")
    print(f"assigned {len(m)} measurements to basins", flush=True)

    # Per-basin trend: fit a line to (year, median annual GWE across the basin's wells).
    rows = []
    for basin_number, g in m.groupby("basin_number"):
        annual = g.groupby("year")["gwe"].median()
        n_wells = int(g["site_code"].nunique())
        if len(annual) < 3 or n_wells < args.min_wells:
            continue
        years = annual.index.to_numpy(dtype=float)
        vals = annual.to_numpy(dtype=float)
        slope = float(np.polyfit(years - years.mean(), vals, 1)[0])  # ft per year
        rows.append(
            {
                "basin_number": str(basin_number),
                "slope_ft_per_yr": slope,
                "n_wells": n_wells,
                "start_year": int(years.min()),
                "end_year": int(years.max()),
            }
        )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_parquet(out)
    declining = int((df["slope_ft_per_yr"] <= -2.0).sum()) if len(df) else 0
    print(
        f"\nwrote {len(df)} basin GW-level trends to {out} "
        f"({declining} declining steeper than 2 ft/yr).",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
