#!/usr/bin/env python
"""Stage 2 of #279: which unmapped groundwater systems sit just outside a B118 basin.

A PWSID with no entry in ``water_supply_sources*.yaml`` scores ``NA``. For the
groundwater-dominant ones, the usual reason promotion failed is that the SABL
service-area **centroid** falls outside every delineated B118 basin, so no basin
number could be attached.

A centroid is a poor test. A service area shaped like an L, a crescent, or a
coastal strip can have its centroid outside itself, let alone outside a basin it
substantially overlaps. So this script replaces the centroid-distance question
with a measurement:

    does the service-area POLYGON intersect the basin, and by how much?

That converts most of the cohort from a judgement call into a number. What is
left over is a genuinely small set of systems that are adjacent to a basin and
outside it -- which is exactly the population the curation work must NOT
promote, because an upland hard-rock system next to an alluvial basin does not
pump that basin, and giving it that basin's band is the
wrong-band-with-false-confidence failure #279 exists to avoid.

**Nothing here writes YAML or promotes anything.** It produces a reviewed list.

The 500 m SABL cap matters here
-------------------------------
The cohort is defined over facilities, and which facilities belong to a PWSID
changed when the nearest-match fallback was capped at 500 m (#292). Re-running
this after the cap is not a refresh -- it is a different question, because a
PWSID whose facilities were all attributed by a 3 km nearest-match no longer has
those facilities to recover. Measured: the cohort went from 52 PWSIDs / 1,206
facilities before the cap to 42 / 1,045 after.

Usage::

    python scripts/stage2_near_basin_review.py
    python scripts/stage2_near_basin_review.py --tolerance-m 2000 --out review.csv
"""

from __future__ import annotations

import argparse
import collections
import pathlib
import sys

import pandas as pd

#: Beyond this the memo's own reasoning stops applying: a service area more than
#: 2 km from a basin is usually a real hard-rock system, not a centroid artefact.
#: See _dwr_sgma.nearest_basin, which refuses to be wired into basin_at for the
#: same reason.
DEFAULT_TOLERANCE_M = 2000.0

#: Overlap fraction at or above which the centroid's position is simply wrong
#: about the service area and the basin attachment is a measurement rather than
#: an inference. A screening convention, not a calibrated threshold -- stated
#: here so a reviewer can move it deliberately.
PROMOTE_OVERLAP = 0.10


def _facility_pwsid_counts(portfolio: pathlib.Path) -> pd.DataFrame:
    """Facilities per PWSID under the CURRENT matching rules, including the cap."""
    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.registry import get_source

    load_builtin_data_sources()
    sabl = get_source("swrcb_sabl")
    if not sabl.is_offline_ready():
        sys.exit("SABL layer not cached; run scripts/prefetch_swrcb_sabl.py first")

    df = pd.read_parquet(portfolio)
    latc = "latitude" if "latitude" in df.columns else "lat"
    lonc = "longitude" if "longitude" in df.columns else "lon"
    df = df.dropna(subset=[latc, lonc])

    counts: collections.Counter = collections.Counter()
    by_match: collections.Counter = collections.Counter()
    meta: dict[str, tuple] = {}
    for r in df.itertuples():
        f = sabl.find_water_system(getattr(r, latc), getattr(r, lonc))
        if f is None:
            continue
        counts[f.pwsid] += 1
        by_match[(f.pwsid, f.matched_by)] += 1
        meta.setdefault(f.pwsid, (f.water_system_name, getattr(f, "county", None)))

    return pd.DataFrame(
        [
            {
                "pwsid": p,
                "facilities": c,
                "contains": by_match[(p, "contains")],
                # Facilities attributed by proximity rather than containment.
                # A row with a high count here carries two inferences stacked:
                # the facility may not be this utility's, and the utility may
                # not pump this basin.
                "nearest": by_match[(p, "nearest")],
                "system": meta[p][0],
                "county": meta[p][1],
            }
            for p, c in counts.items()
        ]
    ).sort_values("facilities", ascending=False)


def _dominant_source(working_dir: pathlib.Path) -> dict[str, str]:
    """PWSID -> dominant source label, from the July-2026 coverage sweeps."""
    dom: dict[str, str] = {}
    small = working_dir / "small_system_coverage.csv"
    if small.exists():
        for r in pd.read_csv(small).itertuples():
            dom.setdefault(str(r.pwsid), str(r.dominant))
    wide = working_dir / "statewide_coverage.csv"
    if wide.exists():
        # This sweep records shares per category rather than a label.
        cols = [
            "modelled",
            "groundwater",
            "import",
            "surface_unresolved",
            "wholesale_unresolved",
            "recycled",
            "other",
        ]
        for r in pd.read_csv(wide).itertuples():
            vals = {c: getattr(r, c, 0) or 0 for c in cols}
            dom.setdefault(str(r.pwsid), max(vals, key=vals.get))
    return dom


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--portfolio",
        type=pathlib.Path,
        default=pathlib.Path("data/interim/full_spi_statewide.parquet"),
    )
    ap.add_argument(
        "--working-dir",
        type=pathlib.Path,
        default=pathlib.Path("../working"),
        help="maintainer working directory where the coverage sweep "
        "CSVs live (outside the repo, not tracked)",
    )
    ap.add_argument("--tolerance-m", type=float, default=DEFAULT_TOLERANCE_M)
    ap.add_argument(
        "--out",
        type=pathlib.Path,
        default=pathlib.Path("data/interim/stage2_near_basin_review.csv"),
    )
    args = ap.parse_args()

    import geopandas as gpd

    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources._water_supply_sources import WaterSupplySources
    from cal_resilience.data_sources.registry import get_source

    load_builtin_data_sources()
    sabl_src = get_source("swrcb_sabl")
    sgma_src = get_source("dwr_sgma")
    curated = WaterSupplySources()

    counts = _facility_pwsid_counts(args.portfolio)
    counts["curated"] = counts.pwsid.map(lambda p: p in curated)
    gap = counts[~counts.curated].copy()
    print(f"matched facilities {counts.facilities.sum():,} across {len(counts)} PWSIDs")
    print(
        f"  curated  {counts.curated.sum():3d} PWSIDs / {counts[counts.curated].facilities.sum():,} fac"
    )
    print(f"  GAP      {len(gap):3d} PWSIDs / {gap.facilities.sum():,} fac")

    gap["dominant"] = gap.pwsid.map(_dominant_source(args.working_dir))

    rows = []
    for r in gap.itertuples():
        c = sabl_src.centroid_for(r.pwsid)
        if c is None:
            continue
        lat, lon = c
        if sgma_src.basin_at(lat, lon) is not None:
            continue  # already inside a basin; it failed promotion for another reason
        near = sgma_src.nearest_basin(lat, lon, args.tolerance_m)
        if near is None:
            continue
        basin, dist = near
        rows.append(
            {
                **{k: v for k, v in r._asdict().items() if k != "Index"},
                "dist_m": round(dist, 1),
                "basin": basin.basin_number,
            }
        )
    cohort = pd.DataFrame(rows)
    gw = cohort[cohort.dominant == "groundwater"].copy()
    print(f"\nnear-basin, groundwater-dominant: {len(gw)} PWSIDs / {gw.facilities.sum():,} fac")

    # The measurement that replaces the judgement call.
    sabl = gpd.read_parquet("data/interim/swrcb_sabl/sabl_polygons.geoparquet").to_crs(3310)
    sgma = gpd.read_parquet("data/interim/dwr_sgma/sgma_basins.geoparquet").to_crs(3310)
    fracs, areas = [], []
    for r in gw.itertuples():
        poly = sabl[sabl.SABL_PWSID.astype(str).str.upper() == str(r.pwsid).upper()]
        b = sgma[sgma.Basin_Subbasin_Number.astype(str) == str(r.basin)]
        if poly.empty or b.empty:
            fracs.append(None)
            areas.append(None)
            continue
        g = poly.geometry.union_all()
        areas.append(round(g.area / 1e6, 3))
        fracs.append(
            round(g.intersection(b.geometry.union_all()).area / g.area, 4) if g.area else 0.0
        )
    gw["poly_area_km2"] = areas
    gw["overlap_frac"] = fracs

    def verdict(r) -> str:
        if r.overlap_frac is None:
            return "no-polygon"
        if r.overlap_frac >= PROMOTE_OVERLAP:
            return "promote"
        if r.overlap_frac > 0:
            return "review-thin-overlap"
        return "review-adjacent" if r.dist_m < 1000 else "reject-upland"

    gw["verdict"] = [verdict(r) for r in gw.itertuples()]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    gw.sort_values(["verdict", "facilities"], ascending=[True, False]).to_csv(args.out, index=False)

    print()
    for v, s in gw.groupby("verdict"):
        print(f"  {v:<20} {len(s):2d} PWSIDs / {s.facilities.sum():>5,} fac")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
