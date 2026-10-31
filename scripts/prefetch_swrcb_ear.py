#!/usr/bin/env python
"""Build the offline SWRCB eAR produced-water cache (one parquet per year).

`SwrcbEarSource.source_mix` reads a PWSID's produced-water split from the eAR.
The live path queries the CKAN datastore *per PWSID per year* — infeasible over
the ~4,500 non-UWMP small systems the eAR small-system expansion targets
(proposal: eAR/A4). This prefetch pulls each year's produced-water resource
wholesale (paginated) and writes a compact per-year parquet to the adapter's
offline cache dir, so `source_mix` filters locally instead of hitting the network.

    conda run -n cal-resilience python scripts/prefetch_swrcb_ear.py

The cache (~a few MB/year) lands under data/interim/swrcb_ear/ (gitignored), like
the SABL / SGMA / Noah-MP caches.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from cal_resilience.data_sources._swrcb_ear import (
    CACHE_COLUMNS,
    CKAN_DATASTORE_URL,
    DEFAULT_CACHE_DIR,
    YEAR_RESOURCE_IDS,
)

PAGE = 10000


def _fetch_page(resource_id: str, offset: int, *, timeout: int, retries: int) -> list[dict]:
    params = {"resource_id": resource_id, "limit": PAGE, "offset": offset}
    url = f"{CKAN_DATASTORE_URL}?{urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as fh:
                payload = json.load(fh)
            if not payload.get("success", False):
                raise RuntimeError(f"CKAN error: {payload.get('error')}")
            return payload.get("result", {}).get("records", [])
        except Exception as exc:
            last = exc
            print(f"    offset {offset} attempt {attempt + 1}: {exc}", flush=True)
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"eAR page@{offset} failed after {retries} attempts: {last}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default=str(DEFAULT_CACHE_DIR))
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--retries", type=int, default=5)
    args = p.parse_args()

    import pandas as pd

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for year, rid in sorted(YEAR_RESOURCE_IDS.items()):
        print(f"year {year} ({rid})", flush=True)
        recs: list[dict] = []
        offset = 0
        while True:
            page = _fetch_page(rid, offset, timeout=args.timeout, retries=args.retries)
            recs.extend(page)
            if len(page) < PAGE:
                break
            offset += PAGE
        # Keep only the columns source_mix reads; drop the rest to stay compact.
        df = pd.DataFrame(recs)
        cols = [c for c in CACHE_COLUMNS if c in df.columns]
        df = df[cols] if cols else df
        path = out / f"{year}.parquet"
        df.to_parquet(path)
        print(f"  wrote {len(df)} rows to {path}", flush=True)

    print(f"\neAR cache built under {out}. source_mix is now offline/bulk.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
