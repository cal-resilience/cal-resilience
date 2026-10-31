"""Bundled Title 24 64-city manifest loader.

Reads the YAML fixture at
``cal_resilience/weather_library/data/t24_cities_ca.yaml`` (produced by
``scripts/build_t24_city_coords.py`` from Mapbox forward geocoding) and
exposes a typed :class:`T24City` model plus a few accessor helpers
used by the registry build-out in steps 4 and 5 of the v0.1.x EPW track.

The 64 cities are the canonical scope per proposal 0003 v2: 16 Title 24
climate zones x (1 reference + 3 secondary) cities each, except CZ 3
which carries 2 reference + 2 secondary per the CEC Building Climate
Zones guide. Total 64 = 4 x 16.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class T24City(BaseModel):
    """One row of the bundled Title 24 64-city manifest."""

    model_config = ConfigDict(frozen=True)

    zone_id: int = Field(..., ge=1, le=16)
    city_name: str
    tier: Literal["reference", "secondary"]
    latitude: float = Field(..., ge=32.0, le=42.5)
    longitude: float = Field(..., ge=-125.0, le=-113.0)
    mapbox_place_name: str
    mapbox_relevance: float = Field(..., ge=0.0, le=1.0)


@lru_cache(maxsize=1)
def load_ca_t24_cities() -> tuple[T24City, ...]:
    """Return the bundled Title 24 64-city manifest.

    Cached for the process lifetime; the YAML is small (~64 rows, ~7 KB)
    and parsed once. Returned as a tuple to keep the result immutable.
    """
    path = resources.files("cal_resilience.weather_library.data").joinpath("t24_cities_ca.yaml")
    with path.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return tuple(T24City(**row) for row in doc["cities"])


def cities_by_zone(zone_id: int) -> tuple[T24City, ...]:
    """Return all cities in ``zone_id``, preserving registry order
    (reference cities before secondaries per the proposal table).
    """
    return tuple(c for c in load_ca_t24_cities() if c.zone_id == zone_id)


def reference_cities_by_zone(zone_id: int) -> tuple[T24City, ...]:
    """Return only the reference-tier cities in ``zone_id``.

    Most zones return a 1-tuple; CZ 3 returns a 2-tuple (Oakland and
    San Francisco).
    """
    return tuple(c for c in cities_by_zone(zone_id) if c.tier == "reference")


__all__ = [
    "T24City",
    "cities_by_zone",
    "load_ca_t24_cities",
    "reference_cities_by_zone",
]
