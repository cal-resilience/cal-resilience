"""Small geographic helpers.

Kept dependency-light (pure math + stdlib) so they can be imported from any
module without pulling in GeoPandas. When a caller really does need projected
geometry, it should reach for GeoPandas/Shapely directly.
"""

from __future__ import annotations

import math

_EARTH_RADIUS_KM = 6371.0088  # IUGG mean radius


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the great-circle distance between two points in kilometers.

    Parameters
    ----------
    lat1, lon1, lat2, lon2
        WGS-84 latitudes and longitudes, in decimal degrees.

    Returns
    -------
    float
        Great-circle distance in kilometers.
    """
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2.0) ** 2
    )
    c = 2.0 * math.asin(math.sqrt(min(1.0, a)))
    return _EARTH_RADIUS_KM * c


def bounding_box(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float]:
    """Return a rough WGS-84 bounding box around ``(lat, lon)``.

    The box is sized so that every point inside is within ``radius_km`` along
    at least one axis. It is **not** a geodesic buffer — it's a
    latitude/longitude-aligned rectangle suitable for feeding to point-in-bbox
    coarse filters (e.g. Cal-Adapt subsetting, FEMA REST ``bbox`` parameters).
    Use Shapely's proper projection pipeline for precise buffers.

    Parameters
    ----------
    lat, lon
        Center point in decimal degrees.
    radius_km
        Half-dimension of the bounding box, in kilometers. Must be positive.

    Returns
    -------
    (min_lon, min_lat, max_lon, max_lat)
        Ordered as GeoJSON / Shapely expect.
    """
    if radius_km <= 0:
        raise ValueError(f"radius_km must be positive, got {radius_km!r}")

    # 1 degree of latitude ≈ 111.32 km everywhere. 1 degree of longitude
    # varies by cos(lat). Guard the cosine near the poles to avoid div-by-zero.
    deg_per_km_lat = 1.0 / 110.574
    cos_lat = max(math.cos(math.radians(lat)), 1e-9)
    deg_per_km_lon = 1.0 / (111.320 * cos_lat)

    dlat = radius_km * deg_per_km_lat
    dlon = radius_km * deg_per_km_lon
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)
