"""California Geological Survey Map Sheet 58 — Deep-Seated Landslide
Susceptibility adapter.

CGS MS58 (Wills et al., 2011) is California's official statewide landslide
susceptibility map. The underlying raster encodes susceptibility on an
11-class integer scale (0 = low, 10 = high) derived from rock strength
and slope using the Wilson & Keefer (1985) framework as implemented by
Ponti et al. (2008).

Two access paths are supported:

1. **ArcGIS REST identify** (default) — per-point HTTPS GET against the
   ``CGS/MS58_LandslideSusceptibility_Classes/MapServer/0`` raster. One
   call per facility cache miss. The full raster is large (~2 GB) so
   this path avoids the download for portfolios up to a few hundred
   facilities. Results are JSON-cached at
   ``data/interim/cgs_landslide/identify_cache.json`` (keyed on
   ``f"{lat:.5f},{lon:.5f}"``) so subsequent runs are local.

2. **Local raster** (advanced) — if a GeoTIFF copy of the raster is
   placed at ``data/interim/cgs_landslide/ms58_california.tif``, the
   adapter samples that instead. Faster for large portfolios.

The adapter exposes ``classify(lat, lon)`` returning one of the four
LEED-aligned strings ``low`` / ``moderate`` / ``high`` / ``very_high``,
mapping the 11-class scale via:

* 0-2  → ``low``
* 3-5  → ``moderate``
* 6-8  → ``high``
* 9-10 → ``very_high``

That mapping mirrors the categorical block in
``config/thresholds.yaml::landslides.susceptibility_class``.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import ClassVar, Literal

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_RASTER_PATH = Path("data/interim/cgs_landslide/ms58_california.tif")
DEFAULT_IDENTIFY_CACHE_PATH = Path("data/interim/cgs_landslide/identify_cache.json")
IDENTIFY_URL_TEMPLATE = (
    "https://gis.conservation.ca.gov/server/rest/services/CGS/"
    "MS58_LandslideSusceptibility_Classes/MapServer/identify?{query}"
)

# Half-width (degrees) of the point-centered mapExtent used for ArcGIS
# `identify`. 0.005 deg over a 600px display is ~1.8 m/pixel — finer than the
# MS58 raster's ~30 m native resolution, so the identify samples the point's
# own cell instead of a coarse ~2 km statewide-extent pixel.
_IDENTIFY_HALF_WIDTH_DEG = 0.005

LandslideClass = Literal["low", "moderate", "high", "very_high"]


def class_value_to_label(value: int) -> LandslideClass:
    """Map the MS58 0-10 integer scale to LEED-aligned class labels.

    The four-bucket mapping is the v1 calibration; the walkthrough
    notebook has an exercise that explores tighter bands.
    """
    v = int(value)
    if v < 0 or v > 10:
        raise ValueError(f"MS58 class value {v} is outside [0, 10]")
    if v <= 2:
        return "low"
    if v <= 5:
        return "moderate"
    if v <= 8:
        return "high"
    return "very_high"


@register("cgs_landslide")
class CgsLandslideSource(DataSource):
    """CGS Map Sheet 58 deep-seated landslide susceptibility, by point."""

    source_metadata_key: ClassVar[str] = "cgs_landslide_ms58"

    def __init__(
        self,
        raster_path: str | Path | None = DEFAULT_RASTER_PATH,
        identify_cache_path: str | Path | None = DEFAULT_IDENTIFY_CACHE_PATH,
    ) -> None:
        self._raster_path = Path(raster_path) if raster_path is not None else None
        self._identify_cache_path = (
            Path(identify_cache_path) if identify_cache_path is not None else None
        )
        self._raster = None  # Lazily opened rioxarray DataArray
        self._identify_cache: dict[str, int] | None = None

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        # Always True — the adapter has the REST fallback. The hazard
        # only fails when the network is unreachable AND no raster is
        # configured.
        return True

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "raster_path": str(self._raster_path) if self._raster_path else None,
            "vintage": "CGS Map Sheet 58 (2011)",
            "scale_classes": "0 (low) - 10 (high)",
        }

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def class_value(self, lat: float, lon: float) -> int:
        """Return the raw 0-10 MS58 susceptibility integer at the point."""
        if self._raster_path and self._raster_path.exists():
            return self._class_value_from_raster(lat, lon)
        return self._class_value_via_identify(lat, lon)

    def classify(self, lat: float, lon: float) -> LandslideClass:
        """Return the LEED-aligned class label for the point.

        Routes ``class_value(lat, lon)`` through :func:`class_value_to_label`.
        """
        return class_value_to_label(self.class_value(lat, lon))

    # ------------------------------------------------------------------ #
    # ArcGIS REST identify (per-point fallback path)
    # ------------------------------------------------------------------ #
    def _identify_cache_load(self) -> dict[str, int]:
        if self._identify_cache is not None:
            return self._identify_cache
        if self._identify_cache_path and self._identify_cache_path.exists():
            with self._identify_cache_path.open("r", encoding="utf-8") as fh:
                self._identify_cache = json.load(fh)
        else:
            self._identify_cache = {}
        return self._identify_cache

    def _identify_cache_save(self) -> None:
        if not self._identify_cache_path or self._identify_cache is None:
            return
        self._identify_cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self._identify_cache_path.open("w", encoding="utf-8") as fh:
            json.dump(self._identify_cache, fh, indent=2, sort_keys=True)

    def _class_value_via_identify(self, lat: float, lon: float) -> int:
        cache = self._identify_cache_load()
        key = f"{float(lat):.5f},{float(lon):.5f}"
        if key in cache:
            return int(cache[key])

        # Center a small mapExtent on the query point instead of a fixed
        # statewide extent. ArcGIS `identify` resolves the point to a screen
        # pixel: a statewide 11-degree extent over 600px is ~2 km/pixel, so a
        # facility got the MS58 class of a ~2 km cell rather than its true
        # point (MS58 native ~= 30 m). A small extent (0.005 deg half-width
        # over 600px) is ~1.8 m/pixel, finer than native, so the identify
        # samples the facility's own raster cell.
        d = _IDENTIFY_HALF_WIDTH_DEG
        params = {
            "geometry": json.dumps(
                {"x": float(lon), "y": float(lat), "spatialReference": {"wkid": 4326}}
            ),
            "geometryType": "esriGeometryPoint",
            "sr": "4326",
            "layers": "all:0",
            "tolerance": "2",
            "mapExtent": f"{lon - d},{lat - d},{lon + d},{lat + d}",
            "imageDisplay": "600,600,96",
            "returnGeometry": "false",
            "f": "json",
        }
        url = IDENTIFY_URL_TEMPLATE.format(query=urllib.parse.urlencode(params))
        log.info("CGS MS58 identify: lat=%s lon=%s", lat, lon)
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience-landslide/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"CGS MS58 identify failed for lat={lat}, lon={lon}: {exc}. "
                f"Set CgsLandslideSource(raster_path=...) to a local "
                f"GeoTIFF to bypass the per-point fetch."
            ) from exc

        results = payload.get("results") or []
        if not results:
            # Outside California → no landslide raster; treat as class 0.
            value = 0
        else:
            raw = results[0].get("attributes", {}).get("Raster.Value")
            value = 0 if raw is None or raw in {"NoData", "NaN"} else int(raw)
        cache[key] = value
        self._identify_cache_save()
        return value

    # ------------------------------------------------------------------ #
    # Local raster (faster for big portfolios)
    # ------------------------------------------------------------------ #
    def _class_value_from_raster(self, lat: float, lon: float) -> int:
        import numpy as np
        import rioxarray  # noqa: F401  (registers .rio accessor)
        import xarray as xr

        if self._raster is None:
            log.info("opening MS58 raster at %s", self._raster_path)
            ds = xr.open_dataarray(self._raster_path, engine="rasterio")
            if "band" in ds.dims and ds.sizes["band"] == 1:
                ds = ds.squeeze("band", drop=True)
            self._raster = ds

        raster = self._raster
        if raster.rio.crs is not None and raster.rio.crs.to_epsg() != 4326:
            from pyproj import Transformer

            transformer = Transformer.from_crs("EPSG:4326", raster.rio.crs, always_xy=True)
            x, y = transformer.transform(lon, lat)
        else:
            x, y = lon, lat

        pixel = raster.sel(x=x, y=y, method="nearest")
        value = int(np.asarray(pixel.values).squeeze())
        if value < 0 or value > 10:
            return 0
        return value
