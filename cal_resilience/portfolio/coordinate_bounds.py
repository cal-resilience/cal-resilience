"""Gross-error check on facility coordinates: is the point in California? (#353)

A coordinate reaches the hazards from three places -- the DGS SPI feed (at an
*assumed* confidence of 1.0, #188), a user-supplied file, or the geocoder -- and
none of them checked it. Two failures have reached real runs:

* **A dropped longitude sign in SPI.** Run 008 found ``SPI-637-59678`` at
  +122.64, in northeastern China; the 2026-09-24 DGS edit introduced three more
  (Placer, Sonoma, Humboldt). Flipping the sign puts each one inside the county
  its SPI record names.
* **A wrong-state geocode.** Run 007b put ``SITE-16`` in Nebraska.

The test is a bounding box, deliberately: it catches errors of hundreds to
thousands of kilometres, which is what both failures are. Its edges take in
slivers of Nevada, Oregon, Arizona and Baja California, so it is not a
state-boundary test and must not be read as one.
"""

from __future__ import annotations

from typing import Literal

#: California's extent (Census cb_2023 state outline: 32.53-42.01 N,
#: 124.41-114.13 W, offshore islands included) padded by ~0.1 deg.
CA_LAT_RANGE: tuple[float, float] = (32.4, 42.1)
CA_LON_RANGE: tuple[float, float] = (-124.6, -114.0)

#: Skip reason a pipeline run reports for a facility rejected by this check.
OUTSIDE_CALIFORNIA_REASON = "coordinate outside California"

CoordinateCheck = Literal["ok", "lon_sign_flipped", "outside_california"]


def in_california(lat: float, lon: float) -> bool:
    """True when (lat, lon) is inside the padded California bounding box."""
    return CA_LAT_RANGE[0] <= lat <= CA_LAT_RANGE[1] and CA_LON_RANGE[0] <= lon <= CA_LON_RANGE[1]


def check_coordinate(lat: float, lon: float) -> CoordinateCheck:
    """Classify a coordinate against the California box.

    ``lon_sign_flipped`` means the point is outside California as given but
    inside it with the longitude negated -- the SPI dropped-minus-sign pattern.
    """
    if in_california(lat, lon):
        return "ok"
    if lon > 0 and in_california(lat, -lon):
        return "lon_sign_flipped"
    return "outside_california"
