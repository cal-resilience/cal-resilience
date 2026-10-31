"""Tests for cal_resilience.portfolio.locations_loader."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from cal_resilience.portfolio.locations_loader import (
    _row_to_facility,
    load_locations_file,
)

# ----------------------------------------------------------------------
# Fixtures / helpers
# ----------------------------------------------------------------------


class _StubGeocoder:
    """Deterministic offline geocoder: maps any address to a fixed point."""

    provider_name = "stub"

    def __init__(self, lat: float = 38.5, lon: float = -121.5, conf: float = 0.9):
        self._result = (lat, lon, conf)
        self.calls: list[str] = []

    def geocode(self, address: str):
        self.calls.append(address)
        return self._result


def _write_csv(path: Path, rows: list[dict]) -> None:
    pd.DataFrame(rows).to_csv(path, index=False)


# ----------------------------------------------------------------------
# CSV
# ----------------------------------------------------------------------


def test_csv_with_coords(tmp_path: Path):
    p = tmp_path / "sites.csv"
    _write_csv(
        p,
        [
            {
                "id": "A1",
                "name": "HQ",
                "lat": 38.58,
                "lon": -121.49,
                "property_type": "Office",
                "year_built": 1990,
            },
            {"id": "A2", "name": "Annex", "lat": 34.05, "lon": -118.24},
        ],
    )
    pf = load_locations_file(p, geocode=False)
    assert pf.source == "user_file"
    assert len(pf) == 2
    f0 = pf.facilities[0]
    assert f0.bldg_id == "USER-A1"
    assert f0.bldg_name == "HQ"
    assert (f0.latitude, f0.longitude) == (38.58, -121.49)
    assert f0.geocoding_source == "user_file"
    assert f0.geocoding_confidence == 1.0
    assert f0.property_type == "Office"
    assert f0.construction_year == 1990


def test_csv_column_alias_tolerance(tmp_path: Path):
    p = tmp_path / "sites.csv"
    # Full-word headers + alternate coordinate names.
    _write_csv(p, [{"latitude": 37.8, "longitude": -122.27, "facility_name": "Court"}])
    pf = load_locations_file(p, geocode=False)
    assert len(pf) == 1
    assert pf.facilities[0].latitude == 37.8
    assert pf.facilities[0].bldg_name == "Court"


def test_csv_missing_id_uses_row_number(tmp_path: Path):
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"lat": 38.0, "lon": -121.0}, {"lat": 39.0, "lon": -122.0}])
    pf = load_locations_file(p, geocode=False)
    assert [f.bldg_id for f in pf.facilities] == ["USER-1", "USER-2"]


def test_invalid_property_type_becomes_none(tmp_path: Path):
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"lat": 38.0, "lon": -121.0, "type": "Spaceport"}])
    assert load_locations_file(p, geocode=False).facilities[0].property_type is None


def test_numeric_id_not_dotted(tmp_path: Path):
    # An int id column with any blank cell makes pandas type it float64;
    # the id must stay USER-123, not become USER-123.0.
    p = tmp_path / "sites.csv"
    p.write_text("id,lat,lon\n123,38.0,-121.0\n,39.0,-122.0\n")
    pf = load_locations_file(p, geocode=False)
    assert [f.bldg_id for f in pf.facilities] == ["USER-123", "USER-2"]


def test_year_built_unk_becomes_none(tmp_path: Path):
    # Reuses the Facility construction_year validator, which maps UNK -> None.
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"lat": 38.0, "lon": -121.0, "year_built": "UNK"}])
    assert load_locations_file(p, geocode=False).facilities[0].construction_year is None


def test_year_built_float_column_becomes_int(tmp_path: Path):
    # A blank in the year column types it float64; 1990.0 must land as int 1990.
    p = tmp_path / "sites.csv"
    _write_csv(
        p,
        [
            {"lat": 38.0, "lon": -121.0, "year_built": 1990},
            {"lat": 39.0, "lon": -122.0},
        ],
    )
    assert load_locations_file(p, geocode=False).facilities[0].construction_year == 1990


def test_xy_columns_not_treated_as_coordinates(tmp_path: Path):
    # Bare x/y are NOT coordinate aliases; a file with x/y + address stays
    # uncoordinated under --no-geocode rather than being placed at x/y.
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"id": "P1", "x": 500000, "y": 4000000, "address": "1 Main St"}])
    pf = load_locations_file(p, geocode=False)
    assert not pf.facilities[0].has_coordinates


# ----------------------------------------------------------------------
# GeoJSON
# ----------------------------------------------------------------------


def test_geojson_points(tmp_path: Path):
    p = tmp_path / "sites.geojson"
    doc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-121.49, 38.58]},
                "properties": {"id": "G1", "name": "Depot", "county": "sacramento"},
            }
        ],
    }
    p.write_text(json.dumps(doc))
    pf = load_locations_file(p, geocode=False)
    assert len(pf) == 1
    f = pf.facilities[0]
    assert f.bldg_id == "USER-G1"
    assert (f.latitude, f.longitude) == (38.58, -121.49)  # [lon,lat] -> lat,lon
    assert f.county == "Sacramento"  # title-cased


def test_geojson_geometry_overrides_property_coords(tmp_path: Path):
    # For a Point feature the geometry is authoritative over lon/lat in props.
    p = tmp_path / "s.geojson"
    doc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-120.0, 36.0]},
                "properties": {"id": "G", "longitude": -118.0, "latitude": 34.0},
            }
        ],
    }
    p.write_text(json.dumps(doc))
    f = load_locations_file(p, geocode=False).facilities[0]
    assert (f.latitude, f.longitude) == (36.0, -120.0)  # geometry wins


def test_geojson_requires_feature_collection(tmp_path: Path):
    p = tmp_path / "bad.geojson"
    p.write_text(json.dumps({"type": "Point", "coordinates": [0, 0]}))
    with pytest.raises(ValueError, match="FeatureCollection"):
        load_locations_file(p, geocode=False)


# ----------------------------------------------------------------------
# Excel
# ----------------------------------------------------------------------


def test_excel_first_sheet(tmp_path: Path):
    p = tmp_path / "sites.xlsx"
    pd.DataFrame([{"id": "X1", "lat": 36.0, "lon": -119.0, "name": "Yard"}]).to_excel(
        p, index=False
    )
    pf = load_locations_file(p, geocode=False)
    assert len(pf) == 1
    assert pf.facilities[0].bldg_id == "USER-X1"
    assert pf.facilities[0].latitude == 36.0


# ----------------------------------------------------------------------
# Geography: coords vs geocode
# ----------------------------------------------------------------------


def test_address_only_geocoded_with_stub(tmp_path: Path):
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"id": "B1", "address": "1 Main St", "city": "Sacramento"}])
    stub = _StubGeocoder(lat=38.5, lon=-121.5)
    pf = load_locations_file(p, geocode=True, geocoder=stub)
    assert len(stub.calls) == 1
    f = pf.facilities[0]
    assert (f.latitude, f.longitude) == (38.5, -121.5)
    assert f.has_coordinates


def test_coords_present_skips_geocoder(tmp_path: Path):
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"id": "C1", "lat": 38.0, "lon": -121.0, "address": "1 Main St"}])
    stub = _StubGeocoder()
    load_locations_file(p, geocode=True, geocoder=stub)
    assert stub.calls == []  # coords present -> geocoder never called


def test_address_only_no_geocode_leaves_uncoordinated(tmp_path: Path):
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"id": "D1", "address": "1 Main St", "city": "Sacramento"}])
    pf = load_locations_file(p, geocode=False)
    assert len(pf) == 1
    assert not pf.facilities[0].has_coordinates


def test_row_with_neither_coords_nor_address_skipped(tmp_path: Path):
    p = tmp_path / "sites.csv"
    _write_csv(p, [{"id": "E1", "name": "orphan"}, {"id": "E2", "lat": 38.0, "lon": -121.0}])
    pf = load_locations_file(p, geocode=False)
    assert [f.bldg_id for f in pf.facilities] == ["USER-E2"]


# ----------------------------------------------------------------------
# Errors
# ----------------------------------------------------------------------


def test_unsupported_extension_raises(tmp_path: Path):
    p = tmp_path / "sites.txt"
    p.write_text("nope")
    with pytest.raises(ValueError, match="unsupported locations file extension"):
        load_locations_file(p)


def test_row_to_facility_unit():
    # Direct unit check of the row mapper's skip contract.
    assert _row_to_facility({"id": "z"}, 1) is None  # no coords, no address
    f = _row_to_facility({"latitude": 38.0, "longitude": -121.0}, 5)
    assert f is not None and f.bldg_id == "USER-5"
