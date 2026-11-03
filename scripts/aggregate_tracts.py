#!/usr/bin/env python
"""Tract results for one Pattern A hazard from the per-cell layer (proposal 0012 PRs 5a, 5b).

    python scripts/aggregate_tracts.py <store_root> <layer_root> <out.csv> --county 067
    python scripts/aggregate_tracts.py <store_root> <layer_root> <out.csv> --hazard drought

Writes one row per tract and weighting (population, the primary, and area):
- the categories at the median and at 17/83 and 5/95, current and service life;
- the ensemble agreement;
- the governing metric (``scoring/metric.py``);
- LOCA2 coverage, and the weighting each tract actually used.

``--geojson`` also writes the tracts with their population-weighted service-life
category, for a map.
"""

from __future__ import annotations

import argparse
import collections
import sys
from pathlib import Path

import pandas as pd

from cal_resilience import load_config
from cal_resilience.areas.aggregate import WEIGHTINGS, tract_hazard_results
from cal_resilience.gridded.engine import HAZARDS
from cal_resilience.gridded.store import LandStore
from cal_resilience.scoring.metric import governing_metric

DEFAULT_WEIGHTS = Path("data/interim/tract_surface/weights_tract_cell.parquet")
DEFAULT_TRACTS = Path("data/interim/census_tracts_2020/tracts.geoparquet")


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("store_root", type=Path)
    ap.add_argument("layer_root", type=Path)
    ap.add_argument("out_csv", type=Path)
    ap.add_argument("--weights", type=Path, default=DEFAULT_WEIGHTS)
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067")
    ap.add_argument("--hazard", choices=HAZARDS, default="extreme_heat")
    ap.add_argument("--geojson", type=Path)
    ap.add_argument("--tracts-geo", type=Path, default=DEFAULT_TRACTS)
    args = ap.parse_args()

    cfg = load_config()
    horizons = cfg.default_horizon_specs()
    store = LandStore.open(args.store_root)
    weights = pd.read_parquet(args.weights)
    tracts = None
    if args.county:
        tracts = sorted(
            weights.tract_geoid[weights.tract_geoid.str[2:5] == args.county.zfill(3)].unique()
        )

    rows = []
    for weighting in WEIGHTINGS:
        for r in tract_hazard_results(
            args.layer_root,
            store,
            weights,
            cfg,
            horizons,
            hazard=args.hazard,
            weighting=weighting,
            tracts=tracts,
        ):
            row = {
                "tract_geoid": r.facility_bldg_id,
                "hazard_id": r.hazard_id,
                "scoring_path": r.metadata.get("scoring_path"),
                "climate_sampling": r.metadata.get("climate_sampling"),
                "weighting": weighting,
                "weighting_used": r.metadata.get("weighting_used"),
                "loca2_coverage": round(r.metadata.get("loca2_coverage", float("nan")), 4),
                "current": r.current_score,
                "service_life": r.service_life_score,
                "service_life_p17": r.service_life_score_p17,
                "service_life_p83": r.service_life_score_p83,
                "service_life_p5": r.service_life_score_p5,
                "service_life_p95": r.service_life_score_p95,
                "agreement_service_life": r.ensemble_agreement.get(horizons[-1].id),
                "na_reason": r.metadata.get("na_reason", ""),
            }
            if r.indicator_results:
                row.update(governing_metric(r, cfg.thresholds).as_row())
            rows.append(row)
    df = pd.DataFrame(rows)
    args.out_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out_csv, index=False)

    for weighting in WEIGHTINGS:
        d = df[df.weighting == weighting]
        print(
            f"{weighting}: {len(d)} tracts; current {dict(collections.Counter(d.current))}; "
            f"service life {dict(collections.Counter(d.service_life))}"
        )
    pop, area = (df[df.weighting == w].set_index("tract_geoid").service_life for w in WEIGHTINGS)
    diverge = (pop != area.reindex(pop.index)).sum()
    print(f"weighting_divergence (service life): {diverge} tracts")

    if args.geojson:
        import geopandas as gpd

        geo = gpd.read_parquet(args.tracts_geo)
        key = next(c for c in ("GEOID", "GEOID20", "tract_geoid") if c in geo.columns)
        p = df[df.weighting == "pop"].rename(columns={"tract_geoid": key})
        out = geo[[key, "geometry"]].merge(p, on=key, how="inner").to_crs("EPSG:4326")
        out.to_file(args.geojson, driver="GeoJSON")
        print(f"wrote {args.geojson} ({len(out)} tracts)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
