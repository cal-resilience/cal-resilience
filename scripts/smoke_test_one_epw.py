#!/usr/bin/env python3
"""Smoke-test a single EPW generation (Sacramento baseline).

This is the option-C smoke test for Capability B. Generates one
EPW for CZ12 Sacramento at the 1961-1990 baseline, end-to-end
through the EPW pipeline (climakitae TMY workflow + EPWWriter).

Goal: catch climakitae catalog-endpoint flakiness or
worker-stall pathology fast - one cell, ~30 min wall-clock,
before committing to the full 15-EPW deliverable.

Outputs under data/processed/weather_library_smoke/
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)


def main() -> int:
    from cal_resilience.weather_library import (
        EPWGenerationRequest,
        WeatherLibraryPipeline,
    )

    output_root = Path("data/processed/weather_library_smoke")
    output_root.mkdir(parents=True, exist_ok=True)

    request = EPWGenerationRequest(
        zone_id=12,  # Sacramento
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=output_root / "cz12_sacramento_baseline_1985-2014.epw",
        ensemble_aggregation="median",
    )

    import climakitae

    import cal_resilience as cr

    pipeline = WeatherLibraryPipeline(
        output_root=output_root,
        cal_resilience_version=getattr(cr, "__version__", "0.1.0"),
        climakitae_version=climakitae.__version__,
    )
    report = pipeline.run(requests=[request], write_summary_csvs=True)

    print()
    print("=" * 60)
    print(f"Smoke-test result: {len(report.results)} success, {len(report.failures)} failure")
    if report.results:
        r = report.results[0]
        print(f"  output: {r.output_path}")
        print(f"  size:   {r.file_size_bytes:,} bytes")
        print(f"  wall:   {r.wall_clock_seconds:.1f} s")
        print(f"  sims:   {r.simulations_used}")
    if report.failures:
        for f in report.failures:
            print(f"  FAIL: {f.error_type}: {f.error_message}")
    return 0 if not report.failures else 1


if __name__ == "__main__":
    sys.exit(main())
