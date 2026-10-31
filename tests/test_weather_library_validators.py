"""Tests for cal_resilience.weather_library.validators.

Three validators:

1. ``validate_epw_structure`` — EPW v8.4 round-trip check.
2. ``compute_hdd_cdd_f`` — HDD/CDD from hourly dry-bulb F.
3. ``validate_hdd_cdd`` — computed-vs-expected within tolerance.

The structural validator is exercised against real EPWs written by
the in-package EPWWriter (we use the same _synthetic_tmy_df helper
the pipeline tests use) so a writer regression surfaces here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cal_resilience.weather_library import (
    T24_ZONES_V0_1,
    EPWGenerationRequest,
    EPWWriter,
    compute_hdd_cdd_f,
    validate_epw_structure,
    validate_hdd_cdd,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _synthetic_tmy_df(*, base_temp_c: float = 15.0) -> pd.DataFrame:
    """8760 hourly rows with a controllable mean dry-bulb in Celsius."""
    times = pd.date_range(start="1985-01-01 00:00", periods=8760, freq="h")
    hour_of_year = np.arange(8760, dtype=float)
    daily = np.sin(2 * np.pi * (hour_of_year % 24) / 24.0)
    seasonal = np.sin(2 * np.pi * hour_of_year / 8760.0)
    return pd.DataFrame(
        {
            "time": times,
            "Air Temperature at 2m": base_temp_c + 8.0 * seasonal + 5.0 * daily,
            "Dew point temperature": (base_temp_c - 5) + 5.0 * seasonal + 2.0 * daily,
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


def _write_synthetic_epw(out_path: Path) -> Path:
    """Helper: write a real EPW via EPWWriter at out_path."""
    df = _synthetic_tmy_df()
    zone = T24_ZONES_V0_1[3][0]  # Oakland
    request = EPWGenerationRequest(
        zone_id=3,
        horizon_label="baseline",
        period_start=1985,
        period_end=2014,
        scenario=None,
        output_path=out_path,
    )
    writer = EPWWriter(cal_resilience_version="0.1.0", climakitae_version="1.5.2")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    writer.write(
        tmy_df=df,
        zone=zone,
        request=request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=out_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    return out_path


# ---------------------------------------------------------------------------
# validate_epw_structure
# ---------------------------------------------------------------------------


def test_structure_validator_passes_on_real_epw(tmp_path: Path) -> None:
    """An EPW written by EPWWriter should pass the v8.4 structural contract."""
    epw_path = _write_synthetic_epw(tmp_path / "test.epw")
    result = validate_epw_structure(epw_path)
    assert result.ok, f"expected pass, got issues: {result.issues}"
    assert result.header_line_count == 8
    assert result.data_line_count == 8760
    assert result.fields_per_data_row_min == 35
    assert result.fields_per_data_row_max == 35
    assert result.first_data_row_calendar == (1985, 1, 1, 1)
    assert result.last_data_row_calendar == (1985, 12, 31, 24)


def test_structure_validator_flags_missing_data_rows(tmp_path: Path) -> None:
    """Truncating data rows should be reported as a count mismatch."""
    epw_path = _write_synthetic_epw(tmp_path / "test.epw")
    text = epw_path.read_text().splitlines()
    truncated = "\n".join(text[: 8 + 100]) + "\n"  # 8 headers + first 100 data rows
    epw_path.write_text(truncated)
    result = validate_epw_structure(epw_path)
    assert not result.ok
    assert any("data line count is 100" in i for i in result.issues)


def test_structure_validator_flags_wrong_field_count(tmp_path: Path) -> None:
    """Stripping a field from a data row triggers the field-count check."""
    epw_path = _write_synthetic_epw(tmp_path / "test.epw")
    lines = epw_path.read_text().splitlines()
    # Drop the last comma-separated field from data row 0
    fields = lines[8].split(",")
    lines[8] = ",".join(fields[:-1])
    epw_path.write_text("\n".join(lines) + "\n")
    result = validate_epw_structure(epw_path)
    assert not result.ok
    assert any("field count" in i for i in result.issues)


def test_structure_validator_raises_for_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        validate_epw_structure(tmp_path / "does_not_exist.epw")


# ---------------------------------------------------------------------------
# compute_hdd_cdd_f
# ---------------------------------------------------------------------------


def test_hdd_cdd_constant_at_base_yields_zero_both() -> None:
    """If every hour is at base, both HDD and CDD are zero."""
    df = pd.DataFrame({"Air Temperature at 2m": [65.0] * 8760})
    result = compute_hdd_cdd_f(df)
    assert result.hdd_f == pytest.approx(0.0, abs=1e-9)
    assert result.cdd_f == pytest.approx(0.0, abs=1e-9)
    assert result.hours_used == 8760


def test_hdd_cdd_constant_below_base_yields_only_hdd() -> None:
    """One year at constant 55 F = (65-55) * 8760 / 24 = 3650 HDD."""
    df = pd.DataFrame({"Air Temperature at 2m": [55.0] * 8760})
    result = compute_hdd_cdd_f(df)
    assert result.hdd_f == pytest.approx(3650.0, rel=1e-3)
    assert result.cdd_f == pytest.approx(0.0, abs=1e-9)


def test_hdd_cdd_constant_above_base_yields_only_cdd() -> None:
    """One year at constant 75 F = 3650 CDD."""
    df = pd.DataFrame({"Air Temperature at 2m": [75.0] * 8760})
    result = compute_hdd_cdd_f(df)
    assert result.hdd_f == pytest.approx(0.0, abs=1e-9)
    assert result.cdd_f == pytest.approx(3650.0, rel=1e-3)


def test_hdd_cdd_alternative_base() -> None:
    """Alternative base 60 F should make a 55 F series yield (60-55) * 8760 / 24 = 1825 HDD."""
    df = pd.DataFrame({"Air Temperature at 2m": [55.0] * 8760})
    result = compute_hdd_cdd_f(df, base_f=60.0)
    assert result.base_f == 60.0
    assert result.hdd_f == pytest.approx(1825.0, rel=1e-3)


def test_hdd_cdd_alternative_column() -> None:
    df = pd.DataFrame({"db_f": [55.0] * 8760})
    result = compute_hdd_cdd_f(df, dry_bulb_column="db_f")
    assert result.hdd_f == pytest.approx(3650.0, rel=1e-3)


def test_hdd_cdd_missing_column_raises() -> None:
    df = pd.DataFrame({"some_other_field": [1.0]})
    with pytest.raises(ValueError, match="not in DataFrame"):
        compute_hdd_cdd_f(df)


def test_hdd_cdd_empty_column_raises() -> None:
    df = pd.DataFrame({"Air Temperature at 2m": pd.Series([], dtype=float)})
    with pytest.raises(ValueError, match="empty"):
        compute_hdd_cdd_f(df)


# ---------------------------------------------------------------------------
# compute_hdd_cdd_f method= (hourly vs daily_mean)
# ---------------------------------------------------------------------------


def _high_diurnal_df(*, daily_mean_f: float, swing_f: float) -> pd.DataFrame:
    """Build an 8760-row series with a fixed daily mean and a square-wave
    diurnal swing of ``swing_f``. Each day: 12 hours at mean+swing, 12 at
    mean-swing. The daily mean equals ``daily_mean_f`` exactly."""
    pattern = [daily_mean_f + swing_f] * 12 + [daily_mean_f - swing_f] * 12
    return pd.DataFrame({"Air Temperature at 2m": pattern * 365})


def test_hdd_cdd_methods_agree_for_constant_temperature() -> None:
    """When there is no diurnal swing the two methods give identical
    HDD/CDD."""
    df = pd.DataFrame({"Air Temperature at 2m": [70.0] * 8760})
    hourly = compute_hdd_cdd_f(df, method="hourly")
    daily = compute_hdd_cdd_f(df, method="daily_mean")
    assert hourly.hdd_f == pytest.approx(daily.hdd_f, abs=1e-9)
    assert hourly.cdd_f == pytest.approx(daily.cdd_f, abs=1e-9)


def test_hdd_cdd_daily_mean_with_daily_mean_at_base_yields_zero() -> None:
    """Daily mean equals base (65 F) with +/- 20 F swing: daily_mean
    method reports both HDD and CDD as zero because every day's mean
    is exactly at base. The hourly method, in contrast, reports
    substantial HDD AND CDD because of the diurnal excursions."""
    df = _high_diurnal_df(daily_mean_f=65.0, swing_f=20.0)
    daily = compute_hdd_cdd_f(df, method="daily_mean")
    hourly = compute_hdd_cdd_f(df, method="hourly")
    assert daily.hdd_f == pytest.approx(0.0, abs=1e-9)
    assert daily.cdd_f == pytest.approx(0.0, abs=1e-9)
    # Hourly: each day contributes (20 F x 12 h)/24 = 10 deg-days of each
    assert hourly.hdd_f == pytest.approx(3650.0, rel=1e-3)
    assert hourly.cdd_f == pytest.approx(3650.0, rel=1e-3)


def test_hdd_cdd_daily_mean_with_hot_summer_climate() -> None:
    """Daily mean of 75 F with +/- 15 F swing: daily method says
    10 deg-days CDD/day x 365 = 3650 CDD; hourly inflates because
    cool-morning hours add HDD on the same day."""
    df = _high_diurnal_df(daily_mean_f=75.0, swing_f=15.0)
    daily = compute_hdd_cdd_f(df, method="daily_mean")
    hourly = compute_hdd_cdd_f(df, method="hourly")
    # Daily: 365 * (75 - 65) = 3650 CDD; HDD = 0
    assert daily.hdd_f == pytest.approx(0.0, abs=1e-9)
    assert daily.cdd_f == pytest.approx(3650.0, rel=1e-3)
    # Hourly: 12 h at 90 F contributes (90-65)*12 = 300 deg-hrs CDD/day,
    # 12 h at 60 F contributes (65-60)*12 = 60 deg-hrs HDD/day.
    # CDD = 365 * 300 / 24 = 4562.5; HDD = 365 * 60 / 24 = 912.5
    assert hourly.cdd_f == pytest.approx(4562.5, rel=1e-3)
    assert hourly.hdd_f == pytest.approx(912.5, rel=1e-3)


def test_hdd_cdd_default_method_is_hourly() -> None:
    """For backward-compat, omitting method= must mean hourly."""
    df = _high_diurnal_df(daily_mean_f=65.0, swing_f=20.0)
    default = compute_hdd_cdd_f(df)
    hourly = compute_hdd_cdd_f(df, method="hourly")
    assert default.hdd_f == pytest.approx(hourly.hdd_f, abs=1e-9)
    assert default.cdd_f == pytest.approx(hourly.cdd_f, abs=1e-9)


def test_validate_hdd_cdd_respects_method() -> None:
    """validate_hdd_cdd must thread the method down to compute_hdd_cdd_f."""
    from cal_resilience.weather_library import validate_hdd_cdd

    df = _high_diurnal_df(daily_mean_f=75.0, swing_f=15.0)
    # Under daily_mean: CDD == 3650; the expected target 3650 should pass.
    daily_result = validate_hdd_cdd(
        df,
        expected_hdd_f=0.0,
        expected_cdd_f=3650.0,
        tolerance=0.05,
        method="daily_mean",
    )
    assert daily_result.cdd_pass is True
    # Under hourly: CDD ~4562; the same 3650 target should fail at 5% tol.
    hourly_result = validate_hdd_cdd(
        df,
        expected_hdd_f=0.0,
        expected_cdd_f=3650.0,
        tolerance=0.05,
        method="hourly",
    )
    assert hourly_result.cdd_pass is False


def test_validate_hdd_cdd_for_city_defaults_to_daily_mean() -> None:
    """The city wrapper defaults to daily_mean because the CEC fixture
    targets were computed under that convention."""
    from cal_resilience.weather_library import validate_hdd_cdd_for_city

    df = _high_diurnal_df(daily_mean_f=75.0, swing_f=15.0)
    # Pick any ok city; we just want to confirm the method default
    # gives the daily-mean result -- comparing computed values is enough.
    default_result = validate_hdd_cdd_for_city(df, zone_id=1, city_name="Eureka")
    daily = compute_hdd_cdd_f(df, method="daily_mean")
    assert default_result.computed.cdd_f == pytest.approx(daily.cdd_f, abs=1e-9)
    assert default_result.computed.hdd_f == pytest.approx(daily.hdd_f, abs=1e-9)


# ---------------------------------------------------------------------------
# validate_hdd_cdd
# ---------------------------------------------------------------------------


def test_validate_hdd_cdd_passes_within_tolerance() -> None:
    """3650 HDD vs expected 3500 = 4.3% delta, well inside 15% tolerance."""
    df = pd.DataFrame({"Air Temperature at 2m": [55.0] * 8760})
    result = validate_hdd_cdd(df, expected_hdd_f=3500.0, expected_cdd_f=None)
    assert result.hdd_pass is True
    assert result.cdd_pass is None  # expected None -> skipped
    assert result.ok is True


def test_validate_hdd_cdd_fails_outside_tolerance() -> None:
    """3650 HDD vs expected 2000 = 82% delta, well outside 15%."""
    df = pd.DataFrame({"Air Temperature at 2m": [55.0] * 8760})
    result = validate_hdd_cdd(df, expected_hdd_f=2000.0, expected_cdd_f=None)
    assert result.hdd_pass is False
    assert result.ok is False


def test_validate_hdd_cdd_none_expected_returns_computed_only() -> None:
    """No expected targets -> just returns the computed values; .ok is True."""
    df = pd.DataFrame({"Air Temperature at 2m": [55.0] * 8760})
    result = validate_hdd_cdd(df, expected_hdd_f=None, expected_cdd_f=None)
    assert result.hdd_pass is None
    assert result.cdd_pass is None
    assert result.ok is True
    assert result.computed.hdd_f == pytest.approx(3650.0, rel=1e-3)


def test_validate_hdd_cdd_tolerance_is_configurable() -> None:
    """Loosening tolerance to 100% makes a 50% delta pass."""
    df = pd.DataFrame({"Air Temperature at 2m": [55.0] * 8760})
    # 50% over expected: tight tolerance fails, loose passes
    result_strict = validate_hdd_cdd(df, expected_hdd_f=2433.3, expected_cdd_f=None, tolerance=0.10)
    assert result_strict.hdd_pass is False
    result_loose = validate_hdd_cdd(df, expected_hdd_f=2433.3, expected_cdd_f=None, tolerance=1.00)
    assert result_loose.hdd_pass is True


# ---------------------------------------------------------------------------
# validate_epw_file (combined structural + HDD/CDD per file)
# ---------------------------------------------------------------------------


def test_validate_epw_file_structural_only_when_zone_and_city_omitted(tmp_path: Path) -> None:
    """Without zone_id and city_name, validate_epw_file runs only the
    structural check. ok mirrors the structural ok."""
    from cal_resilience.weather_library.validators import validate_epw_file

    epw_path = _write_synthetic_epw(tmp_path / "test.epw")
    result = validate_epw_file(epw_path)
    assert result.path == epw_path
    assert result.zone_id is None
    assert result.city_name is None
    assert result.structural.ok is True
    assert result.hdd_cdd_validation is None
    assert result.ok is True


def test_validate_epw_file_runs_hdd_cdd_when_zone_and_city_given(tmp_path: Path) -> None:
    """With a known (zone_id, city_name), the HDD/CDD comparison runs."""
    from cal_resilience.weather_library.validators import validate_epw_file

    epw_path = _write_synthetic_epw(tmp_path / "cz03_oakland_baseline.epw")
    # CZ 3 Oakland is in the CEC fixture with HDD=2909, CDD=128.
    # Our synthetic EPW has annual-mean dry-bulb 15 C (= 59 F) which
    # is implausibly cool for Oakland; the HDD comparison will likely
    # fail, but the structural + lookup-wiring is what we want to test.
    result = validate_epw_file(
        epw_path,
        zone_id=3,
        city_name="Oakland",
        horizon_label="baseline",
        tolerance=0.99,  # very loose -- we're testing wiring, not numerics
    )
    assert result.structural.ok is True
    assert result.hdd_cdd_validation is not None
    assert result.hdd_cdd_validation.expected_hdd_f == 2909.0
    assert result.hdd_cdd_validation.expected_cdd_f == 128.0


def test_validate_epw_file_skips_hdd_cdd_for_suspect_city(tmp_path: Path) -> None:
    """A city flagged suspect_duplicate in the fixture has lookup_cec_target
    return None; validate_hdd_cdd_for_city then reports None expected
    values, so the comparison is effectively skipped (ok=True via the
    None-passes-skip path)."""
    from cal_resilience.weather_library.validators import validate_epw_file

    epw_path = _write_synthetic_epw(tmp_path / "cz05_santa_maria_baseline.epw")
    result = validate_epw_file(
        epw_path,
        zone_id=5,
        city_name="Santa Maria",  # flagged suspect_duplicate
        horizon_label="baseline",
    )
    assert result.hdd_cdd_validation is not None
    assert result.hdd_cdd_validation.expected_hdd_f is None
    assert result.hdd_cdd_validation.expected_cdd_f is None
    # ok property handles None per-metric pass as "skipped, treat as ok"
    assert result.hdd_cdd_validation.ok is True


def test_validate_epw_file_propagates_structural_failure(tmp_path: Path) -> None:
    """If the EPW is structurally broken, the combined result is not ok."""
    from cal_resilience.weather_library.validators import validate_epw_file

    epw_path = _write_synthetic_epw(tmp_path / "test.epw")
    # Truncate to 50 data rows so the structural validator fires.
    text = epw_path.read_text().splitlines()
    epw_path.write_text("\n".join(text[: 8 + 50]) + "\n")

    result = validate_epw_file(epw_path)
    assert result.structural.ok is False
    assert result.ok is False
    assert any("data line count is 50" in i for i in result.issues)


# ---------------------------------------------------------------------------
# CLI: cal-resilience weather validate
# ---------------------------------------------------------------------------


def _write_epw_with_slug(out_dir: Path, slug: str, horizon_label: str, *, zone_id: int) -> Path:
    """Helper: write an EPW under out_dir / subdir / slug_horizon.epw."""
    df = _synthetic_tmy_df()
    from cal_resilience.weather_library import T24_ZONES_V0_1, EPWGenerationRequest, EPWWriter

    zone = T24_ZONES_V0_1[zone_id][0]  # reference city for the zone
    subdir = "baseline" if horizon_label == "baseline" else "ssp370"
    request = EPWGenerationRequest(
        zone_id=zone_id,
        horizon_label=horizon_label,
        period_start=1985 if horizon_label == "baseline" else 2031,
        period_end=2014 if horizon_label == "baseline" else 2060,
        scenario=None if horizon_label == "baseline" else "ssp3-7.0",
        output_path=out_dir / subdir / f"{slug}_{horizon_label}.epw",
    )
    writer = EPWWriter(cal_resilience_version="0.1.0", climakitae_version="1.5.2")
    request.output_path.parent.mkdir(parents=True, exist_ok=True)
    writer.write(
        tmy_df=df,
        zone=zone,
        request=request,
        simulations_used=("WRF_EC-Earth3_r1i1p1f1",),
        ensemble_aggregation="median",
        output_path=request.output_path,
        generated_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
    )
    return request.output_path


def test_cli_weather_validate_runs_on_an_output_tree(tmp_path: Path) -> None:
    """Walk a small synthetic output dir; the CLI runs to completion
    and prints a per-subdir summary."""
    from typer.testing import CliRunner

    from cal_resilience.cli import app

    # 3 EPWs across two subdirs
    _write_epw_with_slug(tmp_path, "cz03_oakland", "baseline", zone_id=3)
    _write_epw_with_slug(tmp_path, "cz03_oakland", "mid_century", zone_id=3)
    _write_epw_with_slug(tmp_path, "cz12_sacramento", "baseline", zone_id=12)

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "weather",
            "validate",
            "--output-dir",
            str(tmp_path),
            "--tolerance",
            "0.99",  # very loose so synthetic EPWs pass HDD/CDD
        ],
    )
    assert "validating 3 EPWs" in result.stdout
    assert "baseline" in result.stdout
    assert "ssp370" in result.stdout
    # Two subdirs reported in the per-subdir table
    assert "TOTAL" in result.stdout


def test_cli_weather_validate_exits_nonzero_on_failure(tmp_path: Path) -> None:
    """A structurally-broken EPW triggers exit code 1."""
    from typer.testing import CliRunner

    from cal_resilience.cli import app

    bad = _write_epw_with_slug(tmp_path, "cz03_oakland", "baseline", zone_id=3)
    # Break the EPW: truncate to 100 data rows.
    text = bad.read_text().splitlines()
    bad.write_text("\n".join(text[: 8 + 100]) + "\n")

    runner = CliRunner()
    result = runner.invoke(app, ["weather", "validate", "--output-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "FAIL" in result.stdout or "fail" in result.stdout.lower()


def test_cli_weather_validate_exits_one_on_empty_dir(tmp_path: Path) -> None:
    """No EPWs found is treated as exit 1 so CI/automation can flag it."""
    from typer.testing import CliRunner

    from cal_resilience.cli import app

    runner = CliRunner()
    result = runner.invoke(app, ["weather", "validate", "--output-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "no EPWs found" in result.stdout
