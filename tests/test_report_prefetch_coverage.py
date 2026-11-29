"""Tests for scripts/report_prefetch_coverage.py.

Deterministic and offline: builds a synthetic status file plus a fake
cache tree in tmp_path and exercises the classification logic. No S3,
no live cache, negligible CPU — safe to run alongside an in-flight
prefetch.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib

import pytest

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SCRIPT = _REPO_ROOT / "scripts" / "report_prefetch_coverage.py"


def _load_report_module():
    spec = importlib.util.spec_from_file_location("_report_prefetch_coverage", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rep = _load_report_module()
from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell  # noqa: E402


def _touch_specs_on_disk(cache_dir: pathlib.Path, lat: float, lon: float, specs) -> None:
    """Create empty .nc files for each spec, mirroring the cache layout."""
    cell_i, cell_j = snap_to_loca2_cell(lat, lon)
    for _label, variable, scenario, start, end in specs:
        rel = rep._pf._cache_path_for_spec(
            variable, scenario, start, end, cell_i, cell_j
        ).relative_to(rep._pf.CACHE_DIR)
        path = cache_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")


def _status_keys(specs) -> list[str]:
    return [rep._pf._spec_status_key(*s) for s in specs]


def _write_status(path: pathlib.Path, facilities: dict) -> None:
    path.write_text(json.dumps({"updated_at": "2026-05-30T00:00:00", "facilities": facilities}))


def _expected_drought_key_count() -> int:
    """Derive the count rather than hardcode it.

    This was `18` -- 3 variables x 3 horizons, plus 3 variables x 3 extended
    SPEI calibration ranges. Adding the ASCE Penman-Monteith inputs to the
    drought variable set (#248) made it 30, and three tests failed on a number
    that carried no meaning at the point of assertion.

    Deriving it means the next variable added fails only the tests that are
    genuinely about counts, and this file keeps testing what it is for: that
    the extended ranges appear and that keys are unique.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_pf", pathlib.Path(__file__).resolve().parents[1] / "scripts" / "prefetch_cal_adapt.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # Fully derived: the extended SPEI ranges now cover EVERY drought variable,
    # not a hardcoded pr/tasmin/tasmax triple. An earlier version of this helper
    # still assumed three, which is the same class of stale constant it was
    # written to remove.
    n_vars = len(mod.HAZARD_VARIABLES["drought"])
    n_standard_horizons = 3
    n_extended_ranges = 3  # 1961-2014 historical, 2015-2060, 2015-2099
    return n_vars * (n_standard_horizons + n_extended_ranges)


def test_resolve_specs_drought_covers_every_variable_and_range():
    specs = rep._resolve_specs(["drought"])
    keys = _status_keys(specs)
    expected = _expected_drought_key_count()
    assert len(keys) == expected
    assert len(set(keys)) == expected, "status keys must be unique"
    # the extended SPEI calibration ranges are present
    assert any(k.startswith("drought_hist_1961_2014|pr|") for k in keys)
    assert any(k.startswith("drought_future_2015_2099|tasmin|") for k in keys)


def test_complete_facility(tmp_path):
    cache = tmp_path / "cache"
    specs = rep._resolve_specs(["drought"])
    lat, lon = 37.7998182, -122.2630036
    _touch_specs_on_disk(cache, lat, lon, specs)
    status = tmp_path / "status.json"
    _write_status(
        status,
        {
            "SITE-09": {
                "bldg_id": "SITE-09",
                "bldg_name": "Test",
                "latitude": lat,
                "longitude": lon,
                "fetched": _status_keys(specs),
            }
        },
    )
    report = rep.build_report(status, cache, ["drought"])
    assert report["counts"] == {"COMPLETE": 1}
    assert report["remaining"] == []


def test_partial_facility(tmp_path):
    cache = tmp_path / "cache"
    specs = rep._resolve_specs(["drought"])
    half = specs[:6]
    lat, lon = 37.7998182, -122.2630036
    _touch_specs_on_disk(cache, lat, lon, half)
    status = tmp_path / "status.json"
    _write_status(
        status,
        {
            "SITE-09": {
                "bldg_id": "SITE-09",
                "bldg_name": "Test",
                "latitude": lat,
                "longitude": lon,
                "fetched": _status_keys(half),
            }
        },
    )
    report = rep.build_report(status, cache, ["drought"])
    assert report["counts"] == {"PARTIAL": 1}
    (row,) = report["remaining"]
    assert row["n_status_keys"] == 6
    assert row["n_expected_keys"] == _expected_drought_key_count()


def test_missing_facility(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    status = tmp_path / "status.json"
    _write_status(
        status,
        {
            "SITE-09": {
                "bldg_id": "SITE-09",
                "bldg_name": "Test",
                "latitude": 37.7998182,
                "longitude": -122.2630036,
                "fetched": [],
            }
        },
    )
    report = rep.build_report(status, cache, ["drought"])
    assert report["counts"] == {"MISSING": 1}


def test_status_only_when_disk_missing(tmp_path):
    """Status claims all keys but no .nc on disk -> STATUS_ONLY.

    This is the 2026-05-05 wipe-without-status-clear failure mode that
    _already_complete in the prefetcher guards against.
    """
    cache = tmp_path / "cache"
    cache.mkdir()  # exists but empty
    specs = rep._resolve_specs(["drought"])
    status = tmp_path / "status.json"
    _write_status(
        status,
        {
            "SITE-09": {
                "bldg_id": "SITE-09",
                "bldg_name": "Test",
                "latitude": 37.7998182,
                "longitude": -122.2630036,
                "fetched": _status_keys(specs),
            }
        },
    )
    report = rep.build_report(status, cache, ["drought"])
    assert report["counts"] == {"STATUS_ONLY": 1}
    (row,) = report["remaining"]
    assert row["n_disk_missing"] == _expected_drought_key_count()


def test_missing_status_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        rep.build_report(tmp_path / "nope.json", tmp_path, ["drought"])
