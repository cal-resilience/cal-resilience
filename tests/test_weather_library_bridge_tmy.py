"""Tests for the warming_level-anchored bridge TMY generator.

Pins:

* The IPCC AR6 warming-level mapping table contents (1.7 C for
  SSP2-4.5 mid-century, 2.1 C for SSP5-8.5 mid-century).
* warming_level_for_bridge happy + missing-row paths.
* BridgeTMYGenerator dispatch: rejects non-bridge scenarios; calls
  climakitae's TMY with the right warming_level for a bridge.
* Pipeline routing: bridge requests go through bridge_tmy_generator,
  primary requests through tmy_generator. No live climakitae.
* EPW COMMENTS 2 carries the bridge-methodology marker only for
  bridge scenarios.

All climakitae interactions are mocked. Live integration is
intentionally deferred per the step-7b skeleton scope.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from cal_resilience.weather_library import (
    T24_ZONES_V0_1,
    EPWGenerationRequest,
    EPWWriter,
    WeatherLibraryPipeline,
)
from cal_resilience.weather_library.bridge_tmy import (
    BRIDGE_SCENARIOS,
    WARMING_LEVEL_BY_BRIDGE,
    BridgeTMYGenerator,
    warming_level_for_bridge,
)
from cal_resilience.weather_library.tmy import TMYResult

# ---------------------------------------------------------------------------
# Mapping table
# ---------------------------------------------------------------------------


def test_bridge_scenarios_constant_lists_the_two_v0_1_bridges() -> None:
    assert frozenset({"ssp2-4.5", "ssp5-8.5"}) == BRIDGE_SCENARIOS


def test_warming_level_table_has_only_mid_century_bridges() -> None:
    """v0.1.x only commits to mid-century bridges per Decision 5;
    extending to end-century requires a Decision 8 amendment first."""
    keys = set(WARMING_LEVEL_BY_BRIDGE.keys())
    assert keys == {("ssp2-4.5", "mid_century"), ("ssp5-8.5", "mid_century")}


def test_warming_level_values_match_ipcc_ar6_table() -> None:
    """Pin the IPCC AR6 WGI Table 4.5 / SPM.6 multi-model mean values.
    Any change here is a methodology change that needs a proposal
    addendum, not a code-level edit."""
    assert warming_level_for_bridge("ssp2-4.5", "mid_century") == 1.7
    assert warming_level_for_bridge("ssp5-8.5", "mid_century") == 2.1


def test_warming_level_raises_for_unmapped_bridge() -> None:
    with pytest.raises(KeyError, match="no warming_level mapped"):
        warming_level_for_bridge("ssp2-4.5", "end_century")
    with pytest.raises(KeyError, match="no warming_level mapped"):
        warming_level_for_bridge("ssp5-8.5", "baseline")


# ---------------------------------------------------------------------------
# BridgeTMYGenerator dispatch
# ---------------------------------------------------------------------------


def test_bridge_generator_rejects_non_bridge_scenarios() -> None:
    """Defensive: passing a primary or unknown scenario to the bridge
    generator must raise rather than silently fall through to climakitae."""
    gen = BridgeTMYGenerator()
    for scenario in (None, "ssp3-7.0", "ssp1-1.9"):
        with pytest.raises(ValueError, match="non-bridge scenario"):
            gen.generate(
                latitude=37.7749,
                longitude=-122.4194,
                scenario=scenario,  # type: ignore[arg-type]
                horizon_label="mid_century",
            )


def test_bridge_generator_rejects_unsupported_aggregation() -> None:
    gen = BridgeTMYGenerator()
    with pytest.raises(ValueError, match="unsupported ensemble_aggregation"):
        gen.generate(
            latitude=37.7749,
            longitude=-122.4194,
            scenario="ssp2-4.5",
            horizon_label="mid_century",
            ensemble_aggregation="max",
        )


def _stub_per_simulation_tmy() -> dict[str, pd.DataFrame]:
    """Synthetic per-simulation TMY mimicking climakitae's output shape:
    8760 hourly rows with a mix of numeric weather variables. The
    aggregation step (median across 4 sims) is exercised end-to-end."""
    n = 8760
    sims: dict[str, pd.DataFrame] = {}
    rng = np.random.default_rng(seed=0)
    for sim_idx, sim_id in enumerate(
        (
            "WRF_EC-Earth3_r1i1p1f1",
            "WRF_MPI-ESM1-2-HR_r3i1p1f1",
            "WRF_TaiESM1_r1i1p1f1",
            "WRF_MIROC6_r1i1p1f1",
        )
    ):
        offset = sim_idx * 0.2  # tiny per-sim variation so median is meaningful
        sims[sim_id] = pd.DataFrame(
            {
                "Air Temperature at 2m": 15.0 + offset + rng.normal(0, 0.1, n),
                "Dew point temperature": 8.0 + offset,
                "Relative humidity": 60.0,
                "Surface Pressure": 101325.0,
                "Instantaneous downwelling longwave flux at bottom": 320.0,
                "Instantaneous downwelling shortwave flux at bottom": 200.0,
                "Shortwave surface downward direct normal irradiance": 150.0,
                "Shortwave surface downward diffuse irradiance": 50.0,
                "Wind direction at 10m": 270.0,
                "Wind speed at 10m": 3.0,
            }
        )
    return sims


def test_bridge_generator_calls_climakitae_with_warming_level(monkeypatch) -> None:
    """Patch _build_tmy so we can observe the climakitae call surface.
    Confirms (a) warming_level matches the IPCC mapping, (b) lat/lon
    pass through, (c) the result aggregates into a single 8760-row
    DataFrame via the shared TMYGenerator._aggregate path."""
    captured: dict[str, object] = {}

    def fake_build(
        self: BridgeTMYGenerator,
        latitude: float,
        longitude: float,
        warming_level: float,
    ):
        captured["latitude"] = latitude
        captured["longitude"] = longitude
        captured["warming_level"] = warming_level
        fake_tmy = MagicMock()
        fake_tmy.tmy_data_to_export = _stub_per_simulation_tmy()
        fake_tmy.generate_tmy.return_value = None
        return fake_tmy

    monkeypatch.setattr(BridgeTMYGenerator, "_build_tmy", fake_build)

    gen = BridgeTMYGenerator()
    result = gen.generate(
        latitude=37.7749,
        longitude=-122.4194,
        scenario="ssp2-4.5",
        horizon_label="mid_century",
    )
    assert captured["latitude"] == 37.7749
    assert captured["longitude"] == -122.4194
    assert captured["warming_level"] == 1.7  # IPCC AR6 mid-century SSP2-4.5

    assert isinstance(result, TMYResult)
    assert len(result.aggregated) == 8760
    assert result.aggregation_method == "median"
    assert set(result.simulations_used) == set(_stub_per_simulation_tmy().keys())


def test_bridge_generator_uses_ssp5_8_5_warming_level(monkeypatch) -> None:
    """SSP5-8.5 mid-century -> 2.1 C; pin separately so a future edit
    to either side of the mapping table fires distinct tests."""
    captured: dict[str, object] = {}

    def fake_build(self, latitude, longitude, warming_level):
        captured["warming_level"] = warming_level
        fake_tmy = MagicMock()
        fake_tmy.tmy_data_to_export = _stub_per_simulation_tmy()
        fake_tmy.generate_tmy.return_value = None
        return fake_tmy

    monkeypatch.setattr(BridgeTMYGenerator, "_build_tmy", fake_build)
    gen = BridgeTMYGenerator()
    gen.generate(
        latitude=32.95,
        longitude=-115.55,
        scenario="ssp5-8.5",
        horizon_label="mid_century",
    )
    assert captured["warming_level"] == 2.1


def test_bridge_generator_raises_when_climakitae_returns_no_simulations(
    monkeypatch,
) -> None:
    def fake_build(self, latitude, longitude, warming_level):
        fake_tmy = MagicMock()
        fake_tmy.tmy_data_to_export = {}  # empty -> trips the RuntimeError
        fake_tmy.generate_tmy.return_value = None
        return fake_tmy

    monkeypatch.setattr(BridgeTMYGenerator, "_build_tmy", fake_build)
    gen = BridgeTMYGenerator()
    with pytest.raises(RuntimeError, match="produced no per-simulation data"):
        gen.generate(
            latitude=37.7749,
            longitude=-122.4194,
            scenario="ssp2-4.5",
            horizon_label="mid_century",
        )


# ---------------------------------------------------------------------------
# Pipeline routing: primary -> tmy_generator, bridge -> bridge_tmy_generator
# ---------------------------------------------------------------------------


def _stub_tmy_result(scenario_tag: str) -> TMYResult:
    """A small but EPW-writer-compatible TMYResult for routing tests.
    The aggregated DataFrame has the minimum required columns so the
    EPW writer doesn't crash; scenario_tag is encoded into the dry-
    bulb column so tests can assert WHICH generator produced the result."""
    n = 8760
    df = pd.DataFrame(
        {
            "Air Temperature at 2m": np.full(n, hash(scenario_tag) % 13 + 5.0),
            "Dew point temperature": np.full(n, 8.0),
            "Relative humidity": np.full(n, 60.0),
            "Surface Pressure": np.full(n, 101325.0),
            "Instantaneous downwelling longwave flux at bottom": np.full(n, 320.0),
            "Instantaneous downwelling shortwave flux at bottom": np.full(n, 200.0),
            "Shortwave surface downward direct normal irradiance": np.full(n, 150.0),
            "Shortwave surface downward diffuse irradiance": np.full(n, 50.0),
            "Wind direction at 10m": np.full(n, 270.0),
            "Wind speed at 10m": np.full(n, 3.0),
        }
    )
    return TMYResult(
        aggregated=df,
        per_simulation={"stub_sim": df},
        simulations_used=("stub_sim",),
        aggregation_method="median",
    )


def test_pipeline_routes_bridge_request_to_bridge_generator(tmp_path: Path) -> None:
    primary_gen = MagicMock()
    primary_gen.generate.side_effect = AssertionError(
        "primary generator must not be called for a bridge request"
    )
    bridge_gen = MagicMock()
    bridge_gen.generate.return_value = _stub_tmy_result("bridge")

    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=primary_gen,
        bridge_tmy_generator=bridge_gen,
    )

    request = EPWGenerationRequest(
        zone_id=12,
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario="ssp2-4.5",
        output_path=tmp_path / "ssp245" / "test.epw",
    )

    report = pipeline.run(requests=[request], write_summary_csvs=False)
    assert report.is_complete, f"expected success, got failures: {report.failures}"
    assert bridge_gen.generate.called
    kwargs = bridge_gen.generate.call_args.kwargs
    assert kwargs["scenario"] == "ssp2-4.5"
    assert kwargs["horizon_label"] == "mid_century"


def test_pipeline_routes_primary_request_to_primary_generator(tmp_path: Path) -> None:
    primary_gen = MagicMock()
    primary_gen.generate.return_value = _stub_tmy_result("primary")
    bridge_gen = MagicMock()
    bridge_gen.generate.side_effect = AssertionError(
        "bridge generator must not be called for a primary request"
    )

    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=primary_gen,
        bridge_tmy_generator=bridge_gen,
    )

    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario="ssp3-7.0",
        output_path=tmp_path / "ssp370" / "test.epw",
    )

    report = pipeline.run(requests=[request], write_summary_csvs=False)
    assert report.is_complete, f"expected success, got failures: {report.failures}"
    assert primary_gen.generate.called
    kwargs = primary_gen.generate.call_args.kwargs
    assert kwargs["period_start"] == 2031
    assert kwargs["period_end"] == 2060


# ---------------------------------------------------------------------------
# EPW COMMENTS 2 bridge marker
# ---------------------------------------------------------------------------


def test_epw_writer_adds_bridge_marker_for_ssp2_4_5(tmp_path: Path) -> None:
    """Bridge EPWs must carry the warming_level proxy marker in
    COMMENTS 2 so external reviewers see the methodology bridge."""
    df = _stub_tmy_result("bridge_ssp245").aggregated
    writer = EPWWriter(cal_resilience_version="0.1.0", climakitae_version="1.5.2")
    zone = T24_ZONES_V0_1[12][0]  # CZ 12 reference city
    out_path = tmp_path / "ssp245" / "test.epw"
    out_path.parent.mkdir(parents=True)
    request = EPWGenerationRequest(
        zone_id=12,
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario="ssp2-4.5",
        output_path=out_path,
    )
    writer.write(
        tmy_df=df,
        zone=zone,
        request=request,
        simulations_used=("stub_sim",),
        ensemble_aggregation="median",
        output_path=out_path,
        generated_at=datetime(2026, 5, 27, 12, 0, tzinfo=UTC),
    )
    text = out_path.read_text(encoding="utf-8")
    assert "warming_level=1.7 C proxy" in text
    assert "SSP2-4.5" in text


def test_epw_writer_omits_bridge_marker_for_primary(tmp_path: Path) -> None:
    """Primary EPWs (None / SSP3-7.0) must NOT carry the bridge marker."""
    df = _stub_tmy_result("primary").aggregated
    writer = EPWWriter(cal_resilience_version="0.1.0", climakitae_version="1.5.2")
    zone = T24_ZONES_V0_1[3][0]
    out_path = tmp_path / "ssp370" / "test.epw"
    out_path.parent.mkdir(parents=True)
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario="ssp3-7.0",
        output_path=out_path,
    )
    writer.write(
        tmy_df=df,
        zone=zone,
        request=request,
        simulations_used=("stub_sim",),
        ensemble_aggregation="median",
        output_path=out_path,
        generated_at=datetime(2026, 5, 27, 12, 0, tzinfo=UTC),
    )
    text = out_path.read_text(encoding="utf-8")
    assert "Bridge methodology" not in text
    assert "warming_level" not in text
