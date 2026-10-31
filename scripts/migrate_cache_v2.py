#!/usr/bin/env python3
"""Migrate the legacy hash-keyed Cal-Adapt cache to the v2 cell-keyed layout.

The legacy layout (built by ``utils.caching.disk_cached``) stored every
fetch as ``<func_namespace>/<sha1_of_args>.nc`` — the file name is a
hash of (variable, lat, lon, scenario, start_year, end_year, ...) and
no metadata about *which* arguments produced it lives in the path. The
v2 layout, set up by ``cal_adapt.cell_cache_path``, is::

    {cache_dir}/{variable}/{downscaling}_{timescale}/{scenario}/
        cell_{cell_i:+06d}_{cell_j:+06d}/{start}_{end}.nc

This script walks the legacy layout, opens each NetCDF, infers the
(variable, scenario, start_year, end_year, lat, lon) from the data and
coords, snaps to the v2 cell, and **copies** the file to the new
location. Files that already exist at their target are skipped.
Duplicates (multiple legacy entries that snap to the same v2 cell)
collapse — a single new file remains, mirroring the cache-collapsing
property of the new layout.

The legacy directory is *not* deleted. Inspect the migration report
first; remove it by hand when you're satisfied.

Assumptions:

* The only scenarios that appear in the legacy cache are
  ``historical`` (years ≤ 2014) and ``ssp3-7.0`` (years ≥ 2015). Other
  scenarios were never run during prototype runs 001/002 and aren't
  in the cache. If you have a stranger scenario in there, this
  classifier will mis-label it; rerun the prefetch with the new
  layout to get it right.
* ``downscaling_method=Statistical`` and ``timescale=daily`` for every
  legacy entry. That's what the prototype runs used.
"""

from __future__ import annotations

import argparse
import logging
import shutil
from collections.abc import Iterable
from pathlib import Path

import xarray as xr

from cal_resilience.data_sources.cal_adapt import (
    VARIABLE_DISPLAY_NAMES,
    CalAdaptSource,
    snap_to_loca2_cell,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("migrate_cache_v2")

LEGACY_CACHE_DIR = Path("data/interim/cal_adapt_cache")
LEGACY_NAMESPACE_GLOBS: tuple[str, ...] = (
    "cal_resilience_data_sources_cal_adapt_CalAdaptSource_fetch_point_cached*",
)

DISPLAY_TO_SHORT = {v: k for k, v in VARIABLE_DISPLAY_NAMES.items()}


def _legacy_files(cache_dir: Path) -> Iterable[Path]:
    for glob in LEGACY_NAMESPACE_GLOBS:
        for ns in cache_dir.glob(glob):
            if ns.is_dir():
                yield from ns.glob("*.nc")


def _infer_variable(ds: xr.Dataset) -> str | None:
    """Pull the CMIP6 short name out of a cached Dataset.

    The legacy save path wrapped a DataArray as
    ``ds["data"] / ds["cached_dataarray"]`` whose ``.name`` was the
    climakitae display name (e.g. "Maximum air temperature at 2m").
    Map that back to ``tasmax`` / ``pr`` / etc.
    """
    for var_name in ds.data_vars:
        # Check the variable's own .name first; some legacy files store
        # the display string as the data-var name itself.
        if str(var_name) in DISPLAY_TO_SHORT:
            return DISPLAY_TO_SHORT[str(var_name)]
        # Otherwise check the variable's long_name attr.
        attrs = ds[var_name].attrs
        for candidate in (attrs.get("long_name"), attrs.get("standard_name")):
            if candidate and str(candidate) in DISPLAY_TO_SHORT:
                return DISPLAY_TO_SHORT[str(candidate)]
        # Fall back to the variable_id attr if present.
        var_id = attrs.get("variable_id")
        if var_id and str(var_id) in VARIABLE_DISPLAY_NAMES:
            return str(var_id)
    return None


def _year_range(ds: xr.Dataset) -> tuple[int, int] | None:
    if "time" not in ds.coords:
        return None
    times = ds["time"].values
    if len(times) == 0:
        return None
    start = int(_year(times[0]))
    end = int(_year(times[-1]))
    return start, end


def _year(t: object) -> int:
    """Best-effort year extraction from a datetime64-ish value."""
    import numpy as np
    import pandas as pd

    if isinstance(t, np.datetime64):
        return pd.Timestamp(t).year
    return pd.Timestamp(t).year


def _infer_scenario(start_year: int, end_year: int) -> str:
    if end_year <= 2014:
        return "historical"
    return "ssp3-7.0"


def _candidate_cells(ds: xr.Dataset) -> list[tuple[int, int]]:
    """Return every (cell_i, cell_j) pair the cached data could serve.

    The pipeline computes its cache key from the *facility coordinate*
    via :func:`snap_to_loca2_cell`, but the migration only sees the
    bounding box that climakitae actually returned (which spans 1–4
    cells whose centres lie inside the original ±0.03° query bbox).

    The facility's own snap cell is *always* one of the returned cells:
    facility_lat lies in some cell ``k = floor(facility_lat * 32)`` whose
    centre is at ``(k + 0.5)/32`` — at most 0.0156° away from
    facility_lat, well inside the 0.03° bbox half-width.

    Emitting a copy of the cached file under every (cell_i, cell_j)
    derived from a returned ``(lat, lon)`` cell centre therefore
    guarantees the pipeline will hit the migrated cache regardless of
    which cell the facility actually sits in.
    """
    import numpy as np

    for lat_name, lon_name in (("lat", "lon"), ("y", "x"), ("latitude", "longitude")):
        if lat_name in ds.coords and lon_name in ds.coords:
            lat_vals = np.asarray(ds[lat_name].values, dtype=float).ravel()
            lon_vals = np.asarray(ds[lon_name].values, dtype=float).ravel()
            cells: set[tuple[int, int]] = set()
            for lat in lat_vals:
                for lon in lon_vals:
                    cells.add(snap_to_loca2_cell(lat, lon))
            return sorted(cells)
    return []


def migrate(cache_dir: Path, *, dry_run: bool) -> dict[str, int]:
    src = CalAdaptSource(cache_dir=cache_dir)
    n_total = 0
    n_skipped_unparseable = 0
    n_already_migrated = 0
    n_copies_written = 0
    n_files_with_copies = 0
    seen_targets: set[Path] = set()

    for path in _legacy_files(cache_dir):
        n_total += 1
        try:
            ds = xr.open_dataset(path)
        except Exception as exc:
            log.warning("could not open %s: %s", path, exc)
            n_skipped_unparseable += 1
            continue
        try:
            variable = _infer_variable(ds)
            year_range = _year_range(ds)
            cells = _candidate_cells(ds)
        finally:
            ds.close()
        if variable is None or year_range is None or not cells:
            log.warning(
                "could not classify %s (variable=%r year_range=%r cells=%r); skipping",
                path,
                variable,
                year_range,
                cells,
            )
            n_skipped_unparseable += 1
            continue
        start_year, end_year = year_range
        scenario = _infer_scenario(start_year, end_year)
        copies_for_this_file = 0
        for cell_i, cell_j in cells:
            target = src.cell_cache_path(
                variable=variable,
                scenario=scenario,
                start_year=start_year,
                end_year=end_year,
                cell_i=cell_i,
                cell_j=cell_j,
            )
            if target.exists() or target in seen_targets:
                if target.exists():
                    n_already_migrated += 1
                continue
            seen_targets.add(target)
            if dry_run:
                log.info(
                    "dry-run: would copy %s → cell_%+06d_%+06d (variable=%s scenario=%s %d-%d)",
                    path.name,
                    cell_i,
                    cell_j,
                    variable,
                    scenario,
                    start_year,
                    end_year,
                )
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
                log.info(
                    "copied %s → cell_%+06d_%+06d",
                    path.name,
                    cell_i,
                    cell_j,
                )
            copies_for_this_file += 1
            n_copies_written += 1
        if copies_for_this_file:
            n_files_with_copies += 1
    return {
        "total_legacy_files": n_total,
        "files_migrated": n_files_with_copies,
        "v2_copies_written": n_copies_written,
        "already_at_v2": n_already_migrated,
        "skipped_unparseable": n_skipped_unparseable,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=LEGACY_CACHE_DIR,
        help=f"Cache root (default {LEGACY_CACHE_DIR}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be done without copying anything.",
    )
    args = parser.parse_args()

    summary = migrate(args.cache_dir, dry_run=args.dry_run)
    print()
    print("=" * 60)
    print("Migration summary")
    print("=" * 60)
    for k, v in summary.items():
        print(f"  {k:<24s} {v:>6d}")
    if not args.dry_run and summary["v2_copies_written"] > 0:
        legacy_dirs = list(args.cache_dir.glob("cal_resilience_data_sources_*"))
        if legacy_dirs:
            print()
            print(
                f"Legacy directory still present at "
                f"{legacy_dirs[0]} — remove by hand when you're sure the v2 "
                f"layout is complete."
            )


if __name__ == "__main__":
    main()
