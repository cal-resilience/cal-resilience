"""Step 7b live integration: one Slate C city through BridgeTMYGenerator.

Runs BridgeTMYGenerator end-to-end against real climakitae for a single
bridge request, writes the resulting EPW, and prints validation stats.
Not part of the runtime package -- this is a one-shot proof-of-life
script that the warming_level path produces a structurally valid EPW
with plausible numbers before we light up Step 8 across all 12
bridges.

Picks Sacramento (CZ 12 extension entry) because (a) it is in the
Slate C set, (b) it carries the state-facility-relevance argument
that motivated adding it as an extension entry in the registry, and
(c) the WRF grid covers it with high data quality at the Sacramento
Executive Airport snap (USAF 724830).

Usage::

    python scripts/step7b_live_integration.py [--scenario ssp2-4.5]

Output:
    data/notes/step7b_live_<scenario>_sacramento.json   timing + stats
    data/notes/step7b_live_<scenario>_sacramento.epw    the EPW itself
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cal_resilience.weather_library import (  # noqa: E402
    T24_ZONES_V0_1,
    BridgeTMYGenerator,
    EPWGenerationRequest,
    EPWWriter,
    compute_hdd_cdd_f,
    validate_epw_structure,
)

log = logging.getLogger("step7b_live")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=["ssp2-4.5", "ssp5-8.5"],
        default="ssp2-4.5",
        help="Bridge scenario (default: ssp2-4.5)",
    )
    parser.add_argument(
        "--ensemble-aggregation",
        choices=["median", "mean"],
        default="median",
        help="Per-simulation aggregation (default: median)",
    )
    args = parser.parse_args()

    sac = next(e for e in T24_ZONES_V0_1[12] if e.city_name == "Sacramento")
    log.info(
        "City: Sacramento (CZ 12 extension) USAF %s at (%.4f, %.4f)",
        sac.tmy3_station_code,
        sac.latitude,
        sac.longitude,
    )

    out_dir = ROOT / "data" / "notes"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_scenario = args.scenario.replace(".", "").replace("-", "")
    epw_path = out_dir / f"step7b_live_{safe_scenario}_sacramento.epw"
    json_path = out_dir / f"step7b_live_{safe_scenario}_sacramento.json"

    request = EPWGenerationRequest(
        zone_id=12,
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario=args.scenario,
        output_path=epw_path,
        ensemble_aggregation=args.ensemble_aggregation,
    )

    log.info("BridgeTMYGenerator.generate() starting...")
    gen_start = time.monotonic()
    gen = BridgeTMYGenerator(verbose=False)
    result = gen.generate(
        latitude=sac.latitude,
        longitude=sac.longitude,
        scenario=args.scenario,
        horizon_label="mid_century",
        ensemble_aggregation=args.ensemble_aggregation,
    )
    gen_wall = time.monotonic() - gen_start
    log.info(
        "BridgeTMYGenerator.generate done in %.1fs; %d sims aggregated; %d rows",
        gen_wall,
        len(result.simulations_used),
        len(result.aggregated),
    )

    log.info("EPWWriter.write() starting...")
    write_start = time.monotonic()
    writer = EPWWriter(cal_resilience_version="0.1.0", climakitae_version="1.5.2")
    writer.write(
        tmy_df=result.aggregated,
        zone=sac,
        request=request,
        simulations_used=result.simulations_used,
        ensemble_aggregation=result.aggregation_method,
        output_path=epw_path,
        generated_at=datetime.now(tz=UTC),
    )
    write_wall = time.monotonic() - write_start
    log.info("EPWWriter.write done in %.1fs (%d bytes)", write_wall, epw_path.stat().st_size)

    # Structural validation
    structural = validate_epw_structure(epw_path)
    log.info("structural ok=%s issues=%s", structural.ok, structural.issues)

    # Annual stats -- both methods so we can see the divergence
    df = result.aggregated.copy()
    # Convert dry-bulb to Fahrenheit for the validators (climakitae gives Celsius)
    df["Air Temperature at 2m F"] = df["Air Temperature at 2m"] * 9.0 / 5.0 + 32.0
    hdd_cdd_hourly = compute_hdd_cdd_f(
        df, dry_bulb_column="Air Temperature at 2m F", method="hourly"
    )
    hdd_cdd_daily = compute_hdd_cdd_f(
        df, dry_bulb_column="Air Temperature at 2m F", method="daily_mean"
    )
    log.info(
        "HDD/CDD (hourly): HDD=%.0f CDD=%.0f",
        hdd_cdd_hourly.hdd_f,
        hdd_cdd_hourly.cdd_f,
    )
    log.info(
        "HDD/CDD (daily_mean): HDD=%.0f CDD=%.0f",
        hdd_cdd_daily.hdd_f,
        hdd_cdd_daily.cdd_f,
    )

    payload = {
        "scenario": args.scenario,
        "horizon_label": "mid_century",
        "warming_level_c": 1.7 if args.scenario == "ssp2-4.5" else 2.1,
        "city": "Sacramento",
        "zone_id": 12,
        "snap_station_usaf": sac.tmy3_station_code,
        "latitude": sac.latitude,
        "longitude": sac.longitude,
        "ensemble_aggregation": args.ensemble_aggregation,
        "simulations_used": list(result.simulations_used),
        "aggregated_rows": len(result.aggregated),
        "generate_wall_seconds": round(gen_wall, 2),
        "write_wall_seconds": round(write_wall, 2),
        "epw_path": str(epw_path.relative_to(ROOT)),
        "epw_bytes": epw_path.stat().st_size,
        "structural_ok": structural.ok,
        "structural_issues": list(structural.issues),
        "hdd_f_hourly": round(hdd_cdd_hourly.hdd_f, 1),
        "cdd_f_hourly": round(hdd_cdd_hourly.cdd_f, 1),
        "hdd_f_daily_mean": round(hdd_cdd_daily.hdd_f, 1),
        "cdd_f_daily_mean": round(hdd_cdd_daily.cdd_f, 1),
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    log.info("report at %s", json_path.relative_to(ROOT))
    log.info("EPW at %s", epw_path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
