"""California coordinate-bounds check (#353).

Two real failures drive this: DGS SPI records with a dropped longitude sign
(SPI-637-59678 in run 008; three more in the 2026-09-24 DGS edit), and a
geocode that put SITE-16 in Nebraska (run 007b). Nothing on any portfolio path
checked a coordinate before the hazards sampled it.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point

from cal_resilience.data_sources.dgs_spi import SpiCacheLocation, SpiSource
from cal_resilience.pipeline import _assess_one_facility
from cal_resilience.portfolio import geocoder
from cal_resilience.portfolio.coordinate_bounds import (
    OUTSIDE_CALIFORNIA_REASON,
    check_coordinate,
    in_california,
)
from cal_resilience.portfolio.schema import Facility
from cal_resilience.portfolio.spi_loader import load_dgs_spi_portfolio

#: The SPI sign flips seen so far, as DGS published them (lat, lon).
REAL_SPI_FLIPS = {
    "SPI-637-59678": (41.702186, 122.641156),  # Siskiyou, run 008
    "SPI-406-34624": (38.934650, 121.052900),  # Placer, 2026-09-24 edit
    "SPI-439-34133": (38.788575, 123.017572),  # Sonoma
    "SPI-398-33780": (40.187280, 123.591140),  # Humboldt
}


class TestCheckCoordinate:
    @pytest.mark.parametrize(
        ("lat", "lon"),
        [
            (38.5754, -121.4949),  # Sacramento
            (41.7558, -124.2026),  # Crescent City, far northwest
            (32.5430, -117.0300),  # San Ysidro, southern edge
            (34.8480, -114.6141),  # Needles, eastern edge
            (34.0380, -120.3720),  # San Miguel Island
            (32.9000, -118.5000),  # San Clemente Island
            (37.6990, -123.0030),  # Southeast Farallon Island
        ],
    )
    def test_california_points_pass(self, lat: float, lon: float) -> None:
        assert check_coordinate(lat, lon) == "ok"

    @pytest.mark.parametrize("bldg_id", sorted(REAL_SPI_FLIPS))
    def test_real_spi_sign_flips_are_recognised(self, bldg_id: str) -> None:
        lat, lon = REAL_SPI_FLIPS[bldg_id]
        assert check_coordinate(lat, lon) == "lon_sign_flipped"

    @pytest.mark.parametrize(
        ("lat", "lon"),
        [
            (41.01, -95.89),  # SITE-16's run-007b geocode (Nebraska)
            (0.0, 0.0),  # null island
            (38.57, 121.49 + 10),  # positive longitude that is NOT a flip of California
            (-38.57, -121.49),  # latitude sign error is not auto-repaired
            (47.6, -122.3),  # Seattle
        ],
    )
    def test_gross_errors_are_outside(self, lat: float, lon: float) -> None:
        assert check_coordinate(lat, lon) == "outside_california"
        assert not in_california(lat, lon)


def _spi_row(rp: int, sn: int, lat: float, lon: float) -> dict:
    return {
        "OBJECTID": sn,
        "County": "PLACER",
        "Real_Property_Number": rp,
        "Real_Property_Name": "CAL FIRE STATION",
        "Agency": "FORESTRY AND FIRE PROTECTION, DEPT OF",
        "Structure_Number": sn,
        "Structure_Name": "BARRACKS",
        "Address": "1 STATION RD",
        "City": "AUBURN",
        "Zip_Code": 95603,
        "Structure_Type": "BARRACKS",
        "Unit_Type": "SQUARE FEET",
        "Qty_of_Unit": 1000,
        "Yr_Built": 1960,
        "Latitude": lat,
        "Longitude": lon,
        "geometry": Point(lon, lat),
    }


@pytest.fixture
def spi_source(tmp_path: Path) -> SpiSource:
    rows = [
        _spi_row(1, 1, 38.9, -121.0),  # fine
        _spi_row(406, 34624, 38.934650, 121.052900),  # dropped sign
        _spi_row(9, 9, 41.01, -95.89),  # outside, not a flip
    ]
    path = tmp_path / "structures.geoparquet"
    gpd.GeoDataFrame(rows, crs="EPSG:4326").to_parquet(path)
    return SpiSource(cache=SpiCacheLocation(structure=path), allow_live_query=False)


class TestSpiLoader:
    def test_dropped_sign_is_corrected_and_marked(self, spi_source, monkeypatch) -> None:
        monkeypatch.setattr(geocoder, "load_manual_coordinates", lambda _p: {})
        by_id = {f.bldg_id: f for f in load_dgs_spi_portfolio(source=spi_source)}

        fixed = by_id["SPI-406-34624"]
        assert fixed.longitude == pytest.approx(-121.052900)
        assert fixed.latitude == pytest.approx(38.934650)
        # Provenance must say the coordinate was altered, not credit DGS as-is.
        assert fixed.geocoding_source == "dgs_spi_lon_sign_corrected"

        assert by_id["SPI-1-1"].geocoding_source == "dgs_spi"
        assert by_id["SPI-1-1"].longitude == pytest.approx(-121.0)

    def test_non_flip_error_is_left_as_published(self, spi_source, monkeypatch) -> None:
        """Only the one known pattern is repaired; anything else is the
        pipeline's to skip, not the loader's to guess at."""
        monkeypatch.setattr(geocoder, "load_manual_coordinates", lambda _p: {})
        by_id = {f.bldg_id: f for f in load_dgs_spi_portfolio(source=spi_source)}
        assert by_id["SPI-9-9"].longitude == pytest.approx(-95.89)
        assert by_id["SPI-9-9"].geocoding_source == "dgs_spi"

    def test_manual_override_wins_over_the_correction(self, spi_source, monkeypatch) -> None:
        monkeypatch.setattr(
            geocoder,
            "load_manual_coordinates",
            lambda _p: {"SPI-406-34624": {"lat": 38.93, "lon": -121.05}},
        )
        by_id = {f.bldg_id: f for f in load_dgs_spi_portfolio(source=spi_source)}
        assert by_id["SPI-406-34624"].longitude == pytest.approx(-121.05)
        assert by_id["SPI-406-34624"].geocoding_source == "manual_coordinates"


class TestPipelineGuard:
    def _assess(self, lat: float | None, lon: float | None):
        facility = Facility(
            bldg_id="T-1",
            bldg_name="test",
            address="1 Main St",
            city="Anytown",
            county="Placer",
            latitude=lat,
            longitude=lon,
        )
        return _assess_one_facility(
            facility,
            assessors={},
            hazard_ids=[],
            horizon_specs=[],
            detail_registry=None,
            enrich_from_spi=False,
            assess_memo={},
        )

    def test_outside_california_is_skipped_by_name(self) -> None:
        outcome = self._assess(41.01, -95.89)
        assert outcome.assessment is None
        assert outcome.skipped == [("T-1", OUTSIDE_CALIFORNIA_REASON)]

    def test_uncorrected_sign_flip_is_skipped(self) -> None:
        """A user file or a pre-fix SPI parquet carries the raw flip; the
        pipeline must not score it."""
        outcome = self._assess(*REAL_SPI_FLIPS["SPI-637-59678"])
        assert outcome.skipped == [("T-1", OUTSIDE_CALIFORNIA_REASON)]

    def test_missing_coordinates_keeps_its_own_reason(self) -> None:
        assert self._assess(None, None).skipped == [("T-1", "missing coordinates")]

    def test_california_point_is_not_skipped_by_the_guard(self) -> None:
        assert self._assess(38.9, -121.0).skipped == []
