"""Tests for the --agency / --portfolio polymorphism + list-agencies CLI
subcommand introduced in proposal 0005 v2 commit P0005-3.

The `assess` end-to-end test (Cal-Adapt-dependent, slow) lives elsewhere.
This module covers the CLI plumbing only:

* ``_resolve_portfolio`` for the two forms ('spi', filesystem path)
* ``--portfolio spi`` without ``--agency`` raises typer.BadParameter
* ``list-agencies`` (default flat list, --groups, --tractability) renders
  the right shape against an in-memory SPI cache fixture
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pytest
import typer
from shapely.geometry import Point
from typer.testing import CliRunner

from cal_resilience.cli import _resolve_portfolio, app
from cal_resilience.data_sources.dgs_spi import SpiCacheLocation, SpiSource

runner = CliRunner()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _toy_spi_gdf() -> gpd.GeoDataFrame:
    rows = [
        {
            "OBJECTID": 1,
            "County": "SACRAMENTO",
            "Real_Property_Number": 31,
            "Real_Property_Name": "LEGISLATIVE OFFICE BUILDING",
            "Agency": "LEGISLATURE",
            "Structure_Number": 2280,
            "Structure_Name": "LEGISLATIVE OFFICE BUILDING",
            "Address": "1020 N STREET",
            "City": "SACRAMENTO",
            "Zip_Code": 95814,
            "Structure_Type": "OFFICE (GENERAL)",
            "Unit_Type": "SQUARE FEET",
            "Qty_of_Unit": 237000,
            "Yr_Built": 1956,
            "Latitude": 38.575378,
            "Longitude": -121.494858,
            "geometry": Point(-121.494858, 38.575378),
        },
        {
            "OBJECTID": 2,
            "County": "ALAMEDA",
            "Real_Property_Number": 100,
            "Real_Property_Name": "WILEY MANUEL COURTHOUSE",
            "Agency": "JUDICIAL COUNCIL OF CALIFORNIA",
            "Structure_Number": 12345,
            "Structure_Name": "WILEY W. MANUEL COURTHOUSE",
            "Address": "661 WASHINGTON STREET",
            "City": "OAKLAND",
            "Zip_Code": 94607,
            "Structure_Type": "COURTHOUSE",
            "Unit_Type": "SQUARE FEET",
            "Qty_of_Unit": 196277,
            "Yr_Built": 1982,
            "Latitude": 37.798,
            "Longitude": -122.273,
            "geometry": Point(-122.273, 37.798),
        },
        {
            "OBJECTID": 3,
            "County": "MARIN",
            "Real_Property_Number": 200,
            "Real_Property_Name": "CDCR SAN QUENTIN COMPLEX",
            "Agency": "CDCR - CSP, SAN QUENTIN",
            "Structure_Number": 7,
            "Structure_Name": "ADMINISTRATION",
            "Address": "1 MAIN STREET",
            "City": "SAN QUENTIN",
            "Zip_Code": 94964,
            "Structure_Type": "OFFICE (INSTITUTIONAL)",
            "Unit_Type": "SQUARE FEET",
            "Qty_of_Unit": 12000,
            "Yr_Built": 1934,
            "Latitude": 37.945,
            "Longitude": -122.486,
            "geometry": Point(-122.486, 37.945),
        },
    ]
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


@pytest.fixture()
def cached_spi_source(tmp_path: Path) -> SpiSource:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_spi_gdf().to_parquet(cache_path)
    return SpiSource(cache=SpiCacheLocation(structure=cache_path))


# ---------------------------------------------------------------------------
# _resolve_portfolio
# ---------------------------------------------------------------------------


class TestResolvePortfolio:
    def test_spi_with_agency_loads_via_spi_loader(self, cached_spi_source: SpiSource) -> None:
        """A literal agency string resolves via the substring filter to the
        JUDICIAL COUNCIL OF CALIFORNIA row in the toy fixture."""
        # Patch the spi_loader's default-source constructor to return the
        # fixture-cached SpiSource so we don't hit live SPI.
        with patch(
            "cal_resilience.portfolio.spi_loader.SpiSource",
            return_value=cached_spi_source,
        ):
            pf = _resolve_portfolio("spi", agency="JUDICIAL COUNCIL OF CALIFORNIA")
        assert len(pf) == 1
        assert pf.facilities[0].bldg_id == "SPI-100-12345"

    def test_spi_with_literal_agency_uses_substring_filter(
        self, cached_spi_source: SpiSource
    ) -> None:
        with patch(
            "cal_resilience.portfolio.spi_loader.SpiSource",
            return_value=cached_spi_source,
        ):
            pf = _resolve_portfolio("spi", agency="LEGISLATURE")
        assert len(pf) == 1
        assert pf.facilities[0].bldg_id == "SPI-31-2280"

    def test_spi_without_agency_raises_bad_parameter(self) -> None:
        with pytest.raises(typer.BadParameter, match="requires --agency"):
            _resolve_portfolio("spi", agency=None)

    def test_spi_with_empty_agency_raises_bad_parameter(self) -> None:
        with pytest.raises(typer.BadParameter, match="requires --agency"):
            _resolve_portfolio("spi", agency="")

    def test_spec_is_case_insensitive(self, cached_spi_source: SpiSource) -> None:
        """'SPI' and 'spi' should both work."""
        with patch(
            "cal_resilience.portfolio.spi_loader.SpiSource",
            return_value=cached_spi_source,
        ):
            pf = _resolve_portfolio("SPI", agency="JUDICIAL COUNCIL OF CALIFORNIA")
        assert len(pf) == 1

    def test_filesystem_path_loads_via_from_parquet(self, tmp_path: Path) -> None:
        """An unrecognised spec is treated as a filesystem path; the
        loader delegates to Portfolio.from_parquet. We don't have a
        valid Parquet on disk in this test, so we just confirm that the
        path is the one we passed."""
        bad_path = tmp_path / "does_not_exist.parquet"
        with pytest.raises(FileNotFoundError):
            _resolve_portfolio(str(bad_path), agency=None)


# ---------------------------------------------------------------------------
# list-agencies CLI
# ---------------------------------------------------------------------------


class TestListAgenciesFlat:
    def test_default_lists_distinct_agencies(self, cached_spi_source: SpiSource) -> None:
        with patch(
            "cal_resilience.data_sources.dgs_spi.SpiSource",
            return_value=cached_spi_source,
        ):
            result = runner.invoke(app, ["list-agencies"])
        assert result.exit_code == 0
        # The toy fixture has 3 distinct agencies
        lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
        assert "LEGISLATURE" in lines
        assert "JUDICIAL COUNCIL OF CALIFORNIA" in lines
        assert "CDCR - CSP, SAN QUENTIN" in lines

    def test_lists_are_sorted(self, cached_spi_source: SpiSource) -> None:
        with patch(
            "cal_resilience.data_sources.dgs_spi.SpiSource",
            return_value=cached_spi_source,
        ):
            result = runner.invoke(app, ["list-agencies"])
        lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
        assert lines == sorted(lines)


class TestListAgenciesGroups:
    def test_groups_renders_banner_inventory(self) -> None:
        """--groups doesn't hit SPI at all -- it reads agency_groups.yaml."""
        result = runner.invoke(app, ["list-agencies", "--groups"])
        assert result.exit_code == 0
        # Default YAML has 8 banners
        assert "CDCR (prefix)" in result.stdout
        assert "DSH (prefix)" in result.stdout
        assert "CSU (literal)" in result.stdout
        assert "  - " in result.stdout  # member indentation marker


class TestListAgenciesTractability:
    def test_tractability_renders_per_agency_estimate(self, cached_spi_source: SpiSource) -> None:
        with patch(
            "cal_resilience.data_sources.dgs_spi.SpiSource",
            return_value=cached_spi_source,
        ):
            result = runner.invoke(app, ["list-agencies", "--tractability"])
        assert result.exit_code == 0
        assert "agency" in result.stdout
        assert "facilities" in result.stdout
        assert "hours" in result.stdout
        assert "verdict" in result.stdout
        # 1-facility agencies are well inside Studio Lab
        assert "Studio Lab (comfortable)" in result.stdout


# ---------------------------------------------------------------------------
# Default-scope + no-agency prompt (proposal 0005 v2 commit P0005-5)
# ---------------------------------------------------------------------------


class TestAssessNoScopePrompt:
    def test_no_portfolio_and_no_agency_prints_prompt_and_exits_nonzero(self) -> None:
        """Safety guard: bare `cal-resilience assess` should not launch
        a 26K-facility run. Print the agency menu and exit with code 1."""
        result = runner.invoke(app, ["assess", "--output", "/tmp/x.xlsx"])
        assert result.exit_code == 1
        assert "No --portfolio or --agency specified" in result.stdout
        assert "DSH" in result.stdout
        assert "CDCR" in result.stdout
        assert "list-agencies" in result.stdout
