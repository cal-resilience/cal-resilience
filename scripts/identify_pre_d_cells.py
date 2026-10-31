#!/usr/bin/env python3
"""Identify pre-D climakitae cells in the warm Cal-Adapt cell cache.

Two cache shapes coexist on disk:

* **pre-D climakitae cells** (5D ``(scenario, simulation, time, lat,
  lon)``) - written before 2026-04-30 via the climakitae backend's
  0.06 deg bounding box. cal-resilience averaged the lat/lon dims
  unweighted in ``hazards/_climate_utils.py:reduce_to_point``.
* **post-D direct_s3 cells** (2D ``(time, simulation)``) - written
  by the active prefetch via the Architecture D direct_s3 path.
  Single-nearest-cell against the published LOCA2-Hybrid grid.

This script walks ``data/interim/cal_adapt_cache/``, classifies
every ``*.nc`` file by its dim signature, and emits a manifest
listing the pre-D cells that should be removed when consolidating
the cache to the canonical single-nearest-cell methodology.

The script is read-only with respect to the cache. It does not
delete anything; pair with ``scripts/wipe_pre_d_cells.py`` for the
removal step.

Output: ``data/notes/pre_d_cells_to_wipe.json`` with the manifest
plus a compact human-readable summary printed to stdout.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("identify_pre_d_cells")

DEFAULT_CACHE_DIR = Path("data/interim/cal_adapt_cache")
DEFAULT_MANIFEST_PATH = Path("data/notes/pre_d_cells_to_wipe.json")


def classify_cache_file(cache_path: Path) -> dict:
    """Classify a single cached file by its dimensional shape.

    Returns a dict containing the path, the cache_origin tag,
    the dims, and the file size. The wrapped ``_save_cached_dataarray``
    layout (Dataset wrapper around a single DataArray) is unwrapped
    via ``_load_cached_dataarray`` so the shape we classify is the
    DataArray's, not the wrapping Dataset's.
    """
    from cal_resilience.data_sources.cal_adapt import _load_cached_dataarray

    try:
        da = _load_cached_dataarray(cache_path)
    except Exception as e:
        return {
            "path": str(cache_path),
            "cache_origin": "unreadable",
            "error": f"{type(e).__name__}: {e}",
            "size_bytes": cache_path.stat().st_size if cache_path.exists() else 0,
        }

    dims = list(da.dims)
    dim_count = len(dims)
    has_lat_lon = "lat" in dims and "lon" in dims
    has_simulation = "simulation" in dims
    has_time = "time" in dims

    # Pre-D climakitae: 5D with scenario, simulation, time, lat, lon
    # (or 4D in some legacy cases - any cached cell with both lat AND lon
    # dims came from the climakitae bbox path).
    if has_lat_lon and has_simulation and has_time:
        origin = "pre_d_climakitae"
    # Post-D direct_s3: 2D with time, simulation
    elif dim_count == 2 and has_simulation and has_time and not has_lat_lon:
        origin = "post_d_direct_s3"
    else:
        origin = f"unknown_shape_{dims}"

    result = {
        "path": str(cache_path),
        "cache_origin": origin,
        "dims": dims,
        "dim_count": dim_count,
        "size_bytes": cache_path.stat().st_size,
    }
    with contextlib.suppress(AttributeError):
        da.close()
    return result


def main() -> int:
    cache_dir = DEFAULT_CACHE_DIR
    if not cache_dir.exists():
        log.error("Cache directory not found: %s", cache_dir)
        return 1

    cached_files = sorted(cache_dir.rglob("*.nc"))
    log.info("Found %d cached files", len(cached_files))

    classifications: list[dict] = []
    for i, cache_file in enumerate(cached_files):
        if i % 50 == 0:
            log.info("Classifying %d/%d", i, len(cached_files))
        classifications.append(classify_cache_file(cache_file))

    by_origin: dict[str, list[dict]] = {}
    for c in classifications:
        by_origin.setdefault(c["cache_origin"], []).append(c)

    pre_d_files = by_origin.get("pre_d_climakitae", [])
    post_d_files = by_origin.get("post_d_direct_s3", [])
    unreadable_files = by_origin.get("unreadable", [])
    unknown_files = [c for c in classifications if c["cache_origin"].startswith("unknown_shape_")]

    pre_d_size_gb = sum(c["size_bytes"] for c in pre_d_files) / (1024**3)
    post_d_size_gb = sum(c["size_bytes"] for c in post_d_files) / (1024**3)

    summary_counts: dict[str, int] = {origin: len(files) for origin, files in by_origin.items()}

    manifest = {
        "metadata": {
            "date": datetime.now().isoformat(),
            "cache_dir": str(cache_dir),
            "total_files": len(classifications),
        },
        "summary": summary_counts,
        "size_impact": {
            "pre_d_to_wipe_gb": pre_d_size_gb,
            "post_d_to_preserve_gb": post_d_size_gb,
        },
        "pre_d_climakitae_cells_to_wipe": [c["path"] for c in pre_d_files],
        "post_d_direct_s3_cells_preserved": [c["path"] for c in post_d_files],
        "unreadable_files": unreadable_files,
        "unknown_shape_files": unknown_files,
    }

    DEFAULT_MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_MANIFEST_PATH.write_text(json.dumps(manifest, indent=2))

    print()
    print("=" * 60)
    print("Pre-D Cell Wipe Manifest")
    print("=" * 60)
    print(f"Total cached files: {len(classifications)}")
    print(f"  Pre-D climakitae cells:  {len(pre_d_files):4d}  ({pre_d_size_gb:6.2f} GB)")
    print(f"  Post-D direct_s3 cells:  {len(post_d_files):4d}  ({post_d_size_gb:6.2f} GB)")
    print(f"  Unreadable:              {len(unreadable_files):4d}")
    print(f"  Unknown shape:           {len(unknown_files):4d}")
    print()
    print(f"Manifest: {DEFAULT_MANIFEST_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
