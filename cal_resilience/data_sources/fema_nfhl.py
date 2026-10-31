"""FEMA National Flood Hazard Layer (NFHL) adapter.

The NFHL is accessible as an ArcGIS REST service
(``hazards.fema.gov/gis/nfhl/rest/services/public/NFHL/MapServer``). The
relevant flood-zone layer exposes polygons with a ``FLD_ZONE`` attribute
whose values include:

* ``A``, ``AE``, ``AH``, ``AO``, ``AR``, ``A99`` — Special Flood Hazard
  Areas (1% annual chance) without or with base flood elevations
* ``V``, ``VE`` — Coastal High Hazard Areas
* ``X`` — Areas of minimal flood hazard
* ``X (500-year)`` / ``B`` — 0.2% annual chance
* ``D`` — Undetermined / possible flood hazard

This adapter has two modes:

1. **Offline lookup** against a cached GeoPackage / GeoParquet (used by the
   default pipeline once the layer has been downloaded).
2. **Live REST query** (used for cache population and integration testing).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlencode

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_LAYER_PATH = Path("data/interim/fema_nfhl/nfhl_ca.geoparquet")

# The flood-zone layer in the NFHL MapServer. As of 2025 the path is
# /arcgis/rest/services/public/... (note: the older /gis/nfhl/rest/...
# path returns 404). Layer 28 is "Flood Hazard Zones" — the polygon
# layer that carries FLD_ZONE.
FEMA_FLOOD_ZONE_LAYER_URL = (
    "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28/query"
)


@register("fema_nfhl")
class FemaNfhlSource(DataSource):
    """FEMA NFHL flood-zone lookup with offline-first + live-REST fallback."""

    source_metadata_key: ClassVar[str] = "fema_nfhl"

    def __init__(
        self,
        layer_path: str | Path | None = DEFAULT_LAYER_PATH,
        *,
        allow_live_query: bool = True,
    ) -> None:
        self._layer_path = Path(layer_path) if layer_path is not None else None
        self._allow_live = allow_live_query
        self._gdf = None  # lazily loaded

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        if self._layer_path is not None and self._layer_path.exists():
            return True
        return self._allow_live

    def is_offline_ready(self) -> bool:
        """True only when the offline layer is actually on disk (#216).

        The base default is ``is_available()``, which is True whenever live
        queries are permitted -- so this source reported itself offline-ready
        with no layer built, and the pipeline's guard let flooding through to
        do ONE LIVE FEMA QUERY PER FACILITY. Statewide that is 26,207 requests
        against a federal service, inside the assessment.

        It is not hypothetical. A portfolio run hit ``Connection reset by
        peer`` on 142 of 420 facilities; the workbook came back missing 142
        flood assessments, eight of which had scored high the run before.

        The guard's own contract says what should happen instead: "a hazard
        whose required sources are not offline-ready is skipped rather than
        made to attempt slow live calls per facility." Reporting honestly here
        is what makes that true.

        Build the layer with ``python scripts/acquire_data.py fema_nfhl``.
        """
        return self._layer_path is not None and self._layer_path.exists()

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "layer_path": str(self._layer_path) if self._layer_path else None,
            "rest_service": FEMA_FLOOD_ZONE_LAYER_URL,
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def classify(self, lat: float, lon: float) -> str:
        """Return the FEMA flood zone code at ``(lat, lon)``.

        Preference order:

        1. Offline GeoParquet/GeoPackage (fast, reproducible).
        2. Live REST query (when offline cache is missing and
           ``allow_live_query`` is enabled).
        3. ``"X"`` fallback (minimal risk) when no data is accessible.

        The fallback is chosen because FEMA's REST service omits areas
        classified as X — a missing response is functionally equivalent to
        X. Callers concerned about unmapped areas should check
        :meth:`is_available` first.
        """
        if self._layer_path is not None and self._layer_path.exists():
            return self._classify_offline(lat, lon)
        if self._allow_live:
            return self._classify_live(lat, lon)
        return "X"

    def _classify_offline(self, lat: float, lon: float) -> str:
        import geopandas as gpd
        from shapely.geometry import Point

        if self._gdf is None:
            log.info("loading FEMA NFHL layer from %s", self._layer_path)
            path = self._layer_path
            assert path is not None
            gdf = gpd.read_parquet(path) if path.suffix == ".geoparquet" else gpd.read_file(path)
            if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(epsg=4326)
            self._gdf = gdf

        point = Point(lon, lat)
        hits = self._gdf[self._gdf.contains(point)]
        if hits.empty:
            return "X"
        col = next(
            (c for c in ["FLD_ZONE", "fld_zone", "ZONE", "FloodZone"] if c in hits.columns),
            None,
        )
        if col is None:
            return "X"
        return str(hits.iloc[0][col])

    def _classify_live(self, lat: float, lon: float) -> str:
        import urllib.request

        # The REST service accepts a point via ``geometryType=esriGeometryPoint``
        # with an ``inSR=4326`` parameter. Response is JSON.
        params = {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "FLD_ZONE",
            "returnGeometry": "false",
            "f": "json",
        }
        url = f"{FEMA_FLOOD_ZONE_LAYER_URL}?{urlencode(params)}"
        log.debug("FEMA NFHL live query: %s", url)
        try:
            with urllib.request.urlopen(url, timeout=30) as fh:
                import json

                payload = json.load(fh)
        except OSError as exc:
            # A transient network failure must NOT be silently scored as
            # zone X (which flooding maps to low). Fail loudly so the
            # pipeline surfaces "couldn't determine" instead of an
            # indistinguishable "no special flood hazard here".
            raise RuntimeError(
                f"FEMA NFHL live query failed for lat={lat}, lon={lon}: {exc}. "
                f"Provide the offline NFHL layer (FemaNfhlSource(layer_path=...)) "
                f"to avoid per-point live queries, or retry when the service is up."
            ) from exc

        # ArcGIS returns HTTP 200 with an {"error": ...} body on server-side
        # failures (e.g. the bbox/query limits behind the acquisition
        # bisect-on-500 issue). Treat that as a failure, not "no flood zone".
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(
                f"FEMA NFHL live query returned a service error for "
                f"lat={lat}, lon={lon}: {payload['error']}"
            )

        features = payload.get("features", [])
        if not features:
            # A successful query with no intersecting SFHA polygon: the point
            # is genuinely outside a mapped special flood hazard area -> zone X.
            return "X"
        attrs = features[0].get("attributes", {})
        return str(attrs.get("FLD_ZONE", "X"))
