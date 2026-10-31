"""Tests for the PortfolioConfig knob (config/portfolio.yaml)."""

from __future__ import annotations

from pathlib import Path

from cal_resilience import load_config
from cal_resilience.config import PortfolioConfig


def test_portfolio_defaults_when_absent():
    # The Pydantic defaults are SPI-first with the no-scope prompt.
    pc = PortfolioConfig()
    assert pc.default_portfolio == "spi"
    assert pc.default_agency is None


def test_shipped_config_is_spi_default():
    cfg = load_config()
    assert cfg.portfolio.default_portfolio == "spi"
    assert cfg.portfolio.default_agency is None


def _copy_required_yamls(dst: Path) -> None:
    src = Path("config")
    for name in ("hazards.yaml", "scenarios.yaml", "thresholds.yaml", "sources.yaml"):
        (dst / name).write_text((src / name).read_text())


def test_load_config_missing_portfolio_yaml_falls_back(tmp_path: Path):
    # A config dir without portfolio.yaml must still load (defaults used).
    _copy_required_yamls(tmp_path)
    cfg = load_config(config_dir=tmp_path)
    assert cfg.portfolio.default_portfolio == "spi"
    assert cfg.portfolio.default_agency is None


def test_load_config_empty_portfolio_yaml_falls_back(tmp_path: Path):
    # A present-but-comment-only portfolio.yaml (user "commented out to use
    # defaults") must fall back to defaults, not crash load_config.
    _copy_required_yamls(tmp_path)
    (tmp_path / "portfolio.yaml").write_text("# default_portfolio: spi\n# default_agency: null\n")
    cfg = load_config(config_dir=tmp_path)
    assert cfg.portfolio.default_portfolio == "spi"
    assert cfg.portfolio.default_agency is None
