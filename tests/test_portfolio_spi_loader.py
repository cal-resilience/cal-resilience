"""Tests for cal_resilience.portfolio.spi_loader.load_dgs_spi_portfolio."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point

from cal_resilience.data_sources.dgs_spi import SpiCacheLocation, SpiSource
from cal_resilience.portfolio.schema import Portfolio
from cal_resilience.portfolio.spi_loader import (
    STRUCTURE_TYPE_TO_PROPERTY_TYPE,
    _structure_record_to_facility,
    _structure_type_to_property,
    load_dgs_spi_portfolio,
)

# ----------------------------------------------------------------------
# Fixture: a tiny SPI Structure-layer GeoParquet on disk
# ----------------------------------------------------------------------


def _toy_structures_gdf() -> gpd.GeoDataFrame:
    rows = [
        # Office building — full Tier 1 + structure type maps to "Office"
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
            "Elevation": 21.23,
            "geometry": Point(-121.494858, 38.575378),
        },
        # Courthouse (Judicial Council) — maps to "Courthouse"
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
            "Elevation": 5.0,
            "geometry": Point(-122.273, 37.798),
        },
        # Barn — maps to "Other"
        {
            "OBJECTID": 3,
            "County": "EL DORADO",
            "Real_Property_Number": 7,
            "Real_Property_Name": "CTC PARCEL - EL DORADO COUNTY",
            "Agency": "TAHOE CONSERVANCY, CALIF",
            "Structure_Number": 50931,
            "Structure_Name": "VAN SICKLE - BARN & CABINS",
            "Address": "3828 MONTREAL ROAD",
            "City": "SOUTH LAKE TAHOE",
            "Zip_Code": 96150,
            "Structure_Type": "BARN",
            "Unit_Type": "SQUARE FEET",
            "Qty_of_Unit": 8380,
            "Yr_Built": 1860,
            "Latitude": 38.953761,
            "Longitude": -119.93868,
            "Elevation": 6364.16,
            "geometry": Point(-119.93868, 38.953761),
        },
        # Missing required fields (no Address) — should be skipped
        {
            "OBJECTID": 4,
            "County": "FRESNO",
            "Real_Property_Number": 999,
            "Real_Property_Name": "INCOMPLETE RECORD",
            "Agency": "FOO",
            "Structure_Number": 1,
            "Structure_Name": "BAD RECORD",
            "Address": None,
            "City": "FRESNO",
            "Zip_Code": 93701,
            "Structure_Type": "OFFICE (GENERAL)",
            "Unit_Type": "SQUARE FEET",
            "Qty_of_Unit": 1000,
            "Yr_Built": None,
            "Latitude": 36.7,
            "Longitude": -119.8,
            "Elevation": 100.0,
            "geometry": Point(-119.8, 36.7),
        },
    ]
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


@pytest.fixture
def spi_source(tmp_path: Path) -> SpiSource:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_structures_gdf().to_parquet(cache_path)
    return SpiSource(cache=SpiCacheLocation(structure=cache_path), allow_live_query=False)


# ----------------------------------------------------------------------
# Structure_Type -> property_type mapping
# ----------------------------------------------------------------------


def test_office_general_maps_to_office() -> None:
    assert _structure_type_to_property("OFFICE (GENERAL)") == "Office"


def test_courthouse_maps_to_courthouse() -> None:
    assert _structure_type_to_property("COURTHOUSE") == "Courthouse"


def test_relocatable_office_maps_to_modular() -> None:
    assert _structure_type_to_property("RELOCATABLE OFFICE") == "Modular"


def test_warehouse_maps_to_warehouse_storage() -> None:
    assert _structure_type_to_property("STORAGE BUILDING") == "Warehouse/Storage"


def test_unknown_type_maps_to_other() -> None:
    assert _structure_type_to_property("BARN") == "Other"
    assert _structure_type_to_property("LABORATORY") == "Other"
    assert _structure_type_to_property("CLASSROOM") == "Other"


def test_none_structure_type_maps_to_other() -> None:
    assert _structure_type_to_property(None) == "Other"
    assert _structure_type_to_property("") == "Other"


def test_mapping_table_uses_only_valid_property_types() -> None:
    """The mapping table can't reference enum values that don't exist."""
    valid_property_types = {
        "Courthouse",
        "Office",
        "Jail",
        "Parking Lot",
        "Parking Structure",
        "Modular",
        "Warehouse/Storage",
        "Land",
        "Other",
    }
    for spi_type, mapped in STRUCTURE_TYPE_TO_PROPERTY_TYPE.items():
        assert mapped in valid_property_types, f"{spi_type!r} -> {mapped!r}"


# ----------------------------------------------------------------------
# Single-record conversion
# ----------------------------------------------------------------------


def test_record_to_facility_basic_office() -> None:
    record = {
        "Real_Property_Number": 31,
        "Structure_Number": 2280,
        "Structure_Name": "LEGISLATIVE OFFICE BUILDING",
        "Real_Property_Name": "LEGISLATIVE OFFICE BUILDING",
        "Address": "1020 N STREET",
        "City": "SACRAMENTO",
        "County": "SACRAMENTO",
        "Zip_Code": 95814,
        "Agency": "LEGISLATURE",
        "Structure_Type": "OFFICE (GENERAL)",
        "Unit_Type": "SQUARE FEET",
        "Qty_of_Unit": 237000,
        "Yr_Built": 1956,
        "Latitude": 38.575378,
        "Longitude": -121.494858,
    }
    f = _structure_record_to_facility(record)
    assert f is not None
    assert f.bldg_id == "SPI-31-2280"
    assert f.bldg_name == "LEGISLATIVE OFFICE BUILDING"
    assert f.address == "1020 N STREET"
    assert f.city == "SACRAMENTO"
    assert f.county == "Sacramento"  # title-case normalised
    assert f.zip_code == "95814"
    assert f.organization == "LEGISLATURE"
    assert f.ownership == "Owned"
    assert f.property_type == "Office"
    assert f.construction_year == 1956
    assert f.building_gross_sf == 237000.0
    assert f.latitude == pytest.approx(38.575378)
    assert f.longitude == pytest.approx(-121.494858)
    assert f.geocoding_source == "dgs_spi"
    assert f.geocoding_confidence == 1.0


def test_record_to_facility_missing_address_returns_none() -> None:
    record = {
        "Real_Property_Number": 999,
        "Structure_Number": 1,
        "Address": None,
        "City": "FRESNO",
        "Agency": "FOO",
    }
    assert _structure_record_to_facility(record) is None


def test_record_to_facility_missing_id_returns_none() -> None:
    record = {
        "Real_Property_Number": None,
        "Structure_Number": 1,
        "Address": "123 MAIN",
        "City": "FRESNO",
    }
    assert _structure_record_to_facility(record) is None


def test_record_to_facility_unknown_unit_type_drops_sqft() -> None:
    """If SPI ever publishes Qty_of_Unit in non-sqft, the loader doesn't lie."""
    record = {
        "Real_Property_Number": 1,
        "Structure_Number": 1,
        "Address": "123 MAIN",
        "City": "FRESNO",
        "County": "FRESNO",
        "Agency": "FOO",
        "Unit_Type": "ACRES",
        "Qty_of_Unit": 5,
        "Latitude": 36.7,
        "Longitude": -119.8,
    }
    f = _structure_record_to_facility(record)
    assert f is not None
    assert f.building_gross_sf is None


def test_record_to_facility_falls_back_to_real_property_name() -> None:
    record = {
        "Real_Property_Number": 31,
        "Structure_Number": 2280,
        "Structure_Name": None,
        "Real_Property_Name": "LEGISLATIVE OFFICE BUILDING",
        "Address": "1020 N STREET",
        "City": "SACRAMENTO",
        "Agency": "LEGISLATURE",
    }
    f = _structure_record_to_facility(record)
    assert f is not None
    assert f.bldg_name == "LEGISLATIVE OFFICE BUILDING"


def test_record_to_facility_yr_built_blank_passes_through_as_none() -> None:
    record = {
        "Real_Property_Number": 1,
        "Structure_Number": 1,
        "Address": "123 MAIN",
        "City": "FRESNO",
        "Agency": "FOO",
        "Yr_Built": None,
    }
    f = _structure_record_to_facility(record)
    assert f is not None
    assert f.construction_year is None


# ----------------------------------------------------------------------
# load_dgs_spi_portfolio — happy path
# ----------------------------------------------------------------------


def test_loader_returns_portfolio(spi_source: SpiSource) -> None:
    pf = load_dgs_spi_portfolio(source=spi_source)
    assert isinstance(pf, Portfolio)
    assert pf.source == "dgs_spi"
    # 4 toy records, 1 missing address → 3 valid
    assert len(pf) == 3
    bldg_ids = {f.bldg_id for f in pf.facilities}
    assert bldg_ids == {"SPI-31-2280", "SPI-100-12345", "SPI-7-50931"}


def test_loader_filters_by_agency(spi_source: SpiSource) -> None:
    pf = load_dgs_spi_portfolio(source=spi_source, agency="JUDICIAL COUNCIL")
    assert len(pf) == 1
    assert pf.facilities[0].bldg_id == "SPI-100-12345"


def test_loader_filters_by_county_case_insensitive(spi_source: SpiSource) -> None:
    pf = load_dgs_spi_portfolio(source=spi_source, county="alameda")
    assert len(pf) == 1
    assert pf.facilities[0].county == "Alameda"


def test_loader_filter_combinations_intersect(spi_source: SpiSource) -> None:
    pf = load_dgs_spi_portfolio(
        source=spi_source,
        agency="LEGISLATURE",
        county="SACRAMENTO",
    )
    assert len(pf) == 1
    pf = load_dgs_spi_portfolio(
        source=spi_source,
        agency="JUDICIAL COUNCIL",
        county="SACRAMENTO",
    )
    assert len(pf) == 0  # no Judicial Council row in Sacramento in the toy set


def test_loaded_facilities_carry_coordinates(spi_source: SpiSource) -> None:
    pf = load_dgs_spi_portfolio(source=spi_source)
    for f in pf.facilities:
        assert f.has_coordinates
        assert f.geocoding_source == "dgs_spi"


def test_loaded_facility_property_types_match_mapping(spi_source: SpiSource) -> None:
    pf = load_dgs_spi_portfolio(source=spi_source)
    by_id = {f.bldg_id: f for f in pf.facilities}
    assert by_id["SPI-31-2280"].property_type == "Office"
    assert by_id["SPI-100-12345"].property_type == "Courthouse"
    assert by_id["SPI-7-50931"].property_type == "Other"


def test_portfolio_summary_works_on_spi_output(spi_source: SpiSource) -> None:
    pf = load_dgs_spi_portfolio(source=spi_source)
    summary = pf.summary()
    assert summary["n_facilities"] == 3
    assert summary["n_geocoded"] == 3
    # 3 distinct counties in the toy fixture
    assert summary["counties"] == 3


# ----------------------------------------------------------------------
# agency_or_group resolution (proposal 0005 v2 commit P0005-2)
# ----------------------------------------------------------------------


def test_loader_agency_or_group_literal_resolves_to_match(
    spi_source: SpiSource,
) -> None:
    """A literal SPI agency string passed via ``agency_or_group`` resolves
    through the resolver and matches the toy fixture's courthouse row. This
    is the path the CLI's --agency flag uses."""
    pf = load_dgs_spi_portfolio(source=spi_source, agency_or_group="JUDICIAL COUNCIL OF CALIFORNIA")
    assert len(pf) == 1
    assert pf.facilities[0].bldg_id == "SPI-100-12345"


def test_loader_agency_or_group_unknown_name_falls_back_to_substring(
    spi_source: SpiSource,
) -> None:
    """An agency name that isn't a banner uses substring-filter behavior,
    same as the legacy ``agency=`` parameter."""
    pf = load_dgs_spi_portfolio(source=spi_source, agency_or_group="JUDICIAL COUNCIL")
    assert len(pf) == 1
    assert pf.facilities[0].bldg_id == "SPI-100-12345"


def test_loader_agency_or_group_case_insensitive_banner_lookup(
    spi_source: SpiSource,
) -> None:
    """Agency lookup is case-insensitive (resolve_agency normalizes)."""
    pf = load_dgs_spi_portfolio(source=spi_source, agency_or_group="judicial council of california")
    assert len(pf) == 1


def test_loader_rejects_both_agency_and_agency_or_group(
    spi_source: SpiSource,
) -> None:
    """Passing both is a caller bug -- the CLI must choose one."""
    with pytest.raises(ValueError, match="at most one"):
        load_dgs_spi_portfolio(source=spi_source, agency="DSH", agency_or_group="CDCR")
