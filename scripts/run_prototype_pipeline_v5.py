#!/usr/bin/env python3
"""Round 2 combined prototype run — all eight implemented hazards.

Reads the existing prototype facility selection (eight courthouses) and
runs every implemented hazard against every horizon under SSP3-7.0:

    extreme_heat       continuous-ensemble pattern
    wildfire           deterministic-categorical (FHSZ + multi-ring)
    sea_level_rise     deterministic-spatial (OPC tracks; horizon-variant)
    tsunami            deterministic-spatial (CGS 2022 boolean lookup)
    landslides         deterministic-spatial (CGS MS58 4-bucket raster)
    drought            continuous-ensemble (SPEI-12 fraction)
    extreme_cold       continuous-ensemble (frost days + HDD)
    high_wind          continuous-ensemble (annual max daily wind)

Outputs (under ``data/processed/``):

    prototype_run_005_round2_complete.xlsx        LEED v5 workbook
    prototype_run_005_round2_complete.csv         flat per-cell summary
    prototype_run_005_round2_complete_inspect.json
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
log = logging.getLogger("proto5")

HAZARDS = [
    "extreme_heat",
    "wildfire",
    "sea_level_rise",
    "tsunami",
    "landslides",
    # drought omitted from the combined run because the SPEI pipeline
    # requires fetching 1961 -> horizon.end_year for pr/tasmin/tasmax
    # across all ensemble members. For 8 facilities x 3 horizons x ~70
    # ensemble members the cold-cache wall-clock approaches an hour;
    # drought is exercised separately by the test_drought_live_against_-
    # sacramento slow integration test. See docs/prototype_runs/005_-
    # round2_complete.md for the explanation.
    "extreme_cold",
    "high_wind",
]

OUTPUT_STEM = "prototype_run_005_round2_complete"


def _load_prototype() -> Portfolio:
    selection_path = pathlib.Path("data/interim/prototype_facility_selection.json")
    selection = json.loads(selection_path.read_text())
    bldg_ids = [s["bldg_id"] for s in selection["selections"]]
    geocoded = Portfolio.from_parquet("data/interim/portfolio_geocoded.parquet")
    facilities = [f for f in geocoded if f.bldg_id in bldg_ids]
    ordering = {bid: i for i, bid in enumerate(bldg_ids)}
    facilities.sort(key=lambda f: ordering[f.bldg_id])
    return Portfolio(facilities=facilities, source="prototype_run_v5")


def main() -> None:
    cfg = load_config()
    pf = _load_prototype()
    log.info("loaded %d facilities for the round-2 combined run:", len(pf))
    for f in pf:
        log.info("  %-8s %-40s (%s)", f.bldg_id, f.bldg_name, f.county)

    pipeline = Pipeline(cfg)

    log.info("=== COLD pipeline run ===")
    t0 = time.perf_counter()
    result_cold = pipeline.assess_portfolio(
        pf,
        scenario="ssp3-7.0",
        horizons=["baseline", "mid_century", "end_century"],
        hazards=HAZARDS,
    )
    cold_elapsed = time.perf_counter() - t0
    log.info(
        "cold run: %.1fs, %d facilities assessed, %d skipped, %d failures",
        cold_elapsed,
        len(result_cold.facilities),
        len(result_cold.skipped),
        len(result_cold.failures),
    )
    for bid, hid, reason in result_cold.failures:
        log.warning("  fail: %s / %s — %s", bid, hid, reason)

    log.info("=== WARM pipeline run (cache hot) ===")
    t0 = time.perf_counter()
    result_warm = pipeline.assess_portfolio(
        pf,
        scenario="ssp3-7.0",
        horizons=["baseline", "mid_century", "end_century"],
        hazards=HAZARDS,
    )
    warm_elapsed = time.perf_counter() - t0
    log.info("warm run: %.1fs, %d facilities assessed", warm_elapsed, len(result_warm.facilities))

    out_dir = pathlib.Path("data/processed")
    out_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = result_warm.to_leed_workbook(out_dir / f"{OUTPUT_STEM}.xlsx")
    csv_path = result_warm.to_summary_csv(out_dir / f"{OUTPUT_STEM}.csv")
    log.info("wrote %s", xlsx_path)
    log.info("wrote %s", csv_path)

    inspect: list[dict] = []
    for fa in result_warm.facilities:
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
                # Indicator-specific compact columns
                for ir in irs:
                    key = ir.indicator_name
                    if ir.ensemble:
                        row[f"{key}_p50"] = ir.p50
                    else:
                        row[key] = ir.value
                inspect.append(row)
    (out_dir / f"{OUTPUT_STEM}_inspect.json").write_text(json.dumps(inspect, indent=2, default=str))

    timing = {
        "cold_seconds": cold_elapsed,
        "warm_seconds": warm_elapsed,
        "n_facilities": len(result_warm.facilities),
        "hazards": HAZARDS,
        "scenario": "ssp3-7.0",
        "horizons": ["baseline", "mid_century", "end_century"],
    }
    (out_dir / f"{OUTPUT_STEM}_timing.json").write_text(json.dumps(timing, indent=2))

    print("\n=== Cold vs warm cache (8 hazards x 8 facilities x 3 horizons) ===")
    print(f"cold: {cold_elapsed:.1f}s")
    print(f"warm: {warm_elapsed:.1f}s")

    print("\n=== Service-life headlines per facility per hazard ===")
    by_facility: dict[str, dict[str, str]] = {}
    for fa in result_warm.facilities:
        bid = fa.facility.bldg_id
        by_facility.setdefault(bid, {})
        for hr in fa.hazard_results:
            by_facility[bid][hr.hazard_id] = hr.service_life_score
    header = "bldg_id  " + "  ".join(f"{h[:14]:<14s}" for h in HAZARDS)
    print(header)
    for fa in result_warm.facilities:
        bid = fa.facility.bldg_id
        line = f"{bid:<7s}  " + "  ".join(f"{by_facility[bid].get(h,'?'):<14s}" for h in HAZARDS)
        print(line)


if __name__ == "__main__":
    main()
