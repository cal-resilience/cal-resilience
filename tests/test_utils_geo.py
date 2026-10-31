"""Unit tests for :mod:`cal_resilience.utils.geo`."""

from __future__ import annotations

import math

import pytest

from cal_resilience.utils.geo import bounding_box, haversine_km


class TestHaversineKm:
    def test_zero_distance_same_point(self) -> None:
        assert haversine_km(37.7749, -122.4194, 37.7749, -122.4194) == pytest.approx(0.0, abs=1e-6)

    def test_known_distance_sf_to_la(self) -> None:
        # San Francisco (37.7749, -122.4194) → Los Angeles (34.0522, -118.2437)
        # Real-world great-circle distance is ≈ 559 km.
        d = haversine_km(37.7749, -122.4194, 34.0522, -118.2437)
        assert 555 <= d <= 563, f"expected ~559 km, got {d:.1f}"

    def test_antipodal_points_half_circumference(self) -> None:
        # Antipodal points should be ~ π * R ≈ 20015 km.
        d = haversine_km(0.0, 0.0, 0.0, 180.0)
        assert d == pytest.approx(math.pi * 6371.0088, rel=1e-3)

    def test_symmetric(self) -> None:
        a = haversine_km(38.58, -121.49, 34.05, -118.24)
        b = haversine_km(34.05, -118.24, 38.58, -121.49)
        assert a == pytest.approx(b)


class TestBoundingBox:
    def test_box_contains_center(self) -> None:
        min_lon, min_lat, max_lon, max_lat = bounding_box(37.0, -122.0, 10.0)
        assert min_lon < -122.0 < max_lon
        assert min_lat < 37.0 < max_lat

    def test_box_size_grows_with_radius(self) -> None:
        small = bounding_box(37.0, -122.0, 5.0)
        large = bounding_box(37.0, -122.0, 50.0)
        assert (large[2] - large[0]) > (small[2] - small[0])
        assert (large[3] - large[1]) > (small[3] - small[1])

    def test_latitude_box_extent_matches_expected(self) -> None:
        # 1 degree latitude ≈ 110.574 km, so 55.287 km ≈ 0.5 degrees.
        _, min_lat, _, max_lat = bounding_box(37.0, -122.0, 55.287)
        assert (max_lat - min_lat) == pytest.approx(1.0, abs=0.01)

    def test_high_latitude_widens_longitude_extent(self) -> None:
        # At the equator the longitude span for a given radius_km should equal
        # the latitude span, but at 60°N the longitude span should be roughly
        # double (1 / cos(60°) = 2).
        eq = bounding_box(0.0, 0.0, 100.0)
        hi = bounding_box(60.0, 0.0, 100.0)
        eq_lon_width = eq[2] - eq[0]
        hi_lon_width = hi[2] - hi[0]
        # lat width is the same for both
        assert hi_lon_width == pytest.approx(2.0 * eq_lon_width, rel=0.05)

    def test_non_positive_radius_raises(self) -> None:
        with pytest.raises(ValueError):
            bounding_box(0.0, 0.0, 0.0)
        with pytest.raises(ValueError):
            bounding_box(0.0, 0.0, -5.0)
