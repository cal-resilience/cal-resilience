"""USGS NLDI / NHDPlus surface-water tracing adapter.

Sub-sprint A3 of proposal 0008 (#110). Resolves a point (a facility or a
service-area centroid) to its upstream surface-water network via the USGS
Network-Linked Data Index (NLDI) — the surface sub-branch of the water-supply
share derivation. Its job: map a *local* surface source to a Noah-MP basin
GageID so the surface fraction attaches to the right modelled basin.

Chain: ``comid_at(lat, lon)`` → ``upstream_usgs_sites(comid)`` → match a site
number against the 142 Noah-MP GageIDs (most of which are USGS GAGES-II site
numbers), via :meth:`nearest_noah_gage`. The upstream basin polygon
(:meth:`upstream_basin`) and the COMID (reused by the v0.4 NWM adapter, R9) come
for free.

**Two load-bearing caveats:**

1. *Local watershed only.* NLDI traces the watershed *local* to the point. For a
   utility whose surface supply is a distant aqueduct (LADWP ← Owens, SF ← Hetch
   Hetchy), the facility/service-area point does NOT trace to the source
   watershed — that attribution comes from the UWMP detail (A2) or the curated
   map (A5).
2. *The site-number crosswalk is partial.* Noah-MP's basin set is
   reservoir-centric — 39 named reservoir gages (FOL, TLG, SHA…) plus ~103
   GAGES-II *reference* sites — which is largely disjoint from the active USGS
   monitoring sites NLDI returns (0 matches were observed for the American,
   Feather, and Tuolumne demand points). So :meth:`nearest_noah_gage` resolves
   only the rare case where an upstream site number *is* one of the 142; it is a
   best-effort helper, not the production resolver. The robust surface→Noah-MP
   crosswalk is a **spatial join** of NLDI's upstream-basin polygon against the
   Noah-MP basin polygons (the ``CA_HUC_10s.shp`` bundle on S3) — a documented
   follow-up (#110). Until then, surface basins come from the curated map (A5),
   and :meth:`upstream_basin` is provided as the input for that spatial join.

The tracing primitives (:meth:`comid_at`, :meth:`upstream_usgs_sites`,
:meth:`upstream_basin`) are the load-bearing deliverable — verified, reused by
the v0.4 NWM adapter (R9), and the basis for the future spatial crosswalk.

Public NLDI REST, no auth. Live by default with an injectable fetch hook + an
in-process memo (portfolio coordinates are stable and few).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import ClassVar

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

NLDI_BASE = "https://api.water.usgs.gov/nldi/linked-data"
DEFAULT_DISTANCE_KM = 200  # Sierra sources can be far upstream of the demand point


@register("usgs_nldi")
class UsgsNldiSource(DataSource):
    """USGS NLDI surface-water tracing (point → COMID → upstream basin / gages)."""

    name: ClassVar[str] = "usgs_nldi"
    source_metadata_key: ClassVar[str] = "usgs_nldi"

    def __init__(self, *, allow_live_query: bool = True, timeout: int = 60) -> None:
        self._allow_live = allow_live_query
        self._timeout = timeout
        self._comid_memo: dict[tuple[float, float], int | None] = {}
        self._sites_memo: dict[tuple[int, int, str], list[str]] = {}

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        return self._allow_live

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "provider": "USGS Network-Linked Data Index (NLDI) / NHDPlus",
            "rest_service": NLDI_BASE,
        }

    # ------------------------------------------------------------------ #
    # Tracing API
    # ------------------------------------------------------------------ #
    def comid_at(self, lat: float, lon: float) -> int | None:
        """The NHDPlus COMID (flowline id) the point snaps to, or ``None``."""
        key = (round(lat, 6), round(lon, 6))
        if key in self._comid_memo:
            return self._comid_memo[key]
        payload = self._get(f"{NLDI_BASE}/comid/position?coords=POINT({lon}%20{lat})&f=json")
        comid: int | None = None
        feats = (payload or {}).get("features", [])
        if feats:
            raw = feats[0].get("properties", {}).get("comid")
            comid = int(raw) if raw is not None else None
        self._comid_memo[key] = comid
        return comid

    def upstream_usgs_sites(
        self, comid: int, *, distance_km: int = DEFAULT_DISTANCE_KM, mode: str = "UM"
    ) -> list[str]:
        """Upstream USGS site numbers (``USGS-`` prefix stripped). ``mode`` is
        NLDI navigation: ``UM`` upstream-main-stem (default) or ``UT`` upstream
        tributaries."""
        key = (comid, distance_km, mode)
        if key in self._sites_memo:
            return self._sites_memo[key]
        payload = self._get(
            f"{NLDI_BASE}/comid/{comid}/navigation/{mode}/nwissite?distance={distance_km}"
        )
        sites: list[str] = []
        for feat in (payload or {}).get("features", []):
            ident = feat.get("properties", {}).get("identifier", "")
            num = str(ident).removeprefix("USGS-").strip()
            if num:
                sites.append(num)
        self._sites_memo[key] = sites
        return sites

    def upstream_basin(self, comid: int) -> dict | None:
        """The upstream drainage basin as a GeoJSON geometry, or ``None``."""
        payload = self._get(f"{NLDI_BASE}/comid/{comid}/basin")
        feats = (payload or {}).get("features", [])
        return feats[0].get("geometry") if feats else None

    def nearest_noah_gage(
        self,
        lat: float,
        lon: float,
        gage_ids: set[str] | frozenset[str] | tuple[str, ...],
        *,
        distance_km: int = DEFAULT_DISTANCE_KM,
    ) -> str | None:
        """Resolve the point's *local* surface source to a Noah-MP basin GageID.

        Traces upstream from the point and returns the first upstream USGS site
        that is one of ``gage_ids`` (the 142 Noah-MP basins). Returns ``None``
        when nothing matches — which for a distant-aqueduct utility means "not a
        local surface source", NOT "no surface supply" (see the module caveat).
        """
        comid = self.comid_at(lat, lon)
        if comid is None:
            return None
        wanted = set(gage_ids)
        for site in self.upstream_usgs_sites(comid, distance_km=distance_km):
            if site in wanted:
                return site
        return None

    # ------------------------------------------------------------------ #
    # Fetch (overridable for tests)
    # ------------------------------------------------------------------ #
    def _get(self, url: str) -> dict | None:
        if not self._allow_live:
            raise RuntimeError(
                "UsgsNldiSource live query is disabled; inject responses via a "
                "subclass/stub for offline use"
            )
        req = urllib.request.Request(
            url, headers={"User-Agent": "cal-resilience/0.3", "Accept": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as fh:
                return json.load(fh)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None  # NLDI 404s when a point has no flowline / basin
            raise RuntimeError(f"NLDI query failed ({url}): {exc}") from exc
        except OSError as exc:
            raise RuntimeError(f"NLDI query failed ({url}): {exc}") from exc
