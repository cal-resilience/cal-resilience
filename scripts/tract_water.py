#!/usr/bin/env python
"""Water supply per tract (proposal 0012 PR 8; ``areas/water.py``).

    python scripts/tract_water.py <out_dir> --run-id tract-run-001
    python scripts/tract_water.py <out_dir> --county 067 --agreement sac_agreement.csv

Assigns every 2020 block to a drinking-water service area (SABL, then DWR i07),
assesses each utility once with the building method, and writes
``tract_water_supply.csv`` (shares of residents and land by utility outcome, per
horizon), ``tract_water_supply_values.csv`` and ``water_utilities.csv`` into
``out_dir``. Reads the offline SABL, i07 and SGMA layers and the Noah-MP basin
cache the building runs read. ``--agreement`` also writes, per block, the
facility lookup's PWSID at the same point and whether it matches.
The groundwater utilities' future-recharge fetches (LOCA2 precipitation at
each service-area centroid, from Cal-Adapt) are made first in batches, one
store-open per store, and the assessment reads them from the cell cache; the
outputs do not depend on it. One at a time, they were most of a 10-hour
statewide run. ``--no-prefetch`` fetches them during the assessment instead.
Run it before ``scripts/aggregate_tracts.py`` on the same ``out_dir`` and the
README lists it.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

SHA_INPUTS = {
    "swrcb_sabl": "data/interim/swrcb_sabl/sabl_polygons.geoparquet",
    "dwr_small_systems": "data/interim/dwr_small_systems/i07_small_systems.geoparquet",
    "water_supply_sources": "config/water_supply_sources.yaml",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067")
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--agreement", type=Path, help="write the block vs facility PWSID table")
    ap.add_argument(
        "--no-prefetch",
        action="store_true",
        help="fetch the future-recharge points one by one during the assessment",
    )
    args = ap.parse_args()
    # progress lines reach a log file under screen/tee as they happen
    sys.stdout.reconfigure(line_buffering=True)

    from cal_resilience import load_config
    from cal_resilience.areas import water
    from cal_resilience.areas.census import load_blocks
    from cal_resilience.areas.writers import Stamp, framework_commit, write_water
    from cal_resilience.data_sources import get_source, load_builtin_data_sources
    from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard

    load_builtin_data_sources()
    cfg = load_config()
    horizons = cfg.default_horizon_specs()
    p = cfg.ensemble.percentiles
    blocks = load_blocks(columns=["GEOID20", "tract_geoid", "POP20", "ALAND20", "geometry"])
    if args.county:
        blocks = blocks[blocks.tract_geoid.str[2:5] == args.county.zfill(3)]
    sabl, i07 = get_source("swrcb_sabl"), get_source("dwr_small_systems")
    hazard = WaterSupplyDroughtHazard(cfg, sabl=sabl, small_systems=i07)

    t = time.time()
    assign = water.assign_blocks(blocks, sabl, i07)
    print(f"assigned {len(assign)} blocks in {time.time() - t:.0f}s")
    t = time.time()
    outcomes = water.utility_outcomes(
        water.utility_features(assign, sabl, i07), hazard, horizons, prefetch=not args.no_prefetch
    )
    print(f"assessed {len({water._utility_key(o.feature) for o in outcomes.values()})} utilities")
    print(f"  in {time.time() - t:.0f}s")
    shares, values = water.tract_water(
        blocks, assign, outcomes, horizons, (p.low, p.median, p.high)
    )
    utilities = water.utility_table(blocks, assign, outcomes, horizons)

    source_sha = ";".join(f"{k}:{_sha256(Path(v))}" for k, v in SHA_INPUTS.items())
    stamp = Stamp(
        run_id=args.run_id, framework_commit=framework_commit(), inputs={"water": source_sha}
    )
    for path in write_water(args.out_dir, shares, values, utilities, stamp, source_sha).values():
        print(f"wrote {path}")

    end = shares[shares.horizon == shares.horizon.iloc[-1]]
    pop = blocks.groupby("tract_geoid").POP20.sum()
    residents = (end.pop_share * end.tract_geoid.map(pop)).groupby(end["class"]).sum()
    print(f"residents by class ({end.horizon.iloc[0]}): {residents.round().astype(int).to_dict()}")

    if args.agreement:

        def find(lat, lon):
            return sabl.find_water_system(lat, lon) or hazard._i07_fallback(lat, lon)

        agree = water.facility_agreement(blocks, assign, find)
        agree.to_csv(args.agreement, index=False)
        bp = agree.GEOID20.map(blocks.set_index("GEOID20").POP20)
        print(
            f"block vs facility PWSID: {int((~agree.agree).sum())} of {len(agree)} blocks "
            f"differ, {int(bp[~agree.agree].sum())} of {int(bp.sum())} residents"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
