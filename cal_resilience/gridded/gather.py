"""Gather California's land cells from each selected LOCA2 store (proposal 0012 PR 3).

For every selected (variable, experiment, run) without a receipt, one worker:

1. opens the store exactly as the facility path does (``_open_store_for``);
2. maps each land cell to the store's lat/lon indices, and asserts the store's
   coordinate there **is** the cell centre ``(k + 0.5) / 32``;
3. reads the bounding window of those cells one source time-chunk at a time,
   puts each block on the shared daily axis with ``normalise_daily_time`` (the
   facility path's own function), and keeps only the land cells;
4. asserts the assembled time axis is the experiment's full daily window, with
   no gaps;
5. writes the run's ``(time, cell)`` slab, then its receipt.

A restart skips runs with a receipt; a run without one is rewritten whole.
Workers are processes, because zarr funnels a process's reads through one
async loop (``_cal_adapt_zarr`` notes, #158).
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
import time as _time
import urllib.request
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from cal_resilience.data_sources._cal_adapt_zarr import (
    DEFAULT_STORAGE_OPTIONS,
    ZarrCatalog,
    _bound_zarr_thread_pool,
    _open_store_for,
    normalise_daily_time,
)
from cal_resilience.gridded.runs import RunSpec, assert_selection_commutes, selected_runs
from cal_resilience.gridded.store import (
    WINDOWS,
    ArraySpec,
    LandStore,
    create_store,
    window_days,
)

log = logging.getLogger(__name__)


def storage_options_for(path: str) -> dict:
    """Anonymous access to the public bucket (ignored for a local path)."""
    return dict(DEFAULT_STORAGE_OPTIONS)


def _axis_index(coord: np.ndarray, centres: np.ndarray, name: str) -> np.ndarray:
    """Index of each cell centre on a 1/32° axis, asserting an exact match.

    Centres are ``(k + 0.5) / 32``, so ``64 * centre`` is an odd integer; a
    store coordinate maps to the same integer, or the store is not on the grid
    this framework assumes.
    """
    keys = np.rint(np.asarray(coord, dtype=np.float64) * 64).astype(np.int64)
    off = np.abs(np.asarray(coord, dtype=np.float64) * 64 - keys)
    lookup = {int(k): i for i, (k, o) in enumerate(zip(keys, off, strict=True)) if o < 1e-3}
    want = np.rint(centres * 64).astype(np.int64)
    missing = [float(c) for c, k in zip(centres, want, strict=True) if int(k) not in lookup]
    if missing:
        raise RuntimeError(
            f"{len(missing)} cell centres are not on the store's {name} axis "
            f"(first: {missing[:3]}); the store is not on the 1/32° LOCA2 grid"
        )
    return np.array([lookup[int(k)] for k in want], dtype=np.int64)


def gather_run(spec: RunSpec, store: LandStore, *, time_block: int | None = None) -> dict[str, Any]:
    """Read one run's land cells into ``store``; return its receipt.

    Memory: the run's whole slab is held at once, and the concatenation briefly
    holds it twice, so a worker peaks at about ``2 x days x cells x 4`` bytes
    plus one source block. Statewide (43,490 cells) that is about 7 GB for a
    historical run (19,723 days) and 11 GB for an SSP3-7.0 run (31,046 days);
    9-13 GB per worker was measured on 2026-12-22. Size ``workers`` to fit.
    """
    _bound_zarr_thread_pool()
    t0 = _time.monotonic()
    ds = _open_store_for(spec.path, storage_options_for(spec.path))
    var = spec.variable if spec.variable in ds.data_vars else next(iter(ds.data_vars))
    da = ds[var].transpose("time", "lat", "lon")

    cells = store.cells
    li = _axis_index(da["lat"].values, cells.lat.to_numpy(), "lat")
    lj = _axis_index(da["lon"].values, cells.lon.to_numpy(), "lon")
    lat_sl = slice(int(li.min()), int(li.max()) + 1)
    lon_sl = slice(int(lj.min()), int(lj.max()) + 1)
    li_local, lj_local = li - lat_sl.start, lj - lon_sl.start

    start, end = WINDOWS[spec.experiment]
    windowed = da.sel(time=slice(start, end)).isel(lat=lat_sl, lon=lon_sl)
    if time_block is None:
        chunks = da.encoding.get("chunks") or (windowed.sizes["time"],)
        time_block = int(chunks[0])
    pieces, times, nbytes = [], [], 0
    for s in range(0, windowed.sizes["time"], time_block):
        block = normalise_daily_time(windowed.isel(time=slice(s, s + time_block)))
        vals = np.asarray(block.values)
        nbytes += vals.nbytes
        pieces.append(vals[:, li_local, lj_local].astype(np.float32, copy=False))
        times.append(block["time"].values)
    slab = np.concatenate(pieces, axis=0)
    got_days = pd.DatetimeIndex(np.concatenate(times))
    want_days = window_days(spec.experiment)
    if not got_days.equals(want_days):
        extra = got_days.difference(want_days)
        gap = want_days.difference(got_days)
        raise RuntimeError(
            f"{spec.label} {spec.variable}/{spec.experiment}: time axis is not the daily window "
            f"{start}..{end} ({len(got_days)} days; {len(gap)} missing, {len(extra)} unexpected, "
            f"duplicates={got_days.has_duplicates})"
        )

    receipt = {
        "label": spec.label,
        "variable": spec.variable,
        "experiment": spec.experiment,
        "path": spec.path,
        "source_bytes_read": int(nbytes),
        "seconds": round(_time.monotonic() - t0, 2),
        "finite_fraction": float(np.isfinite(slab).mean()) if slab.size else 0.0,
        "slab_sha256": hashlib.sha256(np.ascontiguousarray(slab).tobytes()).hexdigest(),
        "shape": list(slab.shape),
    }
    store.write_run(spec.variable, spec.experiment, spec.label, slab, receipt)
    return receipt


def _gather_one(root: str, spec: RunSpec, time_block: int | None) -> dict[str, Any]:
    return gather_run(spec, LandStore.open(Path(root)), time_block=time_block)


def _catalog_sha256(source: str) -> str:
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=120) as fh:
            data = fh.read()
    else:
        data = Path(source).read_bytes()
    return hashlib.sha256(data).hexdigest()


def _code_sha() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, text=True, capture_output=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _units(spec: RunSpec) -> str | None:
    ds = _open_store_for(spec.path, storage_options_for(spec.path))
    var = spec.variable if spec.variable in ds.data_vars else next(iter(ds.data_vars))
    return ds[var].attrs.get("units")


def gather(
    root: Path,
    cells: pd.DataFrame,
    *,
    catalog_source: str,
    variables: Sequence[str],
    experiments: Sequence[str] = ("historical", "ssp370"),
    workers: int = 8,
    time_block: int | None = None,
) -> dict[str, Any]:
    """Gather every selected run of ``variables`` x ``experiments`` into ``root``.

    Each worker holds one run in memory (see :func:`gather_run`): statewide,
    allow about 13 GB per worker. Resumable: runs with a receipt are skipped. Returns a summary; raises after
    all runs have been tried if any failed, so one bad store does not stop the
    others.
    """
    catalog = ZarrCatalog(catalog_source)
    assert_selection_commutes(catalog, variables, tuple(experiments))
    plan: list[RunSpec] = []
    arrays: list[ArraySpec] = []
    for variable in variables:
        for experiment in experiments:
            runs = selected_runs(catalog, variable, experiment)
            if not runs:
                raise RuntimeError(f"no stores for {variable}/{experiment} in {catalog_source}")
            arrays.append(
                ArraySpec(
                    variable, runs[0].experiment, tuple(r.label for r in runs), _units(runs[0])
                )
            )
            plan.extend(runs)
    store = create_store(
        root,
        cells,
        arrays,
        provenance={
            "catalog_source": catalog_source,
            "catalog_sha256": _catalog_sha256(catalog_source),
            "code_sha": _code_sha(),
            "created_utc": pd.Timestamp.now(tz="UTC").isoformat(),
        },
    )
    todo = [r for r in plan if not store.is_done(r.variable, r.experiment, r.label)]
    log.info(
        "gather: %d runs selected, %d already done, %d to read",
        len(plan),
        len(plan) - len(todo),
        len(todo),
    )

    done, failed = [], []
    if workers <= 1:
        for r in todo:
            try:
                done.append(gather_run(r, store, time_block=time_block))
            except Exception as exc:
                log.error("gather failed: %s %s/%s: %r", r.label, r.variable, r.experiment, exc)
                failed.append((r, repr(exc)))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_gather_one, str(root), r, time_block): r for r in todo}
            for fut in as_completed(futures):
                r = futures[fut]
                try:
                    done.append(fut.result())
                    log.info("gathered %s %s/%s", r.label, r.variable, r.experiment)
                except Exception as exc:
                    log.error("gather failed: %s %s/%s: %r", r.label, r.variable, r.experiment, exc)
                    failed.append((r, repr(exc)))
    summary = {
        "selected": len(plan),
        "skipped_done": len(plan) - len(todo),
        "gathered": len(done),
        "failed": len(failed),
    }
    if failed:
        lines = "\n".join(f"  {r.label} {r.variable}/{r.experiment}: {e}" for r, e in failed)
        raise RuntimeError(f"{len(failed)} run(s) failed; re-run to resume:\n{lines}")
    return summary
