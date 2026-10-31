"""Unit tests for ``cal_resilience.weather_library._types`` Pydantic models.

These cover request / result validation, the frozen-immutability
contract, and the JSON round-trip used for the
``comparison_metadata.csv`` artefact.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from cal_resilience.weather_library._types import (
    EPWGenerationRequest,
    EPWGenerationResult,
)


def _make_request(**overrides: object) -> EPWGenerationRequest:
    defaults: dict[str, object] = {
        "zone_id": 3,
        "horizon_label": "baseline",
        "period_start": 1961,
        "period_end": 1990,
        "scenario": None,
        "output_path": Path("/tmp/test.epw"),
        "ensemble_aggregation": "median",
    }
    defaults.update(overrides)
    return EPWGenerationRequest(**defaults)


# ---------------------------------------------------------------------------
# EPWGenerationRequest
# ---------------------------------------------------------------------------


def test_request_baseline_construction() -> None:
    r = _make_request()
    assert r.zone_id == 3
    assert r.horizon_label == "baseline"
    assert r.scenario is None
    assert r.ensemble_aggregation == "median"


def test_request_future_horizon_with_scenario() -> None:
    r = _make_request(
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario="ssp3-7.0",
    )
    assert r.scenario == "ssp3-7.0"
    assert r.horizon_label == "mid_century"


def test_request_is_frozen() -> None:
    r = _make_request()
    with pytest.raises(ValidationError):
        r.zone_id = 9  # type: ignore[misc]


@pytest.mark.parametrize("bad_zone", [0, 17, -1, 100])
def test_request_zone_id_out_of_range(bad_zone: int) -> None:
    with pytest.raises(ValidationError):
        _make_request(zone_id=bad_zone)


@pytest.mark.parametrize("bad_year", [1949, 2101, 1900, 2200])
def test_request_period_out_of_range(bad_year: int) -> None:
    with pytest.raises(ValidationError):
        _make_request(period_start=bad_year)


@pytest.mark.parametrize("bad_label", ["far_future", "historical", "near_term", ""])
def test_request_unknown_horizon_label_rejected(bad_label: str) -> None:
    with pytest.raises(ValidationError):
        _make_request(horizon_label=bad_label)


@pytest.mark.parametrize(
    "method",
    ["median", "mean", "per_simulation"],
)
def test_request_accepts_all_ensemble_aggregations(method: str) -> None:
    assert _make_request(ensemble_aggregation=method).ensemble_aggregation == method


def test_request_unknown_ensemble_aggregation_rejected() -> None:
    with pytest.raises(ValidationError):
        _make_request(ensemble_aggregation="weighted")


def test_request_round_trips_to_json() -> None:
    r = _make_request(
        scenario="ssp3-7.0", horizon_label="end_century", period_start=2070, period_end=2099
    )
    data = r.model_dump_json()
    r2 = EPWGenerationRequest.model_validate_json(data)
    assert r2 == r


# ---------------------------------------------------------------------------
# EPWGenerationResult
# ---------------------------------------------------------------------------


def _make_result(**overrides: object) -> EPWGenerationResult:
    request = _make_request()
    defaults: dict[str, object] = {
        "request": request,
        "output_path": request.output_path,
        "simulations_used": ("WRF_EC-Earth3_r1i1p1f1", "WRF_TaiESM1_r1i1p1f1"),
        "ensemble_aggregation": "median",
        "climakitae_version": "1.5.2",
        "cal_resilience_version": "0.1.0",
        "generated_at": "2026-05-01T18:00:00Z",
        "wall_clock_seconds": 287.5,
        "file_size_bytes": 1_500_000,
    }
    defaults.update(overrides)
    return EPWGenerationResult(**defaults)


def test_result_construction() -> None:
    r = _make_result()
    assert r.request.zone_id == 3
    assert r.simulations_used == ("WRF_EC-Earth3_r1i1p1f1", "WRF_TaiESM1_r1i1p1f1")
    assert r.wall_clock_seconds == 287.5
    assert r.file_size_bytes == 1_500_000


def test_result_is_frozen() -> None:
    r = _make_result()
    with pytest.raises(ValidationError):
        r.file_size_bytes = 0  # type: ignore[misc]


def test_result_negative_wall_clock_rejected() -> None:
    with pytest.raises(ValidationError):
        _make_result(wall_clock_seconds=-1.0)


def test_result_negative_file_size_rejected() -> None:
    with pytest.raises(ValidationError):
        _make_result(file_size_bytes=-100)


def test_result_round_trips_to_json() -> None:
    r = _make_result()
    data = r.model_dump_json()
    r2 = EPWGenerationResult.model_validate_json(data)
    assert r2 == r
