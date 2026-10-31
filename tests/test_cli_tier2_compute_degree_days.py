"""CLI tests for `cal-resilience tier2 compute-degree-days`.

The Cal-Adapt fetch is mocked via the ``fake_cal_adapt`` fixture in
``conftest.py`` so the test suite runs without S3 access. Every test
in this file is a unit test by design — the CLI's full code path
(arg parsing, portfolio lookup, base generation, degree-day
computation, percentile aggregation, CSV write) executes against
synthetic in-memory data in seconds, not minutes.

Live-data integration coverage belongs in a separate
``@pytest.mark.slow`` test if it is needed at all.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
from typer.testing import CliRunner

from cal_resilience.cli import app

# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from text for stable substring matching."""
    return _ANSI_ESCAPE_RE.sub("", text)


# ----------------------------------------------------------------------
# Help-text smoke
#
# These do not call the data-fetch code path, so they don't take a
# fake_cal_adapt fixture. Assertions are ANSI-stripped and check
# unprefixed option names so they survive Typer's rich line-wrapping
# (which can split `--bldg-id` into `--bldg-` + `id`).
# ----------------------------------------------------------------------


def test_help_text_lists_compute_degree_days_under_tier2() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["tier2", "--help"])
    assert result.exit_code == 0
    assert "compute-degree-days" in _strip_ansi(result.stdout)


def test_compute_degree_days_help_text_lists_every_option() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["tier2", "compute-degree-days", "--help"])
    assert result.exit_code == 0
    clean = _strip_ansi(result.stdout)
    # Strip the leading dashes; Typer can wrap `--bldg-id` to `--bldg-\nid`
    # and other rich-formatting quirks. The unprefixed name is stable.
    for option_name in (
        "bldg-id",
        "base-min",
        "base-max",
        "base-step",
        "indicator-type",
        "horizons",
        "aggregation",
        "portfolio",
        "output",
    ):
        assert option_name in clean, f"--{option_name} not found in help text"


def test_aggregation_flag_help_documents_default_both() -> None:
    """Help text shows the default for --aggregation is 'both'."""
    runner = CliRunner()
    result = runner.invoke(app, ["tier2", "compute-degree-days", "--help"])
    assert result.exit_code == 0
    clean = _strip_ansi(result.stdout)
    assert "aggregation" in clean
    # Typer renders defaults as `[default: both]` in the help table.
    assert "default: both" in clean


# ----------------------------------------------------------------------
# End-to-end with mocked Cal-Adapt fetch
# ----------------------------------------------------------------------


def test_writes_csv_with_expected_long_format(
    fake_cal_adapt, toy_portfolio_parquet: Path, tmp_path: Path
) -> None:
    """Mocked fetch -> compute -> CSV path; check structure of output."""
    output_path = tmp_path / "out.csv"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--base-min",
            "60",
            "--base-max",
            "70",
            "--base-step",
            "5",
            "--indicator-type",
            "cdd",
            "--horizons",
            "baseline",
            "--aggregation",
            "annual",
            "--portfolio",
            str(toy_portfolio_parquet),
            "--output",
            str(output_path),
        ],
    )
    assert result.exit_code == 0, result.stdout + (result.stderr or "")
    assert output_path.exists()

    # Fake source was actually consulted
    assert len(fake_cal_adapt.fetch_calls) >= 1
    variables_fetched = {c["variable"] for c in fake_cal_adapt.fetch_calls}
    assert "tasmax" in variables_fetched
    assert "tasmin" in variables_fetched

    df = pd.read_csv(output_path)
    expected_cols = {
        "indicator",
        "aggregation",
        "horizon",
        "year",
        "month",
        "percentile",
        "value",
    }
    assert expected_cols.issubset(df.columns)
    # 3 bases (60, 65, 70) x 1 horizon x 30 years x 3 percentiles = 270 rows
    assert len(df) == 3 * 30 * 3
    assert set(df["indicator"].unique()) == {"cdd_60f", "cdd_65f", "cdd_70f"}
    assert set(df["horizon"].unique()) == {"baseline"}
    assert (df["aggregation"] == "annual").all()
    assert df["month"].isna().all()


def test_aggregation_monthly_emits_12_months_per_year(
    fake_cal_adapt, toy_portfolio_parquet: Path, tmp_path: Path
) -> None:
    output_path = tmp_path / "out_monthly.csv"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--base-min",
            "65",
            "--base-max",
            "70",
            "--base-step",
            "5",
            "--indicator-type",
            "cdd",
            "--horizons",
            "baseline",
            "--aggregation",
            "monthly",
            "--portfolio",
            str(toy_portfolio_parquet),
            "--output",
            str(output_path),
        ],
    )
    assert result.exit_code == 0, result.stdout + (result.stderr or "")
    df = pd.read_csv(output_path)
    # 2 bases x 30 years x 12 months x 3 percentiles = 2160 rows
    assert len(df) == 2 * 30 * 12 * 3
    assert (df["aggregation"] == "monthly").all()
    assert sorted(df["month"].dropna().unique().tolist()) == list(range(1, 13))


def test_aggregation_both_emits_monthly_and_annual_rows(
    fake_cal_adapt, toy_portfolio_parquet: Path, tmp_path: Path
) -> None:
    output_path = tmp_path / "out_both.csv"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--base-min",
            "65",
            "--base-max",
            "70",
            "--base-step",
            "5",
            "--indicator-type",
            "cdd",
            "--horizons",
            "baseline",
            "--aggregation",
            "both",
            "--portfolio",
            str(toy_portfolio_parquet),
            "--output",
            str(output_path),
        ],
    )
    assert result.exit_code == 0, result.stdout + (result.stderr or "")
    df = pd.read_csv(output_path)
    # 2 bases x 30 years x (12 monthly + 1 annual) x 3 percentiles = 2340 rows
    assert len(df) == 2 * 30 * 13 * 3
    assert set(df["aggregation"].unique()) == {"monthly", "annual"}
    annual_rows = df[df["aggregation"] == "annual"]
    monthly_rows = df[df["aggregation"] == "monthly"]
    assert annual_rows["month"].isna().all()
    assert sorted(monthly_rows["month"].dropna().unique().tolist()) == list(range(1, 13))


def test_indicator_type_both_emits_cdd_and_hdd_rows(
    fake_cal_adapt, toy_portfolio_parquet: Path, tmp_path: Path
) -> None:
    output_path = tmp_path / "out.csv"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--base-min",
            "60",
            "--base-max",
            "65",
            "--base-step",
            "5",
            "--indicator-type",
            "both",
            "--horizons",
            "baseline",
            "--aggregation",
            "annual",
            "--portfolio",
            str(toy_portfolio_parquet),
            "--output",
            str(output_path),
        ],
    )
    assert result.exit_code == 0, result.stdout + (result.stderr or "")
    df = pd.read_csv(output_path)
    indicators = set(df["indicator"].unique())
    assert {"cdd_60f", "cdd_65f", "hdd_60f", "hdd_65f"} == indicators


# ----------------------------------------------------------------------
# Error paths
#
# These do not need fake_cal_adapt — they exit before the fetch code
# runs. Keeping the fixture out makes it explicit that no live fetch
# is even possible from these paths.
# ----------------------------------------------------------------------


def test_missing_portfolio_exits_1(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--portfolio",
            str(tmp_path / "missing.parquet"),
        ],
    )
    assert result.exit_code == 1


def test_unknown_bldg_id_exits_1(toy_portfolio_parquet: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "DOES-NOT-EXIST",
            "--portfolio",
            str(toy_portfolio_parquet),
        ],
    )
    assert result.exit_code == 1


def test_invalid_indicator_type_exits_with_bad_parameter(
    toy_portfolio_parquet: Path,
) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--portfolio",
            str(toy_portfolio_parquet),
            "--indicator-type",
            "xdd",
        ],
    )
    assert result.exit_code != 0


def test_invalid_aggregation_exits_with_bad_parameter(
    toy_portfolio_parquet: Path,
) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--portfolio",
            str(toy_portfolio_parquet),
            "--aggregation",
            "quarterly",
        ],
    )
    assert result.exit_code != 0


def test_unknown_horizon_id_exits_1(toy_portfolio_parquet: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--portfolio",
            str(toy_portfolio_parquet),
            "--horizons",
            "no_such_horizon",
        ],
    )
    assert result.exit_code == 1


def test_min_equal_max_base_exits_1(fake_cal_adapt, toy_portfolio_parquet: Path) -> None:
    """generate_base_range requires base_min < base_max — the CLI should
    surface that ValueError rather than silently proceeding."""
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "tier2",
            "compute-degree-days",
            "--bldg-id",
            "TEST-001",
            "--base-min",
            "65",
            "--base-max",
            "65",
            "--portfolio",
            str(toy_portfolio_parquet),
        ],
    )
    assert result.exit_code != 0
