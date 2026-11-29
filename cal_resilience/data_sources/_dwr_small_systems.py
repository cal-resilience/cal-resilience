"""DWR i07 small-water-systems adapter (v0.3 water supply, sub-SABL fallback).

The California Department of Water Resources publishes the **Water Shortage
Vulnerability — Small Water Systems (i07)** layer: one polygon per small public
water system (≤3,000 service connections), the systems that sit *below* SABL's
verified-boundary coverage threshold. Each polygon carries the system's
``PWSID`` directly, so it is the small-system half of the facility→PWSID chain:
a facility that SABL cannot place (unincorporated area, small mutual, mobile-home
park) falls through to this layer before the hazard degrades to "no match".

Precedence in the hazard's resolve path is **SABL verified > i07 > nearest**:
i07 is consulted only when the SABL point-in-polygon returns ``None`` (issue R7
#97, A4 #111). Structurally a clone of :mod:`cal_resilience.data_sources._swrcb_sabl`
— an offline-first GeoParquet cache with a live ArcGIS REST fallback.

Two differences from SABL matter:

* **i07 polygons can OVERLAP** (a point commonly falls in 2+ small-system
  polygons — verified live 2026-07-28). SABL's one-verified-area-per-point
  invariant does not hold here, so an overlap is disambiguated deterministically:
  the **smallest-area** (most specific) polygon wins, tie-broken by PWSID. Live
  mode applies the same rule on the returned geometries.
* The layer is a **MapServer** (not FeatureServer) and has no known failover
  mirror. Endpoint verified 2026-07-28: 4,993 systems, ``PWSID`` fully populated.

Schema (fields carried through to :class:`SmallSystemFeature`): ``PWSID`` (7-char
PWSID), ``WATER_SYSTEM_NAME``, ``COUNTY``, ``POPULATION``,
``SERVICE_CONNECTIONS``, ``FINAL_SAFER_STATUS`` (the SAFER regulatory status).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlencode

from cal_resilience.data_sources._spatial import contained_rows, nearest_row_index
from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_LAYER_PATH = Path("data/interim/dwr_small_systems/i07_small_systems.geoparquet")

# DWR i07 Small Water Systems MapServer layer 0 `/query`. MapServer (not
# FeatureServer); no known failover mirror. Endpoint verified 2026-07-28
# (4,993 systems, PWSID fully populated).
I07_LAYER_URL = (
    "https://gis.water.ca.gov/arcgis/rest/services/Environment/"
    "i07_Water_Shortage_Vulnerability_Small_Water_Systems/MapServer/0/query"
)

# Candidate column names per field, tried in order (the offline parquet keeps the
# live field names; the aliases guard against a future rename of the live layer).
_PWSID_COLS = ("PWSID", "pwsid")
_NAME_COLS = ("WATER_SYSTEM_NAME", "WATER_SYST", "name")
_COUNTY_COLS = ("COUNTY", "county")
_POP_COLS = ("POPULATION", "population")
_CONN_COLS = ("SERVICE_CONNECTIONS", "SERVICE_CO", "service_connections")
_SAFER_COLS = ("FINAL_SAFER_STATUS", "FINAL_SAFE", "safer_status")


@dataclass(frozen=True)
class SmallSystemFeature:
    """A resolved DWR i07 small-water-system match for a facility coordinate."""

    pwsid: str
    water_system_name: str | None
    county: str | None
    population: int | None
    service_connections: int | None
    safer_status: str | None
    # "contains" = the point fell inside this polygon (the smallest containing
    # one, when several overlap); "nearest" = no polygon contained the point,
    # this is the closest one (best-effort, reduced confidence — flag in output).
    matched_by: str


@register("dwr_small_systems")
class DwrSmallSystemsSource(DataSource):
    """DWR i07 small-water-system lookup, offline-first with live-REST fallback."""

    name: ClassVar[str] = "dwr_small_systems"
    source_metadata_key: ClassVar[str] = "dwr_small_systems"

    def __init__(
        self,
        layer_path: str | Path | None = DEFAULT_LAYER_PATH,
        *,
        allow_live_query: bool = True,
        nearest_fallback: bool = False,
    ) -> None:
        # nearest_fallback defaults OFF: i07 is itself the reduced-confidence
        # fallback tier (SABL verified > i07 > nearest), so a *nearest* i07 match
        # is a fallback-of-a-fallback the caller opts into explicitly.
        self._layer_path = Path(layer_path) if layer_path is not None else None
        self._allow_live = allow_live_query
        self._nearest_fallback = nearest_fallback
        self._gdf = None  # lazily loaded

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        if self._layer_path is not None and self._layer_path.exists():
            return True
        return self._allow_live

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "layer_path": str(self._layer_path) if self._layer_path else None,
            "rest_service": I07_LAYER_URL,
            "provider": "California DWR (i07 Water Shortage Vulnerability, Small Water Systems)",
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def find_small_system(self, lat: float, lon: float) -> SmallSystemFeature | None:
        """Return the i07 small-water-system covering ``(lat, lon)``, or ``None``.

        Preference order:

        1. Offline GeoParquet (fast, reproducible). Point-in-polygon
           ``contains``; when several overlapping polygons contain the point the
           **smallest-area** one wins (most specific), tie-broken by PWSID. If no
           polygon contains the point and ``nearest_fallback`` is set, the nearest
           polygon is returned with ``matched_by="nearest"`` (reduced confidence).
        2. Live ArcGIS REST intersect query (offline cache missing and
           ``allow_live_query`` set). Same smallest-area disambiguation.
        3. ``None`` — no data accessible, or the point is outside every small
           system with nearest fallback disabled.
        """
        if self._layer_path is not None and self._layer_path.exists():
            return self._find_offline(lat, lon)
        if self._allow_live:
            return self._find_live(lat, lon)
        return None

    def layer(self):
        """The offline small-systems layer (EPSG:4326), loaded once."""
        import geopandas as gpd

        if self._gdf is None:
            if self._layer_path is None or not self._layer_path.exists():
                raise FileNotFoundError(f"i07 layer not found: {self._layer_path}")
            log.info("loading DWR i07 small-systems layer from %s", self._layer_path)
            path = self._layer_path
            gdf = gpd.read_parquet(path) if path.suffix == ".geoparquet" else gpd.read_file(path)
            if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(epsg=4326)
            self._gdf = gdf
        return self._gdf

    def feature_from_row(self, row: object, *, matched_by: str) -> SmallSystemFeature | None:
        """A :class:`SmallSystemFeature` from one row of :meth:`layer`."""
        return self._feature_from_row(row, matched_by=matched_by)

    @property
    def nearest_fallback(self) -> bool:
        return self._nearest_fallback

    def _find_offline(self, lat: float, lon: float) -> SmallSystemFeature | None:
        from shapely.geometry import Point

        self.layer()
        point = Point(lon, lat)
        # Spatial-index point-in-polygon (identical to a linear gdf.contains
        # scan, index-accelerated); overlaps are still disambiguated by _smallest.
        hits = contained_rows(self._gdf, point)
        if not hits.empty:
            row = self._smallest(hits)
            return self._feature_from_row(row, matched_by="contains")
        if not self._nearest_fallback or self._gdf.empty:
            return None
        # Nearest polygon (best-effort), flagged "nearest" so the reduced
        # confidence surfaces rather than masquerading as a contained hit.
        nearest_idx = nearest_row_index(self._gdf, point)
        if nearest_idx is None:
            return None
        return self._feature_from_row(self._gdf.iloc[nearest_idx], matched_by="nearest")

    def _smallest(self, hits):
        """Pick the smallest-area (most specific) polygon among overlapping hits,
        tie-broken by PWSID for determinism. i07 polygons overlap, so a point can
        fall in several small systems at once."""
        if len(hits) == 1:
            return hits.iloc[0]
        # Area in EPSG:3310 (metres) — planar and geodesically sound for CA.
        areas = hits.geometry.to_crs(3310).area
        col = next((c for c in _PWSID_COLS if c in hits.columns), None)
        order = hits.assign(_area=areas.values)
        sort_cols = ["_area"] + ([col] if col else [])
        return order.sort_values(sort_cols).iloc[0]

    def _find_live(self, lat: float, lon: float) -> SmallSystemFeature | None:
        """Query the i07 `/query` endpoint for polygons intersecting the point.
        Returns geometry so overlaps can be disambiguated by smallest area."""
        from shapely.geometry import Polygon

        params = {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "returnGeometry": "true",
            "outSR": 4326,
            "f": "json",
        }
        try:
            payload = self._get_json(f"{I07_LAYER_URL}?{urlencode(params)}")
        except OSError as exc:
            raise RuntimeError(
                f"DWR i07 endpoint unreachable for lat={lat}, lon={lon}: {exc}. "
                f"Provide the offline layer (DwrSmallSystemsSource(layer_path=...)) "
                f"to avoid per-point live queries, or retry when the service is up."
            ) from exc
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(
                f"DWR i07 live query returned a service error for lat={lat}, "
                f"lon={lon}: {payload['error']}"
            )
        features = payload.get("features", [])
        if not features:
            return None  # genuinely outside every mapped small system

        def _area(feat: dict) -> float:
            rings = (feat.get("geometry") or {}).get("rings") or []
            if not rings:
                return float("inf")
            try:
                return Polygon(max(rings, key=len)).area
            except Exception as exc:
                # silent-ok: inf sorts a degenerate ring last, so it can still
                # win only if nothing else matched -- the conservative direction
                # for a "smallest area is most specific" tie-break.
                log.debug("small-system ring is not a valid polygon: %r", exc)
                return float("inf")

        # Smallest-area (most specific) wins, tie-broken by PWSID for determinism.
        best = min(
            features,
            key=lambda f: (_area(f), str((f.get("attributes") or {}).get("PWSID") or "")),
        )
        return self._feature_from_attrs(best.get("attributes", {}), matched_by="contains")

    @staticmethod
    def _get_json(url: str) -> dict:
        import json
        import urllib.request

        log.debug("DWR i07 live query: %s", url)
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        with urllib.request.urlopen(req, timeout=30) as fh:
            return json.load(fh)

    # ------------------------------------------------------------------ #
    # Row/attr -> SmallSystemFeature
    # ------------------------------------------------------------------ #
    def _feature_from_row(self, row: object, *, matched_by: str) -> SmallSystemFeature | None:
        return self._build(lambda cols: _first_present(row, cols), matched_by=matched_by)

    def _feature_from_attrs(self, attrs: dict, *, matched_by: str) -> SmallSystemFeature | None:
        return self._build(lambda cols: _first_in_dict(attrs, cols), matched_by=matched_by)

    @staticmethod
    def _build(get, *, matched_by: str) -> SmallSystemFeature | None:
        pwsid = get(_PWSID_COLS)
        if pwsid is None or str(pwsid).strip() == "":
            log.warning("i07 match had no PWSID field; treating as no match")
            return None
        return SmallSystemFeature(
            pwsid=str(pwsid).strip(),
            water_system_name=_as_str(get(_NAME_COLS)),
            county=_as_str(get(_COUNTY_COLS)),
            population=_as_int(get(_POP_COLS)),
            service_connections=_as_int(get(_CONN_COLS)),
            safer_status=_as_str(get(_SAFER_COLS)),
            matched_by=matched_by,
        )


def _first_present(row: object, cols: tuple[str, ...]) -> object | None:
    for c in cols:
        try:
            if c in row:  # pandas Series supports __contains__ on the index
                val = row[c]
                if val is not None:
                    return val
        except TypeError:
            continue
    return None


def _first_in_dict(attrs: dict, cols: tuple[str, ...]) -> object | None:
    for c in cols:
        if c in attrs and attrs[c] is not None:
            return attrs[c]
    return None


def _as_str(value: object | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_int(value: object | None) -> int | None:
    if value is None:
        return None
    try:
        text = str(value).strip()
        return int(float(text)) if text else None
    except (TypeError, ValueError):
        return None
