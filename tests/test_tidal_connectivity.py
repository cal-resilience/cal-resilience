"""Tests for the tidal-connectivity gate (#226 part 2).

This gate decides whether sea_level_rise runs at all for a facility, so its
failure modes are asymmetric. Too loose costs an elevation comparison that
returns the right answer anyway. Too tight silently reports not_exposed for a
building that is exposed — and "silently" is the operative word, because the
output looks identical either way. Every test here is oriented around that
asymmetry.

The real rasters are ~393 MB and not in the repo, so these use a synthetic
one-region raster; the live-layer checks live in the integration test at the
bottom and skip when the layer is absent.
"""

from __future__ import annotations

import numpy as np
import pytest

from cal_resilience.data_sources.tidal_connectivity import (
    FILENAME,
    NODATA,
    REGIONS,
    TidalConnectivitySource,
)


@pytest.fixture
def fake_layer(tmp_path):
    """One region raster covering a 1x1 degree box; the west half is connected."""
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_bounds

    d = tmp_path / "noaa_slr"
    d.mkdir()
    w = h = 100
    data = np.full((h, w), NODATA, dtype="uint8")
    data[:, : w // 2] = 1  # west half connected
    path = d / FILENAME.format(region="SFBay")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=h,
        width=w,
        count=1,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_bounds(-123.0, 37.0, -122.0, 38.0, w, h),
        nodata=NODATA,
    ) as ds:
        ds.write(data, 1)
    return d


class TestAvailability:
    def test_a_partial_download_is_not_available(self, fake_layer) -> None:
        """One of seven regions present must not read as ready. A partial layer
        would answer 'not connected' for every facility outside the one region
        it has — statewide, that is 'nothing is exposed'."""
        src = TidalConnectivitySource(layer_dir=fake_layer)
        assert src.is_available() is False
        assert src.is_offline_ready() is False

    def test_missing_regions_are_named(self, fake_layer) -> None:
        """A partial download should be diagnosable, not a blanket 'unavailable'."""
        src = TidalConnectivitySource(layer_dir=fake_layer)
        missing = src.missing_regions()
        assert "SFBay" not in missing
        assert set(missing) == set(REGIONS) - {"SFBay"}

    def test_offline_ready_is_overridden_not_inherited(self) -> None:
        """fema_nfhl shipped without this override and its skip-guard silently
        failed. Assert the method is defined on this class."""
        assert "is_offline_ready" in vars(TidalConnectivitySource)

    def test_no_directory_means_every_region_missing(self) -> None:
        src = TidalConnectivitySource(layer_dir=None)
        assert src.is_available() is False
        assert set(src.missing_regions()) == set(REGIONS)


class TestQuery:
    def test_a_connected_point_reads_true(self, fake_layer) -> None:
        src = TidalConnectivitySource(layer_dir=fake_layer)
        assert src.is_tidally_connected(37.5, -122.75) is True

    def test_a_nodata_point_reads_false(self, fake_layer) -> None:
        src = TidalConnectivitySource(layer_dir=fake_layer)
        assert src.is_tidally_connected(37.5, -122.25) is False

    def test_a_point_outside_every_region_reads_false(self, fake_layer) -> None:
        """Out of bounds is not connected — but it must not raise, or a single
        out-of-state coordinate would abort a statewide run."""
        src = TidalConnectivitySource(layer_dir=fake_layer)
        assert src.is_tidally_connected(45.0, -100.0) is False

    def test_a_missing_layer_raises_rather_than_answering_false(self, tmp_path) -> None:
        """The most dangerous silent failure this class can have. Answering
        False with no data would gate out every facility in California and read
        as 'nothing is exposed'."""
        src = TidalConnectivitySource(layer_dir=tmp_path / "nothing")
        with pytest.raises(FileNotFoundError, match="acquire_data"):
            src.is_tidally_connected(37.5, -122.75)

    def test_datasets_are_opened_once(self, fake_layer) -> None:
        src = TidalConnectivitySource(layer_dir=fake_layer)
        src.is_tidally_connected(37.5, -122.75)
        first = src._datasets
        src.is_tidally_connected(37.5, -122.25)
        assert src._datasets is first


class TestDescribe:
    def test_provenance_names_the_surface(self, fake_layer) -> None:
        """A workbook must be able to say which surface produced the verdict —
        the level matters as much as the source."""
        d = TidalConnectivitySource(layer_dir=fake_layer).describe()
        assert d["level_ft_above_mhhw"] == 10.0
        assert "NOAA" in d["provider"]
        assert d["source_metadata_key"] == "noaa_slr_connected_extent"


@pytest.mark.slow
class TestAgainstTheRealLayer:
    """Controls against the actual NOAA rasters. Skipped when absent."""

    @pytest.fixture
    def live(self):
        src = TidalConnectivitySource()
        if not src.is_available():
            pytest.skip("NOAA connected-extent rasters not downloaded")
        return src

    @pytest.mark.parametrize(
        "label,lat,lon,expected",
        [
            ("SF Embarcadero", 37.7955, -122.3937, True),
            ("Vallejo ferry terminal", 38.0983, -122.2664, True),
            ("Oxnard", 34.1636, -119.2246, True),
            ("San Diego Embarcadero", 32.7157, -117.1739, True),
            # The regression the county allowlist was introduced to prevent.
            ("El Centro (Salton Sink)", 32.7920, -115.5631, False),
            ("Indio (Salton Sink)", 33.7206, -116.2156, False),
            # The waste the allowlist causes.
            ("El Monte (22.8 km inland)", 34.0686, -118.0276, False),
            ("Twin Peaks SF (280 m up)", 37.7544, -122.4477, False),
        ],
    )
    def test_controls(self, live, label: str, lat: float, lon: float, expected: bool) -> None:
        assert live.is_tidally_connected(lat, lon) is expected, label

    def test_open_water_reads_connected(self, live) -> None:
        """Mid-San-Francisco-Bay. A waterfront facility whose coordinate falls
        in the water must not be excluded — and off-grid facilities are
        waterfront by definition."""
        assert live.is_tidally_connected(37.8000, -122.3600) is True
