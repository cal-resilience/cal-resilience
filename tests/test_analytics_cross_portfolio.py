"""Tests for cal_resilience.analytics.cross_portfolio."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cal_resilience.analytics.cross_portfolio import (
    compare_metadata,
    coverage_gap_analysis,
    find_geographic_overlap,
)
from cal_resilience.cli import app
from cal_resilience.portfolio.schema import Facility, Portfolio

runner = CliRunner()

# ----------------------------------------------------------------------
# Fixtures — minimal facilities with the fields the comparison touches
# ----------------------------------------------------------------------

# One Sacramento building, recorded in two portfolios ~40 m apart.
_SAC_A = Facility(
    bldg_id="SITE-17",
    bldg_name="Downtown Sacramento Building",
    address="100 First St",
    city="Sacramento",
    county="Sacramento",
    property_type="Courthouse",
    construction_year=1965,
    building_gross_sf=300_000.0,
    latitude=38.5816,
    longitude=-121.4936,
)
_SAC_SPI = Facility(
    bldg_id="SPI-31-2280",
    bldg_name="DOWNTOWN SACRAMENTO BUILDING",
    address="100 FIRST STREET",
    city="Sacramento",
    county="SACRAMENTO",  # SPI stores uppercase; comparison casefolds
    property_type="Courthouse",
    construction_year=1966,  # off by one — a real metadata discrepancy
    building_gross_sf=305_000.0,
    latitude=38.5820,
    longitude=-121.4936,
)

# A facility far from any counterpart (Los Angeles).
_LA_A = Facility(
    bldg_id="SITE-12",
    bldg_name="Downtown Los Angeles Building",
    address="200 Second St",
    city="Los Angeles",
    county="Los Angeles",
    latitude=34.0577,
    longitude=-118.2430,
)

# A facility with no coordinates — cannot be matched.
_NO_COORDS = Facility(
    bldg_id="DEMO-X9",
    bldg_name="Ungeocoded annex",
    address="1 Unknown Way",
    city="Nowhere",
    county="Kern",
)


def _dist_m(pair) -> float:
    return compare_metadata(pair)["distance_km"] * 1000.0


# ----------------------------------------------------------------------
# find_geographic_overlap
# ----------------------------------------------------------------------


def test_overlap_matches_colocated_facilities():
    pairs = find_geographic_overlap([_SAC_A, _LA_A], [_SAC_SPI])
    assert len(pairs) == 1
    a, b = pairs[0]
    assert a.bldg_id == "SITE-17"
    assert b.bldg_id == "SPI-31-2280"
    assert _dist_m(pairs[0]) < 100  # ~44 m apart


def test_overlap_respects_threshold():
    # LA and Sacramento are ~600 km apart; nothing matches at 0.5 km.
    assert find_geographic_overlap([_LA_A], [_SAC_SPI]) == []


def test_overlap_accepts_portfolio_objects():
    a = Portfolio(facilities=[_SAC_A])
    b = Portfolio(facilities=[_SAC_SPI])
    assert len(find_geographic_overlap(a, b)) == 1


def test_overlap_skips_uncoordinated():
    pairs = find_geographic_overlap([_NO_COORDS], [_SAC_SPI])
    assert pairs == []


def test_overlap_is_one_to_one_nearest_first():
    # Two b-candidates near one a. Only the closest should be paired,
    # and each facility is used at most once.
    near = Facility(
        bldg_id="SPI-near",
        bldg_name="near",
        address="x",
        city="Sacramento",
        county="Sacramento",
        latitude=38.5817,  # ~11 m from _SAC_A
        longitude=-121.4936,
    )
    far = Facility(
        bldg_id="SPI-far",
        bldg_name="far",
        address="y",
        city="Sacramento",
        county="Sacramento",
        latitude=38.5824,  # ~89 m — still inside 0.5 km
        longitude=-121.4936,
    )
    pairs = find_geographic_overlap([_SAC_A], [far, near])
    assert len(pairs) == 1
    assert pairs[0][1].bldg_id == "SPI-near"


def test_overlap_result_sorted_by_distance():
    # Two well-separated locations. The first pair is an exact
    # co-location (distance 0); the second is ~330 m apart. Feeding them
    # in reverse order proves the result is ranked by distance, not input
    # order.
    a1 = Facility(  # exact co-location -> distance 0
        bldg_id="A1",
        bldg_name="a1",
        address="x",
        city="c",
        county="Kern",
        latitude=35.0,
        longitude=-119.0,
    )
    b1 = Facility(
        bldg_id="B1",
        bldg_name="b1",
        address="x",
        city="c",
        county="Kern",
        latitude=35.0,
        longitude=-119.0,
    )
    a2 = Facility(  # ~330 m internal offset, far from the first pair
        bldg_id="A2",
        bldg_name="a2",
        address="x",
        city="c",
        county="Kern",
        latitude=36.0,
        longitude=-120.0,
    )
    b2 = Facility(
        bldg_id="B2",
        bldg_name="b2",
        address="x",
        city="c",
        county="Kern",
        latitude=36.003,
        longitude=-120.0,
    )
    pairs = find_geographic_overlap([a2, a1], [b2, b1])
    assert [p[0].bldg_id for p in pairs] == ["A1", "A2"]  # closest first


def test_overlap_rejects_nonpositive_threshold():
    with pytest.raises(ValueError):
        find_geographic_overlap([_SAC_A], [_SAC_SPI], distance_threshold_km=0.0)


# ----------------------------------------------------------------------
# compare_metadata
# ----------------------------------------------------------------------


def test_compare_metadata_surfaces_year_discrepancy():
    cmp = compare_metadata((_SAC_A, _SAC_SPI))
    assert cmp["bldg_id_a"] == "SITE-17"
    assert cmp["bldg_id_b"] == "SPI-31-2280"
    assert cmp["construction_year"] == {
        "a": 1965,
        "b": 1966,
        "delta": 1,
        "match": False,
    }
    assert cmp["building_gross_sf"]["delta"] == pytest.approx(5000.0)
    assert cmp["property_type"]["match"] is True


def test_compare_metadata_casefolds_county():
    # "Sacramento" vs "SACRAMENTO" should count as a match.
    assert compare_metadata((_SAC_A, _SAC_SPI))["county"]["match"] is True


def test_compare_metadata_handles_missing_fields():
    cmp = compare_metadata((_LA_A, _SAC_SPI))
    # _LA_A has no construction_year -> delta/match are None, not errors.
    assert cmp["construction_year"]["a"] is None
    assert cmp["construction_year"]["delta"] is None
    assert cmp["construction_year"]["match"] is None


def test_compare_metadata_distance_none_when_uncoordinated():
    assert compare_metadata((_NO_COORDS, _SAC_SPI))["distance_km"] is None


# ----------------------------------------------------------------------
# coverage_gap_analysis
# ----------------------------------------------------------------------


def test_gap_analysis_counts_and_gaps():
    a = [_SAC_A, _LA_A, _NO_COORDS]
    b = [_SAC_SPI]
    gaps = coverage_gap_analysis(a, b)

    assert gaps["n_a"] == 3
    assert gaps["n_b"] == 1
    assert gaps["n_a_coordinated"] == 2
    assert gaps["n_uncoordinated_a"] == 1
    assert gaps["n_matched"] == 1
    # The LA building is coordinated but has no counterpart in b.
    assert gaps["only_in_a"] == ["SITE-12"]
    assert gaps["only_in_b"] == []
    assert gaps["match_rate_a"] == pytest.approx(0.5)  # 1 of 2 coordinated
    assert gaps["match_rate_b"] == pytest.approx(1.0)


def test_gap_analysis_uncoordinated_not_counted_as_gap():
    # An ungeocoded facility is not a "coverage gap" — it simply can't
    # be matched. It must not appear in only_in_a.
    gaps = coverage_gap_analysis([_NO_COORDS], [_SAC_SPI])
    assert gaps["only_in_a"] == []
    assert gaps["n_uncoordinated_a"] == 1
    assert gaps["match_rate_a"] == 0.0


def test_gap_analysis_empty_portfolio():
    gaps = coverage_gap_analysis([], [_SAC_SPI])
    assert gaps["n_matched"] == 0
    assert gaps["match_rate_a"] == 0.0
    assert gaps["match_rate_b"] == 0.0
    assert gaps["only_in_b"] == ["SPI-31-2280"]


# ----------------------------------------------------------------------
# CLI: analyze cross-portfolio (filesystem-path form, no network)
# ----------------------------------------------------------------------


def _write_portfolio(path: Path, facilities: list[Facility]) -> None:
    Portfolio(facilities=facilities).to_parquet(path)


def test_cli_cross_portfolio_writes_json(tmp_path: Path):
    pa = tmp_path / "a.parquet"
    pb = tmp_path / "b.parquet"
    _write_portfolio(pa, [_SAC_A, _LA_A])
    _write_portfolio(pb, [_SAC_SPI])
    out = tmp_path / "nested" / "xp.json"  # nested dir must be created

    result = runner.invoke(
        app,
        [
            "analyze",
            "cross-portfolio",
            "--primary-portfolio",
            str(pa),
            "--comparison-portfolio",
            str(pb),
            "--output",
            str(out),
            "--log-level",
            "WARNING",
        ],
    )
    assert result.exit_code == 0, result.stdout
    assert "matched 1 pair(s)" in result.stdout

    payload = json.loads(out.read_text())
    assert payload["summary"]["n_matched"] == 1
    assert payload["summary"]["only_in_a"] == ["SITE-12"]
    assert payload["matched_pairs"][0]["construction_year"]["delta"] == 1


def test_cli_cross_portfolio_summary_only(tmp_path: Path):
    pa = tmp_path / "a.parquet"
    pb = tmp_path / "b.parquet"
    _write_portfolio(pa, [_SAC_A])
    _write_portfolio(pb, [_SAC_SPI])

    result = runner.invoke(
        app,
        [
            "analyze",
            "cross-portfolio",
            "--primary-portfolio",
            str(pa),
            "--comparison-portfolio",
            str(pb),
            "--log-level",
            "WARNING",
        ],
    )
    assert result.exit_code == 0, result.stdout
    assert "matched 1 pair(s)" in result.stdout


def test_cli_cross_portfolio_spi_without_agency_errors(tmp_path: Path):
    # 'spi' side with no --agency must fail via _resolve_portfolio's guard.
    pb = tmp_path / "b.parquet"
    _write_portfolio(pb, [_SAC_SPI])
    result = runner.invoke(
        app,
        [
            "analyze",
            "cross-portfolio",
            "--primary-portfolio",
            "spi",
            "--comparison-portfolio",
            str(pb),
        ],
    )
    assert result.exit_code != 0
