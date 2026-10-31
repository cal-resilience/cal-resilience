"""SPI facilities must honour manual coordinate overrides (statewide run 008).

SPI supplies coordinates directly at an ASSUMED confidence of 1.0, so a wrong
one has nothing to catch it -- and DGS does carry wrong ones. Run 008 found
SPI-637-59678 at longitude +122.641156: northeastern China. Every Pattern-A
hazard reported it off-grid and the USGS NSHM query failed with "Location
[122.6412, 41.7022] out of bounds".

``off_grid_facilities.md`` already told readers that manual_coordinates.yaml
"takes precedence over any geocoder" and is the fix for a coordinate that is
simply incorrect. That was true of user files and NOT of SPI -- the larger
portfolio, and the one nobody can hand-check.
"""

from __future__ import annotations

import pytest

from cal_resilience.portfolio import spi_loader


def _record(rp: str, sn: str, lat: float, lon: float) -> dict:
    """A minimal SPI Structure record. bldg_id is derived from
    (Real_Property_Number, Structure_Number) by the loader."""
    return {
        "Real_Property_Number": rp,
        "Structure_Number": sn,
        "Structure_Name": "STORAGE SHED",
        "Address": "1 Fairlane Rd",
        "City": "Yreka",
        "County": "Siskiyou",
        "Latitude": lat,
        "Longitude": lon,
    }


class TestOverrideApplication:
    def test_spi_carries_the_bad_coordinate_through_unchallenged(self) -> None:
        """The condition that makes the override necessary: SPI hands back
        whatever it was given, at confidence 1.0, with nothing to catch a sign
        error."""
        facility = spi_loader._structure_record_to_facility(
            _record("637", "59678", 41.702186, 122.641156)
        )
        assert facility is not None
        assert facility.longitude == pytest.approx(122.641156)
        assert facility.geocoding_confidence == 1.0
        assert facility.geocoding_source == "dgs_spi"

    def test_the_shipped_entry_corrects_the_sign(self) -> None:
        """The real entry, asserted against the real file: a positive longitude
        in California is always wrong."""
        from cal_resilience.portfolio.geocoder import (
            DEFAULT_MANUAL_COORDINATES_PATH,
            load_manual_coordinates,
        )

        manual = load_manual_coordinates(DEFAULT_MANUAL_COORDINATES_PATH)
        entry = manual.get("SPI-637-59678")
        assert entry, "the run-008 override must be present"
        assert entry["lon"] < 0, "California longitudes are negative"
        assert -125 < entry["lon"] < -114
        assert 32 < entry["lat"] < 42.2

    def test_every_shipped_override_is_inside_california(self) -> None:
        """A typo in this file would be silent -- it overrides a coordinate
        nothing else validates."""
        from cal_resilience.portfolio.geocoder import (
            DEFAULT_MANUAL_COORDINATES_PATH,
            load_manual_coordinates,
        )

        for bldg_id, entry in load_manual_coordinates(DEFAULT_MANUAL_COORDINATES_PATH).items():
            assert -125 < entry["lon"] < -114, f"{bldg_id} longitude out of California"
            assert 32 < entry["lat"] < 42.2, f"{bldg_id} latitude out of California"


class TestLoaderWiring:
    def test_the_loader_reads_the_override_file(self) -> None:
        """Asserted on the source: the loader must consult manual coordinates,
        not just the geocoder path. A behavioural test here needs the SPI
        geoparquet, which CI does not carry."""
        from pathlib import Path

        src = Path(spi_loader.__file__).read_text()
        assert "load_manual_coordinates" in src
        assert "manual.get(facility.bldg_id)" in src

    def test_the_override_restates_provenance(self) -> None:
        """An overridden facility must stop claiming DGS supplied the
        coordinate -- otherwise the workbook credits a source that did not."""
        from pathlib import Path

        src = Path(spi_loader.__file__).read_text()
        assert '"geocoding_source": "manual_coordinates"' in src
        assert '"geocoding_confidence_basis": "hand-verified"' in src
