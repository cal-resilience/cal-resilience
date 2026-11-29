"""Checks on a tract-surface slice (proposal 0012 PR 6; plan §5, V6-V11).

From a store, its per-cell layer and the tract files written by
``areas/writers.py`` for a slice of tracts (Sacramento County for PR 6):

- **V6** a one-cell tract equals its cell, every hazard (gate);
- **V7** the weights reconcile: each tract's weights sum to 1, coverage never
  exceeds 1, and the population total matches when one is expected (gate);
- **V8** every scored tract and cell names a governing metric (gate);
- **V9** category shares for cells, tracts (both weightings) and, when given,
  the facilities inside the slice's tracts, plus the weighting divergences
  (report, not a gate);
- **V10** the within-tract spread is ordered, ``min <= p90 <= max`` (gate). How
  often the tract median falls inside the cells' range is reported, not
  gated: the median over GCMs of a weighted mean need not lie between the
  cells' own medians (two cells with GCM values (10, 0, 0) and (0, 10, 0) both
  have median 0; their mean (5, 5, 0) has median 5).
- **V4** (when facility results are given) a facility on its own cell has its
  cell's category for each Pattern A hazard but wildfire, whose facility
  category also carries the fire-zone and near-field terms (gate). Drought is
  reported with its deltas, since the facility Hargreaves latitude is the
  site's, not the cell centre's.

- **V11** (with ``county_xcheck``) the store's monthly means equal Cal-Adapt's
  published county files, cell by cell, for a fixed sample (gate;
  :mod:`cal_resilience.areas.county_xcheck`).

V2 (gather) and V3 (kernel) parity are the slow EC2 tests
(``tests/test_gridded_gather*.py``, ``tests/test_gridded_engine*.py``); the
report records their outcome when it is passed in.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from cal_resilience.areas.aggregate import COVERAGE_FLOOR, tract_horizon_id
from cal_resilience.areas.grid import cell_index
from cal_resilience.areas.writers import INDICATORS_FILE, SUMMARY_FILE, TRACTS_FILE

#: Pattern A hazards whose facility category is the cell's (V4); wildfire's is not.
FACILITY_COMPARABLE = ("extreme_heat", "extreme_cold", "high_wind", "drought")
#: Drought is reported, not gated (cell-centre vs site latitude in Hargreaves).
FACILITY_REPORTED_ONLY = ("drought",)
_WEIGHT_TOLERANCE = 1e-9
_CATEGORIES = ("low", "medium", "high", "NA")


@dataclass
class Check:
    name: str
    gate: bool
    passed: bool
    detail: dict = field(default_factory=dict)


@dataclass
class SliceReport:
    checks: list[Check]
    tables: dict[str, pd.DataFrame]
    facts: dict

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks if c.gate)


def _read(out_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    summary = pd.read_csv(
        out_dir / SUMMARY_FILE,
        dtype={"tract_geoid": str, "county_fips": str},
        keep_default_na=False,
    )
    return summary, pd.read_parquet(out_dir / INDICATORS_FILE)


def cell_table(layer_root, store, cfg, horizons, cells: Sequence[int], hazards) -> pd.DataFrame:
    """One row per cell x hazard: the categories at the first and last horizons
    (the per-cell layer's current and service life) and the governing metric."""
    from cal_resilience.gridded.engine import cell_results
    from cal_resilience.scoring.metric import EMPTY, governing_metric

    rows = []
    for hz in hazards:
        for k, r in zip(
            cells, cell_results(layer_root, store, cfg, horizons, cells, hz), strict=True
        ):
            row = {"cell_idx": int(k), "cell_id": r.facility_bldg_id, "hazard_id": hz}
            row[tract_horizon_id(horizons[0])] = r.current_score
            row[tract_horizon_id(horizons[-1])] = r.service_life_score
            gm = governing_metric(r, cfg.thresholds) if r.indicator_results else EMPTY
            row["governing_metric"] = gm.metric
            row["scored"] = r.service_life_score != "NA"
            rows.append(row)
    return pd.DataFrame(rows)


def check_single_cell_tracts(summary, weights, cells: pd.DataFrame, store, horizons) -> Check:
    """V6: a tract wholly in one cell has that cell's categories, every hazard and horizon."""
    n = weights.groupby("tract_geoid").size()
    one = weights[weights.tract_geoid.isin(n[n == 1].index)]
    idx = store.cells.set_index(["cell_i", "cell_j"]).cell_idx
    key = pd.MultiIndex.from_arrays([one.cell_i, one.cell_j])
    in_store = key.isin(idx.index)
    one = one[in_store].assign(cell_idx=idx.loc[key[in_store]].to_numpy())
    hids = [tract_horizon_id(h) for h in (horizons[0], horizons[-1])]
    t = summary[summary.climate_sampling == "own_cells"].merge(
        one[["tract_geoid", "cell_idx"]], on="tract_geoid"
    )
    m = t.merge(cells, on=["cell_idx", "hazard_id"], suffixes=("", "_cell"))
    bad = m[np.logical_or.reduce([m[h] != m[f"{h}_cell"] for h in hids])]
    return Check(
        "V6 one-cell tract equals its cell",
        gate=True,
        passed=len(bad) == 0,
        detail={
            "tract_hazards_compared": len(m),
            "tracts": int(m.tract_geoid.nunique()),
            "mismatches": bad[["tract_geoid", "hazard_id"]].to_dict("records")[:20],
        },
    )


def check_weights(weights, summary, expect_population: float | None) -> Check:
    """V7: weights sum to 1 per tract; coverage <= 1; population total."""
    by = weights.groupby("tract_geoid")
    pop_sum = by.pop_weight.sum(min_count=1)
    area_sum = by.area_weight.sum(min_count=1)
    pop_bad = pop_sum[pop_sum.notna() & ((pop_sum - 1).abs() > _WEIGHT_TOLERANCE)]
    area_bad = area_sum[(area_sum - 1).abs() > _WEIGHT_TOLERANCE]
    cov = summary[["loca2_coverage_pop", "loca2_coverage_area"]].to_numpy(float)
    # nan-ok: coverage is always finite (a weight share); this counts rows above 1.
    over = int((cov > 1 + _WEIGHT_TOLERANCE).sum())
    # nan-ok: block populations are never NaN; a slice without residents totals 0.
    population = float(weights["pop"].sum())
    pop_ok = expect_population is None or abs(population - expect_population) < 0.5
    return Check(
        "V7 weights reconcile",
        gate=True,
        passed=pop_bad.empty and area_bad.empty and over == 0 and pop_ok,
        detail={
            "tracts": len(area_sum),
            "population": population,
            "expected_population": expect_population,
            "pop_weight_sum_off": pop_bad.round(12).to_dict(),
            "area_weight_sum_off": area_bad.round(12).to_dict(),
            "coverage_above_1": over,
            "tracts_without_residents": _count(pop_sum.isna() | (pop_sum == 0)),
        },
    )


def check_governing(summary, cells: pd.DataFrame, horizons) -> Check:
    """V8: every scored tract (both weightings) and cell names its governing metric."""
    end = tract_horizon_id(horizons[-1])
    missing = []
    for s in ("", "_area"):
        scored = summary[summary[f"{end}{s}"] != "NA"]
        miss = scored[scored[f"governing_metric{s}"].isin(["", "—"])]
        missing += [(r.tract_geoid, r.hazard_id, s or "_pop") for r in miss.itertuples()]
    cmiss = cells[cells.scored & cells.governing_metric.isin(["", "—"])]
    missing += [(r.cell_id, r.hazard_id, "cell") for r in cmiss.itertuples()]
    return Check(
        "V8 every category names its governing metric",
        gate=True,
        passed=not missing,
        detail={
            "tract_rows_scored": int(
                sum(_count(summary[f"{end}{s}"] != "NA") for s in ("", "_area"))
            ),
            "cell_rows_scored": _count(cells.scored),
            "missing": missing[:20],
        },
    )


def check_spread(indicators: pd.DataFrame) -> Check:
    """V10: spread ordered; tract median inside the cells' range reported."""
    a = indicators[indicators.assessed & indicators.spread_min.notna()]
    ordered = (a.spread_min <= a.spread_p90) & (a.spread_p90 <= a.spread_max)
    inside = (a.spread_min <= a.p50) & (a.p50 <= a.spread_max)
    out = a[~inside]
    return Check(
        "V10 within-tract spread",
        gate=True,
        passed=bool(ordered.all()),
        detail={
            "rows": len(a),
            "unordered": _count(~ordered),
            "median_inside_cell_range_share": float(inside.mean()) if len(a) else float("nan"),
            "median_outside_by_hazard": dict(Counter(out.hazard_id)),
        },
    )


def _shares(series: pd.Series) -> dict:
    c = Counter(series)
    n = sum(c.values())
    return {k: round(c.get(k, 0) / n, 4) if n else 0.0 for k in _CATEGORIES} | {"n": n}


def distributions(summary, cells, horizons, facilities: pd.DataFrame | None) -> pd.DataFrame:
    """V9: end-horizon category shares by hazard for cells, tracts and facilities."""
    end = tract_horizon_id(horizons[-1])
    rows = []
    for hz in sorted(summary.hazard_id.unique()):
        s = summary[summary.hazard_id == hz]
        rows.append(
            {"hazard_id": hz, "unit": "cells", **_shares(cells[cells.hazard_id == hz][end])}
        )
        rows.append({"hazard_id": hz, "unit": "tracts (population)", **_shares(s[end])})
        rows.append({"hazard_id": hz, "unit": "tracts (area)", **_shares(s[f"{end}_area"])})
        if facilities is not None:
            f = facilities[facilities.hazard_id == hz]
            if len(f):
                rows.append({"hazard_id": hz, "unit": "facilities", **_shares(f.service_life)})
        rows.append(
            {
                "hazard_id": hz,
                "unit": "weighting_divergence",
                "n": _count(s.weighting_divergence.astype(str).eq("True")),
            }
        )
    return pd.DataFrame(rows)


def _count(mask) -> int:
    """Rows meeting a condition. Coverage is always finite, so no NaN is lost."""
    return int(np.count_nonzero(np.asarray(mask)))


def coverage_facts(summary, store, layer_root, hazards, slice_cells: Sequence[int]) -> dict:
    """Masked census-land cells, tracts below the floor, substitutions, NA tracts."""
    from cal_resilience.gridded.engine import CellLayer

    layer = CellLayer(Path(layer_root))
    out = {}
    for hz in hazards:
        has = layer.has_data(hz)[np.asarray(slice_cells, dtype=np.int64)]
        s = summary[summary.hazard_id == hz]
        out[hz] = {
            "masked_cells": _count(~has),
            "tracts_below_floor_pop": _count(s.loca2_coverage_pop < COVERAGE_FLOOR),
            "tracts_below_floor_area": _count(s.loca2_coverage_area < COVERAGE_FLOOR),
            "substituted_pop": _count(s.climate_sampling == "substituted"),
            "substituted_area": _count(s.climate_sampling_area == "substituted"),
            "na_pop": _count(s.na_reason != ""),
            "na_area": _count(s.na_reason_area != ""),
        }
    return out


def locate_facilities(coords: pd.DataFrame, store, tracts_geo) -> pd.DataFrame:
    """``bldg_id`` -> ``cell_idx`` (by the facility rule) and ``tract_geoid`` (point in polygon)."""
    import geopandas as gpd

    ij = [cell_index(la, lo) for la, lo in zip(coords.latitude, coords.longitude, strict=True)]
    idx = store.cells.set_index(["cell_i", "cell_j"]).cell_idx
    key = pd.MultiIndex.from_tuples(ij, names=["cell_i", "cell_j"])
    cell_idx = pd.Series(idx.reindex(key).to_numpy(), index=coords.index)
    pts = gpd.GeoDataFrame(
        coords[["bldg_id"]],
        geometry=gpd.points_from_xy(coords.longitude, coords.latitude),
        crs="EPSG:4326",
    ).to_crs(tracts_geo.crs)
    joined = gpd.sjoin(pts, tracts_geo[["tract_geoid", "geometry"]], how="left", predicate="within")
    joined = joined[~joined.index.duplicated()]
    return pd.DataFrame(
        {
            "bldg_id": coords.bldg_id.to_numpy(),
            "cell_idx": cell_idx.to_numpy(),
            "tract_geoid": joined.tract_geoid.reindex(coords.index).to_numpy(),
        }
    )


def check_facilities(
    facility_summary, located, cells, summary, horizons
) -> tuple[Check, pd.DataFrame]:
    """V4 on own-cell facilities, and the facility-vs-own-tract table (context)."""
    end = tract_horizon_id(horizons[-1])
    f = facility_summary[facility_summary.hazard_id.isin(FACILITY_COMPARABLE)].merge(
        located, on="bldg_id"
    )
    # the slice's facilities: in one of its tracts, or on one of its cells
    in_tracts = f.tract_geoid.isin(summary.tract_geoid)
    f = f[in_tracts | f.cell_idx.isin(cells.cell_idx)]
    own = f[(f.climate_sampling == "own_cell") & f.cell_idx.notna()].astype({"cell_idx": int})
    m = own.merge(cells[["cell_idx", "hazard_id", end]], on=["cell_idx", "hazard_id"])
    m["match"] = m.service_life == m[end]
    gated = m[~m.hazard_id.isin(FACILITY_REPORTED_ONLY)]
    by_hazard = (
        m.groupby("hazard_id")
        .match.agg(["size", "sum"])
        .rename(columns={"size": "n", "sum": "equal"})
    )
    check = Check(
        "V4 facility on its own cell has its cell's category",
        gate=True,
        passed=bool(gated.match.all()),
        detail={
            "facilities": int(f.bldg_id.nunique()),
            "facilities_in_slice_tracts": int(
                f[f.tract_geoid.isin(summary.tract_geoid)].bldg_id.nunique()
            ),
            "own_cell_rows": len(m),
            "by_hazard": {
                k: {kk: int(vv) for kk, vv in v.items()}
                for k, v in by_hazard.to_dict("index").items()
            },
            "substituted_or_off_grid": sorted(set(f.bldg_id) - set(own.bldg_id))[:50],
            "mismatches": gated[~gated.match][
                ["bldg_id", "hazard_id", "service_life", end]
            ].to_dict("records")[:20],
            "reported_only": list(FACILITY_REPORTED_ONLY),
        },
    )
    t = f.merge(
        summary[["tract_geoid", "hazard_id", end]], on=["tract_geoid", "hazard_id"], how="inner"
    )
    context = (
        pd.crosstab([t.hazard_id, t.service_life], t[end]).reset_index()
        if len(t)
        else pd.DataFrame()
    )
    return check, context


def validate_slice(
    out_dir: Path,
    store,
    layer_root: Path,
    cfg,
    horizons,
    *,
    expect_population: float | None = None,
    facility_summary: pd.DataFrame | None = None,
    facility_coords: pd.DataFrame | None = None,
    parity: Mapping[str, str] | None = None,
    county_xcheck: bool = False,
    xcheck_counties: Sequence[str] | None = None,
    xcheck_cache: Path | None = None,
) -> SliceReport:
    """Every check on one tract-surface slice."""
    import geopandas as gpd

    out_dir = Path(out_dir)
    summary, indicators = _read(out_dir)
    tracts = sorted(summary.tract_geoid.unique())
    weights = pd.read_parquet(out_dir / "weights_tract_cell.parquet")
    weights = weights[weights.tract_geoid.isin(tracts)]
    idx = store.cells.set_index(["cell_i", "cell_j"]).cell_idx
    key = pd.MultiIndex.from_arrays([weights.cell_i, weights.cell_j]).unique()
    slice_cells = sorted(int(x) for x in idx.reindex(key).dropna())
    hazards = sorted(summary.hazard_id.unique())
    cells = cell_table(layer_root, store, cfg, horizons, slice_cells, hazards)

    checks = [
        check_single_cell_tracts(summary, weights, cells, store, horizons),
        check_weights(weights, summary, expect_population),
        check_governing(summary, cells, horizons),
        check_spread(indicators),
    ]
    tables = {}
    slice_facilities = None
    if facility_summary is not None and facility_coords is not None:
        located = locate_facilities(facility_coords, store, gpd.read_parquet(out_dir / TRACTS_FILE))
        check, context = check_facilities(facility_summary, located, cells, summary, horizons)
        checks.append(check)
        tables["facility_vs_tract"] = context
        # V9 compares like with like: the facilities inside the slice's tracts,
        # not every facility in a statewide run
        inside = located.bldg_id[located.tract_geoid.isin(tracts)]
        slice_facilities = facility_summary[facility_summary.bldg_id.isin(inside)]
    for name, outcome in (parity or {}).items():
        checks.append(
            Check(name, gate=True, passed=outcome == "passed", detail={"outcome": outcome})
        )
    if county_xcheck:
        from cal_resilience.areas import county_xcheck as xc

        counties = xcheck_counties or sorted({t[2:5] for t in tracts})
        table = xc.run_xcheck(
            store,
            weights,
            xc.default_samples(store, counties),
            **({"cache": Path(xcheck_cache)} if xcheck_cache else {}),
        )
        checks.append(xc.check_from_table(table))
        tables["county_xcheck"] = table
    tables["distributions"] = distributions(summary, cells, horizons, slice_facilities)
    facts = {
        "tracts": len(tracts),
        "cells": len(slice_cells),
        "cells_outside_store": int(len(key) - len(slice_cells)),
        "hazards": hazards,
        "coverage": coverage_facts(summary, store, layer_root, hazards, slice_cells),
    }
    return SliceReport(checks, tables, facts)


def _md_table(df: pd.DataFrame) -> str:
    def cell(v) -> str:
        return "" if isinstance(v, float) and np.isnan(v) else str(v)

    head = "| " + " | ".join(map(str, df.columns)) + " |"
    rule = "|" + "---|" * len(df.columns)
    body = ["| " + " | ".join(cell(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([head, rule, *body])


def report_markdown(
    report: SliceReport, title: str, extra_facts: Mapping[str, object] | None = None
) -> str:
    """The report body: gates, facts, tables."""
    lines = [f"# {title}", "", "## Gates", "", "| Check | Gate | Result |", "|---|---|---|"]
    for c in report.checks:
        lines.append(
            f"| {c.name} | {'yes' if c.gate else 'report'} | "
            f"{'pass' if c.passed else '**FAIL**'} |"
        )
    lines += ["", f"Overall: **{'pass' if report.passed else 'FAIL'}**", "", "## Facts", ""]
    for k, v in {**report.facts, **(extra_facts or {})}.items():
        if k != "coverage":
            lines.append(f"- {k}: {v}")
    lines += [
        "",
        "## Coverage",
        "",
        "| Hazard | " + " | ".join(next(iter(report.facts["coverage"].values()))) + " |",
    ]
    lines.append("|---" * (1 + len(next(iter(report.facts["coverage"].values())))) + "|")
    for hz, d in report.facts["coverage"].items():
        lines.append(f"| {hz} | " + " | ".join(str(v) for v in d.values()) + " |")
    for name, df in report.tables.items():
        lines += [
            "",
            f"## {name.replace('_', ' ').capitalize()}",
            "",
            _md_table(df) if len(df) else "(none)",
        ]
    lines += ["", "## Check details", ""]
    for c in report.checks:
        lines.append(f"- **{c.name}**: `{c.detail}`")
    return "\n".join(lines) + "\n"
