"""Simple disk-backed cache for expensive function calls.

Climate point-extraction calls (Cal-Adapt / climakitae) can take 15 seconds
to two minutes per variable because they resolve an intake-esm catalog and
stream data from S3. Memoising the result keyed on the arguments lets
notebooks and regression tests re-run instantly.

The cache is intentionally opinionated and narrow:

* One cache file per ``(function, arguments)`` pair, so a stale cache entry
  can be removed by deleting a single file.
* Supports xarray Datasets (written as NetCDF), pandas DataFrames
  (written as Parquet), and any pickle-serialisable object (written as
  ``.pkl``). Other types can be added later without changing the decorator.
* No TTL. Cache invalidation is explicit — delete the cache file.
* No compression beyond what NetCDF does natively — hit/miss latency
  dominates.

Usage::

    @disk_cached(cache_dir="data/interim/cal_adapt_cache")
    def fetch_climate_point(lat, lon, variable, scenario):
        ...
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import pickle
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar

log = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


def _stable_hash(payload: tuple[Any, ...]) -> str:
    """Produce a short, stable hex digest for a tuple of arguments.

    Uses ``repr`` to encode arguments because ``pickle`` order is not stable
    across Python versions for some types. Float/int/str/bool/None/tuple
    all round-trip cleanly. Unhashable custom objects should provide a
    ``__repr__`` that captures their identity meaningfully.
    """
    raw = repr(payload).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def _save(obj: Any, path: Path) -> Path:
    """Write ``obj`` to disk, picking a format based on its type."""
    # Lazy imports so a caller that never caches xarray doesn't pay the cost.
    try:
        import xarray as xr
    except ImportError:  # pragma: no cover
        xr = None  # type: ignore[assignment]
    try:
        import pandas as pd
    except ImportError:  # pragma: no cover
        pd = None  # type: ignore[assignment]

    path.parent.mkdir(parents=True, exist_ok=True)

    if xr is not None and isinstance(obj, xr.Dataset):
        full = path.with_suffix(".nc")
        obj.to_netcdf(full)
        return full
    if xr is not None and isinstance(obj, xr.DataArray):
        full = path.with_suffix(".nc")
        # Stash the DataArray's variable name so ``_load`` can reverse the
        # Dataset wrapping. Without this, a cache hit turns a DataArray into
        # a Dataset and breaks downstream code that expects the original type.
        ds = obj.to_dataset(name="cached_dataarray")
        ds.attrs["_cached_as_dataarray"] = "1"
        ds.attrs["_cached_dataarray_name"] = "" if obj.name is None else str(obj.name)
        ds.to_netcdf(full)
        return full
    if pd is not None and isinstance(obj, pd.DataFrame):
        full = path.with_suffix(".parquet")
        obj.to_parquet(full)
        return full
    full = path.with_suffix(".pkl")
    with full.open("wb") as fh:
        pickle.dump(obj, fh, protocol=pickle.HIGHEST_PROTOCOL)
    return full


def _load(path: Path) -> Any:
    """Load an object previously written by :func:`_save`."""
    if path.suffix == ".nc":
        import xarray as xr

        ds = xr.open_dataset(path)
        if ds.attrs.get("_cached_as_dataarray") == "1":
            da = ds["cached_dataarray"]
            name = ds.attrs.get("_cached_dataarray_name", "")
            da.name = name or None
            return da
        return ds
    if path.suffix == ".parquet":
        import pandas as pd

        return pd.read_parquet(path)
    with path.open("rb") as fh:
        return pickle.load(fh)


def _find_existing(stub: Path) -> Path | None:
    """Return any existing cache file sharing the given stem, regardless of
    suffix (``.nc``, ``.parquet``, ``.pkl``)."""
    for suffix in (".nc", ".parquet", ".pkl"):
        candidate = stub.with_suffix(suffix)
        if candidate.exists():
            return candidate
    return None


def disk_cached(
    cache_dir: str | Path,
    *,
    namespace: str | None = None,
) -> Callable[[F], F]:
    """Memoise a function's return value to disk, keyed on its arguments.

    Parameters
    ----------
    cache_dir
        Directory under which cache files are written. Created on first use.
    namespace
        Optional prefix appended to the cache dir so multiple decorators can
        share ``cache_dir`` without colliding. Defaults to the decorated
        function's qualified name.

    Notes
    -----
    The cache key is derived from the function name + normalised arguments.
    Default argument values are included so that `f(x=1)` and `f()` (with
    ``x=1`` as the default) map to the same key.
    """
    cache_root = Path(cache_dir)

    def decorator(func: F) -> F:
        sig = inspect.signature(func)
        ns = namespace or f"{func.__module__}.{func.__qualname__}"
        fn_cache_dir = cache_root / ns.replace(".", "_")

        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                bound = sig.bind(*args, **kwargs)
                bound.apply_defaults()
                key_payload = tuple(sorted(bound.arguments.items()))
            except TypeError:
                # If the signature can't be bound (unusual argument types),
                # fall back to the raw args/kwargs. Still deterministic per call.
                key_payload = (args, tuple(sorted(kwargs.items())))

            key = _stable_hash(key_payload)
            stub = fn_cache_dir / key

            existing = _find_existing(stub)
            if existing is not None:
                log.debug("cache hit: %s -> %s", ns, existing)
                return _load(existing)

            log.debug("cache miss: %s (key=%s)", ns, key)
            result = func(*args, **kwargs)
            written = _save(result, stub)
            log.debug("cache stored: %s", written)
            return result

        return wrapper  # type: ignore[return-value]

    return decorator
