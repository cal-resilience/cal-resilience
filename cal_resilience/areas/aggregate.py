"""Cells to tracts: weights, per-run tract values, coverage (``tract_surface.md`` §3).

The order of operations is fixed (§2): each indicator is computed per cell and
per run (the engine), then **weighted to the tract per run**, then collapsed to
GCMs and summarised. A tract's value for run ``r`` is

    sum_c w[t, c] * v[r, c] * finite[r, c]  /  sum_c w[t, c] * finite[r, c]

over the cells ``c`` the tract touches. A cell without a value for that run
drops out and the weights renormalise. ``coverage[t]`` is the tract weight on
cells that have LOCA2 data. Below :data:`COVERAGE_FLOOR` the tract is not
assessed (``outside_loca2_land_mask``) rather than scored on a sliver.

Weights:
- **Population (primary).** A tract with no residents has no population
  weights, so it falls back to area weights and is flagged
  ``area_no_population``.
- **Area,** published alongside.

Every Pattern A hazard is aggregated (PR 5b):
- **Coverage is per indicator and per weighting** (D11): a cell counts for an
  indicator only where the per-cell layer has data for its hazard and a finite
  baseline value for that indicator. A hazard is scored from the indicators
  that clear the floor; one below it is not assessed and cannot govern.
- **Below the floor, masked cells take the nearest land cell within one ring**
  (D3; ``off_grid_facilities.md``), per indicator, inside the aggregation only.
- **Spread within the tract** (D4, §4): the minimum, maximum and weighted 90th
  percentile of the tract's per-cell ensemble medians.
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

#: Minimum covered share of a tract's weight (``tract_surface.md`` §3).
COVERAGE_FLOOR = 0.5
NA_OUTSIDE_LAND_MASK = "outside_loca2_land_mask"

WEIGHTINGS = ("pop", "area")

#: Cells holding less than this share of a tract's weight are left out of its
#: spread (``tract_surface.md`` §4).
SPREAD_MIN_WEIGHT = 0.01
SPREAD_QUANTILE = 0.9
#: Weighted cumulative shares within this of the quantile count as reaching it,
#: so 0.9 summed in floating point from, say, nine equal weights still reaches 0.9.
_CDF_TOLERANCE = 1e-9

#: How a tract category is reached (``tract_surface.md`` §5, §7). Wildfire uses
#: compound fire-weather days alone; every other hazard uses the building
#: indicators and bands unchanged.
SCORING_PATH = {"wildfire": "compound_only"}
SCORING_PATH_DEFAULT = "as_building"

CLIMATE_SAMPLING_OWN = "own_cells"
CLIMATE_SAMPLING_SUBSTITUTED = "substituted"

#: One ring around a cell, in the facility search's visiting order (SW, S, SE,
#: W, E, NW, N, NE), so a tie resolves as it does for a building: west over
#: east, south over north (``off_grid_facilities.md``).
_RING1 = tuple((di, dj) for di in (-1, 0, 1) for dj in (-1, 0, 1) if (di, dj) != (0, 0))
_KM_PER_DEG = 111.32  # as the facility search (``data_sources/cal_adapt.py``)


def tract_horizon_id(horizon) -> str:
    """The tract output id of a horizon (proposal 0012 D10).

    ``baseline_1961_1990``, ``mid_2031_2060``, ``end_2070_2099``: tract outputs
    do not use the building labels "current" and "service life".
    """
    return f"{horizon.id.split('_')[0]}_{horizon.start_year}_{horizon.end_year}"


@dataclass
class TractWeights:
    """Sparse tract x cell weights over a store's cells, for one weighting.

    Rows are tracts (``tract_ids``, sorted). Columns are store ``cell_idx``.
    ``used`` names the weighting each tract actually uses: ``pop``, ``area``,
    or ``area_no_population`` for a population-weighted tract with no
    residents. ``missing_cells_weight`` is each tract's weight on cells the
    store does not hold (counted as uncovered).
    """

    tract_ids: np.ndarray
    matrix: object  # scipy.sparse.csr_matrix, tracts x cells
    used: np.ndarray
    missing_cells_weight: np.ndarray


def build_weights(
    weights: pd.DataFrame,
    store_cells: pd.DataFrame,
    weighting: str = "pop",
    tracts: Sequence[str] | None = None,
) -> TractWeights:
    """A :class:`TractWeights` from ``weights_tract_cell.parquet`` (PR 1).

    ``store_cells`` has ``cell_idx, cell_i, cell_j``. Weight on a cell outside
    the store is kept aside as uncovered, not silently dropped.
    """
    from scipy.sparse import csr_matrix

    if weighting not in WEIGHTINGS:
        raise ValueError(f"weighting must be one of {WEIGHTINGS}")
    w = weights if tracts is None else weights[weights.tract_geoid.isin(set(tracts))]
    w = w[["tract_geoid", "cell_i", "cell_j", "pop_weight", "area_weight"]].copy()
    tract_ids = np.array(sorted(w.tract_geoid.unique()))
    row = pd.Series(np.arange(len(tract_ids)), index=tract_ids)

    # Per tract: population weights, or area weights when it has no residents.
    # nan-ok: all-NaN is tested first; a zero sum is a tract with no residents.
    no_pop = w.groupby("tract_geoid").pop_weight.apply(lambda s: s.isna().all() or s.sum() == 0)
    if weighting == "pop":
        use_area = w.tract_geoid.map(no_pop).to_numpy()
        w["w"] = np.where(use_area, w.area_weight, w.pop_weight)
        used = np.where(no_pop.reindex(tract_ids).to_numpy(), "area_no_population", "pop")
    else:
        w["w"] = w.area_weight
        used = np.full(len(tract_ids), "area", dtype=object)
    w["w"] = w["w"].fillna(0.0)

    m = w.merge(store_cells[["cell_idx", "cell_i", "cell_j"]], on=["cell_i", "cell_j"], how="left")
    inside = m.cell_idx.notna()
    # nan-ok: weights were fillna(0) above; 0 means no weight outside the store.
    missing = m[~inside].groupby("tract_geoid").w.sum().reindex(tract_ids, fill_value=0.0)
    mi = m[inside]
    matrix = csr_matrix(
        (
            mi.w.to_numpy(dtype=np.float64),
            (row[mi.tract_geoid].to_numpy(), mi.cell_idx.to_numpy(dtype=np.int64)),
        ),
        shape=(len(tract_ids), len(store_cells)),
    )
    return TractWeights(tract_ids, matrix, used, missing.to_numpy())


def tract_values(tw: TractWeights, values: np.ndarray) -> np.ndarray:
    """Per-run tract values from per-run cell values ``values[run, cell]``.

    Returns ``[run, tract]``: each run weighted over the cells that have a
    value for it, renormalised. NaN where no weighted cell has one.

    The weights are renormalised first (``w / sum(w)``, per tract and run) and
    only then applied, so a one-cell tract is ``(w / w) * v = v`` exactly: its
    value is its cell's, bit for bit.
    """
    from scipy.sparse import csr_matrix

    v = np.asarray(values, dtype=np.float64)
    finite = np.isfinite(v)
    m = tw.matrix.tocsr()
    rows = np.repeat(np.arange(m.shape[0]), np.diff(m.indptr))
    out = np.full((v.shape[0], m.shape[0]), np.nan)
    for r in range(v.shape[0]):
        w = m.data * finite[r, m.indices]
        den = np.bincount(rows, weights=w, minlength=m.shape[0])
        ok = den > 0
        with np.errstate(invalid="ignore", divide="ignore"):
            wn = w / den[rows]
        norm = csr_matrix((wn, m.indices, m.indptr), shape=m.shape)
        out[r, ok] = (norm @ np.where(finite[r], v[r], 0.0))[ok]
    return out


def coverage(tw: TractWeights, has_data: np.ndarray) -> np.ndarray:
    """Each tract's weight on cells with LOCA2 data (out of all its weight)."""
    covered = tw.matrix @ np.asarray(has_data, dtype=np.float64)
    # nan-ok: a sparse weight matrix holds no NaN; an empty row sums to 0 weight.
    total = np.asarray(tw.matrix.sum(axis=1)).ravel() + tw.missing_cells_weight
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(total > 0, covered / total, 0.0)


def _cell_ids(store_cells: pd.DataFrame) -> np.ndarray:
    """``"<cell_i>_<cell_j>"`` by ``cell_idx``, the per-cell layer's cell id."""
    c = store_cells.sort_values("cell_idx")
    return np.array([f"{i}_{j}" for i, j in zip(c.cell_i, c.cell_j, strict=True)], dtype=object)


def nearest_land_cells(
    store_cells: pd.DataFrame, has_data: np.ndarray, cells: Sequence[int]
) -> dict[int, tuple[int, float]]:
    """For each cell in ``cells`` without data: the nearest store cell with data
    within one ring, and its distance in km (D3).

    The rule is the facility's (``off_grid_facilities.md``): every neighbour in
    the ring is measured from the masked cell's centre, the closest wins, and a
    tie goes to the first visited. A cell with no neighbour holding data is left
    out. Only cells of the tract geography are candidates, since the store
    holds no others.
    """
    c = store_cells.sort_values("cell_idx")
    ci, cj = c.cell_i.to_numpy(dtype=np.int64), c.cell_j.to_numpy(dtype=np.int64)
    pos = {(int(i), int(j)): k for k, (i, j) in enumerate(zip(ci, cj, strict=True))}
    out: dict[int, tuple[int, float]] = {}
    for cell in sorted({int(x) for x in cells}):
        if has_data[cell]:
            continue
        i, j = int(ci[cell]), int(cj[cell])
        coslat = math.cos(math.radians((i + 0.5) / 32.0))
        best: tuple[int, float] | None = None
        for di, dj in _RING1:
            k = pos.get((i + di, j + dj))
            if k is None or not has_data[k]:
                continue
            km = math.hypot(di / 32.0 * _KM_PER_DEG, dj / 32.0 * _KM_PER_DEG * coslat)
            if best is None or km < best[1]:
                best = (k, km)
        if best is not None:
            out[cell] = best
    return out


def substitute(
    tw: TractWeights,
    tracts: np.ndarray,
    has_data: np.ndarray,
    substitutes: dict[int, tuple[int, float]],
    cell_ids: np.ndarray,
) -> tuple[TractWeights, list[list[dict]]]:
    """``tw`` with each masked cell's weight moved to its substitute, for the
    tracts flagged in ``tracts`` only (D3). A tract at or above the floor is
    never substituted.

    Returns the new weights and, per tract, the substitutions made
    (``cell``, ``substitute``, ``km``).
    """
    from scipy.sparse import csr_matrix

    m = tw.matrix.tocoo()
    rows, cols = m.row.copy(), m.col.copy()
    moved: list[list[dict]] = [[] for _ in tw.tract_ids]
    for n in np.flatnonzero(tracts[rows] & ~has_data[cols]):
        s = substitutes.get(int(cols[n]))
        if s is None:
            continue
        moved[rows[n]].append(
            {
                "cell": str(cell_ids[cols[n]]),
                "substitute": str(cell_ids[s[0]]),
                "km": round(s[1], 2),
            }
        )
        cols[n] = s[0]
    # Duplicates sum: a substitute already in the tract gains the moved weight.
    matrix = csr_matrix((m.data, (rows, cols)), shape=m.shape)
    return TractWeights(tw.tract_ids, matrix, tw.used, tw.missing_cells_weight), moved


def cell_medians(values: np.ndarray, runs: Sequence[str]) -> np.ndarray:
    """Each cell's ensemble median: runs collapsed to one value per GCM, then
    the 50th percentile over GCMs, as ``IndicatorResult.from_ensemble`` takes it."""
    from cal_resilience.hazards._ensemble import collapse_rows_to_gcm

    gcm, _ = collapse_rows_to_gcm(values, list(runs))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # a masked cell: all-NaN -> NaN
        return np.nanpercentile(gcm, 50, axis=0)


def spread(tw: TractWeights, has_data: np.ndarray, medians: np.ndarray) -> dict[str, np.ndarray]:
    """The spread of each tract's per-cell medians (D4, ``tract_surface.md`` §4).

    Over the tract's own cells that have data and hold at least
    :data:`SPREAD_MIN_WEIGHT` of its weight (masked and substituted cells are
    never in it): the minimum, the maximum, and the weighted 90th percentile by
    the inverted CDF, with no interpolation (the smallest cell median whose
    cumulative weight share reaches 0.9). NaN where no cell qualifies.
    Reported, never scored.
    """
    m = tw.matrix.tocoo()
    n = len(tw.tract_ids)
    # nan-ok: a sparse weight matrix holds no NaN; an empty row sums to 0 weight.
    total = np.asarray(tw.matrix.sum(axis=1)).ravel() + tw.missing_cells_weight
    v = medians[m.col]
    keep = (
        has_data[m.col]
        & np.isfinite(v)
        & (m.data > 0)
        & (m.data >= SPREAD_MIN_WEIGHT * total[m.row])
    )
    r, v, w = m.row[keep], v[keep], m.data[keep]
    order = np.lexsort((v, r))
    r, v, w = r[order], v[order], w[order]
    out = {k: np.full(n, np.nan) for k in ("min", "max", "p90")}
    if r.size == 0:
        return out
    starts = np.flatnonzero(np.r_[True, r[1:] != r[:-1]])
    ends = np.r_[starts[1:], r.size] - 1
    seg = np.repeat(np.arange(starts.size), np.diff(np.r_[starts, r.size]))
    cw = np.cumsum(w)
    offset = (cw[starts] - w[starts])[seg]
    share = (cw - offset) / (cw[ends][seg] - offset)
    first = np.where(share >= SPREAD_QUANTILE - _CDF_TOLERANCE, np.arange(r.size), r.size)
    tracts = r[starts]
    out["min"][tracts] = v[starts]
    out["max"][tracts] = v[ends]
    out["p90"][tracts] = v[np.minimum.reduceat(first, starts)]
    return out


@dataclass
class _IndicatorAggregate:
    values: dict[str, tuple[np.ndarray, list[str]]]  # horizon id -> ([run, tract], runs)
    own: np.ndarray  # coverage on the tract's own cells
    after: np.ndarray  # coverage after any substitution
    moved: list[list[dict]]
    spread: dict[str, dict[str, np.ndarray]]  # horizon id -> min / max / p90


def _aggregate_indicator(layer, store, tw, hazard, name, horizons, has_hazard, cell_ids):
    from cal_resilience.gridded.engine import _baseline

    raw = {h.id: layer.read(hazard, name, h.id) for h in horizons}
    base, _ = raw[_baseline(horizons).id]
    has = has_hazard & np.isfinite(base).any(axis=0)
    own = coverage(tw, has)
    below = own < COVERAGE_FLOOR
    m = tw.matrix.tocoo()
    subs = nearest_land_cells(store.cells, has, m.col[below[m.row]])
    tw_sub, moved = substitute(tw, below, has, subs, cell_ids)
    return _IndicatorAggregate(
        values={hid: (tract_values(tw_sub, v), runs) for hid, (v, runs) in raw.items()},
        own=own,
        after=coverage(tw_sub, has),
        moved=moved,
        spread={hid: spread(tw, has, cell_medians(v, runs)) for hid, (v, runs) in raw.items()},
    )


def tract_hazard_results(
    layer_root,
    store,
    weights: pd.DataFrame,
    cfg,
    horizons,
    *,
    hazard: str = "extreme_heat",
    weighting: str = "pop",
    tracts: Sequence[str] | None = None,
) -> list:
    """One ``HazardResult`` per tract for a Pattern A hazard, from the per-cell layer.

    Per run, cell values are weighted to the tract (:func:`tract_values`), then
    scored exactly as a facility or a cell is (``areas/score.py``), from the
    indicators that clear the coverage floor. ``metadata`` records:

    - ``weighting``, ``weighting_used``, ``scoring_path``;
    - ``loca2_coverage``: the tract's weight on cells with data for the hazard;
    - ``indicator_coverage``: per indicator, ``own`` and ``after_substitution``;
    - ``not_assessed_indicators``: indicators below the floor, with coverage;
    - ``climate_sampling`` (``own_cells`` or ``substituted``) and ``substitutes``;
    - ``spread``: per indicator and horizon, ``min`` / ``max`` / ``p90``;
    - ``horizon_scores``: every horizon's categories and agreement.

    Horizons are keyed by their config ids here; the writers label them with
    :func:`tract_horizon_id`.
    - ``na_reason`` when the hazard is not assessed.
    """
    from cal_resilience.areas.score import area_hazard_results, not_assessed_result
    from cal_resilience.gridded.engine import INDICATORS, CellLayer, EngineParams, hazard_provenance

    layer = CellLayer(layer_root)
    params = EngineParams(**layer.meta()["params"])
    tw = build_weights(weights, store.cells, weighting, tracts)
    cell_ids = _cell_ids(store.cells)
    has_hazard = layer.has_data(hazard)
    hazard_cov = coverage(tw, has_hazard)
    scored_ind, reported_ind = INDICATORS[hazard]
    agg = {
        name: _aggregate_indicator(layer, store, tw, hazard, name, horizons, has_hazard, cell_ids)
        for name, _ in (*scored_ind, *reported_ind)
    }
    provenance = {
        **hazard_provenance(hazard, params),
        "aggregation": f"{weighting}-weighted mean of cell values, per run",
    }

    def passing(t: int, inds) -> tuple:
        return tuple((n, u) for n, u in inds if agg[n].after[t] >= COVERAGE_FLOOR)

    groups: dict[tuple, list[int]] = {}
    for t in range(len(tw.tract_ids)):
        groups.setdefault((passing(t, scored_ind), passing(t, reported_ind)), []).append(t)

    results: dict[int, object] = {}
    for (scored, reported), members in groups.items():
        if not scored:
            for t in members:
                results[t] = None
            continue
        idx = np.asarray(members)
        for t, r in zip(
            members,
            area_hazard_results(
                list(tw.tract_ids[idx]),
                {
                    (n, h.id): (agg[n].values[h.id][0][:, idx], agg[n].values[h.id][1])
                    for n, _ in (*scored, *reported)
                    for h in horizons
                },
                hazard,
                cfg,
                horizons=horizons,
                indicators=scored,
                reported=reported,
                provenance=provenance,
                horizon_scores=True,
            ),
            strict=True,
        ):
            results[t] = r

    out = []
    for t, tid in enumerate(tw.tract_ids):
        substitutes = list(
            {
                (s["cell"], s["substitute"]): s
                for a in agg.values()
                if a.own[t] < COVERAGE_FLOOR <= a.after[t]  # a failed rescue is not a sample
                for s in a.moved[t]
            }.values()
        )
        meta = {
            "weighting": weighting,
            "weighting_used": str(tw.used[t]),
            "scoring_path": SCORING_PATH.get(hazard, SCORING_PATH_DEFAULT),
            "loca2_coverage": float(hazard_cov[t]),
            "indicator_coverage": {
                n: {"own": float(a.own[t]), "after_substitution": float(a.after[t])}
                for n, a in agg.items()
            },
            "not_assessed_indicators": [
                {"indicator": n, "coverage": float(a.after[t])}
                for n, a in agg.items()
                if a.after[t] < COVERAGE_FLOOR
            ],
            "climate_sampling": (
                CLIMATE_SAMPLING_SUBSTITUTED if substitutes else CLIMATE_SAMPLING_OWN
            ),
            "substitutes": substitutes,
            "spread": {
                n: {
                    hid: {k: float(s[k][t]) for k in ("min", "max", "p90")}
                    for hid, s in a.spread.items()
                }
                for n, a in agg.items()
            },
        }
        r = results[t]
        if r is None:
            best = max(float(agg[n].after[t]) for n, _ in scored_ind)
            r = not_assessed_result(
                tid,
                hazard,
                horizons,
                f"not assessed: {NA_OUTSIDE_LAND_MASK} (LOCA2 coverage {best:.2f} < {COVERAGE_FLOOR})",
                {**meta, "na_reason": NA_OUTSIDE_LAND_MASK},
            )
        else:
            r.metadata.update(meta)
        out.append(r)
    return out
