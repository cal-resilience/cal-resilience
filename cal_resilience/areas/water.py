"""Water supply per tract (``tract_surface.md`` §8; proposal 0012 PR 8).

A tract is served by several utilities, or by none, so its result is a
**distribution, not a score**:

1. **Blocks to utilities.** Each 2020 block goes to the service area holding
   its representative point (:func:`assign_blocks`), the facility tiers in the
   facility order (``hazards/water_supply.py``): a SABL area containing the
   point, the nearest SABL area within the facility cap
   (``DEFAULT_NEAREST_MAX_DISTANCE_M``), a DWR i07 small system containing the
   point, else no service area. Among overlapping areas a potable one beats a
   recycled-water or zero-population boundary, as for a facility, and the
   **smallest** (most specific) wins after that, tie-broken by PWSID. A facility
   takes the first potable area its spatial index returns instead, so a block
   and a facility at the same point can name different utilities where potable
   areas overlap; :func:`facility_agreement` counts how often.
2. **Utilities.** Each utility is assessed once with the building method
   (``WaterSupplyDroughtHazard.assess_utility``), so a utility's outcome is the
   one every facility on it gets.
3. **Tracts.** Per horizon, the share of the tract's residents (and land) whose
   utility is high, medium or low, or not assessed by group
   (``water_supply/na_reasons.py::NA_GROUPS``, with ``no_service_area`` split
   out of ``no_reliable_match``). A runoff deficit is averaged only over the
   residents of utilities scored on it (B2), per GCM, and reported only where
   they are at least :data:`DEFICIT_FLOOR` of the tract: averaging a deficit
   with SGMA groundwater bands is not meaningful (§8).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from cal_resilience.areas.aggregate import COVERAGE_FLOOR, tract_horizon_id
from cal_resilience.areas.overlay import Overlay, tract_shares
from cal_resilience.areas.weights import AREA_CRS
from cal_resilience.water_supply import na_reasons

HAZARD_ID = "water_supply_drought"
SCORED = ("high", "medium", "low")
NO_SERVICE_AREA = "no_service_area"
#: a utility the method scores whose model returned no value (the facility's NA)
UNSCORED = "unscored"
#: classes, worst first; the remainder (``no_service_area``) is last
CLASSES = (*SCORED, *na_reasons.NA_GROUPS, UNSCORED, NO_SERVICE_AREA)
#: Residents on B2-scored utilities a tract needs before its deficit is
#: reported: the Pattern A coverage floor (``tract_surface.md`` §3).
DEFICIT_FLOOR = COVERAGE_FLOOR
#: Points per batched future-recharge fetch. A batch's series are all held
#: until written: one 30-year daily point across up to 51 simulations is ~4.5 MB,
#: ~18 MB at peak with the xarray overhead the Cal-Adapt prefetch budgets for
#: (``scripts/prefetch_cal_adapt.py``), so 200 points stay under ~4 GB. It
#: matches the store reader's own cell batch (``DEFAULT_CELL_BATCH``).
PREFETCH_CHUNK = 200

TIER_SABL = "sabl"
TIER_I07 = "i07"

ASSIGN_COLUMNS = ("GEOID20", "pwsid", "tier", "matched_by", "row")
UTILITY_COLUMNS = (
    "pwsid",
    "tier",
    "utility_name",
    "horizon",
    "signal",
    "class",
    "na_reason",
    "deficit_p50",
    "deficit_p17",
    "deficit_p83",
    "modelled_fraction",
    "ensemble_gcms",
    "residents",
)
VALUE_COLUMNS = (
    "tract_geoid",
    "hazard_id",
    "horizon",
    "residents",
    "assessed_pop_share",
    "surface_pop_share",
    "groundwater_pop_share",
    "deficit_p50",
    "deficit_p17",
    "deficit_p83",
    "ensemble_gcms",
    "n_utilities",
    "main_pwsid",
    "main_pwsid_pop_share",
    "weighting_used",
)

SIGNAL_SURFACE = "surface_b2"
SIGNAL_GROUNDWATER = "groundwater_primary"
SIGNAL_NONE = "not_assessed"


def _representative_points(blocks):
    import shapely

    b = blocks.to_crs("EPSG:4326").reset_index(drop=True)
    return b, shapely.point_on_surface(shapely.make_valid(b.geometry.to_numpy()))


def _contained(points, layer, idx: np.ndarray, potable: np.ndarray):
    """Per point, the layer row containing it: potable first, then the smallest
    area, then PWSID. -1 where none does."""
    import shapely

    geoms = layer.geometry.to_numpy()
    tree = shapely.STRtree(geoms)
    pi, gi = tree.query(points[idx], predicate="within")
    best = np.full(len(idx), -1, dtype=np.int64)
    if not len(pi):
        return best
    area = shapely.area(layer.geometry.to_crs(AREA_CRS).to_numpy())
    pwsid = layer["_pwsid"].to_numpy()
    hits = pd.DataFrame(
        {"p": pi, "g": gi, "np": ~potable[gi], "area": area[gi], "pwsid": pwsid[gi]}
    ).sort_values(["p", "np", "area", "pwsid"], kind="mergesort")
    first = hits.drop_duplicates("p")
    best[first.p.to_numpy()] = first.g.to_numpy()
    return best


def _nearest_within(points, layer, idx: np.ndarray, pool: np.ndarray, max_m: float):
    """Per point, the nearest ``pool`` row (in degrees, as for a facility),
    kept when it is within ``max_m`` metres in EPSG:3310 (0 disables the cap)."""
    import geopandas as gpd
    import shapely

    best = np.full(len(idx), -1, dtype=np.int64)
    if not len(idx) or not len(pool):
        return best
    geoms = layer.geometry.to_numpy()[pool]
    tree = shapely.STRtree(geoms)
    pi, gi = tree.query_nearest(points[idx], all_matches=False)
    rows = pool[gi]
    if max_m > 0:
        pts = gpd.GeoSeries(points[idx][pi], crs="EPSG:4326").to_crs(AREA_CRS)
        polys = layer.geometry.iloc[rows].to_crs(AREA_CRS).reset_index(drop=True)
        ok = pts.reset_index(drop=True).distance(polys).to_numpy() <= max_m
        pi, rows = pi[ok], rows[ok]
    best[pi] = rows
    return best


def _with_pwsid(layer, cols: Sequence[str]):
    col = next(c for c in cols if c in layer.columns)
    return layer.reset_index(drop=True).assign(_pwsid=layer[col].astype(str).str.strip().values)


def assign_blocks(blocks, sabl, small_systems=None) -> pd.DataFrame:
    """One row per block: ``GEOID20, pwsid, tier, matched_by, row``.

    ``sabl`` is a ``SwrcbSablSource`` and ``small_systems`` a
    ``DwrSmallSystemsSource`` (or ``None``), both with offline layers. ``row``
    is the position in that tier's layer; ``pwsid`` is ``None`` for a block in
    no service area.
    """
    from cal_resilience.data_sources._dwr_small_systems import _PWSID_COLS as I07_COLS
    from cal_resilience.data_sources._swrcb_sabl import _PWSID_COLS, nonpotable_mask

    b, points = _representative_points(blocks)
    n = len(b)
    out = pd.DataFrame(
        {
            "GEOID20": b.GEOID20.to_numpy(),
            "pwsid": pd.Series([None] * n, dtype=object),
            "tier": pd.Series([None] * n, dtype=object),
            "matched_by": pd.Series([None] * n, dtype=object),
            "row": -1,
        }
    )
    layer = _with_pwsid(sabl.layer(), _PWSID_COLS)
    potable = ~nonpotable_mask(layer).to_numpy()
    todo = np.arange(n)
    hit = _contained(points, layer, todo, potable)
    _fill(out, todo, hit, layer, TIER_SABL, "contains")
    todo = todo[hit < 0]
    if sabl.nearest_fallback and len(todo):
        pool = np.flatnonzero(potable) if potable.any() else np.arange(len(layer))
        hit = _nearest_within(points, layer, todo, pool, sabl.nearest_max_distance_m)
        _fill(out, todo, hit, layer, TIER_SABL, "nearest")
        todo = todo[hit < 0]
    if small_systems is not None and len(todo):
        i07 = _with_pwsid(small_systems.layer(), I07_COLS)
        hit = _contained(points, i07, todo, np.ones(len(i07), dtype=bool))
        _fill(out, todo, hit, i07, TIER_I07, "i07")
        todo = todo[hit < 0]
        if small_systems.nearest_fallback and len(todo):
            hit = _nearest_within(points, i07, todo, np.arange(len(i07)), 0.0)
            _fill(out, todo, hit, i07, TIER_I07, "i07_nearest")
    return out[list(ASSIGN_COLUMNS)]


def _fill(out, todo, hit, layer, tier: str, matched_by: str) -> None:
    sel = hit >= 0
    at = todo[sel]
    out.loc[at, "pwsid"] = layer["_pwsid"].to_numpy()[hit[sel]]
    out.loc[at, "tier"] = tier
    out.loc[at, "matched_by"] = matched_by
    out.loc[at, "row"] = hit[sel]


def utility_features(assign: pd.DataFrame, sabl, small_systems=None) -> dict:
    """``{(tier, row): SablFeature}`` for every assigned utility polygon, the
    i07 ones adapted as the facility path adapts them."""
    from cal_resilience.hazards.water_supply import small_system_as_sabl

    feats = {}
    for (tier, row), g in assign[assign.pwsid.notna()].groupby(["tier", "row"]):
        mb = g.matched_by.iloc[0]
        if tier == TIER_SABL:
            f = sabl.feature_from_row(sabl.layer().iloc[int(row)], matched_by=mb)
        else:
            f = small_system_as_sabl(
                small_systems.feature_from_row(
                    small_systems.layer().iloc[int(row)],
                    matched_by="contains" if mb == "i07" else "nearest",
                )
            )
        feats[(tier, int(row))] = f
    return feats


def _utility_key(feature) -> object:
    """The utility, whatever the match: ``matched_by`` is provenance only."""
    return replace(feature, matched_by="")


@dataclass
class UtilityOutcome:
    """One assessed utility: its class and B2 members per horizon id."""

    feature: object
    result: object
    classes: dict
    signal: str
    na_reason: str | None
    #: horizon id -> B2 ``IndicatorResult`` (surface utilities only)
    deficit: dict


def _outcome(feature, result, horizons, classify) -> UtilityOutcome:
    from cal_resilience.hazards.water_supply import GROUNDWATER_INDICATOR, INDICATOR_NAME

    meta = result.metadata or {}
    if meta.get("na_reason"):
        code = meta["na_reason"]
        cls = NO_SERVICE_AREA if code == "no_service_area_match" else na_reasons.group(code)
        return UtilityOutcome(feature, result, {h.id: cls for h in horizons}, SIGNAL_NONE, code, {})
    by = {(ir.indicator_name, ir.horizon_id): ir for ir in result.indicator_results}
    if (INDICATOR_NAME, horizons[0].id) in by:
        deficit = {h.id: by[(INDICATOR_NAME, h.id)] for h in horizons}
        # the facility path's p50 classification of the same indicator
        classes = {h: _scored(classify(INDICATOR_NAME, ir.p50)) for h, ir in deficit.items()}
        return UtilityOutcome(feature, result, classes, SIGNAL_SURFACE, None, deficit)
    classes = {h.id: _scored(str(by[(GROUNDWATER_INDICATOR, h.id)].value)) for h in horizons}
    return UtilityOutcome(feature, result, classes, SIGNAL_GROUNDWATER, None, {})


def _scored(category: str) -> str:
    return category if category in SCORED else UNSCORED


def utility_outcomes(features: dict, hazard, horizons, *, prefetch: bool = False) -> dict:
    """``{(tier, row): UtilityOutcome}``, each distinct utility assessed once.

    With ``prefetch`` the future-recharge fetches are made first, in batches
    (:func:`prefetch_recharge`); the assessment is the same loop either way and
    reads them back from the cell cache, so the outcomes do not depend on it."""
    if prefetch:
        prefetch_recharge(features, hazard, horizons)
    done: dict = {}
    out = {}
    for key, f in features.items():
        k = _utility_key(f)
        if k not in done:
            done[k] = _outcome(f, hazard.assess_utility(f, horizons), horizons, hazard.classify)
        out[key] = done[k]
    return out


def recharge_requests(features: dict, hazard, horizons) -> list[dict]:
    """The distinct future-recharge fetches the distinct utilities in
    ``features`` need, one per LOCA2 cell, scenario and period (the cell cache's
    key, so two utilities in one cell share a fetch)."""
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    seen: set = set()
    out = []
    utilities = {_utility_key(f): f for f in features.values()}
    for f in utilities.values():
        for r in hazard.recharge_fetches(f, horizons):
            key = (r["variable"], r["scenario"], r["start_year"], r["end_year"])
            key += snap_to_loca2_cell(r["lat"], r["lon"])
            if key not in seen:
                seen.add(key)
                out.append(r)
    return out


def prefetch_recharge(features: dict, hazard, horizons, *, chunk: int = PREFETCH_CHUNK) -> dict:
    """Fetch the future-recharge points in batches, filling the Cal-Adapt cell
    cache the serial assessment then reads.

    One ``fetch_points_cached`` call per period and ``chunk`` points opens each
    per-GCM store once for all of them (#189), where the assessment's one
    ``fetch_point_cached`` per utility reopens every store each time; it writes
    the same per-cell files, so a prefetched value is the value the assessment
    would have fetched (:meth:`WaterSupplyDroughtHazard.recharge_fetches`). The
    points are sorted by cell so a chunk stays spatially coherent, and
    ``chunk`` bounds the series held in memory at once. A failed batch is
    counted and left to the assessment, which tries those points again and
    reports NA as before."""
    import sys
    import time
    from collections import defaultdict

    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    requests = recharge_requests(features, hazard, horizons)
    counts = {"requests": len(requests), "failed": 0}
    source = hazard.recharge_source()
    if not requests or source is None:
        return counts
    groups: dict = defaultdict(list)
    for r in requests:
        groups[(r["variable"], r["scenario"], r["start_year"], r["end_year"])].append(
            (r["lat"], r["lon"])
        )
    for (variable, scenario, start, end), points in groups.items():
        points = sorted(points, key=lambda p: snap_to_loca2_cell(*p))
        for i in range(0, len(points), chunk):
            part = points[i : i + chunk]
            t = time.time()
            try:
                source.fetch_points_cached(
                    variable=variable,
                    points=part,
                    scenario=scenario,
                    start_year=start,
                    end_year=end,
                )
            except Exception as exc:
                # silent-ok: counted and printed; the assessment fetches these
                # points again one by one and reports NA as it would have.
                counts["failed"] += len(part)
                print(f"  recharge prefetch FAILED: {exc!r}", file=sys.stderr, flush=True)
            done = min(i + chunk, len(points))
            print(
                f"  recharge prefetch {scenario} {start}-{end}: {done}/{len(points)} "
                f"points ({time.time() - t:.0f}s)",
                file=sys.stderr,
                flush=True,
            )
    return counts


def _block_frame(blocks, assign: pd.DataFrame, keys: list) -> pd.DataFrame:
    """Blocks with their tract, residents, land, weight and utility id (index
    into ``keys``; -1 for no service area)."""
    attrs = blocks.set_index("GEOID20")[["tract_geoid", "POP20", "ALAND20"]]
    a = assign.join(attrs, on="GEOID20")
    pos = {k: i for i, k in enumerate(keys)}
    a["uid"] = [
        pos[(t, int(r))] if p is not None else -1
        for t, r, p in zip(a.tier, a.row, a.pwsid, strict=True)
    ]
    # a block's weight: its residents, or its land in a tract with none
    tract_pop = a.groupby("tract_geoid").POP20.transform("sum")
    a["w"] = np.where(tract_pop > 0, a.POP20, a.ALAND20).astype(float)
    return a


def tract_water(blocks, assign: pd.DataFrame, outcomes: dict, horizons, percentiles):
    """``(shares, values)`` per tract and horizon (see the module docstring).

    ``outcomes`` is :func:`utility_outcomes`; ``percentiles`` the ensemble
    bracket, e.g. ``(17, 50, 83)``.
    """
    keys = list(outcomes)
    a = _block_frame(blocks, assign, keys)
    overlay = Overlay(
        "water_supply", HAZARD_ID, (), CLASSES[:-1], NO_SERVICE_AREA, zones=lambda _: None
    )
    signal = np.array([*(outcomes[k].signal for k in keys), SIGNAL_NONE], dtype=object)
    shares, values = [], []
    for h in horizons:
        hid = tract_horizon_id(h)
        cls = np.array([*(outcomes[k].classes[h.id] for k in keys), NO_SERVICE_AREA], dtype=object)
        b = a.assign(cls=cls[a.uid.to_numpy()], sig=signal[a.uid.to_numpy()])
        frac = pd.DataFrame({"GEOID20": b.GEOID20, "class": b.cls, "frac": 1.0})
        s = tract_shares(blocks, frac, overlay).drop(columns="overlay_id")
        s.insert(2, "horizon", hid)
        shares.append(s)
        members = [outcomes[k].deficit.get(h.id) for k in keys]
        v = pd.DataFrame(
            [
                _tract_values(tract, g, members, percentiles)
                for tract, g in b.groupby("tract_geoid", sort=True)
            ]
        )
        v.insert(1, "hazard_id", HAZARD_ID)
        v.insert(2, "horizon", hid)
        used = s.drop_duplicates("tract_geoid").set_index("tract_geoid").weighting_used
        v["weighting_used"] = v.tract_geoid.map(used)
        values.append(v)
    return (
        pd.concat(shares, ignore_index=True),
        pd.concat(values, ignore_index=True)[list(VALUE_COLUMNS)],
    )


def _tract_values(tract: str, g: pd.DataFrame, members: list, percentiles) -> dict:
    # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
    tw = float(g.w.sum())
    # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
    by_sig = g.groupby("sig").w.sum()

    def share(w: float) -> float:
        return w / tw if tw > 0 else np.nan

    surface = share(float(by_sig.get(SIGNAL_SURFACE, 0.0)))
    row = {
        "tract_geoid": tract,
        # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
        "residents": int(g.POP20.sum()),
        # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
        "assessed_pop_share": share(float(g.w[g.cls.isin(SCORED)].sum())),
        "surface_pop_share": surface,
        "groundwater_pop_share": share(float(by_sig.get(SIGNAL_GROUNDWATER, 0.0))),
        "deficit_p50": np.nan,
        "deficit_p17": np.nan,
        "deficit_p83": np.nan,
        "ensemble_gcms": 0,
    }
    if surface >= DEFICIT_FLOOR:
        row.update(_deficit(g[g.sig == SIGNAL_SURFACE], members, percentiles))
    # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
    by_u = g[g.pwsid.notna()].groupby("pwsid").w.sum()
    by_u = by_u[by_u > 0]
    row["n_utilities"] = len(by_u)
    row["main_pwsid"], row["main_pwsid_pop_share"] = None, np.nan
    if len(by_u) and tw > 0:
        # the largest share; ties to the lowest PWSID
        top = by_u[by_u == by_u.max()].sort_index()
        row["main_pwsid"], row["main_pwsid_pop_share"] = top.index[0], share(float(top.iloc[0]))
    return row


def _deficit(g: pd.DataFrame, members: list, percentiles) -> dict:
    """Per GCM, the weighted mean of the utilities' B2 deficits over the GCMs
    they all carry; then the bracket over GCMs."""
    # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
    w = g.groupby("uid").w.sum()
    w = w[w > 0]
    series = {}
    for uid in w.index:
        ir = members[uid]
        if ir is None or ir.ensemble is None or ir.gcm_labels is None:
            return {}  # no members to align: no tract deficit
        series[uid] = pd.Series(np.asarray(ir.ensemble, dtype=float), index=list(ir.gcm_labels))
    m = pd.DataFrame(series).dropna()  # GCMs every utility carries
    if m.empty:
        return {}
    wt = w[m.columns].to_numpy()
    # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
    vals = m.to_numpy() @ wt / wt.sum()
    lo, md, hi = (float(np.percentile(vals, p)) for p in percentiles)
    return {"deficit_p50": md, "deficit_p17": lo, "deficit_p83": hi, "ensemble_gcms": len(vals)}


def utility_table(blocks, assign: pd.DataFrame, outcomes: dict, horizons) -> pd.DataFrame:
    """One row per assessed utility and horizon: its class, signal, B2 deficit
    and the residents of the blocks assigned to it."""
    pop = assign.assign(p=assign.GEOID20.map(blocks.set_index("GEOID20").POP20))
    # nan-ok: block weights are census counts (POP20, ALAND20), never NaN.
    by_poly = pop[pop.pwsid.notna()].groupby(["tier", "row"]).p.sum()
    seen: dict = {}
    for key, o in outcomes.items():
        k = _utility_key(o.feature)
        tier, row = key
        n = int(by_poly.get((tier, row), 0))
        if k in seen:
            seen[k]["residents"] += n
        else:
            seen[k] = {"o": o, "tier": tier, "residents": n}
    rows = []
    for v in seen.values():
        o = v["o"]
        for h in horizons:
            ir = o.deficit.get(h.id)
            meta = ir.source_metadata if ir is not None else {}
            rows.append(
                {
                    "pwsid": o.feature.pwsid,
                    "tier": v["tier"],
                    "utility_name": meta.get("utility_name") or o.feature.water_system_name,
                    "horizon": tract_horizon_id(h),
                    "signal": o.signal,
                    "class": o.classes[h.id],
                    "na_reason": o.na_reason,
                    "deficit_p50": ir.p50 if ir is not None else np.nan,
                    "deficit_p17": ir.p17 if ir is not None else np.nan,
                    "deficit_p83": ir.p83 if ir is not None else np.nan,
                    "modelled_fraction": meta.get("modelled_fraction", np.nan),
                    "ensemble_gcms": ir.ensemble_size if ir is not None else 0,
                    "residents": v["residents"],
                }
            )
    out = pd.DataFrame(rows, columns=list(UTILITY_COLUMNS))
    return out.sort_values(["pwsid", "tier", "horizon"], kind="mergesort").reset_index(drop=True)


def facility_agreement(blocks, assign: pd.DataFrame, find) -> pd.DataFrame:
    """Per block, the block rule's PWSID beside ``find(lat, lon)``'s at the same
    representative point (the facility lookup), and whether they agree."""
    b, pts = _representative_points(blocks)
    fac = []
    for p in pts:
        f = find(p.y, p.x)
        fac.append(f.pwsid if f is not None else None)
    out = pd.DataFrame(
        {
            "GEOID20": b.GEOID20.to_numpy(),
            "block_pwsid": assign.pwsid.to_numpy(),
            "facility_pwsid": fac,
        }
    )
    out["agree"] = [x == y for x, y in zip(out.block_pwsid, out.facility_pwsid, strict=True)]
    return out
