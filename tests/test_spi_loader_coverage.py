"""Additional coverage for cal_resilience.portfolio.spi_loader.

These tests target the defensive / edge-case branches not exercised by
``test_portfolio_spi_loader.py``:

* ``_zip_to_5digit`` numeric-overflow and string-parsing paths
  (lines 122-128).
* ``_structure_record_to_facility`` parse-failure fallbacks for
  ``Yr_Built`` / ``Qty_of_Unit`` / ``Latitude`` / ``Longitude``
  (lines 173-174, 184-185, 192-193).
* ``load_dgs_spi_portfolio`` agency-group resolution edge cases: a
  missing ``agency_groups.yaml`` (281-282, 293), a failing
  ``list_agencies`` snapshot (286-290), and the exact-match banner
  branch (305-306).

Fixtures mirror the toy-GeoParquet style of the sibling test module.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point

from cal_resilience.data_sources.dgs_spi import SpiCacheLocation, SpiSource
from cal_resilience.portfolio.spi_loader import (
    _structure_record_to_facility,
    _zip_to_5digit,
    load_dgs_spi_portfolio,
)

# ----------------------------------------------------------------------
# Fixture: reuse the toy-GeoParquet-on-disk pattern
# ----------------------------------------------------------------------


def _toy_structures_gdf() -> gpd.GeoDataFrame:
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
    ]
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


@pytest.fixture
def spi_source(tmp_path: Path) -> SpiSource:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_structures_gdf().to_parquet(cache_path)
    return SpiSource(cache=SpiCacheLocation(structure=cache_path), allow_live_query=False)


# ----------------------------------------------------------------------
# _zip_to_5digit — lines 122-128
# ----------------------------------------------------------------------


def test_zip_int_overflow_and_nan_return_none() -> None:
    """int(nan)/int(inf) raise ValueError/OverflowError -> None (122-123)."""
    assert _zip_to_5digit(float("nan")) is None
    assert _zip_to_5digit(float("inf")) is None


def test_zip_int_and_float_padded() -> None:
    assert _zip_to_5digit(94607) == "94607"
    # A short numeric ZIP is left-padded to five digits.
    assert _zip_to_5digit(210) == "00210"
    # A float ZIP is truncated to its integer part.
    assert _zip_to_5digit(95814.0) == "95814"


def test_zip_string_extracts_digits() -> None:
    """String path (124-128): ZIP+4 hyphenated, whitespace, non-numeric."""
    assert _zip_to_5digit("95814-1234") == "95814"
    assert _zip_to_5digit("  94607  ") == "94607"
    # Fewer than five leading digits -> left-padded.
    assert _zip_to_5digit("210") == "00210"


def test_zip_blank_or_nondigit_string_returns_none() -> None:
    assert _zip_to_5digit("   ") is None  # 125-126: empty after strip
    assert _zip_to_5digit("N/A") is None  # 127-128: no digits at all
    assert _zip_to_5digit(None) is None


# ----------------------------------------------------------------------
# _structure_record_to_facility — parse-failure fallbacks
# ----------------------------------------------------------------------


def _minimal_record(**overrides: object) -> dict:
    record = {
        "Real_Property_Number": 1,
        "Structure_Number": 1,
        "Address": "123 MAIN",
        "City": "FRESNO",
        "County": "FRESNO",
        "Agency": "FOO",
    }
    record.update(overrides)
    return record


def test_yr_built_unparseable_falls_back_to_none() -> None:
    """Non-integer Yr_Built hits the except at 173-174."""
    f = _structure_record_to_facility(_minimal_record(Yr_Built="not-a-year"))
    assert f is not None
    assert f.construction_year is None


def test_qty_of_unit_unparseable_drops_sqft() -> None:
    """Non-numeric Qty_of_Unit (with a sqft Unit_Type) hits 184-185."""
    f = _structure_record_to_facility(_minimal_record(Unit_Type="SQUARE FEET", Qty_of_Unit="lots"))
    assert f is not None
    assert f.building_gross_sf is None


def test_unparseable_coordinates_drop_both_and_geocoding(spi_source: SpiSource) -> None:
    """A bad Latitude nulls both coords and clears the geocoding stamp (192-193)."""
    f = _structure_record_to_facility(_minimal_record(Latitude="not-a-number", Longitude=-119.8))
    assert f is not None
    assert f.latitude is None
    assert f.longitude is None
    assert f.geocoding_source is None
    assert f.geocoding_confidence is None


# ----------------------------------------------------------------------
# load_dgs_spi_portfolio — agency_or_group resolution edge cases
# ----------------------------------------------------------------------


def test_agency_or_group_missing_yaml_falls_back_to_substring(
    spi_source: SpiSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing agency_groups.yaml must not crash the loader: it degrades
    to substring-filter behavior (281-282 -> empty groups -> 293)."""

    def _boom(*_args: object, **_kwargs: object) -> dict:
        raise FileNotFoundError("agency_groups.yaml not found")

    monkeypatch.setattr("cal_resilience.portfolio.agency_groups.load_agency_groups", _boom)
    pf = load_dgs_spi_portfolio(source=spi_source, agency_or_group="JUDICIAL COUNCIL")
    assert len(pf) == 1
    assert pf.facilities[0].bldg_id == "SPI-100-12345"


def test_agency_or_group_list_agencies_failure_still_resolves(
    spi_source: SpiSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If list_agencies() blows up (e.g. corrupt cache) the loader passes
    available_agencies=None to the resolver rather than crashing (286-290),
    then applies exact-match banner filtering (305-306)."""

    # Non-empty groups so the resolution block runs; the object's contents
    # don't matter because resolve_agency is stubbed below.
    monkeypatch.setattr(
        "cal_resilience.portfolio.agency_groups.load_agency_groups",
        lambda *a, **k: {"BANNER": object()},
    )

    captured: dict[str, object] = {}

    def _fake_resolve(name, groups, *, available_agencies=None):  # type: ignore[no-untyped-def]
        captured["available_agencies"] = available_agencies
        # Multi-institution banner result that differs from the input name
        # -> forces the exact-match (isin) branch at 305-306.
        return ["JUDICIAL COUNCIL OF CALIFORNIA", "SOME OTHER AGENCY"]

    monkeypatch.setattr("cal_resilience.portfolio.agency_groups.resolve_agency", _fake_resolve)

    def _raise() -> list[str]:
        raise RuntimeError("corrupt cache")

    monkeypatch.setattr(spi_source, "list_agencies", _raise)

    pf = load_dgs_spi_portfolio(source=spi_source, agency_or_group="BANNER")
    # list_agencies failure was swallowed -> resolver got None.
    assert captured["available_agencies"] is None
    # Exact-match banner branch selected only the courthouse row.
    assert len(pf) == 1
    assert pf.facilities[0].bldg_id == "SPI-100-12345"


def test_agency_or_group_banner_exact_match_excludes_substring_only_rows(
    spi_source: SpiSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The banner branch matches Agency strings exactly (isin), so a
    resolved institution that is only a substring of a row's Agency is
    NOT pulled in (305-306)."""
    monkeypatch.setattr(
        "cal_resilience.portfolio.agency_groups.load_agency_groups",
        lambda *a, **k: {"BANNER": object()},
    )
    # "JUDICIAL COUNCIL" is a substring of the row's Agency but not an exact
    # match; the exact-match isin filter must therefore return nothing.
    monkeypatch.setattr(
        "cal_resilience.portfolio.agency_groups.resolve_agency",
        lambda name, groups, *, available_agencies=None: [
            "JUDICIAL COUNCIL",
            "ANOTHER",
        ],
    )
    monkeypatch.setattr(spi_source, "list_agencies", lambda: ["LEGISLATURE"])
    pf = load_dgs_spi_portfolio(source=spi_source, agency_or_group="BANNER")
    assert len(pf) == 0
