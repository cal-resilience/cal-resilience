#!/usr/bin/env python3
"""Read-only coverage report for the Cal-Adapt prefetch cache.

Diffs ``prefetch_status.json`` against the ``.nc`` files actually on
disk and classifies every facility as COMPLETE / STATUS_ONLY / PARTIAL /
MISSING for a chosen hazard scope. Prints a summary and (optionally)
writes the list of facilities still missing data so the remaining work
is enumerable.

**This script never writes into the cache or the status file.** It only
``stat``s ``.nc`` paths (no ``open``, no S3, no compute), so it is safe
to run while a prefetch is in flight and will not contend for S3
bandwidth, CPU, or RAM.

It reuses the canonical spec/path helpers from
``prefetch_cal_adapt.py`` (``_build_fetch_specs``,
``_spec_status_key``, ``_cache_path_for_spec``) and
``snap_to_loca2_cell`` from the Cal-Adapt source, so the report can
never drift from what the prefetcher actually writes.

Classifications
---------------
* ``COMPLETE``    — every expected status key is recorded AND every
                    expected ``.nc`` is present on disk.
* ``STATUS_ONLY`` — status claims all keys but at least one ``.nc`` is
                    missing (the 2026-05-05 wipe-without-status-clear
                    failure mode that ``_already_complete`` guards
                    against; see prefetch_cal_adapt.py).
* ``PARTIAL``     — some but not all expected status keys are recorded.
* ``MISSING``     — none of the expected status keys are recorded.

Usage
-----
    # Default: drought scope over the full portfolio, against the live
    # cache. Matches the in-flight `--scope all --hazards drought` run.
    python scripts/report_prefetch_coverage.py

    # Write the remaining-facilities list + JSON summary to a dir.
    python scripts/report_prefetch_coverage.py --out prefetch_coverage_report

    # Re-run against a different hazard set or a finished cache.
    python scripts/report_prefetch_coverage.py --hazards extreme_heat,drought

The ``--out`` directory defaults to outside ``data/`` so the read-only
contract on the cache/data tree is never violated.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import pathlib
import sys
from collections import Counter
from typing import Any

# --------------------------------------------------------------------------- #
# Load the canonical prefetch helpers by file path, regardless of CWD, so this
# report stays in lock-step with the prefetcher's on-disk layout.
# --------------------------------------------------------------------------- #
_HERE = pathlib.Path(__file__).resolve().parent
_PREFETCH_PATH = _HERE / "prefetch_cal_adapt.py"

# Running this as a script puts scripts/ (not the repo root) on sys.path, so
# the cal_resilience package may not be importable. Make the repo root visible.
_REPO_ROOT = _HERE.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _load_prefetch_module() -> Any:
    spec = importlib.util.spec_from_file_location("_prefetch_cal_adapt", _PREFETCH_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot load {_PREFETCH_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_pf = _load_prefetch_module()
HAZARD_VARIABLES: dict[str, tuple[str, ...]] = _pf.HAZARD_VARIABLES
DEFAULT_CACHE_DIR: pathlib.Path = _pf.CACHE_DIR
DEFAULT_STATUS_PATH: pathlib.Path = _pf.STATUS_PATH


# --------------------------------------------------------------------------- #
# Spec construction
# --------------------------------------------------------------------------- #
def _resolve_specs(hazards: list[str]) -> list[tuple[str, str, str, int, int]]:
    """Build the expected (label, variable, scenario, start, end) specs.

    Mirrors prefetch_cal_adapt.main: the variable set is the union over
    the requested hazards, and ``include_drought`` is on iff drought is
    in scope (it adds the extended SPEI calibration ranges).
    """
    variables: list[str] = []
    for hazard in hazards:
        for variable in HAZARD_VARIABLES[hazard]:
            if variable not in variables:
                variables.append(variable)
    include_drought = "drought" in hazards
    return _pf._build_fetch_specs(tuple(variables), include_drought=include_drought)


# --------------------------------------------------------------------------- #
# Per-facility classification
# --------------------------------------------------------------------------- #
def _classify_facility(
    entry: dict[str, Any],
    specs: list[tuple[str, str, str, int, int]],
    cache_dir: pathlib.Path,
    snap: Any,
) -> dict[str, Any]:
    expected_keys = {_pf._spec_status_key(*s) for s in specs}
    fetched = set(entry.get("fetched") or [])
    present_keys = expected_keys & fetched
    n_status = len(present_keys)
    n_expected = len(expected_keys)

    lat = entry.get("latitude")
    lon = entry.get("longitude")
    disk_missing: list[str] = []
    cell = None
    if lat is not None and lon is not None:
        cell_i, cell_j = snap(float(lat), float(lon))
        cell = f"cell_{cell_i:+06d}_{cell_j:+06d}"
        # Only check disk for specs that status claims are done — a
        # missing-on-disk for a claimed key is the STATUS_ONLY failure.
        for label, variable, scenario, start, end in specs:
            key = _pf._spec_status_key(label, variable, scenario, start, end)
            if key not in present_keys:
                continue
            path = _pf._cache_path_for_spec(variable, scenario, start, end, cell_i, cell_j)
            # honour a caller-supplied cache dir without mutating the module global
            path = cache_dir / path.relative_to(_pf.CACHE_DIR)
            if not path.exists():
                disk_missing.append(key)

    if n_status == 0:
        classification = "MISSING"
    elif n_status < n_expected:
        classification = "PARTIAL"
    elif disk_missing:
        classification = "STATUS_ONLY"
    else:
        classification = "COMPLETE"

    return {
        "bldg_id": entry.get("bldg_id"),
        "bldg_name": entry.get("bldg_name"),
        "latitude": lat,
        "longitude": lon,
        "cell": cell,
        "n_status_keys": n_status,
        "n_expected_keys": n_expected,
        "n_disk_missing": len(disk_missing),
        "classification": classification,
        "errors": len(entry.get("errors") or []),
    }


# --------------------------------------------------------------------------- #
# On-disk cache tallies (stat-only, no open)
# --------------------------------------------------------------------------- #
def _cache_tallies(cache_dir: pathlib.Path) -> dict[str, dict[str, Any]]:
    tallies: dict[str, dict[str, Any]] = {}
    if not cache_dir.exists():
        return tallies
    for var_dir in sorted(p for p in cache_dir.iterdir() if p.is_dir()):
        n_files = 0
        n_bytes = 0
        for nc in var_dir.rglob("*.nc"):
            n_files += 1
            try:
                n_bytes += nc.stat().st_size
            except OSError:
                pass
        tallies[var_dir.name] = {"files": n_files, "bytes": n_bytes}
    return tallies


def _fmt_bytes(n: int) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024 or unit == "TB":
            return f"{val:.1f} {unit}"
        val /= 1024
    return f"{val:.1f} TB"


# --------------------------------------------------------------------------- #
# Report assembly
# --------------------------------------------------------------------------- #
def build_report(
    status_path: pathlib.Path,
    cache_dir: pathlib.Path,
    hazards: list[str],
) -> dict[str, Any]:
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    if not status_path.exists():
        raise FileNotFoundError(f"status file not found: {status_path}")
    status = json.loads(status_path.read_text())
    facilities = status.get("facilities", {})
    specs = _resolve_specs(hazards)

    rows = [
        _classify_facility(entry, specs, cache_dir, snap_to_loca2_cell)
        for entry in facilities.values()
    ]
    rows.sort(key=lambda r: (r["classification"] != "COMPLETE", str(r["bldg_id"])))

    counts = Counter(r["classification"] for r in rows)
    remaining = [r for r in rows if r["classification"] != "COMPLETE"]

    return {
        "status_path": str(status_path),
        "cache_dir": str(cache_dir),
        "status_updated_at": status.get("updated_at"),
        "hazards": hazards,
        "expected_keys_per_facility": len(specs),
        "expected_specs": [_pf._spec_status_key(*s) for s in specs],
        "facility_total": len(rows),
        "counts": dict(counts),
        "cache_tallies": _cache_tallies(cache_dir),
        "rows": rows,
        "remaining": remaining,
    }


def print_summary(report: dict[str, Any]) -> None:
    counts = report["counts"]
    total = report["facility_total"]
    print("=" * 68)
    print("Cal-Adapt prefetch coverage report")
    print("=" * 68)
    print(f"status file       : {report['status_path']}")
    print(f"status updated_at : {report['status_updated_at']}")
    print(f"cache dir         : {report['cache_dir']}")
    print(f"hazards in scope  : {', '.join(report['hazards'])}")
    print(f"expected keys/fac : {report['expected_keys_per_facility']}")
    print(f"facilities total  : {total}")
    print("-" * 68)
    for label in ("COMPLETE", "STATUS_ONLY", "PARTIAL", "MISSING"):
        n = counts.get(label, 0)
        pct = (100.0 * n / total) if total else 0.0
        print(f"  {label:<12} {n:>5}  ({pct:5.1f}%)")
    print("-" * 68)
    print("on-disk cache (stat-only):")
    total_bytes = 0
    for var, t in report["cache_tallies"].items():
        total_bytes += t["bytes"]
        print(f"  {var:<14} {t['files']:>6} files  {_fmt_bytes(t['bytes']):>10}")
    print(f"  {'TOTAL':<14} {'':>6}        {_fmt_bytes(total_bytes):>10}")
    print("-" * 68)
    n_remaining = len(report["remaining"])
    print(f"remaining (not COMPLETE): {n_remaining}")
    if report["counts"].get("STATUS_ONLY"):
        print(
            "  WARNING: STATUS_ONLY facilities have status keys with no .nc on "
            "disk.\n  The prefetcher's --resume will refetch these (see "
            "_already_complete)."
        )
    print("=" * 68)


def write_outputs(report: dict[str, Any], out_dir: pathlib.Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {k: v for k, v in report.items() if k not in ("rows", "remaining")}
    summary["remaining_count"] = len(report["remaining"])
    (out_dir / "coverage_summary.json").write_text(json.dumps(summary, indent=2))

    fields = [
        "bldg_id",
        "bldg_name",
        "classification",
        "n_status_keys",
        "n_expected_keys",
        "n_disk_missing",
        "errors",
        "latitude",
        "longitude",
        "cell",
    ]
    with (out_dir / "remaining_facilities.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in report["remaining"]:
            writer.writerow({k: row.get(k) for k in fields})
    with (out_dir / "all_facilities.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in report["rows"]:
            writer.writerow({k: row.get(k) for k in fields})
    print(f"wrote: {out_dir / 'coverage_summary.json'}")
    print(f"wrote: {out_dir / 'remaining_facilities.csv'}")
    print(f"wrote: {out_dir / 'all_facilities.csv'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--status",
        type=pathlib.Path,
        default=DEFAULT_STATUS_PATH,
        help=f"prefetch status JSON (default: {DEFAULT_STATUS_PATH})",
    )
    parser.add_argument(
        "--cache-dir",
        type=pathlib.Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Cal-Adapt cache dir (default: {DEFAULT_CACHE_DIR})",
    )
    parser.add_argument(
        "--hazards",
        default="drought",
        help="comma-separated hazard scope (default: drought). "
        f"Choices: {', '.join(HAZARD_VARIABLES)}",
    )
    parser.add_argument(
        "--out",
        type=pathlib.Path,
        default=None,
        help="directory to write summary JSON + remaining/all CSVs "
        "(default: print summary only; kept outside data/ by convention)",
    )
    args = parser.parse_args(argv)

    hazards = [h.strip() for h in args.hazards.split(",") if h.strip()]
    unknown = [h for h in hazards if h not in HAZARD_VARIABLES]
    if unknown:
        parser.error(f"unknown hazard(s): {unknown}; choices: {list(HAZARD_VARIABLES)}")

    report = build_report(args.status, args.cache_dir, hazards)
    print_summary(report)
    if args.out is not None:
        write_outputs(report, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
