"""California Geological Survey Tsunami Hazard Area adapter.

CGS publishes a statewide polygon layer of tsunami hazard areas (2021
release). The layer pairs every coastal county with two polygons that
together tile the county: one ``Evacuate = "Yes, Tsunami Hazard Area"``
and one ``Evacuate = "No, Outside Hazard Area"``. A facility is exposed
iff its point falls inside a *hazard* polygon (Evacuate starts with
"Yes"); the "Outside Hazard Area" polygons are filtered out at load
time. Without that filter every point in every coastal county returned
True — the bug that surfaced in run 007b's 53% tsunami=high statewide
count (resolved 2026-05-18).

The layer is small enough to ship as a GeoParquet fixture inside the
package cache directory after a one-time download.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import ClassVar

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_LAYER_PATH = Path("data/interim/cgs_tsunami/tsunami_hazard_areas.geoparquet")


@register("cgs_tsunami")
class CgsTsunamiSource(DataSource):
    """Boolean point-in-polygon lookup against the CGS tsunami hazard layer."""

    source_metadata_key: ClassVar[str] = "cgs_tsunami"

    def __init__(self, layer_path: str | Path | None = DEFAULT_LAYER_PATH) -> None:
        self._layer_path = Path(layer_path) if layer_path is not None else None
        self._gdf = None

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        return self._layer_path is not None and self._layer_path.exists()

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "layer_path": str(self._layer_path) if self._layer_path else None,
            "vintage": 2022,
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def in_hazard_area(self, lat: float, lon: float) -> bool:
        """Return True iff the point lies inside a CGS tsunami hazard polygon."""
        import geopandas as gpd
        from shapely.geometry import Point

        if self._layer_path is None or not self._layer_path.exists():
            raise FileNotFoundError(
                f"CGS tsunami layer not found at {self._layer_path!r}. "
                f"Run: python scripts/acquire_data.py cgs_tsunami "
                f"(see docs/runbook/data_acquisition.md for details)."
            )

        if self._gdf is None:
            log.info("loading CGS tsunami layer from %s", self._layer_path)
            path = self._layer_path
            gdf = gpd.read_parquet(path) if path.suffix == ".geoparquet" else gpd.read_file(path)
            if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(epsg=4326)
            # The CGS layer pairs every county with two polygons: one
            # "Yes, Tsunami Hazard Area" and one "No, Outside Hazard Area"
            # that together tile the county. Without this filter
            # contains().any() returns True for every point in any
            # coastal county — inland Sylmar, Palmdale, Lancaster all
            # falsely flagged in run 007b no-drought 2026-05-18. Keep
            # only the hazard polygons.
            if "Evacuate" in gdf.columns:
                gdf = gdf[gdf["Evacuate"].astype(str).str.startswith("Yes")].copy()
            self._gdf = gdf

        point = Point(lon, lat)
        return bool(self._gdf.contains(point).any())
