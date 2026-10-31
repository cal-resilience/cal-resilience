#!/usr/bin/env python3
"""Run the full Cal Resilience pipeline on the prototype facility set.

Reads the selection file written by ``scripts/select_prototype_facilities.py``
and feeds the corresponding ``Facility`` objects into the pipeline for the
three default horizons (baseline, mid_century, end_century) under
SSP3-7.0, assessing both ``extreme_heat`` and ``wildfire`` (the two
implemented hazards as of v0.2).

Outputs:

* ``data/processed/prototype_run_v2.xlsx``
* ``data/processed/prototype_run_v2.csv``
* ``data/processed/prototype_run_v2_timing.json`` (cold vs warm-cache timing)
* ``data/processed/prototype_run_v2_inspect.json`` (per-facility-per-horizon summary)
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
log = logging.getLogger("proto")

HAZARDS = ["extreme_heat", "wildfire"]


def _load_prototype() -> Portfolio:
    selection_path = pathlib.Path("data/interim/prototype_facility_selection.json")
    selection = json.loads(selection_path.read_text())
    bldg_ids = [s["bldg_id"] for s in selection["selections"]]
    geocoded = Portfolio.from_parquet("data/interim/portfolio_geocoded.parquet")
    facilities = [f for f in geocoded if f.bldg_id in bldg_ids]
    ordering = {bid: i for i, bid in enumerate(bldg_ids)}
    facilities.sort(key=lambda f: ordering[f.bldg_id])
    return Portfolio(facilities=facilities, source="prototype_run_v2")


def main() -> None:
    cfg = load_config()
    pf = _load_prototype()
    log.info("loaded %d facilities for the prototype run:", len(pf))
    for f in pf:
        log.info("  %-8s %-40s (%s)", f.bldg_id, f.bldg_name, f.county)

    pipeline = Pipeline(cfg)

    log.info("=== COLD pipeline run (assumes Cal-Adapt + FHSZ caches present) ===")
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
    xlsx_path = result_warm.to_leed_workbook(out_dir / "prototype_run_v2.xlsx")
    csv_path = result_warm.to_summary_csv(out_dir / "prototype_run_v2.csv")
    log.info("wrote %s", xlsx_path)
    log.info("wrote %s", csv_path)

    timing = {
        "cold_seconds": cold_elapsed,
        "warm_seconds": warm_elapsed,
        "n_facilities": len(result_warm.facilities),
        "hazards": HAZARDS,
        "scenario": "ssp3-7.0",
        "horizons": ["baseline", "mid_century", "end_century"],
    }
    (out_dir / "prototype_run_v2_timing.json").write_text(json.dumps(timing, indent=2))

    # Per-facility-per-hazard-per-horizon summary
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
                if hr.hazard_id == "extreme_heat":
                    days = next(
                        (i for i in irs if i.indicator_name == "days_above_threshold"), None
                    )
                    mean_t = next(
                        (i for i in irs if i.indicator_name == "annual_mean_max_temp"), None
                    )
                    row["days_above_eht_p50"] = days.p50 if days else None
                    row["mean_tmax_f_p50"] = mean_t.p50 if mean_t else None
                elif hr.hazard_id == "wildfire":
                    fhsz = next((i for i in irs if i.indicator_name == "fhsz_class"), None)
                    row["fhsz_class"] = fhsz.value if fhsz else None
                inspect.append(row)
    (out_dir / "prototype_run_v2_inspect.json").write_text(
        json.dumps(inspect, indent=2, default=str)
    )

    print("\n=== Cold vs warm cache ===")
    print(f"cold: {cold_elapsed:.1f}s")
    print(f"warm: {warm_elapsed:.1f}s")

    print("\n=== Wildfire (FHSZ class is horizon-invariant) ===")
    print(f"{'bldg_id':<8s} {'county':<14s} {'name':<28s} {'FHSZ':<14s} {'service_life':<12s}")
    for fa in result_warm.facilities:
        for hr in fa.hazard_results:
            if hr.hazard_id != "wildfire":
                continue
            ir = hr.indicator_results[0] if hr.indicator_results else None
            fhsz = ir.value if ir else "?"
            print(
                f"{fa.facility.bldg_id:<8s} {fa.facility.county:<14s} "
                f"{fa.facility.bldg_name[:26]:<28s} {fhsz:<14s} {hr.service_life_score:<12s}"
            )

    print("\n=== Extreme heat (end-century p50) ===")
    print(
        f"{'bldg_id':<8s} {'county':<14s} {'days>EHT':>10s} {'meanTmax':>10s} {'service_life':<12s} {'agreement':<25s}"
    )
    for fa in result_warm.facilities:
        for hr in fa.hazard_results:
            if hr.hazard_id != "extreme_heat":
                continue
            irs = [i for i in hr.indicator_results if i.horizon_id == "end_century"]
            days = next((i for i in irs if i.indicator_name == "days_above_threshold"), None)
            mean_t = next((i for i in irs if i.indicator_name == "annual_mean_max_temp"), None)
            print(
                f"{fa.facility.bldg_id:<8s} {fa.facility.county:<14s} "
                f"{(days.p50 if days else 0):>10.1f} "
                f"{(mean_t.p50 if mean_t else 0):>10.2f} "
                f"{hr.service_life_score:<12s} "
                f"{hr.ensemble_agreement.get('end_century', 'na'):<25s}"
            )


if __name__ == "__main__":
    main()
