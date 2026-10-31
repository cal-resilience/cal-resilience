"""Bundled CEC HDD/CDD lookup-table loader.

Reads the YAML fixture at
``cal_resilience/weather_library/data/cec_hdd_cdd_ca.yaml`` (extracted
from the Pacific Energy Center 2006 Guide to California Climate Zones)
and exposes a typed :class:`CecCityDegreeDays` model plus lookup
helpers used by :func:`validate_hdd_cdd_for_city`.

64 entries cover the same Title 24 city manifest as t24_cities_ca.yaml.
Six entries are flagged as suspect (5 ``suspect_duplicate`` for
cross-zone column-clone errors and 1 ``suspect_outlier`` for Lompoc
CDD which is off by ~20x on its own merits). :func:`lookup_cec_target`
returns ``None`` for any suspect entry so downstream comparisons are
skipped rather than fail. Callers needing the raw flagged value can
use :func:`lookup_cec_target_strict`.

The suspect assignment was cross-validated against NREL TMY3
1976-2005, TMYx 2007-2021, and NOAA 1981-2010 climate normals; the
side of each duplicate pair whose value agrees with the
cross-validation reference is left as ``ok`` and the other side is
flagged. See the YAML header for the per-entry rationale.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class CecCityDegreeDays(BaseModel):
    """One row of the CEC HDD/CDD lookup table."""

    model_config = ConfigDict(frozen=True)

    zone_id: int = Field(..., ge=1, le=16)
    city_name: str
    tier: Literal["reference", "secondary"]
    hdd_f: float = Field(..., ge=0.0)
    cdd_f: float = Field(..., ge=0.0)
    base_f: float = Field(..., gt=0.0)
    source_page: int = Field(..., gt=0)
    data_quality: Literal["ok", "suspect_duplicate", "suspect_outlier"]
    duplicate_of: str | None = None


@lru_cache(maxsize=1)
def load_cec_hdd_cdd() -> tuple[CecCityDegreeDays, ...]:
    """Return the bundled 64-city CEC HDD/CDD manifest.

    Cached for the process lifetime; the YAML is small (~64 rows, ~9 KB)
    and parsed once. Returned as a tuple to keep the result immutable.
    """
    path = resources.files("cal_resilience.weather_library.data").joinpath("cec_hdd_cdd_ca.yaml")
    with path.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return tuple(CecCityDegreeDays(**row) for row in doc["cities"])


def lookup_cec_target(zone_id: int, city_name: str) -> CecCityDegreeDays | None:
    """Look up a CEC HDD/CDD target by ``(zone_id, city_name)``.

    Returns ``None`` when the entry is missing or any kind of suspect
    (``suspect_duplicate`` or ``suspect_outlier``). This is the safe
    accessor for validators: a ``None`` return means "skip the
    comparison", not "no such city". Use
    :func:`lookup_cec_target_strict` to inspect flagged rows.
    """
    entry = lookup_cec_target_strict(zone_id, city_name, strict=False)
    if entry is None or entry.data_quality != "ok":
        return None
    return entry


def lookup_cec_target_strict(
    zone_id: int,
    city_name: str,
    *,
    strict: bool = True,
) -> CecCityDegreeDays | None:
    """Look up a CEC HDD/CDD target regardless of ``data_quality``.

    When ``strict`` is True (default) a missing entry raises
    :class:`KeyError`; when ``strict`` is False a missing entry returns
    ``None``. Flagged ``suspect_duplicate`` rows are returned in both
    modes — this is the unfiltered accessor.
    """
    for entry in load_cec_hdd_cdd():
        if entry.zone_id == zone_id and entry.city_name == city_name:
            return entry
    if strict:
        raise KeyError(f"no CEC HDD/CDD entry for zone {zone_id} city {city_name!r}")
    return None


__all__ = [
    "CecCityDegreeDays",
    "load_cec_hdd_cdd",
    "lookup_cec_target",
    "lookup_cec_target_strict",
]
