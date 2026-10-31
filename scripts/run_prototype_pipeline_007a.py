#!/usr/bin/env python3
"""Run 007a — v0.1 prototype-feature-complete LEED workbook.

The 8-facility prototype × 10 implemented hazards × 3 horizons combined
run that closes Round 4. The 11th LEED v5 California-material hazard
(``wildfire_smoke``) is deferred to v0.2 because Cal-Adapt has no PM2.5
product; see ``docs/methods/wildfire_smoke_data.md``.

Hazards exercised end-to-end:

    extreme_heat     continuous-ensemble (Pattern A)
    extreme_cold     continuous-ensemble (Pattern A)
    drought          continuous-ensemble with extended SPEI calibration (Pattern A)
    high_wind        continuous-ensemble (Pattern A)
    wildfire         deterministic-categorical (Pattern B), FHSZ + multi-ring
    landslides       deterministic-categorical (Pattern B), CGS MS58 raster
    flooding         deterministic-categorical (Pattern B), FEMA NFHL V/VE + A/AE
    earthquake       deterministic-categorical (Pattern B), USGS NSHM 2018 PGA
    sea_level_rise   deterministic-spatial   (Pattern C), OPC 2024 + storm surge
    tsunami          deterministic-spatial   (Pattern C), CGS 2022 boolean

Outputs (under ``data/processed/``):

    prototype_run_007a_v0_1_complete.xlsx        LEED v5 workbook
    prototype_run_007a_v0_1_complete.csv         flat per-cell summary
    prototype_run_007a_v0_1_complete_inspect.json
    prototype_run_007a_v0_1_complete_timing.json

The cache is already warm (no-drought + drought prototype prefetches
chained 2026-04-27 → 2026-04-28; see
``data/notes/prefetch_round4_continuation.md``). This script does a
single warm-cache run rather than the cold-vs-warm pair v5 did, since
the cold-cache wall-clock would just thrash existing files unnecessarily.
"""

from __future__ import annotations

import json
import logging
import pathlib
import time

from cal_resilience import load_config
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.schema import Portfolio

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("run_007a")

HAZARDS = [
    "extreme_heat",
    "extreme_cold",
    "drought",
    "high_wind",
    "wildfire",
    "landslides",
    "flooding",
    "earthquake",
    "sea_level_rise",
    "tsunami",
]

OUTPUT_STEM = "prototype_run_007a_v0_1_complete"


def _load_prototype() -> Portfolio:
    selection_path = pathlib.Path("data/interim/prototype_facility_selection.json")
    selection = json.loads(selection_path.read_text())
    bldg_ids = [s["bldg_id"] for s in selection["selections"]]
    geocoded = Portfolio.from_parquet("data/interim/portfolio_geocoded.parquet")
    facilities = [f for f in geocoded if f.bldg_id in bldg_ids]
    ordering = {bid: i for i, bid in enumerate(bldg_ids)}
    facilities.sort(key=lambda f: ordering[f.bldg_id])
    return Portfolio(facilities=facilities, source="prototype_run_007a")


def main() -> None:
    cfg = load_config()
    pf = _load_prototype()
    log.info(
        "loaded %d facilities for the v0.1 prototype-feature-complete run:", len(pf)
    )
    for f in pf:
        log.info("  %-8s %-40s (%s)", f.bldg_id, f.bldg_name, f.county)
    log.info("hazards: %s (10 of 11; wildfire_smoke deferred to v0.2)", HAZARDS)
    log.info("scenario: ssp3-7.0; horizons: baseline / mid_century / end_century")

    pipeline = Pipeline(cfg)

    log.info("=== Run 007a — single warm-cache assessment ===")
    t0 = time.perf_counter()
    result = pipeline.assess_portfolio(
        pf,
        scenario="ssp3-7.0",
        horizons=["baseline", "mid_century", "end_century"],
        hazards=HAZARDS,
    )
    elapsed = time.perf_counter() - t0
    log.info(
        "run: %.1fs, %d facilities assessed, %d skipped, %d failures",
        elapsed,
        len(result.facilities),
        len(result.skipped),
        len(result.failures),
    )
    for bid, hid, reason in result.failures:
        log.warning("  fail: %s / %s — %s", bid, hid, reason)

    out_dir = pathlib.Path("data/processed")
    out_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = result.to_leed_workbook(out_dir / f"{OUTPUT_STEM}.xlsx")
    csv_path = result.to_summary_csv(out_dir / f"{OUTPUT_STEM}.csv")
    log.info("wrote %s", xlsx_path)
    log.info("wrote %s", csv_path)

    inspect: list[dict] = []
    for fa in result.facilities:
        for hr in fa.hazard_results:
            for h in ["baseline", "mid_century", "end_century"]:
                irs = [i for i in hr.indicator_results if i.horizon_id == h]
                if not irs:
                    continue
                row: dict[str, object] = {
                    "bldg_id": fa.facility.bldg_id,
                    "bldg_name": fa.facility.bldg_name,
                    "county": fa.facility.county,
                    "hazard": hr.hazard_id,
                    "horizon": h,
                    "agreement": hr.ensemble_agreement.get(h, "na"),
                    "current_score": hr.current_score,
                    "service_life_score": hr.service_life_score,
                }
                for ir in irs:
                    key = ir.indicator_name
                    if ir.ensemble:
                        row[f"{key}_p17"] = ir.p17
                        row[f"{key}_p50"] = ir.p50
                        row[f"{key}_p83"] = ir.p83
                    else:
                        row[key] = ir.value
                inspect.append(row)
    (out_dir / f"{OUTPUT_STEM}_inspect.json").write_text(
        json.dumps(inspect, indent=2, default=str)
    )

    timing = {
        "warm_seconds": elapsed,
        "n_facilities": len(result.facilities),
        "n_skipped": len(result.skipped),
        "n_failures": len(result.failures),
        "hazards": HAZARDS,
        "scenario": "ssp3-7.0",
        "horizons": ["baseline", "mid_century", "end_century"],
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (out_dir / f"{OUTPUT_STEM}_timing.json").write_text(json.dumps(timing, indent=2))

    print(f"\n=== Run 007a — {len(result.facilities)} facilities × {len(HAZARDS)} hazards × 3 horizons ===")
    print(f"warm: {elapsed:.1f}s")
    print(f"failures: {len(result.failures)}")

    print("\n=== Service-life headlines per facility per hazard ===")
    by_facility: dict[str, dict[str, str]] = {}
    for fa in result.facilities:
        bid = fa.facility.bldg_id
        by_facility.setdefault(bid, {})
        for hr in fa.hazard_results:
            by_facility[bid][hr.hazard_id] = hr.service_life_score
    # Compact display
    header_cells = [f"{h[:6]:<6s}" for h in HAZARDS]
    print(f"{'bldg_id':<8s}  " + "  ".join(header_cells))
    for fa in result.facilities:
        bid = fa.facility.bldg_id
        line = f"{bid:<8s}  " + "  ".join(
            f"{by_facility[bid].get(h, '?'):<6s}" for h in HAZARDS
        )
        print(line)


if __name__ == "__main__":
    main()
