"""USBR RISE adapter — CVP reservoir imported-water context (v0.4, R9 #106).

The Central Valley Project (CVP) portion of a utility's imported supply — one of
the ``unassessed_fraction`` components the B2 hazard surfaces but cannot model —
gets operational **context** here: current storage / release at the CVP
reservoirs, via the U.S. Bureau of Reclamation RISE API. This is a sibling of the
CDEC adapter (SWP context); together they cover the SWP + CVP reservoirs behind
California's imported water.

Deliberately **context, not a projected score**: RISE publishes operational /
historical time series, not a climate projection, and CVP contractor deliveries
(the decision-relevant number) are not in the API — only reservoir storage /
release. SWP/CVP allocation modelling needs DWR's CalSim, out of scope
(proposal 0007 deferral #4).

Two API facts (verified 2026-07-26):

1. RISE **requires** the ``Accept: application/vnd.api+json`` header — plain
   ``application/json`` returns HTTP 406.
2. The catalog/location ``query`` parameter is **unreliable** — it does not
   keyword-filter (a "Shasta" query returns Cachuma/Millerton items). So
   discovery-by-name is not dependable; a caller supplies a known catalog
   ``item_id`` (numeric ``_id``) and fetches its series at
   ``/result?itemId=<id>``. Because of this, **CDEC is the primary CVP/SWP
   reservoir-context source** (it already covers Shasta/Folsom); RISE is a
   secondary federal source used when a specific RISE item id is known.

Public, no auth. NOAA NWM (streamflow by COMID) is the third R9 increment.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import quote

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

RISE_API_BASE = "https://data.usbr.gov/rise/api"
# RISE rejects application/json (HTTP 406); this media type is mandatory.
RISE_ACCEPT = "application/vnd.api+json"


@dataclass(frozen=True)
class RiseItem:
    """A RISE catalog item (a single measured parameter at a location)."""

    item_id: int
    title: str


@dataclass(frozen=True)
class RiseResult:
    """One RISE time-series observation."""

    date: str
    value: float | None


@register("usbr_rise")
class UsbrRiseSource(DataSource):
    """USBR RISE lookup — CVP reservoir operational context (imported water)."""

    name: ClassVar[str] = "usbr_rise"
    source_metadata_key: ClassVar[str] = "usbr_rise"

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
            "provider": "U.S. Bureau of Reclamation RISE API",
            "role": "CVP reservoir operational context (not a projected score)",
            "media_type": RISE_ACCEPT,
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def search_items(self, query: str, *, max_items: int = 10) -> list[RiseItem]:
        """Query the RISE catalog. NB: RISE's ``query`` param does not reliably
        keyword-filter (see the module docstring), so results may include
        unrelated locations — prefer fetching a known ``item_id`` via
        :meth:`results`. Kept as a thin primitive over the catalog endpoint."""
        payload = self._get(f"/catalog-item?query={quote(query)}&itemsPerPage={max_items}")
        out: list[RiseItem] = []
        for it in (payload or {}).get("data", []):
            attrs = it.get("attributes", {})
            iid = attrs.get("_id")
            if iid is None:
                continue
            out.append(RiseItem(item_id=int(iid), title=str(attrs.get("itemTitle", ""))))
        return out

    def results(self, item_id: int, *, max_results: int = 30) -> list[RiseResult]:
        """Most-recent time-series results for a catalog item (newest first)."""
        payload = self._get(
            f"/result?itemId={item_id}&itemsPerPage={max_results}&order%5BdateTime%5D=desc"
        )
        out: list[RiseResult] = []
        for res in (payload or {}).get("data", []):
            attrs = res.get("attributes", {})
            out.append(
                RiseResult(
                    date=str(attrs.get("dateTime", "")), value=_to_float(attrs.get("result"))
                )
            )
        return out

    def latest_result(self, item_id: int) -> RiseResult | None:
        """The most recent non-null result for a known catalog ``item_id``."""
        for res in self.results(item_id):
            if res.value is not None:
                return res
        return None

    # ------------------------------------------------------------------ #
    # Fetch (overridable for tests)
    # ------------------------------------------------------------------ #
    def _get(self, path: str) -> dict | None:
        if not self._allow_live:
            raise RuntimeError(
                "UsbrRiseSource live query is disabled; inject responses via a "
                "subclass/stub for offline use"
            )
        req = urllib.request.Request(
            RISE_API_BASE + path,
            headers={"User-Agent": "cal-resilience/0.3", "Accept": RISE_ACCEPT},
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as fh:
                return json.load(fh)
        except urllib.error.HTTPError as exc:
            if exc.code == 406:  # a plain-json Accept slipped through
                raise RuntimeError(
                    f"RISE returned 406 for {path}; the '{RISE_ACCEPT}' Accept header is required"
                ) from exc
            raise RuntimeError(f"RISE query failed ({path}): {exc}") from exc
        except OSError as exc:
            raise RuntimeError(f"RISE query failed ({path}): {exc}") from exc


def _to_float(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
