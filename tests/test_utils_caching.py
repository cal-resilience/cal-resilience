"""Unit tests for :mod:`cal_resilience.utils.caching`."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.utils.caching import disk_cached


def test_cache_returns_memoised_value(tmp_path: Path) -> None:
    calls = {"n": 0}

    @disk_cached(cache_dir=tmp_path)
    def expensive(x: int, y: int = 10) -> int:
        calls["n"] += 1
        return x * y

    assert expensive(3) == 30
    assert expensive(3) == 30  # second call served from cache
    assert calls["n"] == 1


def test_cache_distinguishes_different_arguments(tmp_path: Path) -> None:
    calls = {"n": 0}

    @disk_cached(cache_dir=tmp_path)
    def expensive(x: int) -> int:
        calls["n"] += 1
        return x * 2

    expensive(1)
    expensive(2)
    assert calls["n"] == 2
    expensive(1)  # same as first call
    assert calls["n"] == 2


def test_cache_default_args_match_explicit(tmp_path: Path) -> None:
    calls = {"n": 0}

    @disk_cached(cache_dir=tmp_path)
    def f(x: int, y: int = 5) -> int:
        calls["n"] += 1
        return x + y

    f(1)
    f(1, y=5)
    # Both calls should hit the same cache entry thanks to apply_defaults().
    assert calls["n"] == 1


def test_cache_roundtrips_dataframe(tmp_path: Path) -> None:
    @disk_cached(cache_dir=tmp_path)
    def make_df(n: int) -> pd.DataFrame:
        return pd.DataFrame({"x": range(n), "y": [v * 2 for v in range(n)]})

    original = make_df(5)
    reloaded = make_df(5)
    pd.testing.assert_frame_equal(original.reset_index(drop=True), reloaded.reset_index(drop=True))


def test_cache_roundtrips_xarray_dataset(tmp_path: Path) -> None:
    @disk_cached(cache_dir=tmp_path)
    def make_ds(n: int) -> xr.Dataset:
        data = np.arange(n, dtype="float64")
        return xr.Dataset({"tasmax": ("time", data)}, coords={"time": np.arange(n)})

    original = make_ds(4)
    reloaded = make_ds(4)
    xr.testing.assert_identical(original, reloaded)


def test_cache_roundtrips_xarray_dataarray(tmp_path: Path) -> None:
    """A cached DataArray must come back as a DataArray, not a Dataset.

    Cal-Adapt / climakitae returns DataArrays; the hazard code relies on
    receiving the same type on cache hits.
    """

    @disk_cached(cache_dir=tmp_path)
    def make_da(n: int) -> xr.DataArray:
        return xr.DataArray(
            np.arange(n, dtype="float64"),
            dims=["time"],
            coords={"time": np.arange(n)},
            name="tasmax",
            attrs={"units": "K"},
        )

    original = make_da(4)
    reloaded = make_da(4)
    assert isinstance(reloaded, xr.DataArray)
    assert reloaded.name == original.name
    np.testing.assert_array_equal(reloaded.values, original.values)


def test_cache_writes_file_under_cache_dir(tmp_path: Path) -> None:
    @disk_cached(cache_dir=tmp_path, namespace="myns")
    def f(x: int) -> int:
        return x + 1

    f(7)
    # Exactly one cache file was written somewhere under the cache dir
    files = list(tmp_path.rglob("*"))
    data_files = [p for p in files if p.is_file()]
    assert len(data_files) == 1


def test_deleting_cache_file_forces_recomputation(tmp_path: Path) -> None:
    calls = {"n": 0}

    @disk_cached(cache_dir=tmp_path)
    def f(x: int) -> int:
        calls["n"] += 1
        return x + 1

    f(1)
    assert calls["n"] == 1

    # Delete any cached file
    for p in tmp_path.rglob("*"):
        if p.is_file():
            p.unlink()

    f(1)
    assert calls["n"] == 2


@pytest.mark.parametrize("value", [42, 3.14, "hello", None, (1, 2, 3)])
def test_cache_roundtrips_scalar_types(tmp_path: Path, value: object) -> None:
    @disk_cached(cache_dir=tmp_path)
    def identity(v: object) -> object:
        return v

    assert identity(value) == value
    assert identity(value) == value
