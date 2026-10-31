#!/usr/bin/env python3
"""Full-portfolio assessment with drought included (run 007b extension).

Run 007b's original ``full_portfolio_run_007b_no_drought_v0_1.*`` outputs
landed 2026-05-18 against the 423-facility reference portfolio with every
material hazard *except* drought; the drought hazard was deferred
because its SPEI calibration window (1961 -> horizon.end_year for
three variables across the LOCA2-Hybrid 62-member ensemble) hadn't
been prefetched yet. The drought prefetch finished 2026-06-10 21:09
(415/415 facilities, ~20 GB cache, 5,133 NetCDF files); this script
re-runs the same assessment with drought enabled so the
``full_portfolio_run_007b_*`` artifacts carry real drought scores
instead of the empty placeholders the earlier all_hazards merge
emitted.

The script uses the existing geocoded portfolio Parquet (the bldg_ids
that match the 007b cache state).

Outputs land at::

    data/processed/full_portfolio_run_007b_with_drought_v0_1.xlsx
    data/processed/full_portfolio_run_007b_with_drought_v0_1.csv
    data/processed/full_portfolio_run_007b_with_drought_v0_1.geojson
    data/processed/full_portfolio_run_007b_with_drought_v0_1_timing.json
"""

from __future__ import annotations

import json
import logging
import pathlib
import time

from cal_resilience import load_config
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.schema import Portfolio

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("run_007b_drought")

PORTFOLIO_PATH = pathlib.Path("data/interim/portfolio_geocoded.parquet")
OUTPUT_STEM = "full_portfolio_run_007b_with_drought_v0_1"


def main() -> None:
    cfg = load_config()

    log.info("loading portfolio: %s", PORTFOLIO_PATH)
    portfolio = Portfolio.from_parquet(PORTFOLIO_PATH)
    log.info(
        "portfolio: %d facilities, %d geocoded",
        len(portfolio),
        sum(1 for f in portfolio if f.has_coordinates),
    )

    pipeline = Pipeline(cfg)

    t0 = time.perf_counter()
    log.info("=== assess_portfolio (warm cache; drought cached 2026-06-10) ===")
    assessment = pipeline.assess_portfolio(portfolio)
    elapsed = time.perf_counter() - t0
    log.info(
        "assess complete: %.1fs, %d facilities, %d skipped, %d failures",
        elapsed,
        len(assessment.facilities),
        len(assessment.skipped),
        len(assessment.failures),
    )
    for bid, hid, reason in assessment.failures[:20]:
        log.warning("  fail: %s / %s -- %s", bid, hid, reason)
    if len(assessment.failures) > 20:
        log.warning("  ... and %d more failures", len(assessment.failures) - 20)

    out_dir = pathlib.Path("data/processed")
    out_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = assessment.to_leed_workbook(out_dir / f"{OUTPUT_STEM}.xlsx")
    csv_path = assessment.to_summary_csv(out_dir / f"{OUTPUT_STEM}.csv")
    geojson_path = assessment.to_geojson(out_dir / f"{OUTPUT_STEM}.geojson")

    log.info("wrote LEED workbook -> %s", xlsx_path)
    log.info("wrote summary CSV   -> %s", csv_path)
    log.info("wrote GeoJSON       -> %s", geojson_path)

    timing = {
        "started_at_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "assess_seconds": round(elapsed, 1),
        "n_facilities": len(portfolio),
        "n_assessed": len(assessment.facilities),
        "n_skipped": len(assessment.skipped),
        "n_failures": len(assessment.failures),
        "outputs": {
            "xlsx": str(xlsx_path),
            "csv": str(csv_path),
            "geojson": str(geojson_path),
        },
    }
    timing_path = out_dir / f"{OUTPUT_STEM}_timing.json"
    timing_path.write_text(json.dumps(timing, indent=2))
    log.info("wrote timing JSON   -> %s", timing_path)


if __name__ == "__main__":
    main()
