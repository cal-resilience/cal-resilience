"""Tests for step 7: Slate C bridge-scenario requests.

Pins the request-manifest shape per proposal 0003 v2 Decision 5
(Slate C of 6 cities x {SSP2-4.5, SSP5-8.5} x mid-century = 12
bridges) and the fail-fast guard that prevents pipeline.run() from
silently using the WRF-anchored TMY generator for bridges.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from cal_resilience.weather_library import (
    EPWGenerationRequest,
    default_v0_1_requests,
)
from cal_resilience.weather_library.pipeline import (
    _BRIDGE_HORIZONS,
    _SLATE_C_BRIDGE_CITIES,
    _subdir_for_scenario,
    _validate_request_scenario_supported,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


def test_slate_c_cities_are_six_per_decision_5() -> None:
    """Proposal 0003 v2 Decision 5 names exactly 6 Slate C cities."""
    assert len(_SLATE_C_BRIDGE_CITIES) == 6
    expected = {
        (1, "Eureka"),
        (3, "San Francisco"),
        (9, "LA Civic Center"),
        (12, "Sacramento"),
        (15, "Brawley"),
        (16, "Bishop"),
    }
    assert set(_SLATE_C_BRIDGE_CITIES) == expected


def test_bridge_horizons_are_mid_century_only() -> None:
    """Bridges land at mid-century only per Decision 5."""
    assert len(_BRIDGE_HORIZONS) == 2
    horizons = {h[0] for h in _BRIDGE_HORIZONS}
    assert horizons == {"mid_century"}
    scenarios = {h[3] for h in _BRIDGE_HORIZONS}
    assert scenarios == {"ssp2-4.5", "ssp5-8.5"}


# ---------------------------------------------------------------------------
# _subdir_for_scenario
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        (None, "baseline"),
        ("ssp3-7.0", "ssp370"),
        ("ssp2-4.5", "ssp245"),
        ("ssp5-8.5", "ssp585"),
        ("ssp1-2.6", "ssp126"),  # forward-compat: other SSPs map cleanly
    ],
)
def test_subdir_for_scenario(scenario: str | None, expected: str) -> None:
    assert _subdir_for_scenario(scenario) == expected


# ---------------------------------------------------------------------------
# default_v0_1_requests bridge handling
# ---------------------------------------------------------------------------


def test_request_manifest_total_is_207(tmp_path: Path) -> None:
    """65 primary cities x 3 horizons + 6 Slate C bridges x 2 scenarios = 207."""
    requests = default_v0_1_requests(tmp_path)
    assert len(requests) == 207


def test_request_manifest_bridge_count_is_twelve(tmp_path: Path) -> None:
    """12 bridge requests, all at mid-century, split evenly between the
    two bridge scenarios."""
    requests = default_v0_1_requests(tmp_path)
    bridges = [r for r in requests if r.scenario in ("ssp2-4.5", "ssp5-8.5")]
    assert len(bridges) == 12
    by_scenario = Counter(r.scenario for r in bridges)
    assert by_scenario["ssp2-4.5"] == 6
    assert by_scenario["ssp5-8.5"] == 6
    assert {r.horizon_label for r in bridges} == {"mid_century"}


def test_request_manifest_bridges_cover_all_slate_c_cities(tmp_path: Path) -> None:
    """Every Slate C city has exactly 2 bridge requests."""
    requests = default_v0_1_requests(tmp_path)
    bridges = [r for r in requests if r.scenario in ("ssp2-4.5", "ssp5-8.5")]
    by_zone = Counter(r.zone_id for r in bridges)
    expected_zones = {z for z, _ in _SLATE_C_BRIDGE_CITIES}
    assert set(by_zone.keys()) == expected_zones
    for z, n in by_zone.items():
        assert n == 2, f"CZ {z} has {n} bridge requests; expected 2 (SSP2-4.5 + SSP5-8.5)"


def test_request_manifest_bridges_route_to_correct_subdirs(tmp_path: Path) -> None:
    requests = default_v0_1_requests(tmp_path)
    bridges = [r for r in requests if r.scenario in ("ssp2-4.5", "ssp5-8.5")]
    for r in bridges:
        expected_sub = "ssp245" if r.scenario == "ssp2-4.5" else "ssp585"
        assert r.output_path.parent == tmp_path / expected_sub


def test_request_manifest_primary_set_unchanged(tmp_path: Path) -> None:
    """The primary 195 requests still cover 65 cities x 3 horizons under SSP3-7.0."""
    requests = default_v0_1_requests(tmp_path)
    primary = [r for r in requests if r.scenario in (None, "ssp3-7.0")]
    assert len(primary) == 195


# ---------------------------------------------------------------------------
# Scenario validation guard (post step 7b: bridges are now supported)
# ---------------------------------------------------------------------------


def _make_bridge_request(tmp_path: Path, scenario: str) -> EPWGenerationRequest:
    return EPWGenerationRequest(
        zone_id=12,
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario=scenario,
        output_path=tmp_path / _subdir_for_scenario(scenario) / "test.epw",
    )


@pytest.mark.parametrize("scenario", [None, "ssp3-7.0", "ssp2-4.5", "ssp5-8.5"])
def test_supported_scenarios_pass_the_guard(tmp_path: Path, scenario: str | None) -> None:
    """Baseline (None), SSP3-7.0 primary, and SSP2-4.5 / SSP5-8.5 bridges
    all pass the guard. The bridge path routes to BridgeTMYGenerator
    inside the pipeline; the guard only rejects scenarios outside the
    union of primary + bridge sets."""
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline" if scenario is None else "mid_century",
        period_start=1985 if scenario is None else 2031,
        period_end=2014 if scenario is None else 2060,
        scenario=scenario,
        output_path=tmp_path / _subdir_for_scenario(scenario) / "test.epw",
    )
    _validate_request_scenario_supported(request)  # no exception expected


@pytest.mark.parametrize("scenario", ["ssp1-1.9", "ssp1-2.6", "rcp4.5"])
def test_unknown_scenarios_still_raise(tmp_path: Path, scenario: str) -> None:
    """Scenarios outside the primary + bridge union still hit
    NotImplementedError so the pipeline never silently picks the
    wrong generator for an unrecognised scenario."""
    request = _make_bridge_request(tmp_path, scenario)
    with pytest.raises(NotImplementedError, match="neither a primary"):
        _validate_request_scenario_supported(request)
