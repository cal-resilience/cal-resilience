"""Bundled California TMY3 station catalog loader.

Reads the YAML fixture at
``cal_resilience/weather_library/data/tmy3_stations_ca.yaml`` (sourced
from the NREL TMY3 archive — see ``scripts/build_tmy3_station_catalog.py``
for the build procedure and provenance) and exposes a typed
:class:`TMY3Station` model plus a haversine-based snap-to-nearest helper
used by the registry build-out in steps 4 and 5 of the v0.1.x EPW
track.

Per the proposal 0003 v2 addendum, decision 1, every Title 24 city in
``T24_ZONES_V0_1`` snaps to its nearest TMY3 station so each
cal-resilience EPW has a directly-comparable NREL TMY3 reference at
the same USAF identifier. The snap is computed once at registry build
time, not at every fetch.
"""

from __future__ import annotations

import math
from functools import lru_cache
from importlib import resources
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

EARTH_RADIUS_KM = 6371.0088  # mean Earth radius (NSRDB convention)


class TMY3Station(BaseModel):
    """One row of the bundled California TMY3 station catalog."""

    model_config = ConfigDict(frozen=True)

    usaf: str = Field(..., min_length=6, max_length=6, pattern=r"^[0-9]{6}$")
    name: str
    latitude: float = Field(..., ge=32.0, le=42.5)
    longitude: float = Field(..., ge=-125.0, le=-113.0)
    elevation_m: int
    tz_offset_pst: int = -8
    class_: Literal["I", "II", "III"] = Field(..., alias="class")


@lru_cache(maxsize=1)
def load_ca_tmy3_stations() -> tuple[TMY3Station, ...]:
    """Return the bundled California TMY3 station catalog.

    Cached for the process lifetime; the YAML is small (~73 rows, ~5 KB)
    and parsed once. Returned as a tuple to keep the result immutable
    against accidental caller mutation.
    """
    path = resources.files("cal_resilience.weather_library.data").joinpath("tmy3_stations_ca.yaml")
    with path.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return tuple(TMY3Station(**row) for row in doc["stations"])


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres between two (lat, lon) pairs.

    Earth radius convention matches NSRDB / climate-data tooling
    (6371.0088 km). The formula is the standard haversine; for
    California-scale distances (< 2000 km) the error vs an ellipsoidal
    geodesic is sub-percent and the simpler form is preferred for
    auditability.
    """
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def nearest_tmy3_station(
    latitude: float,
    longitude: float,
    *,
    prefer_class: tuple[str, ...] = ("I", "II", "III"),
    max_km: float | None = None,
) -> TMY3Station | None:
    """Return the nearest TMY3 station to the (latitude, longitude) point.

    Parameters
    ----------
    latitude, longitude
        City centroid coordinates.
    prefer_class
        Iterable of TMY3 class grades in preference order. Only stations
        whose class is in this set are considered. Default accepts all
        classes (I, II, III). For Title-24-grade snapping the proposal
        recommends ``("I", "II")`` to drop Class-III AWOS sites.
    max_km
        If set, return ``None`` when no station is within ``max_km``.
        Useful as a guardrail for cities in regions with no nearby TMY3
        site (Klamath right at the OR border, Hetch Hetchy in the high
        Sierra).
    """
    allowed = set(prefer_class)
    best: tuple[float, TMY3Station] | None = None
    for st in load_ca_tmy3_stations():
        if st.class_ not in allowed:
            continue
        d = haversine_km(latitude, longitude, st.latitude, st.longitude)
        if best is None or d < best[0]:
            best = (d, st)
    if best is None:
        return None
    if max_km is not None and best[0] > max_km:
        return None
    return best[1]


__all__ = [
    "EARTH_RADIUS_KM",
    "TMY3Station",
    "haversine_km",
    "load_ca_tmy3_stations",
    "nearest_tmy3_station",
]
