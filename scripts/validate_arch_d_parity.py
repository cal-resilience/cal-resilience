#!/usr/bin/env python3
"""Architecture D multi-cell parity validation.

Walks the on-disk Cal-Adapt cell cache, samples N (variable, scenario,
year-range, cell) entries at random, fetches each one fresh through
the Architecture D (``direct_s3``) backend, and compares the cached
ensemble-and-time mean to the fresh one. Writes a JSON report at
``data/notes/arch_d_parity_validation.json``.

Two cache shapes coexist on disk:

* **pre-D climakitae cells** (5D ``(scenario, simulation, time, lat,
  lon)``) - written before 2026-04-30 via the climakitae backend's
  2x2 bounding-box. We expect a small nonzero residual (~0.1 K for
  temperature, the size of 2x2-vs-nearest-cell).
* **post-D direct_s3 cells** (2D ``(time, simulation)``) - written
  by the active prefetch via the same direct_s3 path the parity
  comparison uses. We expect ~0 residual (byte-identical Zarr stores
  read deterministically).

The script is read-only with respect to the on-disk cache (the
parity ``CalAdaptSource`` runs with ``cache_dir=None``), so it can
run alongside the active full-portfolio prefetch without conflict.

Usage::

    # Default: 50-cell sample, seed=42, write to data/notes/.
    python scripts/validate_arch_d_parity.py

    # Larger sample, custom seed, alternate report path.
    python scripts/validate_arch_d_parity.py --sample 100 --seed 7 \\
        --report data/notes/arch_d_parity_v2.json

    # Dry-run: walk the cache and print sample plan, no fetches.
    python scripts/validate_arch_d_parity.py --sample 10 --dry-run
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import xarray as xr

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("validate_arch_d_parity")


DEFAULT_CACHE_DIR = Path("data/interim/cal_adapt_cache")
DEFAULT_REPORT_PATH = Path("data/notes/arch_d_parity_validation.json")

LOCA2_DIVISIONS_PER_DEGREE = 32

# Per-variable absolute tolerances. The 0.5 K choice for temperature
# matches the tolerance threshold from the M3 parity test and the
# 0.086 K residual measured against on-disk climakitae cells on
# 2026-04-30. Precipitation tolerance is 1e-6 kg/m^2/s (~0.1 mm/day),
# loose enough to absorb the bbox-vs-nearest-cell residual on a
# wet-cell mean.
VARIABLE_ABS_TOLERANCES: dict[str, float] = {
    "tasmax": 0.5,
    "tasmin": 0.5,
    "wspeed": 0.5,
    "pr": 1.0e-6,
}

# Path pattern: data/interim/cal_adapt_cache/{var}/statistical_daily/
#               {scenario}/cell_{i:+06d}_{j:+06d}/{start}_{end}.nc
CELL_DIR_RE = re.compile(r"^cell_([+-]\d{5})_([+-]\d{5})$")
YEAR_RANGE_RE = re.compile(r"^(\d{4})_(\d{4})\.nc$")


@dataclass(frozen=True)
class CacheEntry:
    """A single on-disk cache file, parsed."""

    path: Path
    variable: str
    downscaling: str  # "statistical" or "dynamical"
    timescale: str  # "daily"
    scenario: str
    cell_i: int
    cell_j: int
    start_year: int
    end_year: int

    @property
    def lat_center(self) -> float:
        return (self.cell_i + 0.5) / LOCA2_DIVISIONS_PER_DEGREE

    @property
    def lon_center(self) -> float:
        return (self.cell_j + 0.5) / LOCA2_DIVISIONS_PER_DEGREE


def parse_cache_path(path: Path, cache_root: Path) -> CacheEntry | None:
    """Parse a structured cell-cache path into a :class:`CacheEntry`.

    Returns ``None`` if the path does not match the structured layout
    (e.g. legacy hashed-path files under
    ``cal_resilience_data_sources_...__fetch/<hash>.nc``).
    """
    try:
        rel = path.relative_to(cache_root)
    except ValueError:
        return None

    parts = rel.parts
    if len(parts) != 5:
        return None
    var, downscale_timescale, scenario, cell_dir, fname = parts

    if "_" not in downscale_timescale:
        return None
    downscaling, _, timescale = downscale_timescale.partition("_")
    if not downscaling or not timescale:
        return None

    cell_match = CELL_DIR_RE.match(cell_dir)
    if cell_match is None:
        return None
    cell_i = int(cell_match.group(1))
    cell_j = int(cell_match.group(2))

    year_match = YEAR_RANGE_RE.match(fname)
    if year_match is None:
        return None
    start_year = int(year_match.group(1))
    end_year = int(year_match.group(2))

    return CacheEntry(
        path=path,
        variable=var,
        downscaling=downscaling,
        timescale=timescale,
        scenario=scenario,
        cell_i=cell_i,
        cell_j=cell_j,
        start_year=start_year,
        end_year=end_year,
    )


def walk_cache(cache_root: Path) -> list[CacheEntry]:
    """Return every structured-path entry under ``cache_root``.

    Skips the legacy hashed-path files (the
    ``cal_resilience_data_sources_..._fetch/<hash>.nc`` directory),
    which lack the metadata needed to fetch a fresh comparison.
    """
    if not cache_root.exists():
        return []
    entries: list[CacheEntry] = []
    for nc_path in cache_root.rglob("*.nc"):
        entry = parse_cache_path(nc_path, cache_root)
        if entry is not None:
            entries.append(entry)
    return entries


def cached_dim_signature(da: xr.DataArray) -> str:
    """Return a short signature describing the cached DataArray's shape."""
    return ",".join(str(d) for d in da.dims)


def classify_cache_origin(da: xr.DataArray) -> str:
    """Tag a cached DataArray as pre-D (climakitae) or post-D (direct_s3).

    The two backends produce distinct shapes:

    * climakitae returns ``(scenario, simulation, time, lat, lon)`` -
      the lat/lon dims survive because climakitae fetches a 2x2
      bounding box rather than a single cell.
    * direct_s3 returns ``(time, simulation)`` - the spatial dim is
      collapsed to a single nearest-cell point during the lookup.

    Anything else is returned as ``"unknown"``; the caller should
    record it but not fail the run.
    """
    dims = set(da.dims)
    if {"lat", "lon"} & dims:
        return "pre_d_climakitae"
    if dims == {"time", "simulation"}:
        return "post_d_direct_s3"
    return "unknown"


@dataclass
class ComparisonResult:
    """Outcome of a single (cached, fresh) parity comparison."""

    entry: CacheEntry
    cache_origin: str
    cached_dims: str
    cached_mean: float
    fresh_mean: float
    abs_diff: float
    abs_tol: float
    passed: bool
    fetch_seconds: float
    error: str | None = None


def compute_scalar_mean(da: xr.DataArray) -> float:
    """Reduce a DataArray to a single ensemble-and-time mean scalar.

    Uses ``skipna=True`` so calendar-padding NaNs (introduced by the
    direct_s3 ``convert_calendar`` step for non-Gregorian source
    calendars) do not poison the mean.
    """
    return float(da.mean(skipna=True).item())


def compare_one(
    entry: CacheEntry,
    *,
    source: object,
    abs_tol: float,
) -> ComparisonResult:
    """Compare one cached entry to a fresh direct_s3 fetch."""
    from cal_resilience.data_sources.cal_adapt import _load_cached_dataarray

    cached = _load_cached_dataarray(entry.path)
    cache_origin = classify_cache_origin(cached)
    cached_dims = cached_dim_signature(cached)
    cached_mean = compute_scalar_mean(cached)

    t0 = time.perf_counter()
    try:
        fresh = source.fetch_point(  # type: ignore[attr-defined]
            variable=entry.variable,
            lat=entry.lat_center,
            lon=entry.lon_center,
            scenario=entry.scenario,
            start_year=entry.start_year,
            end_year=entry.end_year,
        )
        fetch_seconds = time.perf_counter() - t0
        fresh_mean = compute_scalar_mean(fresh)
    except Exception as exc:
        fetch_seconds = time.perf_counter() - t0
        return ComparisonResult(
            entry=entry,
            cache_origin=cache_origin,
            cached_dims=cached_dims,
            cached_mean=cached_mean,
            fresh_mean=float("nan"),
            abs_diff=float("nan"),
            abs_tol=abs_tol,
            passed=False,
            fetch_seconds=fetch_seconds,
            error=f"{type(exc).__name__}: {exc}",
        )

    abs_diff = abs(cached_mean - fresh_mean)
    return ComparisonResult(
        entry=entry,
        cache_origin=cache_origin,
        cached_dims=cached_dims,
        cached_mean=cached_mean,
        fresh_mean=fresh_mean,
        abs_diff=abs_diff,
        abs_tol=abs_tol,
        passed=bool(abs_diff <= abs_tol),
        fetch_seconds=fetch_seconds,
        error=None,
    )


def select_sample(
    entries: list[CacheEntry],
    *,
    sample_size: int,
    seed: int,
) -> list[CacheEntry]:
    """Deterministic random sample stratified by variable.

    Aims to give every variable in the cache at least one slot, then
    fills the rest by uniform random draw.
    """
    if not entries:
        return []
    rng = random.Random(seed)
    if sample_size >= len(entries):
        return list(entries)

    by_var: dict[str, list[CacheEntry]] = {}
    for e in entries:
        by_var.setdefault(e.variable, []).append(e)

    selected: list[CacheEntry] = []
    chosen_paths: set[Path] = set()
    for var, items in sorted(by_var.items()):
        if len(selected) >= sample_size:
            break
        pick = rng.choice(items)
        selected.append(pick)
        chosen_paths.add(pick.path)
        del var

    remaining = [e for e in entries if e.path not in chosen_paths]
    rng.shuffle(remaining)
    fill = remaining[: sample_size - len(selected)]
    selected.extend(fill)
    return selected


def summarise(results: list[ComparisonResult]) -> dict:
    """Aggregate a per-cell result list into a JSON-friendly summary."""
    by_origin: dict[str, list[ComparisonResult]] = {}
    by_variable: dict[str, list[ComparisonResult]] = {}
    for r in results:
        by_origin.setdefault(r.cache_origin, []).append(r)
        by_variable.setdefault(r.entry.variable, []).append(r)

    def _agg(rs: list[ComparisonResult]) -> dict:
        ok = [r for r in rs if r.error is None]
        diffs = [r.abs_diff for r in ok]
        passed = sum(1 for r in ok if r.passed)
        return {
            "count": len(rs),
            "errors": len(rs) - len(ok),
            "passed": passed,
            "failed": len(ok) - passed,
            "abs_diff_max": max(diffs) if diffs else None,
            "abs_diff_mean": (sum(diffs) / len(diffs)) if diffs else None,
        }

    return {
        "all": _agg(results),
        "by_origin": {k: _agg(v) for k, v in sorted(by_origin.items())},
        "by_variable": {k: _agg(v) for k, v in sorted(by_variable.items())},
    }


def result_to_dict(r: ComparisonResult) -> dict:
    """Render a single comparison result for JSON output."""
    d = {
        "path": str(r.entry.path),
        "variable": r.entry.variable,
        "scenario": r.entry.scenario,
        "downscaling": r.entry.downscaling,
        "timescale": r.entry.timescale,
        "cell_i": r.entry.cell_i,
        "cell_j": r.entry.cell_j,
        "lat_center": r.entry.lat_center,
        "lon_center": r.entry.lon_center,
        "start_year": r.entry.start_year,
        "end_year": r.entry.end_year,
        "cache_origin": r.cache_origin,
        "cached_dims": r.cached_dims,
        "cached_mean": r.cached_mean,
        "fresh_mean": r.fresh_mean,
        "abs_diff": r.abs_diff,
        "abs_tol": r.abs_tol,
        "passed": r.passed,
        "fetch_seconds": r.fetch_seconds,
        "error": r.error,
    }
    return d


def write_report(
    *,
    report_path: Path,
    results: list[ComparisonResult],
    cache_root: Path,
    sample_size: int,
    seed: int,
    elapsed_seconds: float,
    cache_total_entries: int,
) -> None:
    """Serialise the run to JSON."""
    payload = {
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
        "cache_root": str(cache_root),
        "cache_total_structured_entries": cache_total_entries,
        "sample_size_requested": sample_size,
        "sample_size_actual": len(results),
        "seed": seed,
        "elapsed_seconds": elapsed_seconds,
        "tolerances": dict(VARIABLE_ABS_TOLERANCES),
        "summary": summarise(results),
        "results": [result_to_dict(r) for r in results],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(payload, indent=2, default=str))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Cell-cache root (default: {DEFAULT_CACHE_DIR})",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help=f"Output JSON path (default: {DEFAULT_REPORT_PATH})",
    )
    parser.add_argument(
        "--sample",
        type=int,
        default=50,
        help="Number of cells to sample (default: 50)",
    )
    parser.add_argument(
        "--max-year-span",
        type=int,
        default=None,
        help=(
            "If set, exclude cache entries whose year-range span "
            "(end_year - start_year + 1) exceeds this. Useful to skip "
            "the 46-/54-/85-year extended drought ranges when running "
            "alongside an active prefetch contending for S3 bandwidth."
        ),
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for sample selection (default: 42)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Walk the cache, pick the sample, print it, but skip the fresh fetches",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cache_root: Path = args.cache_dir
    log.info("Walking cache at %s", cache_root)
    entries = walk_cache(cache_root)
    log.info("Found %d structured cache entries", len(entries))
    if not entries:
        log.error("No structured-path cache files found under %s", cache_root)
        return 2

    if args.max_year_span is not None:
        before = len(entries)
        entries = [e for e in entries if (e.end_year - e.start_year + 1) <= args.max_year_span]
        log.info(
            "Filtered to year-span <= %d: %d -> %d entries",
            args.max_year_span,
            before,
            len(entries),
        )
        if not entries:
            log.error("No entries remain after --max-year-span filter")
            return 2

    sample = select_sample(entries, sample_size=args.sample, seed=args.seed)
    log.info("Sampled %d entries (seed=%d)", len(sample), args.seed)

    if args.dry_run:
        for e in sample:
            log.info(
                "  %s %s %s cell=(%d,%d) lat=%.4f lon=%.4f years=%d-%d",
                e.variable,
                e.scenario,
                f"{e.downscaling}_{e.timescale}",
                e.cell_i,
                e.cell_j,
                e.lat_center,
                e.lon_center,
                e.start_year,
                e.end_year,
            )
        return 0

    from cal_resilience.data_sources.cal_adapt import CalAdaptSource

    source = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")

    t_start = time.perf_counter()
    results: list[ComparisonResult] = []
    for i, entry in enumerate(sample, start=1):
        abs_tol = VARIABLE_ABS_TOLERANCES.get(entry.variable, 1.0)
        log.info(
            "[%d/%d] %s %s cell=(%d,%d) %d-%d ...",
            i,
            len(sample),
            entry.variable,
            entry.scenario,
            entry.cell_i,
            entry.cell_j,
            entry.start_year,
            entry.end_year,
        )
        result = compare_one(entry, source=source, abs_tol=abs_tol)
        results.append(result)
        if result.error:
            log.warning(
                "  FAIL (%s) cached=%g fresh=NaN err=%s",
                result.cache_origin,
                result.cached_mean,
                result.error,
            )
        else:
            verdict = "PASS" if result.passed else "FAIL"
            log.info(
                "  %s (%s) cached=%g fresh=%g diff=%g tol=%g (%.1fs)",
                verdict,
                result.cache_origin,
                result.cached_mean,
                result.fresh_mean,
                result.abs_diff,
                result.abs_tol,
                result.fetch_seconds,
            )
        # Incremental write so a SIGINT-interrupted run still leaves a usable
        # partial report on disk. Cost is one JSON dump per cell - negligible.
        write_report(
            report_path=args.report,
            results=results,
            cache_root=cache_root,
            sample_size=args.sample,
            seed=args.seed,
            elapsed_seconds=time.perf_counter() - t_start,
            cache_total_entries=len(entries),
        )

    elapsed = time.perf_counter() - t_start
    write_report(
        report_path=args.report,
        results=results,
        cache_root=cache_root,
        sample_size=args.sample,
        seed=args.seed,
        elapsed_seconds=elapsed,
        cache_total_entries=len(entries),
    )
    summary = summarise(results)["all"]
    log.info(
        "Done in %.1fs: %d passed, %d failed, %d errored. Report: %s",
        elapsed,
        summary["passed"],
        summary["failed"],
        summary["errors"],
        args.report,
    )

    # Exit non-zero if any genuine parity failures (excluding fetch errors)
    return 0 if summary["failed"] == 0 else 1


# Re-export for tests
__all__ = [
    "VARIABLE_ABS_TOLERANCES",
    "CacheEntry",
    "ComparisonResult",
    "classify_cache_origin",
    "compare_one",
    "compute_scalar_mean",
    "main",
    "parse_cache_path",
    "result_to_dict",
    "select_sample",
    "summarise",
    "walk_cache",
    "write_report",
]


if __name__ == "__main__":
    sys.exit(main())
