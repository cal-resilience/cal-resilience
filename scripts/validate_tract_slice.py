#!/usr/bin/env python
"""Validate a tract-surface slice (proposal 0012 PR 6; ``areas/validate.py``).

    python scripts/validate_tract_slice.py <store_root> <layer_root> <tract_dir> \\
        --report sac_report.md --json sac_report.json --expect-population 1585055

``tract_dir`` is the output of ``scripts/aggregate_tracts.py`` for the slice
(with the weights copied through). With ``--facility-summary`` (a run's
``*_summary.csv``) and ``--facility-coords`` (the run's GeoJSON, or a CSV of
``bldg_id, latitude, longitude``)
the report adds V4 and the facility-vs-tract table. ``--parity NAME=OUTCOME``
records an EC2 parity test result (V2, V3), e.g. ``--parity "V3 kernel=passed"``.
``--county-xcheck`` adds V11: the store's monthly means against Cal-Adapt's
published county files for a fixed sample (``areas/county_xcheck.py``; fetches
a few MB per county into ``data/interim/cal_adapt_county/``);
``--xcheck-counties 067,019`` names the counties.

Exits 1 if any gate fails.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from cal_resilience import load_config
from cal_resilience.areas.validate import report_markdown, validate_slice
from cal_resilience.gridded.engine import timing
from cal_resilience.gridded.store import LandStore


def _bytes(root: Path) -> int:
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def _coords(path: Path) -> pd.DataFrame:
    if path.suffix in (".geojson", ".json"):
        import geopandas as gpd

        g = gpd.read_file(path)
        return pd.DataFrame(
            {"bldg_id": g.bldg_id, "latitude": g.geometry.y, "longitude": g.geometry.x}
        )
    return pd.read_csv(path)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("store_root", type=Path)
    ap.add_argument("layer_root", type=Path)
    ap.add_argument("tract_dir", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--title", default="Tract surface validation")
    ap.add_argument("--expect-population", type=float)
    ap.add_argument("--facility-summary", type=Path)
    ap.add_argument("--facility-coords", type=Path)
    ap.add_argument("--parity", action="append", default=[], metavar="NAME=OUTCOME")
    ap.add_argument("--county-xcheck", action="store_true", help="add V11")
    ap.add_argument("--xcheck-counties", help="comma-separated 3-digit FIPS")
    ap.add_argument("--xcheck-cache", type=Path)
    args = ap.parse_args()
    if bool(args.facility_summary) != bool(args.facility_coords):
        ap.error("--facility-summary and --facility-coords go together")

    cfg = load_config()
    horizons = cfg.default_horizon_specs()
    store = LandStore.open(args.store_root)
    fsum = fcoords = None
    if args.facility_summary:
        fsum = pd.read_csv(args.facility_summary, keep_default_na=False)
        fcoords = _coords(args.facility_coords)
    parity = dict(p.split("=", 1) for p in args.parity)

    report = validate_slice(
        args.tract_dir,
        store,
        args.layer_root,
        cfg,
        horizons,
        expect_population=args.expect_population,
        facility_summary=fsum,
        facility_coords=fcoords,
        parity=parity,
        county_xcheck=args.county_xcheck,
        xcheck_counties=args.xcheck_counties.split(",") if args.xcheck_counties else None,
        xcheck_cache=args.xcheck_cache,
    )
    extra = {"store_bytes": _bytes(args.store_root)}
    if (args.layer_root / "_done").exists():
        extra["engine_timing"] = timing(args.layer_root)

    for c in report.checks:
        print(f"{'PASS' if c.passed else 'FAIL'}  {c.name}")
    if args.report:
        args.report.write_text(report_markdown(report, args.title, extra))
    if args.json:
        args.json.write_text(
            json.dumps(
                {
                    "passed": report.passed,
                    "checks": [vars(c) for c in report.checks],
                    "facts": {**report.facts, **extra},
                    "tables": {k: v.to_dict("records") for k, v in report.tables.items()},
                },
                indent=2,
                default=str,
            )
            + "\n"
        )
    print("overall:", "pass" if report.passed else "FAIL")
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
