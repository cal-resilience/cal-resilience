"""Unit tests for ``scripts/validate_arch_d_parity.py``.

These tests stub out ``CalAdaptSource.fetch_point`` so no Cal-Adapt
S3 round-trips happen during ``pytest -m "not slow"``. They exercise
the parts that have real logic risk:

* path parsing (legacy hashed-path files must be skipped),
* cache-shape classification (5D pre-D vs 2D post-D),
* deterministic stratified sampling,
* tolerance application (pass / fail / fetch-error),
* JSON report shape.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

# Load the script as a module: ``scripts/`` is not a package.
_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "validate_arch_d_parity.py"
_spec = importlib.util.spec_from_file_location("_validate_arch_d_parity", _SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
validate = importlib.util.module_from_spec(_spec)
sys.modules["_validate_arch_d_parity"] = validate
_spec.loader.exec_module(validate)


# ---------------------------------------------------------------------------
# Cache-fixture helpers
# ---------------------------------------------------------------------------


def _make_post_d_dataarray(
    *,
    start_year: int = 2031,
    end_year: int = 2060,
    base: float = 295.0,
    n_simulations: int = 5,
) -> xr.DataArray:
    """A 2D ``(time, simulation)`` DataArray, the post-D direct_s3 shape."""
    times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    rng = np.random.default_rng(7)
    data = base + rng.standard_normal((len(times), n_simulations)) * 0.5
    return xr.DataArray(
        data,
        coords={
            "time": times,
            "simulation": [f"SIM_{i:02d}" for i in range(n_simulations)],
        },
        dims=("time", "simulation"),
    )


def _make_pre_d_dataarray(
    *,
    start_year: int = 1961,
    end_year: int = 1990,
    base: float = 290.0,
    n_simulations: int = 4,
) -> xr.DataArray:
    """A 5D ``(scenario, simulation, time, lat, lon)`` pre-D shape."""
    times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    rng = np.random.default_rng(11)
    shape = (1, n_simulations, len(times), 2, 2)
    data = base + rng.standard_normal(shape) * 0.5
    return xr.DataArray(
        data,
        coords={
            "scenario": ["historical"],
            "simulation": [f"SIM_{i:02d}" for i in range(n_simulations)],
            "time": times,
            "lat": [37.4, 37.43],
            "lon": [-122.1, -122.07],
        },
        dims=("scenario", "simulation", "time", "lat", "lon"),
    )


def _save_dataarray(da: xr.DataArray, path: Path) -> None:
    """Save in the ``_save_cached_dataarray`` wrapped form."""
    from cal_resilience.data_sources.cal_adapt import _save_cached_dataarray

    path.parent.mkdir(parents=True, exist_ok=True)
    _save_cached_dataarray(da, path)


def _build_cache(tmp_path: Path) -> dict[str, Path]:
    """Build a mini structured cache with two structured + one legacy file."""
    cache = tmp_path / "cal_adapt_cache"

    post_d = (
        cache / "tasmax" / "statistical_daily" / "ssp3-7.0" / "cell_+01200_-03908" / "2031_2060.nc"
    )
    _save_dataarray(_make_post_d_dataarray(), post_d)

    pre_d = (
        cache
        / "tasmin"
        / "statistical_daily"
        / "historical"
        / "cell_+01160_-03830"
        / "1961_1990.nc"
    )
    _save_dataarray(_make_pre_d_dataarray(), pre_d)

    pr_post_d = (
        cache / "pr" / "statistical_daily" / "ssp3-7.0" / "cell_+01067_-03787" / "2070_2099.nc"
    )
    _save_dataarray(
        _make_post_d_dataarray(start_year=2070, end_year=2099, base=2.0e-5),
        pr_post_d,
    )

    legacy_dir = cache / "cal_resilience_data_sources_cal_adapt_CalAdaptSource__locals__fetch"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_file = legacy_dir / "deadbeef.nc"
    _save_dataarray(_make_post_d_dataarray(), legacy_file)

    return {
        "cache": cache,
        "post_d": post_d,
        "pre_d": pre_d,
        "pr_post_d": pr_post_d,
        "legacy": legacy_file,
    }


# ---------------------------------------------------------------------------
# Path parsing
# ---------------------------------------------------------------------------


def test_parse_cache_path_post_d(tmp_path: Path) -> None:
    cache = _build_cache(tmp_path)
    e = validate.parse_cache_path(cache["post_d"], cache["cache"])
    assert e is not None
    assert e.variable == "tasmax"
    assert e.scenario == "ssp3-7.0"
    assert e.downscaling == "statistical"
    assert e.timescale == "daily"
    assert e.cell_i == 1200
    assert e.cell_j == -3908
    assert e.start_year == 2031
    assert e.end_year == 2060
    # Cell-center decoding: cell_i / 32 + 0.5/32
    assert abs(e.lat_center - (1200 + 0.5) / 32) < 1e-9
    assert abs(e.lon_center - (-3908 + 0.5) / 32) < 1e-9


def test_parse_cache_path_skips_legacy(tmp_path: Path) -> None:
    cache = _build_cache(tmp_path)
    assert validate.parse_cache_path(cache["legacy"], cache["cache"]) is None


def test_walk_cache_filters_to_structured(tmp_path: Path) -> None:
    cache = _build_cache(tmp_path)
    entries = validate.walk_cache(cache["cache"])
    paths = {str(e.path) for e in entries}
    assert str(cache["post_d"]) in paths
    assert str(cache["pre_d"]) in paths
    assert str(cache["pr_post_d"]) in paths
    assert str(cache["legacy"]) not in paths
    assert len(entries) == 3


# ---------------------------------------------------------------------------
# Cache-shape classification
# ---------------------------------------------------------------------------


def test_classify_post_d() -> None:
    da = _make_post_d_dataarray()
    assert validate.classify_cache_origin(da) == "post_d_direct_s3"


def test_classify_pre_d() -> None:
    da = _make_pre_d_dataarray()
    assert validate.classify_cache_origin(da) == "pre_d_climakitae"


def test_classify_unknown() -> None:
    da = xr.DataArray(np.zeros((3, 4)), dims=("time", "weird"))
    assert validate.classify_cache_origin(da) == "unknown"


# ---------------------------------------------------------------------------
# Sample selection
# ---------------------------------------------------------------------------


def test_select_sample_deterministic_and_stratified(tmp_path: Path) -> None:
    cache = _build_cache(tmp_path)
    entries = validate.walk_cache(cache["cache"])

    a = validate.select_sample(entries, sample_size=2, seed=42)
    b = validate.select_sample(entries, sample_size=2, seed=42)
    assert [e.path for e in a] == [e.path for e in b]
    assert len(a) == 2
    assert len({e.variable for e in a}) >= 2  # stratified on first pass

    full = validate.select_sample(entries, sample_size=999, seed=42)
    assert len(full) == len(entries)


# ---------------------------------------------------------------------------
# compare_one: pass / fail / error paths
# ---------------------------------------------------------------------------


class _StubSource:
    """Minimal CalAdaptSource stand-in for compare_one."""

    def __init__(self, *, da: xr.DataArray | None, exc: Exception | None = None) -> None:
        self._da = da
        self._exc = exc
        self.calls: list[dict] = []

    def fetch_point(self, **kwargs: object) -> xr.DataArray:
        self.calls.append(kwargs)
        if self._exc is not None:
            raise self._exc
        assert self._da is not None
        return self._da


def test_compare_one_passes_when_within_tolerance(tmp_path: Path) -> None:
    cache = _build_cache(tmp_path)
    entries = validate.walk_cache(cache["cache"])
    entry = next(e for e in entries if e.variable == "tasmax")

    cached_mean = float(
        validate.compute_scalar_mean(
            __import__(
                "cal_resilience.data_sources.cal_adapt", fromlist=["_load_cached_dataarray"]
            )._load_cached_dataarray(entry.path)
        )
    )
    fresh = _make_post_d_dataarray(base=cached_mean)  # by construction, within tolerance
    source = _StubSource(da=fresh)
    result = validate.compare_one(entry, source=source, abs_tol=0.5)

    assert result.error is None
    assert result.passed is True
    assert result.cache_origin == "post_d_direct_s3"
    assert source.calls[0]["variable"] == "tasmax"
    assert source.calls[0]["scenario"] == "ssp3-7.0"
    assert source.calls[0]["start_year"] == 2031
    assert source.calls[0]["end_year"] == 2060


def test_compare_one_fails_outside_tolerance(tmp_path: Path) -> None:
    cache = _build_cache(tmp_path)
    entries = validate.walk_cache(cache["cache"])
    entry = next(e for e in entries if e.variable == "tasmax")

    fresh = _make_post_d_dataarray(base=400.0)  # very far from cached
    source = _StubSource(da=fresh)
    result = validate.compare_one(entry, source=source, abs_tol=0.5)

    assert result.error is None
    assert result.passed is False
    assert result.abs_diff > 0.5


def test_compare_one_records_fetch_error(tmp_path: Path) -> None:
    cache = _build_cache(tmp_path)
    entries = validate.walk_cache(cache["cache"])
    entry = next(e for e in entries if e.variable == "tasmax")

    source = _StubSource(da=None, exc=RuntimeError("S3 timeout"))
    result = validate.compare_one(entry, source=source, abs_tol=0.5)

    assert result.error is not None
    assert "S3 timeout" in result.error
    assert result.passed is False


# ---------------------------------------------------------------------------
# JSON report shape
# ---------------------------------------------------------------------------


def test_summarise_partitions_correctly() -> None:
    def _make(origin: str, var: str, passed: bool, error: str | None = None):
        e = validate.CacheEntry(
            path=Path("dummy.nc"),
            variable=var,
            downscaling="statistical",
            timescale="daily",
            scenario="historical",
            cell_i=0,
            cell_j=0,
            start_year=1961,
            end_year=1990,
        )
        return validate.ComparisonResult(
            entry=e,
            cache_origin=origin,
            cached_dims="time,simulation",
            cached_mean=290.0,
            fresh_mean=290.0 if passed else 295.0,
            abs_diff=0.0 if passed else 5.0,
            abs_tol=0.5,
            passed=passed,
            fetch_seconds=1.0,
            error=error,
        )

    results = [
        _make("post_d_direct_s3", "tasmax", True),
        _make("post_d_direct_s3", "tasmin", False),
        _make("pre_d_climakitae", "wspeed", True),
        _make("post_d_direct_s3", "pr", False, error="boom"),
    ]
    summary = validate.summarise(results)
    assert summary["all"]["count"] == 4
    assert summary["all"]["passed"] == 2
    assert summary["all"]["failed"] == 1
    assert summary["all"]["errors"] == 1
    assert summary["by_origin"]["post_d_direct_s3"]["count"] == 3
    assert summary["by_origin"]["pre_d_climakitae"]["count"] == 1
    assert summary["by_variable"]["tasmax"]["passed"] == 1


def test_write_report_round_trips(tmp_path: Path) -> None:
    cache_root = tmp_path / "cache"
    cache_root.mkdir()
    out = tmp_path / "report.json"

    e = validate.CacheEntry(
        path=cache_root / "x.nc",
        variable="tasmax",
        downscaling="statistical",
        timescale="daily",
        scenario="ssp3-7.0",
        cell_i=1200,
        cell_j=-3908,
        start_year=2031,
        end_year=2060,
    )
    r = validate.ComparisonResult(
        entry=e,
        cache_origin="post_d_direct_s3",
        cached_dims="time,simulation",
        cached_mean=295.0,
        fresh_mean=295.05,
        abs_diff=0.05,
        abs_tol=0.5,
        passed=True,
        fetch_seconds=80.0,
    )
    validate.write_report(
        report_path=out,
        results=[r],
        cache_root=cache_root,
        sample_size=1,
        seed=42,
        elapsed_seconds=80.0,
        cache_total_entries=1,
    )
    payload = json.loads(out.read_text())
    assert payload["version"] == 1
    assert payload["sample_size_actual"] == 1
    assert payload["seed"] == 42
    assert payload["summary"]["all"]["passed"] == 1
    assert payload["results"][0]["variable"] == "tasmax"
    assert payload["results"][0]["passed"] is True


# ---------------------------------------------------------------------------
# Dry-run main() smoke test
# ---------------------------------------------------------------------------


def test_main_dry_run_returns_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache = _build_cache(tmp_path)
    rc = validate.main(
        [
            "--cache-dir",
            str(cache["cache"]),
            "--report",
            str(tmp_path / "out.json"),
            "--sample",
            "2",
            "--seed",
            "1",
            "--dry-run",
        ]
    )
    assert rc == 0
    # Dry-run never writes the report:
    assert not (tmp_path / "out.json").exists()


def test_main_no_cache_returns_two(tmp_path: Path) -> None:
    rc = validate.main(
        [
            "--cache-dir",
            str(tmp_path / "does_not_exist"),
            "--report",
            str(tmp_path / "out.json"),
            "--sample",
            "1",
            "--dry-run",
        ]
    )
    assert rc == 2
