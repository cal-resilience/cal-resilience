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
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

#: Minimum covered share of a tract's weight (``tract_surface.md`` §3).
COVERAGE_FLOOR = 0.5
NA_OUTSIDE_LAND_MASK = "outside_loca2_land_mask"

WEIGHTINGS = ("pop", "area")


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


def tract_hazard_results(
    layer_root,
    store,
    weights: pd.DataFrame,
    cfg,
    horizons,
    *,
    weighting: str = "pop",
    tracts: Sequence[str] | None = None,
) -> list:
    """Extreme-heat ``HazardResult`` per tract, from the per-cell layer.

    Per run, cell values are weighted to the tract (:func:`tract_values`), then
    scored exactly as a facility or a cell is (``areas/score.py``). A tract
    below :data:`COVERAGE_FLOOR` is not assessed. ``metadata`` records the
    coverage and the weighting each tract used.
    """
    from cal_resilience.areas.score import area_hazard_results, not_assessed_result
    from cal_resilience.gridded.engine import CellLayer
    from cal_resilience.hazards._kernels import HEAT_INDICATORS

    layer = CellLayer(layer_root)
    tw = build_weights(weights, store.cells, weighting, tracts)
    eht = layer.threshold("eht_f")
    cov = coverage(tw, ~np.isnan(eht))
    ok = cov >= COVERAGE_FLOOR
    values = {}
    for h in horizons:
        for name, _ in HEAT_INDICATORS:
            v, runs = layer.read("extreme_heat", name, h.id)
            values[(name, h.id)] = (tract_values(tw, v)[:, ok], runs)
    scored = iter(
        area_hazard_results(
            list(tw.tract_ids[ok]),
            values,
            "extreme_heat",
            cfg,
            horizons=horizons,
            indicators=HEAT_INDICATORS,
            provenance={
                "variable": "tasmax",
                "aggregation": f"{weighting}-weighted mean of cell values, per run",
            },
            area_provenance={
                "loca2_coverage": [float(c) for c in cov[ok]],
                "weighting_used": list(tw.used[ok]),
            },
        )
    )
    out = []
    for tid, good, c, used in zip(tw.tract_ids, ok, cov, tw.used, strict=True):
        meta = {"loca2_coverage": float(c), "weighting_used": str(used), "weighting": weighting}
        if good:
            r = next(scored)
            r.metadata.update(meta)
            out.append(r)
        else:
            out.append(
                not_assessed_result(
                    tid,
                    "extreme_heat",
                    horizons,
                    f"not assessed: {NA_OUTSIDE_LAND_MASK} (LOCA2 coverage {c:.2f} < {COVERAGE_FLOOR})",
                    {**meta, "na_reason": NA_OUTSIDE_LAND_MASK},
                )
            )
    return out
