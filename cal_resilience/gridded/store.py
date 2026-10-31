"""The local land-cell store (proposal 0012 PR 3, plan §3.2).

Layout under ``root``::

    manifest.json                     what was gathered: catalog sha256, code SHA,
                                      cell-table sha256, windows, runs per array
    cells.parquet                     cell_idx, cell_i, cell_j, lat, lon, tile
    {variable}/{experiment}.zarr      data[run, time, cell], float32, NaN fill
    _done/{variable}/{experiment}/{run}.json   one receipt per gathered run

- **Each array holds only the selected runs** (:mod:`.runs`), in catalog order.
  The run labels, the time window and the units are in the array's attributes.
- **Time is the full, daily, gap-free window** of the experiment
  (:data:`WINDOWS`). Horizons are slices of it.
- **Cells are the land cells of the tract geography** (``cells.parquet`` from
  PR 1), ordered by 8 x 16-cell tiles, then ``(cell_i, cell_j)``. A 128-cell
  chunk is then a compact patch (about 28 x 45 km), and a county touches few
  chunks.
- **Chunks are ``(1, T, 128)``**: one run, every day, 128 cells. That is the
  unit the engine reads, and the unit a gather worker writes, so two workers
  never write the same chunk.
- **Compression is lossless:** blosc zstd level 3 with byte shuffle. No 16-bit
  packing; that would be a methods decision.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr

#: The continuous window gathered per experiment (catalog experiment ids).
WINDOWS: dict[str, tuple[str, str]] = {
    "historical": ("1961-01-01", "2014-12-31"),
    "ssp370": ("2015-01-01", "2099-12-31"),
}
CELL_CHUNK = 128
TILE_ROWS, TILE_COLS = 8, 16
LOCA2_N = 32  # cells per degree


def window_days(experiment: str) -> pd.DatetimeIndex:
    start, end = WINDOWS[experiment]
    return pd.date_range(start, end, freq="D")


def order_cells(cells: pd.DataFrame) -> pd.DataFrame:
    """The store's cell order: by 8 x 16-cell tile, then ``(cell_i, cell_j)``.

    Adds ``cell_idx`` (the position in the store), ``lat``/``lon`` (cell
    centres) and ``tile``.
    """
    c = cells[["cell_i", "cell_j"]].astype("int64").drop_duplicates().copy()
    i0, j0 = c.cell_i.min(), c.cell_j.min()
    c["tile_r"] = (c.cell_i - i0) // TILE_ROWS
    c["tile_c"] = (c.cell_j - j0) // TILE_COLS
    c = c.sort_values(["tile_r", "tile_c", "cell_i", "cell_j"]).reset_index(drop=True)
    c["tile"] = c.tile_r.astype(str) + "_" + c.tile_c.astype(str)
    c["lat"] = (c.cell_i + 0.5) / LOCA2_N
    c["lon"] = (c.cell_j + 0.5) / LOCA2_N
    c.insert(0, "cell_idx", np.arange(len(c), dtype=np.int32))
    return c.drop(columns=["tile_r", "tile_c"])


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _atomic_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


@dataclass(frozen=True)
class ArraySpec:
    """One ``{variable}/{experiment}`` array: its runs and units."""

    variable: str
    experiment: str
    runs: tuple[str, ...]
    units: str | None = None


def create_store(
    root: Path,
    cells: pd.DataFrame,
    arrays: Sequence[ArraySpec],
    *,
    provenance: dict[str, Any] | None = None,
) -> LandStore:
    """Create (or re-open, if it matches) a store for ``cells`` and ``arrays``.

    Re-creating over an existing store with different cells or runs is refused,
    so a resumed gather cannot write into a store laid out for something else.
    """
    import zarr
    from zarr.codecs import BloscCodec, BloscShuffle

    root = Path(root)
    ordered = order_cells(cells)
    cells_path = root / "cells.parquet"
    if (root / "manifest.json").exists():
        store = LandStore.open(root)
        existing = {
            (a["variable"], a["experiment"]): tuple(a["runs"]) for a in store.manifest["arrays"]
        }
        wanted = {(a.variable, a.experiment): a.runs for a in arrays}
        same_cells = store.cells[["cell_i", "cell_j"]].equals(ordered[["cell_i", "cell_j"]])
        if not same_cells or existing != wanted:
            raise RuntimeError(f"{root} holds a store with different cells or runs; use a new root")
        return store

    root.mkdir(parents=True, exist_ok=True)
    ordered.to_parquet(cells_path, index=False)
    compressor = BloscCodec(cname="zstd", clevel=3, shuffle=BloscShuffle.shuffle)
    for a in arrays:
        days = window_days(a.experiment)
        arr = zarr.create_array(
            store=str(root / a.variable / f"{a.experiment}.zarr"),
            shape=(len(a.runs), len(days), len(ordered)),
            chunks=(1, len(days), CELL_CHUNK),
            dtype="float32",
            fill_value=float("nan"),
            compressors=compressor,
            overwrite=True,
        )
        arr.attrs.update(
            {
                "variable": a.variable,
                "experiment": a.experiment,
                "runs": list(a.runs),
                "time_start": str(days[0].date()),
                "time_end": str(days[-1].date()),
                "units": a.units,
                "dims": ["run", "time", "cell"],
            }
        )
    manifest = {
        "format": "cal-resilience land-cell store v1",
        "cells": {"n": len(ordered), "sha256": _sha256_file(cells_path)},
        "cell_chunk": CELL_CHUNK,
        "windows": {a.experiment: list(WINDOWS[a.experiment]) for a in arrays},
        "arrays": [
            {
                "variable": a.variable,
                "experiment": a.experiment,
                "runs": list(a.runs),
                "units": a.units,
            }
            for a in arrays
        ],
        **(provenance or {}),
    }
    _atomic_json(root / "manifest.json", manifest)
    return LandStore.open(root)


class LandStore:
    """Read and write access to a land-cell store."""

    def __init__(self, root: Path, manifest: dict, cells: pd.DataFrame) -> None:
        self.root, self.manifest, self.cells = root, manifest, cells
        self._index = {
            (int(i), int(j)): int(k)
            for k, i, j in zip(cells.cell_idx, cells.cell_i, cells.cell_j, strict=True)
        }

    @classmethod
    def open(cls, root: Path) -> LandStore:
        root = Path(root)
        manifest = json.loads((root / "manifest.json").read_text())
        return cls(root, manifest, pd.read_parquet(root / "cells.parquet"))

    # ---- layout ------------------------------------------------------- #
    def array(self, variable: str, experiment: str, mode: str = "r"):
        import zarr

        return zarr.open_array(str(self.root / variable / f"{experiment}.zarr"), mode=mode)

    def runs(self, variable: str, experiment: str) -> list[str]:
        return list(self.array(variable, experiment).attrs["runs"])

    def cell_idx(self, cell_i: int, cell_j: int) -> int | None:
        return self._index.get((int(cell_i), int(cell_j)))

    # ---- receipts ----------------------------------------------------- #
    def receipt_path(self, variable: str, experiment: str, run: str) -> Path:
        return self.root / "_done" / variable / experiment / f"{run}.json"

    def is_done(self, variable: str, experiment: str, run: str) -> bool:
        return self.receipt_path(variable, experiment, run).exists()

    def write_run(
        self, variable: str, experiment: str, run: str, slab: np.ndarray, receipt: dict
    ) -> None:
        """Write one run's ``(time, cell)`` slab, then its receipt (last, atomically).

        A run interrupted mid-write has no receipt, so a resumed gather simply
        rewrites it.
        """
        arr = self.array(variable, experiment, mode="r+")
        k = arr.attrs["runs"].index(run)
        if slab.shape != arr.shape[1:]:
            raise ValueError(
                f"slab {slab.shape} does not fit {variable}/{experiment} {arr.shape[1:]}"
            )
        arr[k, :, :] = slab.astype(np.float32, copy=False)
        _atomic_json(self.receipt_path(variable, experiment, run), receipt)

    # ---- reads -------------------------------------------------------- #
    def read(
        self,
        variable: str,
        experiment: str,
        cells: np.ndarray | Sequence[int],
        *,
        time: slice | None = None,
        runs: Sequence[str] | None = None,
    ) -> xr.DataArray:
        """``[time, simulation, cell]`` float32 for store cell indices ``cells``.

        ``time`` is a label slice (``slice("1961-01-01", "1990-12-31")``);
        ``runs`` a subset of run labels. Units are carried in ``attrs``.
        """
        arr = self.array(variable, experiment)
        all_runs = list(arr.attrs["runs"])
        days = pd.date_range(arr.attrs["time_start"], arr.attrs["time_end"], freq="D")
        t_sel = np.arange(len(days)) if time is None else days.slice_indexer(time.start, time.stop)
        run_idx = list(range(len(all_runs))) if runs is None else [all_runs.index(r) for r in runs]
        cells = np.asarray(cells, dtype=np.int64)
        # oindex: orthogonal selection (runs list x time slice x cell list).
        data = arr.oindex[run_idx, t_sel, cells]
        da = xr.DataArray(
            np.moveaxis(data, 0, 1),
            dims=["time", "simulation", "cell"],
            coords={
                "time": days[t_sel],
                "simulation": [all_runs[i] for i in run_idx],
                "cell": cells.astype(np.int32),
            },
        )
        # The same attributes the facility path's fetch returns.
        da.attrs["long_name"] = arr.attrs["variable"]
        if arr.attrs.get("units"):
            da.attrs["units"] = arr.attrs["units"]
        return da

    def has_data(self, variable: str = "tasmax", experiment: str = "historical") -> np.ndarray:
        """Per cell: any finite value in 1961-1990, the facility path's
        ``has_grid_data`` rule (``off_grid_facilities.md``)."""
        idx = self.cells.cell_idx.to_numpy()
        out = np.zeros(len(idx), dtype=bool)
        step = CELL_CHUNK * 8  # bounded memory: ~1.5 GB per block statewide
        for start in range(0, len(idx), step):
            block = idx[start : start + step]
            da = self.read(variable, experiment, block, time=slice("1961-01-01", "1990-12-31"))
            out[start : start + len(block)] = np.isfinite(da.values).any(axis=(0, 1))
        return out
