"""CDEC operational-reservoir adapter — imported-water context (v0.4, R9 #106).

The imported fraction of a utility's supply (State Water Project, Central Valley
Project, Colorado River) is *unmodellable* by Noah-MP and surfaced by the B2
hazard as an explicit ``unassessed_fraction``. This adapter provides operational
**context** for that fraction — the current storage state of the reservoirs the
imports flow from — via the California Data Exchange Center (CDEC) JSON API.

It is deliberately **context, not a projected score**: CDEC publishes historical
+ near-real-time operations, not a climate projection, and SWP/CVP delivery
allocation needs DWR's CalSim (out of cal-resilience scope, proposal 0007
deferral #4). The B2 output can attach a CDEC storage pointer to a named import
so a reader sees the state of e.g. Oroville (SWP) behind an "SWP unassessed"
fraction, without implying cal-resilience projects it.

Public JSON, no auth. The USBR RISE (CVP) and NOAA NWM (streamflow) context
adapters are the other R9 increments.
"""

from __future__ import annotations

import json
import logging
import urllib.request
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import urlencode

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

CDEC_JSON_URL = "https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet"
SENSOR_RESERVOIR_STORAGE = 15  # CDEC sensor number for reservoir storage (AF)

# The reservoirs behind the major imports, for attaching context to a named
# import fraction. Station id -> (label, project).
IMPORT_CONTEXT_STATIONS: dict[str, tuple[str, str]] = {
    "ORO": ("Lake Oroville", "SWP"),  # State Water Project headwater reservoir
    "SNL": ("San Luis Reservoir", "SWP/CVP"),  # joint SWP + CVP storage
    "SHA": ("Shasta Lake", "CVP"),  # Central Valley Project
    "FOL": ("Folsom Lake", "CVP"),
}


@dataclass(frozen=True)
class CdecReading:
    """One CDEC observation."""

    station: str
    date: str
    value: float | None
    units: str | None
    sensor_type: str | None


@register("cdec")
class CdecSource(DataSource):
    """CDEC operational-reservoir lookup (imported-water context)."""

    name: ClassVar[str] = "cdec"
    source_metadata_key: ClassVar[str] = "cdec"

    def __init__(self, *, allow_live_query: bool = True, timeout: int = 40) -> None:
        self._allow_live = allow_live_query
        self._timeout = timeout

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        return self._allow_live

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "provider": "California Data Exchange Center (CDEC), DWR",
            "role": "imported-water operational context (not a projected score)",
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def timeseries(
        self,
        station: str,
        *,
        sensor: int = SENSOR_RESERVOIR_STORAGE,
        dur_code: str = "M",
        start: str,
        end: str,
    ) -> list[CdecReading]:
        """Fetch a station's observations for ``[start, end]`` (YYYY-MM-DD)."""
        payload = self._get(
            CDEC_JSON_URL
            + "?"
            + urlencode(
                {
                    "Stations": station,
                    "SensorNums": sensor,
                    "dur_code": dur_code,
                    "Start": start,
                    "End": end,
                }
            )
        )
        out: list[CdecReading] = []
        for rec in payload or []:
            out.append(
                CdecReading(
                    station=str(rec.get("stationId", station)),
                    date=str(rec.get("date", "")),
                    value=_to_float(rec.get("value")),
                    units=rec.get("units"),
                    sensor_type=rec.get("sensorType"),
                )
            )
        return out

    def latest_storage(self, station: str, *, start: str, end: str) -> CdecReading | None:
        """The most recent non-null storage reading in ``[start, end]``, or None."""
        readings = [
            r for r in self.timeseries(station, start=start, end=end) if r.value is not None
        ]
        return readings[-1] if readings else None

    # ------------------------------------------------------------------ #
    # Fetch (overridable for tests)
    # ------------------------------------------------------------------ #
    def _get(self, url: str) -> list | None:
        if not self._allow_live:
            raise RuntimeError(
                "CdecSource live query is disabled; inject responses via a "
                "subclass/stub for offline use"
            )
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as fh:
                return json.load(fh)
        except OSError as exc:
            raise RuntimeError(f"CDEC query failed ({url}): {exc}") from exc


def _to_float(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
