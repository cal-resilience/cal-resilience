"""One vote per GCM: ``ensemble_handling.md`` decision 2, in one place (#355).

LOCA2-Hybrid publishes several initial-condition runs for some GCMs and one for
others: on ssp3-7.0 ``tasmax``, CESM2-LENS, IPSL-CM6A-LR and MPI-ESM1-2-HR carry
10 runs each, while CNRM-ESM2-1, GFDL-ESM4 and TaiESM1 carry 1. The fetch layer
returns every run, labelled ``LOCA2_<GCM>_<member>``. Percentiles taken over
those runs give a 10-run GCM ten votes. Decision 2 rejects that: those runs
sample internal variability, not structural model disagreement.

The rule, as decision 2 states it:

* **Indicator values** -- per GCM, the ``r1i1p1f1`` run's value when that run
  exists, otherwise the median across that GCM's runs.
  :func:`collapse_to_gcm` / :func:`collapse_da_to_gcm`.
* **Pooled baseline thresholds** (the EHT p98, the wildfire p85/p15) -- one
  *representative* run per GCM, so each model contributes equally to the pool:
  ``r1i1p1f1``, else the lowest-numbered member. :func:`representative_runs`.

:func:`select_gcm_runs` applies the first rule early, to the raw series, so a
GCM that has ``r1i1p1f1`` is carried as that one run through every indicator
computation. Only a GCM without ``r1i1p1f1`` keeps several runs (in the current
catalog, HadGEM3-GC31-LL's three historical runs). Their indicator values are
then collapsed by median.

A label that does not parse as ``<prefix>_<GCM>_<member>`` (for example a bare
GCM name in a unit test) is its own GCM, so these functions are no-ops on
already one-per-GCM input.
"""

from __future__ import annotations

import re
import warnings
from collections.abc import Sequence

import numpy as np
import xarray as xr

#: The run decision 2 prefers when a GCM publishes several.
PREFERRED_MEMBER = "r1i1p1f1"

ENSEMBLE_DIM = "simulation"

_MEMBER_RE = re.compile(r"^r(\d+)i(\d+)p(\d+)f(\d+)$")


def gcm_of(label: object) -> str:
    """``LOCA2_MPI-ESM1-2-HR_r2i1p1f1`` -> ``MPI-ESM1-2-HR``.

    Also accepts ``<GCM>_<member>``. Anything else is returned unchanged.
    """
    parts = str(label).split("_")
    if len(parts) >= 3 and _MEMBER_RE.match(parts[-1]):
        return "_".join(parts[1:-1])
    if len(parts) == 2 and _MEMBER_RE.match(parts[1]):
        return parts[0]
    return str(label)


def member_of(label: object) -> str | None:
    """The ``r<i>i<i>p<i>f<i>`` member id in ``label``, or None."""
    tail = str(label).split("_")[-1]
    return tail if _MEMBER_RE.match(tail) else None


def _member_key(label: object) -> tuple[int, ...]:
    m = _MEMBER_RE.match(member_of(label) or "")
    return tuple(int(x) for x in m.groups()) if m else (10**9,)


def _groups(labels: Sequence[object]) -> dict[str, list[int]]:
    """GCM -> indices into ``labels``, in first-appearance order."""
    out: dict[str, list[int]] = {}
    for i, lab in enumerate(labels):
        out.setdefault(gcm_of(lab), []).append(i)
    return out


def _preferred(labels: Sequence[object], idx: list[int]) -> int | None:
    for i in idx:
        if member_of(labels[i]) == PREFERRED_MEMBER:
            return i
    return None


def _labels_of(da: xr.DataArray, dim: str) -> list[str] | None:
    if dim not in da.dims:
        return None
    coord = da.coords.get(dim)
    if coord is None:
        return None
    return [str(x) for x in coord.values]


def select_gcm_labels(labels: Sequence[object]) -> list[int]:
    """Indices (sorted) of the runs :func:`select_gcm_runs` keeps.

    Works on labels alone, so a gather can select runs before reading any data
    (proposal 0012) with the same rule the facility path applies afterwards.
    """
    keep: list[int] = []
    for idx in _groups(labels).values():
        pref = _preferred(labels, idx)
        keep.extend([pref] if pref is not None else idx)
    return sorted(keep)


def representative_labels(labels: Sequence[object]) -> list[int]:
    """Indices (sorted) of the runs :func:`representative_runs` keeps."""
    keep = []
    for idx in _groups(labels).values():
        pref = _preferred(labels, idx)
        keep.append(pref if pref is not None else min(idx, key=lambda i: _member_key(labels[i])))
    return sorted(keep)


def select_gcm_runs(da: xr.DataArray, dim: str = ENSEMBLE_DIM) -> xr.DataArray:
    """Keep each GCM's ``r1i1p1f1`` run where it has one; keep every run of a
    GCM that does not (its indicator values are median-collapsed later)."""
    labels = _labels_of(da, dim)
    if labels is None:
        return da
    keep = select_gcm_labels(labels)
    if len(keep) == len(labels):
        return da
    return da.isel({dim: keep})


def representative_runs(da: xr.DataArray, dim: str = ENSEMBLE_DIM) -> xr.DataArray:
    """Exactly one run per GCM -- ``r1i1p1f1``, else the lowest-numbered member.

    For pooled baseline thresholds, where a median of runs is not defined.
    """
    labels = _labels_of(da, dim)
    if labels is None:
        return da
    keep = representative_labels(labels)
    if len(keep) == len(labels):
        return da
    return da.isel({dim: keep})


def collapse_to_gcm(
    values: Sequence[float] | np.ndarray, labels: Sequence[object]
) -> tuple[np.ndarray, tuple[str, ...], int]:
    """Per-run indicator values -> one value per GCM.

    NaN runs are dropped first. Per GCM: the ``r1i1p1f1`` value if present,
    else the median of its runs. Returns ``(values, gcm_names, n_runs)``,
    where ``n_runs`` is the number of finite runs that went in.
    """
    arr = np.asarray(values, dtype=float).ravel()
    if len(labels) != arr.size:
        raise ValueError(
            f"{arr.size} ensemble values but {len(labels)} labels; labels must be "
            "taken from the same horizon's array as the values"
        )
    ok = ~np.isnan(arr)
    kept_labels = [lab for lab, k in zip(labels, ok, strict=True) if k]
    kept = arr[ok]
    out_vals: list[float] = []
    out_names: list[str] = []
    for gcm, idx in _groups(kept_labels).items():
        pref = _preferred(kept_labels, idx)
        out_vals.append(float(kept[pref]) if pref is not None else float(np.median(kept[idx])))
        out_names.append(gcm)
    return np.asarray(out_vals, dtype=float), tuple(out_names), int(kept.size)


def collapse_rows_to_gcm(
    values: np.ndarray, labels: Sequence[object]
) -> tuple[np.ndarray, tuple[str, ...]]:
    """:func:`collapse_to_gcm`, element-wise: ``values[run, ...]`` -> ``[gcm, ...]``.

    At every position: the GCM's ``r1i1p1f1`` value if it is finite, else the
    median of that GCM's finite runs (NaN if none). That is exactly what
    :func:`collapse_to_gcm` returns for the same position's run values, so a
    daily series collapsed here agrees, day by day, with collapsing each day's
    values on their own.
    """
    arr = np.asarray(values, dtype=float)
    if arr.shape[0] != len(labels):
        raise ValueError(f"{arr.shape[0]} runs but {len(labels)} labels")

    def nanmedian(sub: np.ndarray) -> np.ndarray:
        if sub.shape[0] == 0:
            return np.full(arr.shape[1:], np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN slice -> NaN
            return np.nanmedian(sub, axis=0)

    rows, names = [], []
    for gcm, idx in _groups(labels).items():
        pref = _preferred(labels, idx)
        if pref is None:
            row = nanmedian(arr[idx])
        else:
            # The r1i1p1f1 value where it is finite. Where it is not,
            # collapse_to_gcm has dropped it, so the GCM's value is the median
            # of its other finite runs.
            others = arr[[i for i in idx if i != pref]]
            row = np.where(np.isfinite(arr[pref]), arr[pref], nanmedian(others))
        rows.append(row)
        names.append(gcm)
    return np.stack(rows), tuple(names)


def collapse_da_to_gcm(da: xr.DataArray, dim: str = ENSEMBLE_DIM) -> xr.DataArray:
    """The :func:`collapse_to_gcm` rule along ``dim`` of a DataArray.

    ``dim`` is kept, relabelled with GCM names, so callers that reduce over it
    (``quantile``, ``median``) need no change.
    """
    labels = _labels_of(da, dim)
    if labels is None:
        return da
    groups = _groups(labels)
    if all(len(idx) == 1 for idx in groups.values()):
        return da.assign_coords({dim: list(groups)})
    pieces = []
    for gcm, idx in groups.items():
        pref = _preferred(labels, idx)
        if pref is not None:
            piece = da.isel({dim: pref})
        else:
            piece = da.isel({dim: idx}).median(dim, skipna=True)
        pieces.append(piece.expand_dims({dim: [gcm]}))
    return xr.concat(pieces, dim=dim)
