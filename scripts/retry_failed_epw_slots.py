#!/usr/bin/env python3
"""Retry only the failed slots from a Step 8 EPW generation run.

Step 8 (``scripts/run_step8_epw_generation.py``) processes the 207-EPW
manifest sequentially with one retry on transient Cal-Adapt errors.
When Cal-Adapt is having a brownout (DNS flakes, S3 read timeouts,
catalog 404s), the one-retry budget gets exhausted and the affected
slots end up in :attr:`PipelineRunReport.failures` -- logged but not
written to disk. This orchestrator replays those failures against the
current code (which may carry retry-heuristic improvements that
weren't live in the original process).

Failure source
--------------
Two input modes:

* ``--log <path>`` -- parse a Step 8 log file. Pairs each
  ``ERROR ... EPW generation failed for <slug> <horizon>`` line with
  the nearest preceding ``[N/207]`` slot-start INFO line and uses N
  as the canonical key. Robust to bridge ambiguity (Slate C cities
  have three ``mid_century`` slots with different scenarios; the slot
  index disambiguates).
* ``--failures-json <path>`` -- load a structured failures.json (not
  written by Step 8 yet; included for future runs).

Resume safety
-------------
The replay calls ``pipeline.run(..., resume=True)``, so any slot that
got written between the original failure and this retry pass is
silently skipped (e.g. Step 8 succeeded on a manual re-run, or this
orchestrator was launched in parallel with another retry).

DO NOT run alongside an active Step 8 process if both target the same
output root -- both processes write the summary CSVs and would race.
Wait for Step 8 to exit, then invoke this script.

Usage
-----
::

    # Dry-run: list the slots that would be retried, no generation
    python scripts/retry_failed_epw_slots.py \\
        --log data/interim/step8_epw_generation_20260612_122226.log \\
        --dry-run

    # Real retry pass
    python scripts/retry_failed_epw_slots.py \\
        --log data/interim/step8_epw_generation_20260612_122226.log
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import logging
import pathlib
import re
import sys
import time

from cal_resilience.weather_library import (
    EPWGenerationRequest,
    WeatherLibraryPipeline,
    default_v0_1_requests,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("retry_failed_epw_slots")

_SLOT_START_RE = re.compile(
    r"INFO cal_resilience\.weather_library\.pipeline: "
    r"\[(?P<slot>\d+)/(?P<total>\d+)\] "
    r"(?P<slug>cz\d+_[a-z0-9_]+) (?P<horizon>\w+) "
    r"(?P<period>\d+-\d+)"
)
_FAIL_RE = re.compile(
    r"ERROR cal_resilience\.weather_library\.pipeline: "
    r"EPW generation failed for (?P<slug>cz\d+_[a-z0-9_]+) (?P<horizon>\w+)"
)


def _slot_indices_from_log(log_path: pathlib.Path) -> list[int]:
    """Read the log and return slot indices that failed, in order.

    A slot has failed when an ``ERROR ... EPW generation failed for ...``
    line follows a ``[N/total] ...`` slot-start line without an
    intervening ``ok in ...`` success line. We track the most recent
    slot-start and emit it as failed on each matching ERROR.
    """
    failed: list[int] = []
    current: int | None = None
    with log_path.open() as fh:
        for line in fh:
            m = _SLOT_START_RE.search(line)
            if m:
                current = int(m.group("slot"))
                continue
            if _FAIL_RE.search(line) and current is not None:
                failed.append(current)
                current = None
    return failed


def _slot_indices_from_failures_json(
    json_path: pathlib.Path,
    requests: list[EPWGenerationRequest],
) -> list[int]:
    """Map failures.json entries to slot indices via the canonical manifest."""
    with json_path.open() as fh:
        failures = json.load(fh)
    keys = {
        (f["zone_id"], f["city_slug"], f["horizon_label"], f.get("scenario"))
        for f in failures
    }
    indices: list[int] = []
    for index, req in enumerate(requests, start=1):
        key = (req.zone_id, req.city_slug, req.horizon_label, req.scenario)
        if key in keys:
            indices.append(index)
    return indices


def _dedup_preserving_order(xs: list[int]) -> list[int]:
    """Drop later duplicates; preserve first-occurrence order."""
    seen: set[int] = set()
    out: list[int] = []
    for x in xs:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _version(package: str, fallback: str) -> str:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return fallback


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Retry failed Step 8 EPW slots.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--log",
        type=pathlib.Path,
        help="Step 8 log file to parse for failed slots",
    )
    src.add_argument(
        "--failures-json",
        type=pathlib.Path,
        help="failures.json dumped by a prior pipeline run",
    )
    parser.add_argument(
        "--output-root",
        type=pathlib.Path,
        default=pathlib.Path("data/processed/weather_files/v0_1_x"),
        help="EPW output root (matches the Step 8 runner default)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List the slots that would be retried but don't generate",
    )
    parser.add_argument(
        "--no-summary-csvs",
        action="store_true",
        help="Skip writing comparison_metadata.csv / summary_statistics.csv. "
        "Required when running several retry workers in parallel against the "
        "same --output-root: each worker's CSV would otherwise cover only its "
        "own subset and clobber the others. Regenerate the aggregate CSVs once "
        "after all workers finish.",
    )
    args = parser.parse_args()

    requests = default_v0_1_requests(args.output_root)

    if args.log:
        slots = _slot_indices_from_log(args.log)
        source = f"log {args.log}"
    else:
        slots = _slot_indices_from_failures_json(args.failures_json, requests)
        source = f"failures.json {args.failures_json}"

    unique_slots = _dedup_preserving_order(slots)
    if not unique_slots:
        log.info("no failed slots found in %s; nothing to retry", source)
        return 0

    failed_requests = [requests[i - 1] for i in unique_slots]
    log.info("source: %s", source)
    log.info("output root: %s", args.output_root)
    log.info("found %d failed slot(s) to retry", len(failed_requests))
    for index, req in zip(unique_slots, failed_requests, strict=True):
        log.info(
            "  slot %3d: %s %s %d-%d scenario=%r",
            index,
            req.city_slug,
            req.horizon_label,
            req.period_start,
            req.period_end,
            req.scenario,
        )

    if args.dry_run:
        log.info("dry-run: not executing pipeline")
        return 0

    pipeline = WeatherLibraryPipeline(
        output_root=args.output_root,
        cal_resilience_version=_version("cal-resilience", "0.1.0"),
        climakitae_version=_version("climakitae", "1.6.0"),
    )

    t0 = time.perf_counter()
    report = pipeline.run(
        requests=failed_requests,
        resume=True,
        write_summary_csvs=not args.no_summary_csvs,
    )
    elapsed_s = time.perf_counter() - t0

    log.info("=== retry pass complete ===")
    log.info("elapsed: %.0fs (%.2fh)", elapsed_s, elapsed_s / 3600.0)
    log.info("results: %d", len(report.results))
    log.info("failures: %d", len(report.failures))
    if report.failures:
        log.warning("slots still failing after retry pass:")
        for failure in report.failures:
            log.warning(
                "  %s %s scenario=%r: %s: %s",
                failure.request.city_slug,
                failure.request.horizon_label,
                failure.request.scenario,
                failure.error_type,
                failure.error_message,
            )
    return 0 if not report.failures else 1


if __name__ == "__main__":
    sys.exit(main())
