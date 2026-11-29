"""End-to-end tests for the cal-resilience tier2 CLI subcommands."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cal_resilience.cli import app
from cal_resilience.tier2 import DETAILS_DIR_ENV

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "tier_2"


@pytest.fixture()
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture()
def fixtures_env(monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(DETAILS_DIR_ENV, str(FIXTURES_DIR))
    return FIXTURES_DIR


class TestValidateCommand:
    def test_validates_99_a1_fixture(self, runner: CliRunner) -> None:
        result = runner.invoke(app, ["tier2", "validate", str(FIXTURES_DIR / "DEMO-A1.yaml")])
        assert result.exit_code == 0
        assert "ok:" in result.stdout
        assert "DEMO-A1" in result.stdout

    def test_missing_file_exits_1(self, runner: CliRunner, tmp_path: Path) -> None:
        result = runner.invoke(app, ["tier2", "validate", str(tmp_path / "absent.yaml")])
        assert result.exit_code == 1
        assert "does not exist" in result.stderr or "does not exist" in result.stdout

    def test_invalid_schema_exits_1(self, runner: CliRunner, tmp_path: Path) -> None:
        bad = tmp_path / "bad.yaml"
        bad.write_text("bldg_id: 'X'\nbogus_extra_field: 42\n")
        result = runner.invoke(app, ["tier2", "validate", str(bad)])
        assert result.exit_code == 1


class TestListCommand:
    def test_lists_fixtures(self, runner: CliRunner, fixtures_env: Path) -> None:
        result = runner.invoke(app, ["tier2", "list"])
        assert result.exit_code == 0
        for bid in ("DEMO-A1", "DEMO-B1", "DEMO-C1", "DEMO-D1"):
            assert bid in result.stdout

    def test_show_completeness_includes_percentages(
        self, runner: CliRunner, fixtures_env: Path
    ) -> None:
        result = runner.invoke(app, ["tier2", "list", "--show-completeness"])
        assert result.exit_code == 0
        assert "completeness" in result.stdout
        assert "/" in result.stdout  # field counts like "68 / 82"
        assert "%" in result.stdout

    def test_missing_env_var_exits_1(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(DETAILS_DIR_ENV, raising=False)
        result = runner.invoke(app, ["tier2", "list"])
        assert result.exit_code == 1


class TestInspectCommand:
    def test_inspects_high_completeness_record(self, runner: CliRunner, fixtures_env: Path) -> None:
        result = runner.invoke(app, ["tier2", "inspect", "DEMO-A1"])
        assert result.exit_code == 0
        assert "Tier 2 Detail: DEMO-A1" in result.stdout
        assert "Building Characterization" in result.stdout
        assert "Operational Sensitivity" in result.stdout
        assert "stories_above_grade" in result.stdout
        # Sections with no populated fields are omitted; for DEMO-A1
        # everything should appear.
        assert "Resilience interventions" in result.stdout

    def test_inspects_low_completeness_omits_empty_sections(
        self, runner: CliRunner, fixtures_env: Path
    ) -> None:
        result = runner.invoke(app, ["tier2", "inspect", "DEMO-C1"])
        assert result.exit_code == 0
        # DEMO-C1 only populates Building section.
        assert "Building Characterization" in result.stdout
        # Sections that are entirely None should be skipped.
        assert "Operational Sensitivity" not in result.stdout

    def test_missing_record_exits_1(self, runner: CliRunner, fixtures_env: Path) -> None:
        result = runner.invoke(app, ["tier2", "inspect", "ZZ-Z9"])
        assert result.exit_code == 1
        assert "no Tier 2 record" in result.stdout
