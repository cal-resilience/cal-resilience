#!/usr/bin/env python3
"""Step 8 — generate the v0.1.x California Future Weather Library.

Drives :class:`WeatherLibraryPipeline` over the
:func:`default_v0_1_requests` manifest (65 cities x 3 horizons +
12 Slate C bridges = 207 EPWs). Resume-safe: re-running the script
after a crash, kill, or partial cycle skips EPWs that already exist
and are at least 1 KB.

Per-EPW wall clock is dominated by climakitae's WRF reads (30 to 60
minutes on a cold S3 cache; near-instant after the cache is warm).
Plan accordingly: the full 207-EPW run takes 30 to 90 wall-clock
hours on a cold cache and should be launched under ``screen`` so the
session survives a terminal disconnect.

Usage:

    # Launch under screen (recommended for the cold-cache full run)
    screen -dmS step8 python scripts/run_step8_epw_generation.py

    # Or launch in the foreground for a small subset / debug
    python scripts/run_step8_epw_generation.py

Outputs land under ``data/processed/weather_files/v0_1_x/`` with the
two provenance CSVs:

    comparison_metadata.csv  -- one row per EPW (headline, per-model,
                                 percentile bracket, overlay if any)
    summary_statistics.csv   -- annual TMY summary stats per EPW

The default request set does NOT enable per-model, percentile-bracket,
or overlay sidecars. To publish the full ensemble ladder, edit
default_v0_1_requests or build a custom request list with
``publish_per_model=True`` / ``publish_percentile_bracket=True`` /
``publish_overlay_bracket=True``. See
``docs/methods/tmy_methodology.md`` for the methodology.
"""

from __future__ import annotations

import datetime as _dt
import importlib.metadata
import json
import logging
import pathlib
import time

from cal_resilience.weather_library import (
    PipelineRunReport,
    WeatherLibraryPipeline,
    default_v0_1_requests,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("step8_epw")

OUTPUT_ROOT = pathlib.Path("data/processed/weather_files/v0_1_x")


def _version(package: str, fallback: str) -> str:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return fallback


def _dump_failures_json(report: PipelineRunReport, output_root: pathlib.Path) -> pathlib.Path:
    """Write report.failures to a JSON file beside the EPW output tree.

    Consumed by ``scripts/retry_failed_epw_slots.py --failures-json``
    to replay failed slots against the current (possibly retry-
    heuristic-improved) code. Filename is timestamped so successive
    runs don't clobber each other.
    """
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    failures_path = output_root / f"failures_{stamp}.json"
    payload = [
        {
            "zone_id": f.request.zone_id,
            "city_slug": f.request.city_slug,
            "horizon_label": f.request.horizon_label,
            "period_start": f.request.period_start,
            "period_end": f.request.period_end,
            "scenario": f.request.scenario,
            "output_path": str(f.request.output_path),
            "error_type": f.error_type,
            "error_message": f.error_message,
        }
        for f in report.failures
    ]
    failures_path.write_text(json.dumps(payload, indent=2))
    return failures_path


def main() -> None:
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

    cal_resilience_version = _version("cal-resilience", "0.1.0")
    climakitae_version = _version("climakitae", "1.6.0")

    pipeline = WeatherLibraryPipeline(
        output_root=OUTPUT_ROOT,
        cal_resilience_version=cal_resilience_version,
        climakitae_version=climakitae_version,
    )

    requests = default_v0_1_requests(OUTPUT_ROOT)
    log.info("=== Step 8 EPW generation ===")
    log.info("output root: %s", OUTPUT_ROOT)
    log.info("cal_resilience version: %s", cal_resilience_version)
    log.info("climakitae version: %s", climakitae_version)
    log.info("manifest: %d requests (195 primary + 12 Slate C bridges)", len(requests))

    t0 = time.perf_counter()
    report = pipeline.run(requests=requests, resume=True, write_summary_csvs=True)
    elapsed_s = time.perf_counter() - t0

    log.info("=== complete ===")
    log.info("elapsed: %.0fs (%.2fh)", elapsed_s, elapsed_s / 3600.0)
    log.info("results: %d", len(report.results))
    log.info("failures: %d", len(report.failures))
    if report.failures:
        log.warning("first 10 failures:")
        for f in report.failures[:10]:
            log.warning(
                "  zone=CZ%d horizon=%s scenario=%r: %s: %s",
                f.request.zone_id,
                f.request.horizon_label,
                f.request.scenario,
                f.error_type,
                f.error_message,
            )
        if len(report.failures) > 10:
            log.warning("  ... and %d more", len(report.failures) - 10)
        failures_json = _dump_failures_json(report, OUTPUT_ROOT)
        log.info("failures JSON: %s", failures_json)
    if report.metadata_csv_path is not None:
        log.info("metadata CSV: %s", report.metadata_csv_path)
    if report.summary_csv_path is not None:
        log.info("summary CSV: %s", report.summary_csv_path)


if __name__ == "__main__":
    main()
