"""A land store from the facility cell cache, and the facility interface over a store.

Two uses (proposal 0012 PR 3):

- **Local development without S3.** :func:`build_store_from_cell_cache` fills
  a store from ``data/interim/cal_adapt_cache``, the per-cell NetCDFs the
  facility pipeline wrote. The cache holds horizon windows only (1961-1990,
  2031-2060, 2070-2099, plus whatever else was fetched), so the rest of each
  experiment's window stays NaN.
- **Parity.** :class:`StoreBackedCalAdaptSource` answers ``fetch_point_cached``
  and ``has_grid_data`` from a store, so the facility hazards can be run over
  gathered data unchanged and compared with their cached-data results.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr

from cal_resilience.data_sources._cal_adapt_zarr import translate_experiment_id
from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell
from cal_resilience.gridded.store import (
    ArraySpec,
    LandStore,
    create_store,
    order_cells,
    window_days,
)
from cal_resilience.hazards._ensemble import select_gcm_labels

#: Facility scenario id -> the cache's directory name for it.
CACHE_SCENARIO_DIR = {"historical": "historical", "ssp370": "ssp3-7.0"}


def _cache_files(cache_dir: Path, variable: str, experiment: str, cell_i: int, cell_j: int):
    d = (
        Path(cache_dir)
        / variable
        / "statistical_daily"
        / CACHE_SCENARIO_DIR[experiment]
        / f"cell_{cell_i:+06d}_{cell_j:+06d}"
    )
    return sorted(d.glob("*.nc")) if d.exists() else []


def build_store_from_cell_cache(
    cache_dir: Path,
    cells: pd.DataFrame,
    root: Path,
    *,
    variables: Sequence[str],
    experiments: Sequence[str] = ("historical", "ssp370"),
) -> LandStore:
    """Fill a store from the facility cell cache, for ``cells`` that are cached.

    Runs are the cache's labels after the facility selection rule. Every
    cached window of a cell is placed at its dates; a value cached in two
    overlapping windows must agree, or the build stops.
    """
    from cal_resilience.data_sources.cal_adapt import _load_cached_dataarray

    ordered = order_cells(cells)
    arrays, slabs = [], {}
    for variable in variables:
        for experiment in experiments:
            exp = translate_experiment_id(experiment)
            days = window_days(exp)
            runs: list[str] | None = None
            units = None
            slab = np.full((len(days), len(ordered)), np.nan, dtype=np.float32)
            per_run: dict[str, np.ndarray] = {}
            for k, (ci, cj) in enumerate(zip(ordered.cell_i, ordered.cell_j, strict=True)):
                for f in _cache_files(cache_dir, variable, exp, int(ci), int(cj)):
                    da = _load_cached_dataarray(f).load()
                    labels = [str(x) for x in da["simulation"].values]
                    sel = [labels[i] for i in select_gcm_labels(labels)]
                    runs = runs or sel
                    units = units or da.attrs.get("units")
                    da = da.sel(simulation=[r for r in runs if r in sel])
                    pos = days.get_indexer(pd.DatetimeIndex(da["time"].values))
                    ok = pos >= 0
                    for r in da["simulation"].values:
                        col = per_run.setdefault(str(r), np.full_like(slab, np.nan))
                        new = da.sel(simulation=r).values[ok].astype(np.float32)
                        old = col[pos[ok], k]
                        clash = np.isfinite(old) & ~((old == new) | (np.isnan(old) & np.isnan(new)))
                        if clash.any():
                            raise RuntimeError(f"{f}: overlapping cache windows disagree for {r}")
                        col[pos[ok], k] = new
            if runs is None:
                continue
            arrays.append(ArraySpec(variable, exp, tuple(runs), units))
            slabs[(variable, exp)] = {r: per_run.get(r, slab) for r in runs}
    store = create_store(
        root, ordered[["cell_i", "cell_j"]], arrays, provenance={"built_from": str(cache_dir)}
    )
    for (variable, exp), by_run in slabs.items():
        for run, s in by_run.items():
            store.write_run(variable, exp, run, s, {"label": run, "source": "cell cache"})
    return store


class StoreBackedCalAdaptSource:
    """The facility ``cal_adapt`` source interface, answered from a land store.

    Returns the store's (already selected) runs as ``(time, simulation)``
    float32 with the cache's attributes. The facility hazards select runs
    again, which is a no-op on selected runs, so their results are those of
    the cached path for the same data.
    """

    name = "cal_adapt"
    source_metadata_key = "cal_adapt_analytics_engine"

    def __init__(self, store: LandStore) -> None:
        self._store = store

    def is_available(self) -> bool:
        return True

    def is_offline_ready(self) -> bool:
        return True

    def describe(self) -> dict[str, Any]:
        return {
            "source_metadata_key": self.source_metadata_key,
            "land_store": str(self._store.root),
        }

    def _cell(self, lat: float, lon: float) -> int:
        k = self._store.cell_idx(*snap_to_loca2_cell(lat, lon))
        if k is None:
            raise KeyError(f"({lat}, {lon}) is outside the land store")
        return k

    def fetch_point_cached(
        self,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        *,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> xr.DataArray:
        da = self._store.read(
            variable,
            translate_experiment_id(scenario),
            [self._cell(lat, lon)],
            time=slice(f"{start_year}-01-01", f"{end_year}-12-31"),
        )
        return da.isel(cell=0, drop=True)

    fetch_point = fetch_point_cached

    def has_grid_data(
        self,
        lat: float,
        lon: float,
        *,
        scenario: str,
        start_year: int,
        end_year: int,
        variable: str = "tasmax",
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> bool:
        da = self.fetch_point_cached(variable, lat, lon, scenario, start_year, end_year)
        return bool(np.isfinite(da.values).any())
