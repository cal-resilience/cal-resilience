"""Tests for cal_resilience.portfolio.resolve — the shared portfolio
resolver used by both the CLI and the prefetch script."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from cal_resilience.portfolio.resolve import (
    PortfolioResolutionError,
    resolve_default_scope,
    resolve_portfolio,
)


def _cfg(default_portfolio="spi", default_agency=None):
    return SimpleNamespace(
        portfolio=SimpleNamespace(
            default_portfolio=default_portfolio, default_agency=default_agency
        )
    )


# ----------------------------------------------------------------------
# resolve_default_scope
# ----------------------------------------------------------------------


def test_scope_explicit_portfolio_passthrough():
    assert resolve_default_scope("spi", "DSH", _cfg()) == ("spi", "DSH")


def test_scope_agency_only_uses_default_portfolio():
    assert resolve_default_scope(None, "DSH", _cfg(default_portfolio="spi")) == ("spi", "DSH")


def test_scope_neither_no_default_agency_signals_prompt():
    assert resolve_default_scope(None, None, _cfg(default_agency=None)) == (None, None)


def test_scope_neither_with_default_agency_runs_it():
    assert resolve_default_scope(None, None, _cfg(default_agency="DSH")) == ("spi", "DSH")


# ----------------------------------------------------------------------
# resolve_portfolio dispatch
# ----------------------------------------------------------------------


def test_resolve_spi_requires_agency():
    with pytest.raises(PortfolioResolutionError, match="requires --agency"):
        resolve_portfolio("spi", agency=None)


def test_resolve_parquet_path_propagates_filenotfound(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        resolve_portfolio(str(tmp_path / "nope.parquet"))


def test_resolve_unknown_extension_rejected(tmp_path: Path):
    # A .txt (or typo'd) path must give a directed error, not a cryptic
    # parquet failure.
    p = tmp_path / "sites.txt"
    p.write_text("x")
    with pytest.raises(PortfolioResolutionError, match="unsupported"):
        resolve_portfolio(str(p))


def test_resolve_csv_dispatches_to_locations_loader(tmp_path: Path):
    csv = tmp_path / "sites.csv"
    csv.write_text("id,lat,lon\nS1,38.0,-121.0\n")
    pf = resolve_portfolio(str(csv), geocode=False)
    assert pf.source == "user_file"
    assert pf.facilities[0].bldg_id == "USER-S1"


def test_resolve_geojson_dispatches_to_locations_loader(tmp_path: Path):
    gj = tmp_path / "sites.geojson"
    gj.write_text(
        '{"type":"FeatureCollection","features":[{"type":"Feature",'
        '"geometry":{"type":"Point","coordinates":[-121.0,38.0]},'
        '"properties":{"id":"G1"}}]}'
    )
    pf = resolve_portfolio(str(gj), geocode=False)
    assert pf.facilities[0].bldg_id == "USER-G1"


def test_resolve_spi_uses_spi_loader(tmp_path: Path):
    # Patch the loader so we don't hit the network; assert dispatch only.
    with patch("cal_resilience.portfolio.spi_loader.load_dgs_spi_portfolio") as mock_load:
        mock_load.return_value = "PF"
        assert resolve_portfolio("spi", agency="DSH") == "PF"
        mock_load.assert_called_once_with(agency_or_group="DSH")
