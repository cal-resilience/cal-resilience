"""Tests for cal_resilience.weather_library.pipeline orchestrator.

The TMYGenerator is mocked with a synthetic-DataFrame stub so the
tests run without climakitae or Cal-Adapt access. The EPWWriter is
real — we want to exercise the full pipeline -> writer -> CSV
provenance path end-to-end on disk.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cal_resilience.weather_library import (
    T24_ZONES_V0_1,
    EPWGenerationRequest,
    EPWWriter,
    PipelineRunReport,
    TMYResult,
    WeatherLibraryPipeline,
    default_v0_1_requests,
)


class _StubTMYGenerator:
    """Deterministic TMY producer for pipeline tests.

    Returns a synthetic 8760-row DataFrame with known column names
    so the EPWWriter has data to format. Records every (lat, lon,
    period) request for assertions.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[float, float, int, int]] = []

    def generate(
        self,
        latitude: float,
        longitude: float,
        period_start: int,
        period_end: int,
        ensemble_aggregation: str = "median",
    ) -> TMYResult:
        self.calls.append((latitude, longitude, period_start, period_end))
        df = _synthetic_tmy_df(latitude=latitude, period_start=period_start)
        return TMYResult(
            aggregated=df,
            per_simulation={
                "WRF_EC-Earth3_r1i1p1f1": df,
                "WRF_MPI-ESM1-2-HR_r3i1p1f1": df,
                "WRF_TaiESM1_r1i1p1f1": df,
                "WRF_MIROC6_r1i1p1f1": df,
            },
            simulations_used=(
                "WRF_EC-Earth3_r1i1p1f1",
                "WRF_MPI-ESM1-2-HR_r3i1p1f1",
                "WRF_TaiESM1_r1i1p1f1",
                "WRF_MIROC6_r1i1p1f1",
            ),
            aggregation_method=ensemble_aggregation,
        )


class _RaisingTMYGenerator:
    """TMYGenerator stub that raises for one specific period (failure path)."""

    def __init__(self, fail_for_period_start: int) -> None:
        self.fail_for_period_start = fail_for_period_start

    def generate(
        self,
        latitude: float,
        longitude: float,
        period_start: int,
        period_end: int,
        ensemble_aggregation: str = "median",
    ) -> TMYResult:
        if period_start == self.fail_for_period_start:
            raise RuntimeError(f"synthetic failure for period_start={period_start}")
        df = _synthetic_tmy_df(latitude=latitude, period_start=period_start)
        return TMYResult(
            aggregated=df,
            per_simulation={"WRF_EC-Earth3_r1i1p1f1": df},
            simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
            aggregation_method=ensemble_aggregation,
        )


class _StubBridgeTMYGenerator:
    """Deterministic bridge TMY producer mirroring BridgeTMYGenerator's
    call surface (scenario + horizon_label parameters instead of year
    range). Used everywhere the test uses default_v0_1_requests() so
    the 12 bridge slots resolve without touching climakitae / S3.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[float, float, str, str]] = []

    def generate(
        self,
        latitude: float,
        longitude: float,
        scenario: str,
        horizon_label: str,
        ensemble_aggregation: str = "median",
    ) -> TMYResult:
        self.calls.append((latitude, longitude, scenario, horizon_label))
        # Use a synthetic period_start so the EPW year stamp is stable
        df = _synthetic_tmy_df(latitude=latitude, period_start=2031)
        return TMYResult(
            aggregated=df,
            per_simulation={
                "WRF_EC-Earth3_r1i1p1f1_historical+ssp370": df,
                "WRF_MPI-ESM1-2-HR_r3i1p1f1_historical+ssp370": df,
                "WRF_TaiESM1_r1i1p1f1_historical+ssp370": df,
                "WRF_MIROC6_r1i1p1f1_historical+ssp370": df,
            },
            simulations_used=(
                "WRF_EC-Earth3_r1i1p1f1_historical+ssp370",
                "WRF_MPI-ESM1-2-HR_r3i1p1f1_historical+ssp370",
                "WRF_TaiESM1_r1i1p1f1_historical+ssp370",
                "WRF_MIROC6_r1i1p1f1_historical+ssp370",
            ),
            aggregation_method=ensemble_aggregation,
        )


def _synthetic_tmy_df(latitude: float, period_start: int) -> pd.DataFrame:
    times = pd.date_range(
        start=f"{period_start}-01-01 00:00",
        periods=8760,
        freq="h",
    )
    hour_of_year = np.arange(8760, dtype=float)
    daily = np.sin(2 * np.pi * (hour_of_year % 24) / 24.0)
    seasonal = np.sin(2 * np.pi * hour_of_year / 8760.0)
    # Mean temperature varies by latitude so summary stats differ
    # per zone — useful for the summary-CSV test.
    base_temp = 25.0 - (latitude - 32.0) * 0.6
    return pd.DataFrame(
        {
            "time": times,
            "Air Temperature at 2m": base_temp + 8.0 * seasonal + 5.0 * daily,
            "Dew point temperature": (base_temp - 5) + 5.0 * seasonal + 2.0 * daily,
            "Relative humidity": 60.0 + 20.0 * np.cos(hour_of_year / 100.0),
            "Surface Pressure": 101325.0 + 100.0 * seasonal,
            "Instantaneous downwelling longwave flux at bottom": 350.0 + 30.0 * seasonal,
            "Instantaneous downwelling shortwave flux at bottom": np.maximum(
                0.0, 500.0 * np.maximum(0.0, daily)
            ),
            "Shortwave surface downward direct normal irradiance": np.maximum(
                0.0, 400.0 * np.maximum(0.0, daily)
            ),
            "Shortwave surface downward diffuse irradiance": np.maximum(
                0.0, 100.0 * np.maximum(0.0, daily)
            ),
            "Wind direction at 10m": (180.0 + 90.0 * np.sin(hour_of_year / 200.0)) % 360.0,
            "Wind speed at 10m": 3.0 + 2.0 * np.cos(hour_of_year / 50.0),
        }
    )


# ----------------------------------------------------------------------
# default_v0_1_requests
# ----------------------------------------------------------------------


def test_default_requests_yield_v0_1_epws(tmp_path: Path) -> None:
    """Post-step-4 the default request set is 65 primary + 12 bridge = 207."""
    requests = default_v0_1_requests(tmp_path)
    assert len(requests) == 207
    zones = {r.zone_id for r in requests}
    horizons = {r.horizon_label for r in requests}
    assert zones == set(T24_ZONES_V0_1.keys())
    assert horizons == {"baseline", "mid_century", "end_century"}


def test_default_requests_use_methodology_doc_periods(tmp_path: Path) -> None:
    """Period bounds match the methodology doc.

    The baseline is 1985-2014 — fully inside Cal-Adapt's WRF Historical
    Climate window of (1980, 2015). It deliberately differs from the
    LOCA2-driven hazard baseline of 1961-1990; see
    docs/methods/tmy_methodology.md for why the WRF EPW path needs its
    own baseline.
    """
    requests = default_v0_1_requests(tmp_path)
    by_horizon = {r.horizon_label: (r.period_start, r.period_end) for r in requests}
    assert by_horizon["baseline"] == (1985, 2014)
    assert by_horizon["mid_century"] == (2031, 2060)
    assert by_horizon["end_century"] == (2070, 2099)


def test_default_requests_scenarios_per_horizon(tmp_path: Path) -> None:
    """Baselines: scenario None. Primary futures: SSP3-7.0. Bridge
    mid-century: SSP2-4.5 and SSP5-8.5 (Slate C cities only)."""
    requests = default_v0_1_requests(tmp_path)
    baseline_scenarios = {r.scenario for r in requests if r.horizon_label == "baseline"}
    future_scenarios = {r.scenario for r in requests if r.horizon_label != "baseline"}
    assert baseline_scenarios == {None}
    # Primary future SSP3-7.0 covers every city; bridges add SSP2-4.5/5-8.5
    # for Slate C cities at mid-century only.
    assert future_scenarios == {"ssp3-7.0", "ssp2-4.5", "ssp5-8.5"}
    bridge_requests = [r for r in requests if r.scenario in ("ssp2-4.5", "ssp5-8.5")]
    assert len(bridge_requests) == 12  # 6 Slate C cities x 2 bridge scenarios
    assert {r.horizon_label for r in bridge_requests} == {"mid_century"}


def test_default_requests_carry_city_slug_per_request(tmp_path: Path) -> None:
    """Each registered city in the manifest produces a request with its
    own city_slug so the pipeline resolves to the right coordinates and
    EPW LOCATION header. Closes the pre-2026-06-12 wrong-city bug where
    every CZ1 request used Eureka's coordinates regardless of which
    specific city it targeted."""
    from cal_resilience.weather_library import iter_all_cities

    requests = default_v0_1_requests(tmp_path)
    assert all(r.city_slug is not None for r in requests)
    primary_slugs = {r.city_slug for r in requests if r.scenario in (None, "ssp3-7.0")}
    expected_slugs = {c.file_slug for c in iter_all_cities()}
    assert primary_slugs == expected_slugs
    cz1_baseline = [r for r in requests if r.zone_id == 1 and r.horizon_label == "baseline"]
    assert len(cz1_baseline) == 4
    slugs = {r.city_slug for r in cz1_baseline}
    assert slugs == {"cz01_eureka", "cz01_scotia", "cz01_klamath", "cz01_fort_bragg"}


def test_pipeline_resolves_secondary_city_not_reference(tmp_path: Path) -> None:
    """The pipeline uses city_slug -> specific city, not the zone's
    reference. End-to-end check: a Klamath request produces an EPW
    whose LOCATION header carries Klamath's coordinates, not Eureka's."""
    from cal_resilience.weather_library import get_city_by_slug

    klamath = get_city_by_slug(1, "cz01_klamath")
    eureka = get_city_by_slug(1, "cz01_eureka")
    assert klamath.latitude != eureka.latitude
    assert klamath.longitude != eureka.longitude

    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=1,
        city_slug="cz01_klamath",
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz01_klamath_baseline.epw",
    )
    report = pipeline.run(requests=[request], write_summary_csvs=False)
    assert len(report.failures) == 0

    epw_text = (out_dir / "cz01_klamath_baseline.epw").read_text()
    location_line = epw_text.splitlines()[0]
    assert location_line.startswith("LOCATION,")
    parts = location_line.split(",")
    epw_lat = float(parts[6])
    epw_lon = float(parts[7])
    assert epw_lat == pytest.approx(klamath.latitude)
    assert epw_lon == pytest.approx(klamath.longitude)
    assert epw_lat != pytest.approx(eureka.latitude)


def test_pipeline_falls_back_to_reference_city_when_slug_omitted(
    tmp_path: Path,
) -> None:
    """Backward-compatible behavior: a request with city_slug=None
    (typical for hand-built requests in legacy tests) still resolves
    to the zone's reference city."""
    from cal_resilience.weather_library import reference_city

    cz1_ref = reference_city(1)
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=1,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "legacy.epw",
    )
    report = pipeline.run(requests=[request], write_summary_csvs=False)
    assert len(report.failures) == 0
    epw_text = (out_dir / "legacy.epw").read_text()
    location_line = epw_text.splitlines()[0]
    parts = location_line.split(",")
    assert float(parts[6]) == pytest.approx(cz1_ref.latitude)
    assert float(parts[7]) == pytest.approx(cz1_ref.longitude)


def test_default_requests_use_methodology_doc_directory_layout(
    tmp_path: Path,
) -> None:
    """Output paths route by scenario: baseline/ + ssp370/ + ssp245/ + ssp585/."""
    requests = default_v0_1_requests(tmp_path)
    expected_subdir = {
        None: "baseline",
        "ssp3-7.0": "ssp370",
        "ssp2-4.5": "ssp245",
        "ssp5-8.5": "ssp585",
    }
    for request in requests:
        assert request.output_path.parent == tmp_path / expected_subdir[request.scenario]


# ----------------------------------------------------------------------
# Pipeline.run — happy path
# ----------------------------------------------------------------------


def test_pipeline_run_writes_all_v0_1_epws(tmp_path: Path) -> None:
    """Post step 7b: all 207 EPWs succeed.

    The manifest carries 207 requests (195 primary + 12 Slate C
    bridges). Both generators are stubbed so the run is deterministic
    and offline. Bridges land under ssp245/ and ssp585/ per
    _subdir_for_scenario.
    """
    stub = _StubTMYGenerator()
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
        bridge_tmy_generator=bridge_stub,
        epw_writer=EPWWriter(
            cal_resilience_version="0.1.0",
            climakitae_version="1.5.2",
        ),
    )
    report = pipeline.run()
    assert isinstance(report, PipelineRunReport)
    assert len(report.results) == 207
    assert len(report.failures) == 0
    assert report.is_complete is True
    # 65 baseline + 130 ssp370 + 6 ssp245 + 6 ssp585 = 207 EPW files
    baselines = list((tmp_path / "baseline").glob("*.epw"))
    futures = list((tmp_path / "ssp370").glob("*.epw"))
    bridges_ssp245 = list((tmp_path / "ssp245").glob("*.epw"))
    bridges_ssp585 = list((tmp_path / "ssp585").glob("*.epw"))
    assert len(baselines) == 65
    assert len(futures) == 130
    assert len(bridges_ssp245) == 6
    assert len(bridges_ssp585) == 6
    # Bridge stub saw every Slate C city across both scenarios
    assert len(bridge_stub.calls) == 12
    scenarios_seen = {scenario for _, _, scenario, _ in bridge_stub.calls}
    assert scenarios_seen == {"ssp2-4.5", "ssp5-8.5"}


def test_pipeline_run_records_metadata_rows(tmp_path: Path) -> None:
    stub = _StubTMYGenerator()
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
        bridge_tmy_generator=bridge_stub,
    )
    report = pipeline.run()
    metadata = pd.read_csv(report.metadata_csv_path)
    assert len(metadata) == 207
    assert {"zone_id", "horizon_label", "period_start", "period_end", "scenario"}.issubset(
        metadata.columns
    )
    # Every row has a non-empty simulations_used field
    assert (metadata["simulations_used"].str.len() > 0).all()


def test_pipeline_run_records_summary_rows(tmp_path: Path) -> None:
    stub = _StubTMYGenerator()
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
        bridge_tmy_generator=bridge_stub,
    )
    report = pipeline.run()
    summary = pd.read_csv(report.summary_csv_path)
    assert len(summary) == 207
    assert {
        "zone_label",
        "city_name",
        "horizon_label",
        "scenario",
        "annual_mean_temp_C",
        "annual_min_temp_C",
        "annual_max_temp_C",
    }.issubset(summary.columns)
    # Summary stats round-trip through the EPW (so they should be
    # finite, with the mean temp roughly matching the synthetic
    # setup — base 25 - (lat-32)*0.6 plus seasonal/diurnal cycles
    # average to base over a year).
    assert summary["annual_mean_temp_C"].notna().all()
    assert summary["annual_min_temp_C"].notna().all()
    assert summary["annual_max_temp_C"].notna().all()


def test_pipeline_calls_tmy_with_zone_coordinates(tmp_path: Path) -> None:
    stub = _StubTMYGenerator()
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
        bridge_tmy_generator=bridge_stub,
    )
    pipeline.run(write_summary_csvs=False)
    # 195 primary calls to the primary stub; bridges route to bridge_stub
    assert len(stub.calls) == 195
    assert len(bridge_stub.calls) == 12
    # Every call must use one of the registered zones' WRF *sampling*
    # coordinates (the town when a sample_* override is set, else the
    # station) — issue #48 decoupled sampling from the TMY3 station.
    sample_coords = {
        (z.wrf_sample_latitude, z.wrf_sample_longitude)
        for cities in T24_ZONES_V0_1.values()
        for z in cities
    }
    for lat, lon, _, _ in stub.calls:
        assert (lat, lon) in sample_coords
    for lat, lon, _, _ in bridge_stub.calls:
        assert (lat, lon) in sample_coords


# ----------------------------------------------------------------------
# Pipeline.run — failure path (record-and-continue)
# ----------------------------------------------------------------------


def test_pipeline_records_failures_and_continues(tmp_path: Path) -> None:
    """A TMY failure for one period must not abort the rest of the run."""
    raiser = _RaisingTMYGenerator(fail_for_period_start=2031)  # mid_century
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=raiser,
        bridge_tmy_generator=bridge_stub,
    )
    report = pipeline.run()
    # 65 baselines + 65 end-century = 130 primary successes;
    # 65 mid-century SSP3-7.0 -> raiser fail; 12 bridges -> bridge_stub succeed.
    # Total: 130 + 12 = 142 successes, 65 failures.
    assert len(report.results) == 142
    assert len(report.failures) == 65
    error_types = {f.error_type for f in report.failures}
    assert error_types == {"RuntimeError"}
    assert all(f.request.horizon_label == "mid_century" for f in report.failures)
    assert all(f.request.scenario == "ssp3-7.0" for f in report.failures)
    assert report.is_complete is False


def test_pipeline_skips_summary_csvs_when_no_results(tmp_path: Path) -> None:
    """No EPWs written -> no metadata or summary CSVs."""
    raiser = _RaisingTMYGenerator(fail_for_period_start=1985)

    # Build requests that all use the failure period_start so all fail.
    def all_fail_requests() -> list[EPWGenerationRequest]:
        return [
            EPWGenerationRequest(
                zone_id=3,
                horizon_label="baseline",
                period_start=1961,
                period_end=1990,
                scenario=None,
                output_path=tmp_path / "baseline" / "x.epw",
            )
        ]

    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=raiser,
    )
    report = pipeline.run(requests=all_fail_requests())
    assert report.results == []
    assert report.metadata_csv_path is None
    assert report.summary_csv_path is None


# ----------------------------------------------------------------------
# Custom requests
# ----------------------------------------------------------------------


def test_pipeline_run_with_subset_of_requests(tmp_path: Path) -> None:
    """A caller can pass a subset (e.g. one zone only) — pipeline doesn't enforce 15."""
    stub = _StubTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
    )
    one_request = [
        EPWGenerationRequest(
            zone_id=12,
            horizon_label="baseline",
            period_start=1985,
            period_end=2014,
            scenario=None,
            output_path=tmp_path / "baseline" / "cz12_only.epw",
        )
    ]
    report = pipeline.run(requests=one_request)
    assert len(report.results) == 1
    assert (tmp_path / "baseline" / "cz12_only.epw").exists()


def test_pipeline_summary_temp_differs_per_zone(tmp_path: Path) -> None:
    """Sanity check: a southern zone (lower lat) reads warmer than a northern one."""
    stub = _StubTMYGenerator()
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
        bridge_tmy_generator=bridge_stub,
    )
    report = pipeline.run()
    summary = pd.read_csv(report.summary_csv_path)
    # CZ 9 (LA Civic Center / LA, lat 33.9) should be warmer than
    # CZ 16 (Bishop, lat 37.4, elev 1250 m). Both pins use slot 0
    # which is the reference city for the zone.
    la_baseline = summary[
        (summary["zone_label"] == "CZ 9") & (summary["horizon_label"] == "baseline")
    ]["annual_mean_temp_C"].iloc[0]
    bishop_baseline = summary[
        (summary["zone_label"] == "CZ 16") & (summary["horizon_label"] == "baseline")
    ]["annual_mean_temp_C"].iloc[0]
    assert la_baseline > bishop_baseline


# ----------------------------------------------------------------------
# CLI smoke
# ----------------------------------------------------------------------


def test_cli_list_zones_runs_cleanly() -> None:
    """`cal-resilience weather list-zones` doesn't blow up and prints all registered cities."""
    from typer.testing import CliRunner

    from cal_resilience.cli import app

    runner = CliRunner()
    result = runner.invoke(app, ["weather", "list-zones"])
    assert result.exit_code == 0
    for zone in [c for cities in T24_ZONES_V0_1.values() for c in cities]:
        assert zone.zone_label in result.stdout
        # IATA is optional (None for some military / AWOS stations); only
        # assert presence when populated.
        if zone.station_iata is not None:
            assert zone.station_iata in result.stdout


def test_cli_weather_help_is_reachable() -> None:
    from typer.testing import CliRunner

    from cal_resilience.cli import app

    runner = CliRunner()
    result = runner.invoke(app, ["weather", "--help"])
    assert result.exit_code == 0
    assert "list-zones" in result.stdout
    assert "generate" in result.stdout


# ----------------------------------------------------------------------
# requests_pending + resume mode for step 8 partial-run resumes
# ----------------------------------------------------------------------


def test_requests_pending_filters_existing_files(tmp_path: Path) -> None:
    """A request whose target file already exists is dropped from the
    pending set; missing files stay."""
    from cal_resilience.weather_library import default_v0_1_requests, requests_pending

    requests = default_v0_1_requests(tmp_path)
    assert len(requests) == 207

    # Pre-create 3 EPWs (>= 1 KB each) to simulate a partial prior run.
    completed = requests[:3]
    for r in completed:
        r.output_path.parent.mkdir(parents=True, exist_ok=True)
        r.output_path.write_bytes(b"x" * 2048)

    pending = requests_pending(requests)
    assert len(pending) == 207 - 3
    assert all(r not in completed for r in pending)


def test_requests_pending_treats_small_files_as_pending(tmp_path: Path) -> None:
    """A zero-byte (or sub-1KB) placeholder counts as pending, so we
    redo the EPW rather than skipping a crashed prior write."""
    from cal_resilience.weather_library import default_v0_1_requests, requests_pending

    requests = default_v0_1_requests(tmp_path)
    target = requests[0]
    target.output_path.parent.mkdir(parents=True, exist_ok=True)
    target.output_path.write_bytes(b"")  # empty placeholder

    pending = requests_pending(requests)
    assert target in pending


def test_pipeline_run_resume_skips_completed(tmp_path: Path) -> None:
    """pipeline.run(resume=True) honors the file-existence filter and
    only calls the TMY stub for the still-pending requests."""
    stub = _StubTMYGenerator()
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
        bridge_tmy_generator=bridge_stub,
    )
    # Pre-write 5 baseline EPWs so they're treated as already complete.
    from cal_resilience.weather_library import default_v0_1_requests

    requests = default_v0_1_requests(tmp_path)
    pre_written = [r for r in requests if r.horizon_label == "baseline"][:5]
    for r in pre_written:
        r.output_path.parent.mkdir(parents=True, exist_ok=True)
        r.output_path.write_bytes(b"x" * 2048)

    report = pipeline.run(resume=True, write_summary_csvs=False)
    assert len(report.results) == 207 - 5
    # Primary stub was called for primary pending only (195 - 5 = 190).
    # Bridge stub still called for all 12 bridges.
    assert len(stub.calls) == 195 - 5
    assert len(bridge_stub.calls) == 12


def test_pipeline_run_resume_no_completed_runs_all(tmp_path: Path) -> None:
    """With nothing pre-existing, resume=True is equivalent to resume=False."""
    stub = _StubTMYGenerator()
    bridge_stub = _StubBridgeTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
        bridge_tmy_generator=bridge_stub,
    )
    report = pipeline.run(resume=True, write_summary_csvs=False)
    assert len(report.results) == 207
    assert len(stub.calls) == 195
    assert len(bridge_stub.calls) == 12


def test_pipeline_run_resume_keeps_the_csv_rows_of_earlier_files(tmp_path: Path) -> None:
    """A resume that regenerates one EPW keeps the CSV rows for the rest.

    Step 8 on EC2 lost one request to a network error; the resume wrote it
    and rewrote both CSVs with that one row, dropping the other 206.
    """

    def _pipeline() -> WeatherLibraryPipeline:
        return WeatherLibraryPipeline(
            output_root=tmp_path,
            cal_resilience_version="0.1.0",
            climakitae_version="1.5.2",
            tmy_generator=_StubTMYGenerator(),
            bridge_tmy_generator=_StubBridgeTMYGenerator(),
        )

    first = _pipeline().run()
    metadata_before = pd.read_csv(first.metadata_csv_path, keep_default_na=False)
    summary_before = pd.read_csv(first.summary_csv_path, keep_default_na=False)
    lost = first.results[10].request.output_path
    lost.unlink()

    resumed = _pipeline().run(resume=True)
    assert len(resumed.results) == 1

    metadata = pd.read_csv(resumed.metadata_csv_path, keep_default_na=False)
    summary = pd.read_csv(resumed.summary_csv_path, keep_default_na=False)
    assert len(metadata) == 207
    assert len(summary) == 207
    assert metadata["output_filename"].tolist().count(lost.name) == 1
    regenerated = metadata["generated_at"] == resumed.results[0].generated_at
    assert regenerated.sum() == 1
    key = ["scenario", "output_filename"]
    assert metadata.sort_values(key)[key].values.tolist() == (
        metadata_before.sort_values(key)[key].values.tolist()
    )
    assert sorted(map(tuple, summary.iloc[:, :4].values.tolist())) == sorted(
        map(tuple, summary_before.iloc[:, :4].values.tolist())
    )
    assert not list(tmp_path.glob("*.tmp"))


def test_pipeline_run_without_resume_rewrites_the_csvs(tmp_path: Path) -> None:
    """Without resume the CSVs describe only this run's files, as before."""
    from cal_resilience.weather_library import default_v0_1_requests

    requests = default_v0_1_requests(tmp_path)
    for subset in (requests[:5], requests[:2]):
        report = WeatherLibraryPipeline(
            output_root=tmp_path,
            cal_resilience_version="0.1.0",
            climakitae_version="1.5.2",
            tmy_generator=_StubTMYGenerator(),
            bridge_tmy_generator=_StubBridgeTMYGenerator(),
        ).run(subset)
    assert len(pd.read_csv(report.metadata_csv_path)) == 2
    assert len(pd.read_csv(report.summary_csv_path)) == 2


def test_cli_weather_status_runs_cleanly(tmp_path: Path) -> None:
    """`cal-resilience weather status` doesn't blow up and prints
    per-subdirectory coverage. Empty output dir => all 207 missing."""
    from typer.testing import CliRunner

    from cal_resilience.cli import app

    runner = CliRunner()
    result = runner.invoke(app, ["weather", "status", "--output-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "Manifest: 207 EPWs" in result.stdout
    assert "baseline" in result.stdout
    assert "ssp370" in result.stdout
    assert "ssp245" in result.stdout
    assert "ssp585" in result.stdout
    # Empty dir => 207 missing
    assert "207" in result.stdout


def test_cli_weather_status_reports_partial_coverage(tmp_path: Path) -> None:
    """When some EPWs exist on disk, status reports them as ok and the
    rest as missing."""
    from typer.testing import CliRunner

    from cal_resilience.cli import app
    from cal_resilience.weather_library import default_v0_1_requests

    requests = default_v0_1_requests(tmp_path)
    for r in requests[:10]:
        r.output_path.parent.mkdir(parents=True, exist_ok=True)
        r.output_path.write_bytes(b"x" * 2048)

    runner = CliRunner()
    result = runner.invoke(app, ["weather", "status", "--output-dir", str(tmp_path)])
    assert result.exit_code == 0
    # 207 total, 10 ok, 197 missing
    assert "207" in result.stdout
    # ok count of 10 should appear somewhere
    assert " 10 " in result.stdout or "10\n" in result.stdout


# ----------------------------------------------------------------------
# Pre-flight period validation
# ----------------------------------------------------------------------


def _make_request(period_start: int, period_end: int, scenario: str | None) -> EPWGenerationRequest:
    return EPWGenerationRequest(
        zone_id=12,
        horizon_label="baseline" if scenario is None else "mid_century",
        period_start=period_start,
        period_end=period_end,
        scenario=scenario,
        output_path=Path("/tmp/x.epw"),
        ensemble_aggregation="median",
    )


def test_pre_flight_rejects_baseline_starting_before_wrf_historical(tmp_path: Path) -> None:
    """1961-1990 was the original v0.1 baseline; WRF historical starts 1980,
    so this period must be rejected before climakitae burns 30+ min and
    crashes inside its TMY weighted-month picker."""
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    report = pipeline.run(
        requests=[_make_request(1961, 1990, None)],
        write_summary_csvs=False,
    )
    assert len(report.failures) == 1
    err = report.failures[0]
    assert err.error_type == "ValueError"
    assert "WRF Historical Climate" in err.error_message
    assert "1961-1990" in err.error_message


def test_pre_flight_rejects_baseline_ending_after_wrf_historical(tmp_path: Path) -> None:
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    report = pipeline.run(
        requests=[_make_request(2010, 2020, None)],
        write_summary_csvs=False,
    )
    assert len(report.failures) == 1
    assert report.failures[0].error_type == "ValueError"


def test_pre_flight_rejects_ssp_period_outside_wrf_ssp_coverage(tmp_path: Path) -> None:
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    report = pipeline.run(
        requests=[_make_request(2000, 2030, "ssp3-7.0")],
        write_summary_csvs=False,
    )
    assert len(report.failures) == 1
    assert "SSP" in report.failures[0].error_message


def test_pre_flight_accepts_v0_1_default_periods(tmp_path: Path) -> None:
    """The baseline 1985-2014, mid 2031-2060, end 2070-2099 all pass."""
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    requests = [
        _make_request(1985, 2014, None),
        _make_request(2031, 2060, "ssp3-7.0"),
        _make_request(2070, 2099, "ssp3-7.0"),
    ]
    report = pipeline.run(requests=requests, write_summary_csvs=False)
    assert len(report.failures) == 0
    assert len(report.results) == 3


# ----------------------------------------------------------------------
# Per-model EPW publication (v0.2 candidate per tmy_methodology.md)
# ----------------------------------------------------------------------


def _make_request_with_per_model(
    *,
    out_dir: Path,
    period_start: int = 1985,
    period_end: int = 2014,
    scenario: str | None = None,
    publish_per_model: bool = True,
) -> EPWGenerationRequest:
    horizon = "baseline" if scenario is None else "mid_century"
    return EPWGenerationRequest(
        zone_id=3,
        horizon_label=horizon,
        period_start=period_start,
        period_end=period_end,
        scenario=scenario,
        output_path=out_dir / f"cz03_oakland_{horizon}.epw",
        ensemble_aggregation="median",
        publish_per_model=publish_per_model,
    )


def test_simulation_slug_examples() -> None:
    """The slug helper compacts WRF simulation ids into filename-safe slugs."""
    from cal_resilience.weather_library import simulation_slug

    assert simulation_slug("WRF_EC-Earth3_r1i1p1f1") == "ec_earth3"
    assert simulation_slug("WRF_MPI-ESM1-2-HR_r3i1p1f1") == "mpi_esm1_2_hr"
    assert simulation_slug("WRF_TaiESM1_r1i1p1f1") == "taiesm1"
    assert simulation_slug("WRF_MIROC6_r1i1p1f1") == "miroc6"


def test_publish_per_model_defaults_to_false() -> None:
    """The v0.1 default behavior is preserved: median EPW only, no per-model."""
    req = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=Path("/tmp/x.epw"),
    )
    assert req.publish_per_model is False


def test_pipeline_writes_per_model_epws_when_requested(tmp_path: Path) -> None:
    """publish_per_model=True writes one EPW per WRF model under per_model/
    in addition to the headline median EPW."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = _make_request_with_per_model(out_dir=out_dir)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.failures) == 0
    assert len(report.results) == 1
    result = report.results[0]

    # Headline EPW is still where the v0.1 behavior put it.
    assert result.output_path == out_dir / "cz03_oakland_baseline.epw"
    assert result.output_path.exists()

    # Per-model EPWs landed under per_model/ with the simulation-slug suffix.
    per_model_dir = out_dir / "per_model"
    assert per_model_dir.is_dir()
    per_model_files = sorted(p.name for p in per_model_dir.glob("*.epw"))
    expected = sorted(
        [
            "cz03_oakland_baseline_ec_earth3.epw",
            "cz03_oakland_baseline_mpi_esm1_2_hr.epw",
            "cz03_oakland_baseline_taiesm1.epw",
            "cz03_oakland_baseline_miroc6.epw",
        ]
    )
    assert per_model_files == expected

    # Result record carries the per-model metadata.
    assert len(result.per_model_paths) == 4
    assert len(result.per_model_simulations) == 4
    # Same order: paths[i] was generated from simulations[i]; the
    # simulation id is in COMMENTS 2 (covered by the
    # test_per_model_epws_carry_single_simulation_in_comments test).
    for path in result.per_model_paths:
        assert path.is_file()
        assert path.parent == per_model_dir


def test_pipeline_skips_per_model_by_default(tmp_path: Path) -> None:
    """publish_per_model defaults to False, so no per_model/ directory or
    sidecar files appear."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = _make_request_with_per_model(out_dir=out_dir, publish_per_model=False)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.results) == 1
    result = report.results[0]
    assert result.output_path.exists()
    assert result.per_model_paths == ()
    assert result.per_model_simulations == ()
    assert not (out_dir / "per_model").exists()


def test_metadata_csv_includes_per_model_rows(tmp_path: Path) -> None:
    """comparison_metadata.csv carries one extra row per per-model EPW,
    with simulations_used = the single contributing model id and
    ensemble_aggregation = 'per_model'."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = _make_request_with_per_model(out_dir=out_dir)
    report = pipeline.run(requests=[request], write_summary_csvs=True)

    assert report.metadata_csv_path is not None
    # 1 headline + 4 per-model = 5 data rows (plus the header)
    with report.metadata_csv_path.open() as f:
        lines = f.readlines()
    assert len(lines) == 6
    headline_row = lines[1]
    assert "cz03_oakland_baseline.epw" in headline_row
    assert "median" in headline_row

    per_model_rows = lines[2:]
    assert len(per_model_rows) == 4
    # Each per-model row carries 'per_model' as the aggregation tag and
    # exactly one simulation id.
    for row in per_model_rows:
        assert ",per_model," in row
    # The four expected slugs appear across the per-model rows.
    blob = "".join(per_model_rows)
    for slug in ("ec_earth3", "mpi_esm1_2_hr", "taiesm1", "miroc6"):
        assert f"_{slug}.epw" in blob


def test_per_model_epws_carry_single_simulation_in_comments(tmp_path: Path) -> None:
    """Each per-model EPW's COMMENTS 2 header records exactly the one
    simulation that produced it (not the full ensemble), and the
    ensemble_aggregation token is 'per_model'."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = _make_request_with_per_model(out_dir=out_dir)
    pipeline.run(requests=[request], write_summary_csvs=False)

    per_model_dir = out_dir / "per_model"
    ec_earth_path = per_model_dir / "cz03_oakland_baseline_ec_earth3.epw"
    assert ec_earth_path.exists()
    text = ec_earth_path.read_text()
    # COMMENTS 2 line records the single model and 'per_model' aggregation.
    assert "WRF_EC-Earth3_r1i1p1f1" in text
    assert "per_model" in text
    # And does NOT mention the other three -- this is the single-model TMY.
    for other in ("WRF_MPI-ESM1-2-HR", "WRF_TaiESM1", "WRF_MIROC6"):
        # COMMENTS 2 line should not include the other models
        # (the data rows obviously don't either; reading the file as one
        # string suffices because the headers are in line 7 only).
        comments_2 = [ln for ln in text.splitlines() if ln.startswith("COMMENTS 2")]
        assert comments_2, "COMMENTS 2 line missing"
        assert other not in comments_2[0]


# ----------------------------------------------------------------------
# 17/50/83 percentile bracket EPW publication
# (v0.2 candidate per ensemble_handling.md decision 1)
# ----------------------------------------------------------------------


class _VaryingPerSimTMYGenerator:
    """TMY stub that returns per-simulation DataFrames with intentionally
    different temperature offsets so percentile aggregation produces
    visibly distinct p17 / p50 / p83 values. Used by the bracket tests
    to confirm the bracket EPWs aren't byte-identical copies of the
    headline."""

    # Temperature offsets per sim. Ordered so the cross-sim spread at
    # each (hour, variable) is wide enough that p17 < p50 < p83.
    _OFFSETS: tuple[float, ...] = (-4.0, -1.0, +1.0, +4.0)
    _SIMS: tuple[str, ...] = (
        "WRF_EC-Earth3_r1i1p1f1",
        "WRF_MPI-ESM1-2-HR_r3i1p1f1",
        "WRF_TaiESM1_r1i1p1f1",
        "WRF_MIROC6_r1i1p1f1",
    )

    def generate(
        self,
        latitude: float,
        longitude: float,
        period_start: int,
        period_end: int,
        ensemble_aggregation: str = "median",
    ) -> TMYResult:
        base_df = _synthetic_tmy_df(latitude=latitude, period_start=period_start)
        per_simulation: dict[str, pd.DataFrame] = {}
        for sim, offset in zip(self._SIMS, self._OFFSETS, strict=True):
            shifted = base_df.copy()
            shifted["Air Temperature at 2m"] = shifted["Air Temperature at 2m"] + offset
            per_simulation[sim] = shifted

        # Median aggregate using the actual aggregator path so the
        # headline matches what the real pipeline would emit.
        from cal_resilience.weather_library.tmy import TMYGenerator

        aggregated = TMYGenerator._aggregate(per_simulation, ensemble_aggregation)
        return TMYResult(
            aggregated=aggregated,
            per_simulation=per_simulation,
            simulations_used=self._SIMS,
            aggregation_method=ensemble_aggregation,
        )


def test_publish_percentile_bracket_defaults_to_false() -> None:
    """v0.1 default behavior preserved: median EPW only, no bracket sidecars."""
    req = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=Path("/tmp/x.epw"),
    )
    assert req.publish_percentile_bracket is False


def test_pipeline_writes_bracket_epws_when_requested(tmp_path: Path) -> None:
    """publish_percentile_bracket=True writes p17 and p83 sidecar EPWs
    under percentiles/."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        ensemble_aggregation="median",
        publish_percentile_bracket=True,
    )
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.failures) == 0
    result = report.results[0]
    assert result.output_path.exists()  # headline (median) is on disk

    percentile_dir = out_dir / "percentiles"
    assert percentile_dir.is_dir()
    bracket_files = sorted(p.name for p in percentile_dir.glob("*.epw"))
    assert bracket_files == [
        "cz03_oakland_baseline_p17.epw",
        "cz03_oakland_baseline_p83.epw",
    ]
    assert result.bracket_paths == (
        percentile_dir / "cz03_oakland_baseline_p17.epw",
        percentile_dir / "cz03_oakland_baseline_p83.epw",
    )
    assert result.bracket_percentiles == (17, 83)


def test_pipeline_skips_bracket_by_default(tmp_path: Path) -> None:
    """publish_percentile_bracket defaults to False; no sidecar dir appears."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
    )
    report = pipeline.run(requests=[request], write_summary_csvs=False)
    result = report.results[0]
    assert result.bracket_paths == ()
    assert result.bracket_percentiles == ()
    assert not (out_dir / "percentiles").exists()


def test_metadata_csv_includes_bracket_rows(tmp_path: Path) -> None:
    """comparison_metadata.csv gains one extra row per bracket EPW
    tagged with the percentile aggregation method (p17, p83)."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        publish_percentile_bracket=True,
    )
    report = pipeline.run(requests=[request], write_summary_csvs=True)
    assert report.metadata_csv_path is not None

    with report.metadata_csv_path.open() as f:
        lines = f.readlines()
    # 1 headline + 2 bracket = 3 data rows + 1 header
    assert len(lines) == 4
    headline = lines[1]
    p17_row = next(r for r in lines[2:] if "_p17.epw" in r)
    p83_row = next(r for r in lines[2:] if "_p83.epw" in r)
    assert ",median," in headline
    assert ",p17," in p17_row
    assert ",p83," in p83_row
    # Bracket rows preserve the full ensemble in simulations_used
    # (the percentile aggregation REDUCED the same per-sim TMYs).
    assert "WRF_EC-Earth3_r1i1p1f1" in p17_row
    assert "WRF_MIROC6_r1i1p1f1" in p17_row


def test_bracket_epws_are_distinct_from_median(tmp_path: Path) -> None:
    """The p17 and p83 sidecar EPWs are numerically distinct from the
    median headline -- the percentile aggregator actually fired."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        publish_percentile_bracket=True,
    )
    pipeline.run(requests=[request], write_summary_csvs=False)

    median = (out_dir / "cz03_oakland_baseline.epw").read_text().splitlines()
    p17 = (out_dir / "percentiles" / "cz03_oakland_baseline_p17.epw").read_text().splitlines()
    p83 = (out_dir / "percentiles" / "cz03_oakland_baseline_p83.epw").read_text().splitlines()
    # First data row is line 9 (8 header lines + 1). All three should
    # differ on the temperature column.
    median_row = median[8].split(",")
    p17_row = p17[8].split(",")
    p83_row = p83[8].split(",")
    # EPW column 6 (0-indexed) is dry-bulb temperature in Celsius
    median_temp = float(median_row[6])
    p17_temp = float(p17_row[6])
    p83_temp = float(p83_row[6])
    assert (
        p17_temp < median_temp < p83_temp
    ), f"expected p17 < median < p83, got {p17_temp} {median_temp} {p83_temp}"


def test_bracket_epw_comments_record_percentile_aggregation(tmp_path: Path) -> None:
    """Each bracket EPW's COMMENTS 2 header records the p<N> aggregation
    method so a reviewer inspecting the file knows it's a percentile,
    not a single-model TMY."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        publish_percentile_bracket=True,
    )
    pipeline.run(requests=[request], write_summary_csvs=False)

    p17 = (out_dir / "percentiles" / "cz03_oakland_baseline_p17.epw").read_text()
    p83 = (out_dir / "percentiles" / "cz03_oakland_baseline_p83.epw").read_text()
    p17_comments = [ln for ln in p17.splitlines() if ln.startswith("COMMENTS 2")]
    p83_comments = [ln for ln in p83.splitlines() if ln.startswith("COMMENTS 2")]
    assert p17_comments, "p17 COMMENTS 2 missing"
    assert p83_comments, "p83 COMMENTS 2 missing"
    assert "p17" in p17_comments[0]
    assert "p83" in p83_comments[0]
    # All four contributing simulations are recorded in COMMENTS 2
    # (the bracket isn't a single-model TMY).
    for sim in (
        "WRF_EC-Earth3_r1i1p1f1",
        "WRF_MPI-ESM1-2-HR_r3i1p1f1",
        "WRF_TaiESM1_r1i1p1f1",
        "WRF_MIROC6_r1i1p1f1",
    ):
        assert sim in p17_comments[0]


def test_aggregate_percentile_method_rejects_out_of_range() -> None:
    """The _aggregate helper rejects p0 and p100 (open interval)."""
    from cal_resilience.weather_library.tmy import TMYGenerator

    sims = {
        "a": pd.DataFrame({"x": [1.0, 2.0]}),
        "b": pd.DataFrame({"x": [3.0, 4.0]}),
    }
    with pytest.raises(ValueError, match="must be in"):
        TMYGenerator._aggregate(sims, "p0")
    with pytest.raises(ValueError, match="must be in"):
        TMYGenerator._aggregate(sims, "p100")


def test_aggregate_percentile_method_rejects_unknown() -> None:
    """The _aggregate helper still rejects gibberish aggregation methods."""
    from cal_resilience.weather_library.tmy import TMYGenerator

    sims = {"a": pd.DataFrame({"x": [1.0]})}
    with pytest.raises(ValueError, match="unsupported"):
        TMYGenerator._aggregate(sims, "p17.5")  # non-integer percentile
    with pytest.raises(ValueError, match="unsupported"):
        TMYGenerator._aggregate(sims, "bogus")


# ----------------------------------------------------------------------
# 5/95 overlay bracket EPW publication
# (v0.2 candidate; IPCC AR6 very-likely-range overlay per
# ensemble_handling.md decision 1)
# ----------------------------------------------------------------------


def test_publish_overlay_bracket_defaults_to_false() -> None:
    """v0.1 default behavior preserved: median EPW only, no overlay sidecars."""
    req = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=Path("/tmp/x.epw"),
    )
    assert req.publish_overlay_bracket is False


def test_pipeline_writes_overlay_epws_when_requested(tmp_path: Path) -> None:
    """publish_overlay_bracket=True writes p5 and p95 EPWs under
    percentiles/ alongside the median headline."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        publish_overlay_bracket=True,
    )
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.failures) == 0
    result = report.results[0]
    assert result.output_path.exists()

    percentile_dir = out_dir / "percentiles"
    assert percentile_dir.is_dir()
    overlay_files = sorted(p.name for p in percentile_dir.glob("*.epw"))
    assert overlay_files == [
        "cz03_oakland_baseline_p5.epw",
        "cz03_oakland_baseline_p95.epw",
    ]
    assert result.overlay_paths == (
        percentile_dir / "cz03_oakland_baseline_p5.epw",
        percentile_dir / "cz03_oakland_baseline_p95.epw",
    )
    assert result.overlay_percentiles == (5, 95)
    # Primary-bracket fields are empty because we only flipped the overlay flag.
    assert result.bracket_paths == ()
    assert result.bracket_percentiles == ()


def test_pipeline_writes_full_ladder_when_both_flags_set(tmp_path: Path) -> None:
    """Setting both publish_percentile_bracket and publish_overlay_bracket
    writes the full 5/17/50/83/95 ladder: 4 sidecars + the median
    headline, all in the same percentiles/ directory (p50 stays at the
    headline output_path)."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        publish_percentile_bracket=True,
        publish_overlay_bracket=True,
    )
    report = pipeline.run(requests=[request], write_summary_csvs=False)
    result = report.results[0]
    sidecar_files = sorted(p.name for p in (out_dir / "percentiles").glob("*.epw"))
    # Primary 17/83 plus overlay 5/95 = 4 sidecars total
    assert sidecar_files == [
        "cz03_oakland_baseline_p17.epw",
        "cz03_oakland_baseline_p5.epw",
        "cz03_oakland_baseline_p83.epw",
        "cz03_oakland_baseline_p95.epw",
    ]
    assert result.bracket_percentiles == (17, 83)
    assert result.overlay_percentiles == (5, 95)


def test_overlay_epws_bracket_the_primary_bracket(tmp_path: Path) -> None:
    """Numerically: p5 < p17 < p50 (median) < p83 < p95 -- the overlay
    really is a wider tail than the primary bracket."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        publish_percentile_bracket=True,
        publish_overlay_bracket=True,
    )
    pipeline.run(requests=[request], write_summary_csvs=False)

    # Read the temperature column out of each EPW's first data row.
    def temp_at_first_row(path: Path) -> float:
        lines = path.read_text().splitlines()
        return float(lines[8].split(",")[6])  # col 6 = dry-bulb (°C)

    p5 = temp_at_first_row(out_dir / "percentiles" / "cz03_oakland_baseline_p5.epw")
    p17 = temp_at_first_row(out_dir / "percentiles" / "cz03_oakland_baseline_p17.epw")
    median = temp_at_first_row(out_dir / "cz03_oakland_baseline.epw")
    p83 = temp_at_first_row(out_dir / "percentiles" / "cz03_oakland_baseline_p83.epw")
    p95 = temp_at_first_row(out_dir / "percentiles" / "cz03_oakland_baseline_p95.epw")
    assert (
        p5 < p17 < median < p83 < p95
    ), f"expected wider tail than primary, got {p5} {p17} {median} {p83} {p95}"


def test_metadata_csv_includes_overlay_rows(tmp_path: Path) -> None:
    """comparison_metadata.csv carries one extra row per overlay EPW
    alongside the primary bracket rows."""
    out_dir = tmp_path / "baseline"
    out_dir.mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_VaryingPerSimTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_dir / "cz03_oakland_baseline.epw",
        publish_percentile_bracket=True,
        publish_overlay_bracket=True,
    )
    report = pipeline.run(requests=[request], write_summary_csvs=True)
    assert report.metadata_csv_path is not None

    with report.metadata_csv_path.open() as f:
        lines = f.readlines()
    # 1 headline + 2 primary + 2 overlay = 5 data rows + 1 header
    assert len(lines) == 6
    body = "".join(lines[1:])
    assert ",median," in body
    assert ",p17," in body
    assert ",p83," in body
    assert ",p5," in body
    assert ",p95," in body


# ----------------------------------------------------------------------
# Transient Zarr/Zstd retry on TMY generation
# (observed during 2026-06-11 Step 8 cold-cache run; ~30% transient
#  failure rate that did not reproduce in isolation)
# ----------------------------------------------------------------------


class _FlakyTMYGenerator:
    """TMYGenerator stub that fails N times with a transient Zstd error
    before succeeding. Lets the retry test count attempts and confirm
    the retry path fires when the error message matches the heuristic."""

    def __init__(self, fail_count: int, error_message: str) -> None:
        self.fail_count = fail_count
        self.error_message = error_message
        self.attempts: list[tuple[float, int]] = []

    def generate(
        self,
        latitude: float,
        longitude: float,
        period_start: int,
        period_end: int,
        ensemble_aggregation: str = "median",
    ) -> TMYResult:
        self.attempts.append((latitude, period_start))
        if len(self.attempts) <= self.fail_count:
            raise RuntimeError(self.error_message)
        df = _synthetic_tmy_df(latitude=latitude, period_start=period_start)
        return TMYResult(
            aggregated=df,
            per_simulation={"WRF_EC-Earth3_r1i1p1f1": df},
            simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
            aggregation_method=ensemble_aggregation,
        )


def test_pipeline_retries_once_on_transient_zstd_error(tmp_path: Path) -> None:
    """One Zstd failure on a request should retry once and then succeed."""
    flaky = _FlakyTMYGenerator(
        fail_count=1,
        error_message="Zstd decompression error: invalid input data",
    )
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=flaky,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    # Retry succeeded -> 1 successful result, 0 failures
    assert len(report.results) == 1
    assert len(report.failures) == 0
    # 2 attempts: the failed one + the successful retry
    assert len(flaky.attempts) == 2


def test_pipeline_retries_recognise_zstd_frame_size_variant(
    tmp_path: Path,
) -> None:
    """The other observed Zstd signature -- 'Could not set determine zstd
    frame size' -- also matches the transient-error heuristic."""
    flaky = _FlakyTMYGenerator(
        fail_count=1,
        error_message=("Could not set determine zstd frame size: b'Unknown frame descriptor'"),
    )
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=flaky,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.results) == 1
    assert len(report.failures) == 0
    assert len(flaky.attempts) == 2


def test_pipeline_records_failure_after_retries_exhausted(tmp_path: Path) -> None:
    """When the same Zstd error fires on every attempt, the pipeline
    records a failure rather than crashing or looping. Attempt count
    is bounded by ``_TMY_RETRIES_ON_ZSTD + 1``; assert against the
    class const so a future retry-budget bump doesn't silently
    re-break this test."""
    max_attempts = WeatherLibraryPipeline._TMY_RETRIES_ON_ZSTD + 1
    flaky = _FlakyTMYGenerator(
        fail_count=max_attempts,  # every attempt fails
        error_message="Zstd decompression error: invalid input data",
    )
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=flaky,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.results) == 0
    assert len(report.failures) == 1
    assert report.failures[0].error_type == "RuntimeError"
    assert "zstd" in report.failures[0].error_message.lower()
    # Attempt count is bounded by the retry budget; no extra attempts.
    assert len(flaky.attempts) == max_attempts


def test_pipeline_does_not_retry_non_transient_runtime_error(tmp_path: Path) -> None:
    """A RuntimeError that doesn't look like a transient Zarr/Zstd issue
    is propagated as a failure on the first attempt -- no retry."""
    flaky = _FlakyTMYGenerator(
        fail_count=1,
        error_message="some unrelated runtime error",
    )
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=flaky,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.results) == 0
    assert len(report.failures) == 1
    # Only one attempt -- the heuristic refused to retry
    assert len(flaky.attempts) == 1


def test_is_transient_zarr_error_heuristic() -> None:
    """The standalone heuristic recognises the three observed Cal-Adapt
    transient signatures and rejects unrelated errors."""
    is_transient = WeatherLibraryPipeline._is_transient_zarr_error

    assert is_transient(RuntimeError("Zstd decompression error: invalid input data"))
    assert is_transient(
        RuntimeError("Could not set determine zstd frame size: b'Unknown frame descriptor'")
    )
    # Case-insensitive
    assert is_transient(RuntimeError("ZSTD DECOMPRESSION ERROR: invalid input data"))
    # Cal-Adapt catalog 404 -- observed during 2026-06-12 Step 8 restart
    assert is_transient(FileNotFoundError("https://cadcat.s3.amazonaws.com/cae-collection.json"))
    assert is_transient(
        FileNotFoundError("404 reading https://cadcat.s3.amazonaws.com/cae-collection.json")
    )
    # Unrelated runtime errors stay non-transient
    assert not is_transient(RuntimeError("connection refused"))
    assert not is_transient(RuntimeError("KeyError on missing key"))
    # A FileNotFoundError that's NOT about Cal-Adapt's catalog -- e.g.
    # a missing local config file -- stays non-transient
    assert not is_transient(FileNotFoundError("/no/such/local/file.yaml"))
    # Non-RuntimeError, non-FileNotFoundError exceptions stay non-transient
    assert not is_transient(ValueError("Zstd decompression error: invalid input data"))


def test_is_transient_zarr_error_recognises_aio_read_timeout() -> None:
    """The aiobotocore.response.AioReadTimeoutError signature observed
    on the 2026-06-12 second Step 8 restart is also transient."""
    is_transient = WeatherLibraryPipeline._is_transient_zarr_error

    # Synthetic shaped like the real aiobotocore exception. Class name
    # is what the heuristic matches against, so we synthesise a class
    # with the right name.
    class AioReadTimeoutError(Exception):
        pass

    exc = AioReadTimeoutError(
        "Read timeout on endpoint URL: "
        '"https://cadcat.s3.amazonaws.com/wrf/ucla/taiesm1/...psfc/d03/psfc/28.4.2"'
    )
    assert is_transient(exc)

    class TimeoutError_(Exception):
        pass

    exc2 = TimeoutError_("Read timeout on endpoint URL: https://cadcat.s3.amazonaws.com/...")
    assert is_transient(exc2)

    # A timeout against an unrelated endpoint is NOT considered transient
    # in cal-Adapt's specific sense -- we only retry Cal-Adapt blips.
    exc3 = AioReadTimeoutError('Read timeout on endpoint URL: "https://example.com/some/path"')
    assert not is_transient(exc3)


def test_is_transient_zarr_error_recognises_dns_failure() -> None:
    """The botocore.EndpointConnectionError / aiohttp.ClientConnectorDNSError
    pair surfaces when local DNS resolution is briefly broken
    (laptop suspended-resumed, hotspot reconnecting). Observed on
    2026-06-12 slot 2 of the Step 8 restart as a no-retry failure that
    the heuristic now recognises as transient."""
    is_transient = WeatherLibraryPipeline._is_transient_zarr_error

    class EndpointConnectionError(Exception):
        pass

    exc = EndpointConnectionError(
        'Could not connect to the endpoint URL: "https://cadcat.s3.amazonaws.com/'
        'wrf/ucla/ec-earth3/historical/1hr/t2/d03/time/3"'
    )
    assert is_transient(exc)

    class ClientConnectorDNSError(Exception):
        pass

    exc2 = ClientConnectorDNSError(
        "Cannot connect to host cadcat.s3.amazonaws.com:443 ssl:default "
        "[nodename nor servname provided, or not known]"
    )
    assert is_transient(exc2)

    # Aiohttp's parent class (covers other ClientConnector* failures).
    class ClientConnectorError(Exception):
        pass

    exc3 = ClientConnectorError("Cannot connect to host cadcat.s3.amazonaws.com:443")
    assert is_transient(exc3)

    # DNS failure against an unrelated endpoint is NOT transient in
    # Cal-Adapt's sense.
    exc4 = EndpointConnectionError(
        'Could not connect to the endpoint URL: "https://example.com/path"'
    )
    assert not is_transient(exc4)


def test_pipeline_retries_on_aio_read_timeout(tmp_path: Path) -> None:
    """A simulated AioReadTimeoutError against cadcat retries once and
    succeeds. Mirrors the 2026-06-12 second-restart failure mode."""

    class _AioReadTimeoutError(Exception):
        """Synthetic stand-in for aiobotocore.response.AioReadTimeoutError --
        the pipeline matches on class name, not the import path."""

    # Pytest fixtures introspect class names via __name__; pin the
    # display name so the heuristic's substring match fires.
    _AioReadTimeoutError.__name__ = "AioReadTimeoutError"

    class _TimingOutGenerator:
        def __init__(self) -> None:
            self.attempts = 0

        def generate(
            self,
            latitude: float,
            longitude: float,
            period_start: int,
            period_end: int,
            ensemble_aggregation: str = "median",
        ) -> TMYResult:
            self.attempts += 1
            if self.attempts == 1:
                raise _AioReadTimeoutError(
                    "Read timeout on endpoint URL: "
                    '"https://cadcat.s3.amazonaws.com/wrf/ucla/taiesm1/...psfc"'
                )
            df = _synthetic_tmy_df(latitude=latitude, period_start=period_start)
            return TMYResult(
                aggregated=df,
                per_simulation={"WRF_EC-Earth3_r1i1p1f1": df},
                simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
                aggregation_method=ensemble_aggregation,
            )

    flaky = _TimingOutGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=flaky,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.results) == 1
    assert len(report.failures) == 0
    assert flaky.attempts == 2


def test_pipeline_per_slot_timeout_marks_slot_as_failure(tmp_path: Path) -> None:
    """A slot that hangs longer than per_slot_timeout_seconds is
    interrupted by SIGALRM and recorded as a failure. Guards against
    the 2026-06-12 Step 8 wedge: an asyncio thread stuck in kevent
    waiting on Cal-Adapt S3 events that never arrived; the process
    sat for 22 hours with zero forward progress. With a per-slot
    cap the wedge converts to a recorded failure and the run
    continues to the next slot."""

    class _HangingGenerator:
        def __init__(self) -> None:
            self.attempts = 0

        def generate(
            self,
            latitude: float,
            longitude: float,
            period_start: int,
            period_end: int,
            ensemble_aggregation: str = "median",
        ) -> TMYResult:
            self.attempts += 1
            # time.sleep is signal-interruptible on Unix; SIGALRM
            # fires inside this call and the alarm handler raises
            # TimeoutError, which propagates out of generate().
            time.sleep(30)
            raise AssertionError("sleep should have been interrupted by the timeout")

    hanging = _HangingGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=hanging,
        per_slot_timeout_seconds=1,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.results) == 0
    assert len(report.failures) == 1
    failure = report.failures[0]
    assert failure.error_type == "TimeoutError"
    assert "per-slot wall-clock timeout" in failure.error_message
    # The retry path runs inside the alarm window too; the hanging
    # generator gets one attempt before the alarm fires.
    assert hanging.attempts >= 1


def test_pipeline_per_slot_timeout_disabled_when_zero(tmp_path: Path) -> None:
    """A per_slot_timeout_seconds of 0 disables the watchdog entirely
    (sentinel for callers that want unbounded slot wall-clock, e.g.
    long-running test envs or batch runs supervised externally).
    A normal successful slot should complete without the alarm
    interrupting anything."""

    class _NormalGenerator:
        def generate(
            self,
            latitude: float,
            longitude: float,
            period_start: int,
            period_end: int,
            ensemble_aggregation: str = "median",
        ) -> TMYResult:
            df = _synthetic_tmy_df(latitude=latitude, period_start=period_start)
            return TMYResult(
                aggregated=df,
                per_simulation={"WRF_EC-Earth3_r1i1p1f1": df},
                simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
                aggregation_method=ensemble_aggregation,
            )

    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_NormalGenerator(),
        per_slot_timeout_seconds=0,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)
    assert len(report.results) == 1
    assert len(report.failures) == 0


def test_pipeline_retries_on_cadcat_catalog_404(tmp_path: Path) -> None:
    """A transient FileNotFoundError against cadcat.s3.amazonaws.com
    triggers the retry path -- same blip as the 2026-06-12 Step 8
    restart that recovered within seconds."""

    class _CatalogBlipGenerator:
        def __init__(self) -> None:
            self.attempts = 0

        def generate(
            self,
            latitude: float,
            longitude: float,
            period_start: int,
            period_end: int,
            ensemble_aggregation: str = "median",
        ) -> TMYResult:
            self.attempts += 1
            if self.attempts == 1:
                raise FileNotFoundError("https://cadcat.s3.amazonaws.com/cae-collection.json")
            df = _synthetic_tmy_df(latitude=latitude, period_start=period_start)
            return TMYResult(
                aggregated=df,
                per_simulation={"WRF_EC-Earth3_r1i1p1f1": df},
                simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
                aggregation_method=ensemble_aggregation,
            )

    flaky = _CatalogBlipGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=flaky,
    )
    request = _make_request(1985, 2014, None)
    report = pipeline.run(requests=[request], write_summary_csvs=False)

    assert len(report.results) == 1
    assert len(report.failures) == 0
    assert flaky.attempts == 2


def test_pipeline_samples_wrf_at_town_not_station(tmp_path: Path) -> None:
    """Issue #48: WRF is sampled at the true town coordinate (wrf_sample_*),
    not the snapped TMY3 station in latitude/longitude."""
    (tmp_path / "baseline").mkdir()
    stub = _StubTMYGenerator()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=stub,
    )
    request = EPWGenerationRequest(
        zone_id=11,
        city_slug="cz11_grass_valley",
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=tmp_path / "baseline" / "cz11_grass_valley_baseline.epw",
    )
    report = pipeline.run(requests=[request], write_summary_csvs=False)
    assert len(report.failures) == 0

    lat, lon, _ps, _pe = stub.calls[0]
    # Sampled at the Grass Valley town ...
    assert lat == pytest.approx(39.2191)
    assert lon == pytest.approx(-121.0621)
    # ... NOT the Blue Canyon station (39.300, -120.717).
    assert (lat, lon) != (39.3, -120.717)


def test_metadata_csv_records_true_site_not_reference_city(tmp_path: Path) -> None:
    """Issue #48 + city-stamping fix: each metadata row documents the ACTUAL
    site's sampling location and the separate TMY3 station, not the zone
    reference city."""
    (tmp_path / "baseline").mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=11,
        city_slug="cz11_grass_valley",  # secondary site; reference city is Red Bluff
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=tmp_path / "baseline" / "cz11_grass_valley_baseline.epw",
    )
    report = pipeline.run(requests=[request], write_summary_csvs=True)
    assert len(report.failures) == 0

    meta = pd.read_csv(report.metadata_csv_path)
    row = meta[meta["output_filename"] == "cz11_grass_valley_baseline.epw"].iloc[0]
    # Actual site, NOT the reference city (Red Bluff).
    assert row["city_slug"] == "cz11_grass_valley"
    assert row["city_name"] == "Grass Valley"
    # WRF sampling location = the town.
    assert row["sample_latitude"] == pytest.approx(39.2191)
    assert row["sample_longitude"] == pytest.approx(-121.0621)
    assert row["sample_elevation_m"] == pytest.approx(738.1)
    # Separate TMY3 bias-anchor station columns = Blue Canyon.
    assert "Blue Canyon" in str(row["station_name"])
    assert row["station_latitude"] == pytest.approx(39.3)
    assert row["station_elevation_m"] == pytest.approx(1609.0)
    # WRF cell columns exist (empty until live capture is wired).
    for col in ("wrf_cell_latitude", "wrf_cell_longitude", "wrf_cell_elevation_m"):
        assert col in meta.columns


def test_summary_csv_records_true_site_city_name(tmp_path: Path) -> None:
    """Summary rows carry the actual site city_name, not the reference city."""
    (tmp_path / "baseline").mkdir()
    pipeline = WeatherLibraryPipeline(
        output_root=tmp_path,
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
        tmy_generator=_StubTMYGenerator(),
    )
    request = EPWGenerationRequest(
        zone_id=16,
        city_slug="cz16_mount_shasta",
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=tmp_path / "baseline" / "cz16_mount_shasta_baseline.epw",
    )
    report = pipeline.run(requests=[request], write_summary_csvs=True)
    summary = pd.read_csv(report.summary_csv_path)
    assert "Mount Shasta" in set(summary["city_name"])
    assert "Bishop" not in set(summary["city_name"])  # not the CZ16 reference
