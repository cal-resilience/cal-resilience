"""DGS State Property Inventory (SPI) data-source adapter.

The California Department of General Services publishes the Statewide
Property Inventory through a public ArcGIS Web AppBuilder app at
https://spigis.apps.dgs.ca.gov/. The underlying ESRI FeatureServer is
public, read-only, and exposes three layers:

* ``Lease`` (1,910 records, 16 fields) — leased structures (DGS as
  lessee), one record per lease.
* ``Structure`` (~26,000 records, 22 fields) — every state-owned
  structure with year built, square footage, structure type, agency,
  parent real-property record, address, lat/lon.
* ``RealProperty`` (~2,750 records, 15 fields) — parent parcels
  aggregating one or more structures.

For cal-resilience the Structure layer is the primary input — it has
the address / lat-lon / year-built / sqft / structure-type fields the
:class:`cal_resilience.portfolio.schema.Facility` model needs.

The adapter follows the same offline-first + live-REST-fallback shape
as :class:`cal_resilience.data_sources.fema_nfhl.FemaNfhlSource`. A
GeoParquet snapshot is cached under
``data/interim/dgs_spi/structures.geoparquet`` (gitignored). The
default cache TTL is 7 days; DGS edits the live layers daily-to-weekly
based on agency-verification activity, so 7 days is a sensible
freshness window. Override the TTL or the cache path through the
constructor.

See
* ``notebooks/17_dgs_spi_reconnaissance.ipynb`` — endpoint discovery,
  schema inspection, and SPI agency cross-reference that grounded this
  module's design.
* ``docs/runbook/spi_loader.md`` — short operator runbook for refresh
  and offline-cache hygiene.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import urlencode

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

if TYPE_CHECKING:
    import geopandas as gpd

log = logging.getLogger(__name__)

# Public FeatureServer published by DGS. Resolved through the
# Web AppBuilder shell config + webmap operationalLayers; see the
# reconnaissance notebook for the discovery walk-through.
SPI_FEATURESERVER_BASE = (
    "https://services8.arcgis.com/a4GMqC2tQHvYiVtK/arcgis/rest/services/"
    "SPIPublicMapViewer/FeatureServer"
)
SPI_LAYER_LEASE = 0
SPI_LAYER_STRUCTURE = 1
SPI_LAYER_REAL_PROPERTY = 2

# ArcGIS REST imposes a server-side maxRecordCount; SPI's is 2,000.
# Pagination uses resultOffset.
SPI_MAX_RECORD_COUNT = 2000

# Default cache locations — gitignored under data/interim/.
DEFAULT_CACHE_DIR = Path("data/interim/dgs_spi")
DEFAULT_STRUCTURE_CACHE = DEFAULT_CACHE_DIR / "structures.geoparquet"
DEFAULT_REAL_PROPERTY_CACHE = DEFAULT_CACHE_DIR / "real_properties.geoparquet"
DEFAULT_LEASE_CACHE = DEFAULT_CACHE_DIR / "leases.geoparquet"

# Cache freshness window. SPI edits land daily-to-weekly; 7 days is the
# default trade-off between freshness and S3 / network load.
DEFAULT_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60


@dataclass(frozen=True)
class SpiCacheLocation:
    """Where the offline GeoParquet snapshots for the three SPI layers live."""

    structure: Path = DEFAULT_STRUCTURE_CACHE
    real_property: Path = DEFAULT_REAL_PROPERTY_CACHE
    lease: Path = DEFAULT_LEASE_CACHE


@register("dgs_spi")
class SpiSource(DataSource):
    """DGS State Property Inventory adapter — public ArcGIS REST FeatureServer."""

    name: ClassVar[str] = "dgs_spi"
    source_metadata_key: ClassVar[str] = "dgs_spi"

    def __init__(
        self,
        cache: SpiCacheLocation | None = None,
        *,
        allow_live_query: bool = True,
        cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        self._cache = cache or SpiCacheLocation()
        self._allow_live = allow_live_query
        self._cache_ttl = cache_ttl_seconds

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        """True if either the offline cache or the live REST is usable."""
        if self._cache.structure.exists():
            return True
        return self._allow_live

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "service_url": SPI_FEATURESERVER_BASE,
            "structure_cache": str(self._cache.structure),
            "cache_ttl_seconds": int(self._cache_ttl),
        }

    # ------------------------------------------------------------------ #
    # Public load API
    # ------------------------------------------------------------------ #
    def load_structures(self, refresh: bool = False) -> gpd.GeoDataFrame:
        """Return the Structure layer as a GeoDataFrame.

        Order of preference:

        1. Fresh GeoParquet cache (mtime within ``cache_ttl_seconds``).
        2. Live REST pull (when ``allow_live_query`` is True), which then
           writes the cache for the next call.
        3. Stale cache (any age) — used as a fallback if live fails and a
           cache file exists.

        Parameters
        ----------
        refresh
            Force a live pull even if a fresh cache is present.
        """
        return self._load_layer(
            layer_id=SPI_LAYER_STRUCTURE,
            cache_path=self._cache.structure,
            refresh=refresh,
            label="structures",
        )

    def load_real_properties(self, refresh: bool = False) -> gpd.GeoDataFrame:
        """Return the RealProperty layer as a GeoDataFrame."""
        return self._load_layer(
            layer_id=SPI_LAYER_REAL_PROPERTY,
            cache_path=self._cache.real_property,
            refresh=refresh,
            label="real_properties",
        )

    def load_leases(self, refresh: bool = False) -> gpd.GeoDataFrame:
        """Return the Lease layer as a GeoDataFrame."""
        return self._load_layer(
            layer_id=SPI_LAYER_LEASE,
            cache_path=self._cache.lease,
            refresh=refresh,
            label="leases",
        )

    def list_agencies(self, refresh: bool = False) -> list[str]:
        """Return the sorted list of distinct ``Agency`` strings from the
        Structure layer.

        Powers the ``cal-resilience list-agencies`` CLI command and the
        ``portfolio.agency_groups.resolve_agency`` auto-discovery path for
        parent banners (CDCR, DSH) that use the ``prefix`` strategy.

        Reads the (already cached) Structure layer; no extra REST traffic
        unless ``refresh=True``. NaN / empty-string values are dropped.
        """
        gdf = self.load_structures(refresh=refresh)
        if "Agency" not in gdf.columns:
            return []
        agencies = gdf["Agency"].dropna().astype(str).str.strip()
        agencies = agencies[agencies != ""]
        return sorted(set(agencies.tolist()))

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _load_layer(
        self,
        layer_id: int,
        cache_path: Path,
        refresh: bool,
        label: str,
    ) -> gpd.GeoDataFrame:
        import geopandas as gpd

        if not refresh and self._cache_is_fresh(cache_path):
            log.info("loading SPI %s from fresh cache: %s", label, cache_path)
            return gpd.read_parquet(cache_path)

        if self._allow_live:
            try:
                gdf = self._fetch_live(layer_id, label)
            except Exception:
                # Fall back to stale cache if a live fetch fails — better
                # to keep operating on yesterday's data than to crash.
                if cache_path.exists():
                    log.warning(
                        "live SPI %s fetch failed; using stale cache %s",
                        label,
                        cache_path,
                    )
                    return gpd.read_parquet(cache_path)
                raise
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            gdf.to_parquet(cache_path)
            log.info(
                "wrote SPI %s cache: %s (%d rows)",
                label,
                cache_path,
                len(gdf),
            )
            return gdf

        if cache_path.exists():
            log.info(
                "live disabled and cache stale; reading SPI %s from %s",
                label,
                cache_path,
            )
            return gpd.read_parquet(cache_path)

        raise RuntimeError(
            f"SPI {label} unavailable: no cache at {cache_path} and " f"allow_live_query=False"
        )

    def _cache_is_fresh(self, path: Path) -> bool:
        if not path.exists():
            return False
        age = time.time() - path.stat().st_mtime
        return age < self._cache_ttl

    def _fetch_live(self, layer_id: int, label: str) -> gpd.GeoDataFrame:
        """Paginated bulk pull of one SPI layer."""
        import geopandas as gpd
        import requests

        log.info(
            "live SPI %s fetch: layer %d at %s",
            label,
            layer_id,
            SPI_FEATURESERVER_BASE,
        )
        all_features: list[dict] = []
        offset = 0
        while True:
            params = {
                "where": "1=1",
                "outFields": "*",
                "returnGeometry": "true",
                "resultOffset": offset,
                "resultRecordCount": SPI_MAX_RECORD_COUNT,
                "f": "geojson",
            }
            url = f"{SPI_FEATURESERVER_BASE}/{layer_id}/query?{urlencode(params)}"
            resp = requests.get(url, timeout=120)
            resp.raise_for_status()
            payload = resp.json()
            batch = payload.get("features", [])
            if not batch:
                break
            all_features.extend(batch)
            log.debug(
                "  SPI %s offset %d: +%d (running total %d)",
                label,
                offset,
                len(batch),
                len(all_features),
            )
            # Continue on the server's authoritative "more data?" flag rather
            # than a page-size heuristic. A `len(batch) < SPI_MAX_RECORD_COUNT`
            # test silently truncates the portfolio if the server lowers its
            # maxRecordCount below our assumed value or returns a short partial
            # page mid-stream. GeoJSON output puts the flag at the top level on
            # some ArcGIS versions and under `properties` on others.
            exceeded = payload.get("exceededTransferLimit")
            if exceeded is None:
                exceeded = (payload.get("properties") or {}).get("exceededTransferLimit")
            if not exceeded:
                break
            # Advance by the ACTUAL page size, not the requested count, so a
            # short page does not skip records.
            offset += len(batch)

        if not all_features:
            raise RuntimeError(f"SPI {label} live fetch returned 0 features")

        gdf = gpd.GeoDataFrame.from_features(
            {"type": "FeatureCollection", "features": all_features},
            crs="EPSG:4326",
        )
        log.info("SPI %s live fetch complete: %d features", label, len(gdf))
        return gdf
