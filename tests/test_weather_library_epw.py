"""Tests for cal_resilience.weather_library.epw EPW writer.

Synthetic 8760-row TMY DataFrames are used throughout — no
climakitae or Cal-Adapt access required.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cal_resilience.weather_library import T24_ZONES_V0_1, EPWGenerationRequest
from cal_resilience.weather_library.epw import (
    EPW_DATA_SOURCE_FLAGS,
    EPW_FIELD_ORDER,
    PACIFIC_STANDARD_TIME_OFFSET_HOURS,
    EPWHeaderRecords,
    EPWWriter,
    clamp_dew_point_and_diffuse,
)

# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------


def _synthetic_tmy_df(year: int = 1985) -> pd.DataFrame:
    """Build an 8760-row TMY DataFrame matching climakitae's column layout.

    Values are deterministic functions of the hour-of-year so a test
    can pick a specific row and assert exact round-trip values.
    """
    times = pd.date_range(
        start=f"{year}-01-01 00:00",
        periods=8760,
        freq="h",
    )
    hour_of_year = np.arange(8760, dtype=float)
    # Diurnal cycle on top of a seasonal sinusoid for plausible-looking
    # synthetic temperatures; exact values don't matter for tests, but
    # they should not be NaN and they should round-trip exactly.
    daily = np.sin(2 * np.pi * (hour_of_year % 24) / 24.0)
    seasonal = np.sin(2 * np.pi * hour_of_year / 8760.0)
    return pd.DataFrame(
        {
            "time": times,
            "Air Temperature at 2m": 15.0 + 8.0 * seasonal + 5.0 * daily,
            "Dew point temperature": 8.0 + 5.0 * seasonal + 2.0 * daily,
            "Relative humidity": 60.0 + 20.0 * np.cos(hour_of_year / 100.0),
            "Surface Pressure": 101325.0 + 100.0 * seasonal,
            "Instantaneous downwelling longwave flux at bottom": 350.0 + 30.0 * seasonal,
            "Instantaneous downwelling shortwave flux at bottom": np.maximum(
                0.0,
                500.0 * np.maximum(0.0, daily) * (1.0 + 0.5 * seasonal),
            ),
            "Shortwave surface downward direct normal irradiance": np.maximum(
                0.0,
                400.0 * np.maximum(0.0, daily),
            ),
            "Shortwave surface downward diffuse irradiance": np.maximum(
                0.0,
                100.0 * np.maximum(0.0, daily),
            ),
            "Wind direction at 10m": (180.0 + 90.0 * np.sin(hour_of_year / 200.0)) % 360.0,
            "Wind speed at 10m": 3.0 + 2.0 * np.cos(hour_of_year / 50.0),
        }
    )


@pytest.fixture
def writer() -> EPWWriter:
    return EPWWriter(
        cal_resilience_version="0.1.0",
        climakitae_version="1.5.2",
    )


@pytest.fixture
def baseline_request(tmp_path: Path) -> EPWGenerationRequest:
    return EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1961,
        period_end=1990,
        scenario=None,
        output_path=tmp_path / "cz03_oakland_baseline.epw",
    )


@pytest.fixture
def midcentury_request(tmp_path: Path) -> EPWGenerationRequest:
    return EPWGenerationRequest(
        zone_id=12,
        horizon_label="mid_century",
        period_start=2031,
        period_end=2060,
        scenario="ssp3-7.0",
        output_path=tmp_path / "cz12_sacramento_mid_century.epw",
    )


# ----------------------------------------------------------------------
# Header construction
# ----------------------------------------------------------------------


def test_writer_produces_eight_header_records(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """The EPW spec mandates exactly 8 header records before data rows."""
    df = _synthetic_tmy_df()
    headers = writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    assert isinstance(headers, EPWHeaderRecords)
    assert len(headers.to_lines()) == 8


def test_location_record_carries_t24_framing(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """LOCATION line includes T24 climate zone label so reviewers see methodology hook first."""
    df = _synthetic_tmy_df()
    headers = writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    fields = headers.location.split(",")
    assert fields[0] == "LOCATION"
    assert "T24 CZ 3" in fields[1]
    assert "OAKLAND" in fields[1]
    assert fields[2] == "CA"
    assert fields[3] == "USA"
    # lat / lon / tz / elevation slots — step 4 retuned Oakland's
    # coords from the FAA airport reference to the NREL TMY3 station
    # coords for USAF 724930 (per Decision 7 in proposal 0003 v2
    # addendum: registry uses station coords as the fetch point).
    # Catalog value is (37.717, -122.217, 2 m).
    assert float(fields[6]) == pytest.approx(37.717)
    assert float(fields[7]) == pytest.approx(-122.217)
    assert float(fields[8]) == PACIFIC_STANDARD_TIME_OFFSET_HOURS
    assert float(fields[9]) == pytest.approx(2.0)


def test_comments_2_carries_full_provenance(
    writer: EPWWriter,
    midcentury_request: EPWGenerationRequest,
) -> None:
    """COMMENTS 2 must record version, period, simulations, aggregation, and timestamp."""
    df = _synthetic_tmy_df()
    sims = (
        "WRF_EC-Earth3_r1i1p1f1",
        "WRF_MPI-ESM1-2-HR_r3i1p1f1",
        "WRF_TaiESM1_r1i1p1f1",
        "WRF_MIROC6_r1i1p1f1",
    )
    headers = writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[12][0],
        request=midcentury_request,
        simulations_used=sims,
        ensemble_aggregation="median",
        output_path=midcentury_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    body = headers.comments_2
    assert body.startswith("COMMENTS 2,")
    assert "median" in body
    assert "2031-2060" in body
    assert "mid_century" in body
    for sim in sims:
        assert sim in body
    # Generated timestamp is the pinned generated_at
    assert "2026-04-28T12:00:00+00:00" in body
    # Methods doc URL
    assert "tmy_methodology.md" in body


def test_comments_1_baseline_uses_historical_climate_label(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """For baseline (scenario=None) COMMENTS 1 reports 'Historical Climate'."""
    df = _synthetic_tmy_df()
    headers = writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    assert "Historical Climate" in headers.comments_1
    assert "Cal Resilience v0.1.0" in headers.comments_1
    assert "climakitae v1.5.2" in headers.comments_1
    assert "CZ 3" in headers.comments_1


def test_comments_1_future_horizon_uses_scenario_label(
    writer: EPWWriter,
    midcentury_request: EPWGenerationRequest,
) -> None:
    """Future horizons report the SSP scenario in COMMENTS 1."""
    df = _synthetic_tmy_df()
    headers = writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[12][0],
        request=midcentury_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=midcentury_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    assert "ssp3-7.0" in headers.comments_1


def test_comments_1_carries_snap_notice_for_far_snap_city(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """For cities whose nearest TMY3 station is >10 km away, the EPW
    writer surfaces the snap distance in COMMENTS 1 per Decision 7.
    Hetch Hetchy (CZ 16) snaps to Merced at 97.86 km — the canonical
    far-snap example."""
    df = _synthetic_tmy_df()
    # Find Hetch Hetchy in the registry
    cz16 = T24_ZONES_V0_1[16]
    hetch = next(c for c in cz16 if c.city_name == "Hetch Hetchy")
    headers = writer.write(
        tmy_df=df,
        zone=hetch,
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    assert "Snap notice" in headers.comments_1
    assert "97.9 km" in headers.comments_1 or "97.86 km" in headers.comments_1
    assert "Hetch Hetchy" in headers.comments_1


def test_comments_1_omits_snap_notice_for_near_snap_city(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """For cities snapping within 10 km of their TMY3 station, no snap
    notice appears in COMMENTS 1. Napa (CZ 2 reference) snaps to Napa
    Co. Airport at 9.1 km — just under threshold."""
    df = _synthetic_tmy_df()
    napa = T24_ZONES_V0_1[2][0]
    headers = writer.write(
        tmy_df=df,
        zone=napa,
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    assert "Snap notice" not in headers.comments_1


# ----------------------------------------------------------------------
# Data rows
# ----------------------------------------------------------------------


def test_data_rows_count_is_8760(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    df = _synthetic_tmy_df()
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    text = baseline_request.output_path.read_text()
    lines = text.splitlines()
    # 8 header lines + 8760 data lines = 8768 total
    assert len(lines) == 8768


def test_each_data_row_has_35_fields(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """EPW spec mandates exactly 35 comma-separated fields per data row."""
    df = _synthetic_tmy_df()
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    lines = baseline_request.output_path.read_text().splitlines()
    data_lines = lines[8:]
    assert len(EPW_FIELD_ORDER) == 35
    for row_idx, line in enumerate(data_lines):
        fields = line.split(",")
        assert len(fields) == 35, f"row {row_idx} has {len(fields)} fields, expected 35"


def test_first_data_row_has_jan_1_hour_1(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """EPW data rows are 1-indexed at hour=1 and start Jan 1."""
    df = _synthetic_tmy_df(year=1985)
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    first_data_line = baseline_request.output_path.read_text().splitlines()[8]
    fields = first_data_line.split(",")
    assert fields[1] == "1"  # month = January
    assert fields[2] == "1"  # day = 1
    assert fields[3] == "1"  # hour = 1 (not 0)


def test_last_data_row_has_dec_31_hour_24(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """The 8760th row terminates on Dec 31 hour 24."""
    df = _synthetic_tmy_df(year=1985)
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    last = baseline_request.output_path.read_text().splitlines()[-1]
    fields = last.split(",")
    assert fields[1] == "12"
    assert fields[2] == "31"
    assert fields[3] == "24"


def test_time_column_with_nat_rows_falls_back_to_synthesised_year(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Observed on 2026-06-26 Step 8: 14 of 48 failures raised
    pandas IntCastingNaNError from dt.year.astype(int) because
    climakitae emitted NaT rows in the ``time`` column. The writer
    detects NaT and falls back to the canonical-year range so the
    EPW write completes and the run makes progress. Regression
    guard: without this test, a future refactor could re-introduce
    the naive astype(int) path and re-break the same 14 slots."""
    import logging

    df = _synthetic_tmy_df(year=1985)
    # Inject NaT at a handful of rows spread across the year -- the
    # kind of hole climakitae was emitting on the failing baselines.
    df.loc[100, "time"] = pd.NaT
    df.loc[2500, "time"] = pd.NaT
    df.loc[7000, "time"] = pd.NaT

    with caplog.at_level(logging.WARNING, logger="cal_resilience.weather_library.epw"):
        writer.write(
            tmy_df=df,
            zone=T24_ZONES_V0_1[3][0],
            request=baseline_request,
            simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
            ensemble_aggregation="median",
            output_path=baseline_request.output_path,
            generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
        )

    # A warning was logged about the NaT substitution.
    assert any(
        "NaT" in rec.message for rec in caplog.records
    ), f"expected a NaT warning; got: {[r.message for r in caplog.records]}"

    # And the EPW was actually written (8760 data rows with clean
    # canonical-year timestamps): the injected NaT rows now hold the
    # synthesised date at that hour-of-year.
    lines = baseline_request.output_path.read_text().splitlines()
    assert len(lines) == 8768  # 8 header + 8760 data

    # Spot check row 100 (should be Jan 5 hour 5 = row index 100 = hour 100).
    # hour_of_year 100 -> Jan 5 at 04:00 -> EPW hour=5 (1-indexed).
    # Year comes from the baseline_request fixture's period_start
    # (1961), not the synthetic DataFrame's data year (1985) -- the
    # fallback uses period_start for the canonical calendar year,
    # matching the non-NaT path's behaviour.
    row_100_fields = lines[8 + 100].split(",")
    assert row_100_fields[0] == "1961"  # year from request.period_start
    assert row_100_fields[1] == "1"  # month = January
    assert row_100_fields[2] == "5"  # day = 5
    assert row_100_fields[3] == "5"  # EPW hour = 5


def test_time_column_without_nat_does_not_trigger_fallback(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The clean-time-column path must not log the NaT warning --
    the fallback is a defensive branch, not the normal write path."""
    import logging

    df = _synthetic_tmy_df(year=1985)
    with caplog.at_level(logging.WARNING, logger="cal_resilience.weather_library.epw"):
        writer.write(
            tmy_df=df,
            zone=T24_ZONES_V0_1[3][0],
            request=baseline_request,
            simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
            ensemble_aggregation="median",
            output_path=baseline_request.output_path,
            generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
        )
    assert not any("NaT" in rec.message for rec in caplog.records)


def test_data_source_flag_string_matches_spec(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    df = _synthetic_tmy_df()
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    sample = baseline_request.output_path.read_text().splitlines()[8].split(",")
    assert sample[5] == EPW_DATA_SOURCE_FLAGS


def test_synthetic_temperature_round_trips(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """A specific synthetic value round-trips to the EPW file (one decimal)."""
    df = _synthetic_tmy_df()
    expected_temp = round(float(df["Air Temperature at 2m"].iloc[100]), 1)
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    line_100 = baseline_request.output_path.read_text().splitlines()[8 + 100]
    fields = line_100.split(",")
    # field index 6 = dry-bulb temperature
    assert float(fields[6]) == pytest.approx(expected_temp, abs=0.05)


def test_clamp_caps_dew_point_and_diffuse_and_counts_changes() -> None:
    dew, dhi, n_dew, n_dhi = clamp_dew_point_and_diffuse(
        dry_bulb=np.array([10.0, 10.0, 99.9, 12.0]),
        dew_point=np.array([10.4, 9.0, 5.0, 99.9]),
        ghi=np.array([100.0, 0.0, 9999.0, 50.0]),
        dhi=np.array([120.0, 0.0, 30.0, 9999.0]),
    )
    # capped where above; sentinels on either side are left alone
    assert dew.tolist() == [10.0, 9.0, 5.0, 99.9]
    assert dhi.tolist() == [100.0, 0.0, 30.0, 9999.0]
    assert (n_dew, n_dhi) == (1, 1)


def test_clamp_on_rounded_values_matches_clamp_before_rounding() -> None:
    rng = np.random.default_rng(0)
    dry = rng.uniform(-5, 30, 5000)
    dew = dry + rng.normal(-2, 1.5, 5000)
    ghi = rng.uniform(0, 900, 5000)
    dhi = ghi * rng.uniform(0.2, 1.3, 5000)
    d1, h1, _, _ = clamp_dew_point_and_diffuse(dry, dew, ghi, dhi)
    d2, h2, _, _ = clamp_dew_point_and_diffuse(
        np.round(dry, 1), np.round(dew, 1), np.round(ghi), np.round(dhi)
    )
    assert np.array_equal(np.round(d1, 1), d2)
    assert np.array_equal(np.round(h1), h2)


def test_writer_never_writes_dew_point_above_dry_bulb_or_diffuse_above_global(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    df = _synthetic_tmy_df()
    df["Dew point temperature"] = df["Air Temperature at 2m"] + 0.5
    df["Shortwave surface downward diffuse irradiance"] = (
        df["Instantaneous downwelling shortwave flux at bottom"] + 20.0
    )
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    rows = [line.split(",") for line in baseline_request.output_path.read_text().splitlines()[8:]]
    assert all(float(r[7]) <= float(r[6]) for r in rows)
    assert all(float(r[15]) <= float(r[13]) for r in rows)


# ----------------------------------------------------------------------
# Error paths
# ----------------------------------------------------------------------


def test_writer_rejects_wrong_row_count(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    df = _synthetic_tmy_df().iloc[:100]
    with pytest.raises(ValueError, match="8760-row"):
        writer.write(
            tmy_df=df,
            zone=T24_ZONES_V0_1[3][0],
            request=baseline_request,
            simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
            ensemble_aggregation="median",
            output_path=baseline_request.output_path,
        )


def test_writer_handles_missing_column_with_sentinel(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """If the upstream TMY drops a variable, the slot fills with the EPW sentinel."""
    df = _synthetic_tmy_df()
    df = df.drop(columns=["Wind speed at 10m"])
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    fields = baseline_request.output_path.read_text().splitlines()[8].split(",")
    # field index 21 = wind speed (m/s); sentinel is 999 per EPW spec
    assert float(fields[21]) == 999.0


def test_writer_creates_parent_directory(
    writer: EPWWriter,
    tmp_path: Path,
) -> None:
    """The writer is responsible for mkdir-parents-of-output."""
    nested_output = tmp_path / "deeply" / "nested" / "out.epw"
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1961,
        period_end=1990,
        scenario=None,
        output_path=nested_output,
    )
    df = _synthetic_tmy_df()
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=nested_output,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    assert nested_output.exists()


def test_file_is_ascii_with_unix_newlines(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """EPW files must be ASCII; EnergyPlus on all platforms tolerates LF."""
    df = _synthetic_tmy_df()
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    raw_bytes = baseline_request.output_path.read_bytes()
    assert b"\r\n" not in raw_bytes
    raw_bytes.decode("ascii")  # raises if non-ASCII bytes present


def test_writer_handles_datetime_indexed_dataframe(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """A DatetimeIndex on the input is honored for year/month/day fields."""
    df = _synthetic_tmy_df(year=1985)
    df = df.set_index("time")
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    first = baseline_request.output_path.read_text().splitlines()[8].split(",")
    assert first[0] == "1985"


def test_writer_synthesises_timestamps_for_unindexed_dataframe(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """If the DataFrame has neither 'time' column nor DatetimeIndex,
    timestamps are synthesised from period_start.
    """
    df = _synthetic_tmy_df().drop(columns=["time"]).reset_index(drop=True)
    writer.write(
        tmy_df=df,
        zone=T24_ZONES_V0_1[3][0],
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    first = baseline_request.output_path.read_text().splitlines()[8].split(",")
    assert int(first[0]) == baseline_request.period_start


def test_comments_1_records_wrf_sampling_location_for_resampled_site(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """Issue #48: a site with a town sampling override records the true WRF
    sampling location in COMMENTS 1, and notes the TMY3 station is the bias
    reference. Grass Valley samples the town (~738 m), not Blue Canyon."""
    df = _synthetic_tmy_df()
    gv = next(c for c in T24_ZONES_V0_1[11] if c.city_name == "Grass Valley")
    headers = writer.write(
        tmy_df=df,
        zone=gv,
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    c1 = headers.comments_1
    assert "WRF sampling location" in c1
    assert "cz11_grass_valley" in c1
    assert "39.2191" in c1 and "-121.0621" in c1  # town coords, not station
    assert "738" in c1  # sampling elevation
    assert "bias reference" in c1
    assert "Blue Canyon" in c1  # station named as the bias anchor


def test_comments_1_notes_station_equals_town_when_no_override(
    writer: EPWWriter,
    baseline_request: EPWGenerationRequest,
) -> None:
    """A site with no sampling override notes sampling == station."""
    df = _synthetic_tmy_df()
    napa = T24_ZONES_V0_1[2][0]  # no sample_* override
    headers = writer.write(
        tmy_df=df,
        zone=napa,
        request=baseline_request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=baseline_request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    assert "WRF sampling location" in headers.comments_1
    assert "Sampling coordinate = TMY3 station" in headers.comments_1
