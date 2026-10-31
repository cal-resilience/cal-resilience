"""Tidal-connectivity adapter — is a point reachable by the ocean?

``sea_level_rise`` must not flag a low-lying but hydrologically **disconnected**
site as exposed. Run 007b (2026-05-18) did exactly that: El Centro and Indio
courthouses came back SLR-exposed because they sit below sea level in the
Salton Sink, 50-120 mi inland with no path to the Pacific. The first fix was a
county allowlist, which works but is coarse in the other direction — Los Angeles
County is on it because the county touches the Pacific at San Pedro, so
facilities 41 km inland pass the gate too.

This adapter answers the question per facility, using NOAA's own connectivity
analysis rather than a proxy for it.

**The data.** NOAA Office for Coastal Management publishes, for the Sea Level
Rise Viewer, rasters of *ocean-connected* inundation extent — the files are
named ``connectRaster`` because NOAA performs the hydrologic connectivity
analysis itself, distinguishing water that can reach a cell from low-lying
ground that merely sits below a given level. California is published as seven
regional cloud-optimized GeoTIFFs.

**Why the 10 ft level.** The gate needs a *superset*: any facility that could be
exposed at any horizon must pass it, because a gate that is too tight silently
drops an exposed facility while one that is too loose merely costs an elevation
comparison that returns the right answer anyway. 10 ft above MHHW is the highest
level NOAA publishes, and since MHHW sits roughly 2.5-4.5 ft above MSL along the
California coast it corresponds to about 12.5-14.5 ft above MSL — bracketing the
framework's own 13.4 ft ceiling (OPC High 2100 at 7.4 ft plus a 6 ft surge
buffer) in the north, and close to it in the south. See
``docs/methods/sea_level_rise.md`` for the datum discussion and the residual
gap.

**Open water reads as connected.** Verified against the layer: a point in the
middle of San Francisco Bay returns a data value, not nodata. This matters more
than it sounds — a waterfront facility whose coordinate falls slightly into the
water must not be excluded, and off-grid facilities are waterfront by
definition (``docs/methods/off_grid_facilities.md``).

Rasters are sampled directly rather than vectorized. At the source's ~3 m
resolution a statewide vectorization would carry more vertices than the rasters
carry pixels, and the point query needs no spatial index.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import ClassVar

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_LAYER_DIR = Path("data/interim/noaa_slr")

#: NOAA's California subdivision. The regions overlap (Delta and SFBay share
#: Solano and Contra Costa), so a point may be covered by more than one; the
#: query returns connected if ANY covering region says so, which is the
#: err-generous direction.
REGIONS: tuple[str, ...] = (
    "Catalina",
    "Central",
    "Delta",
    "North1",
    "North2",
    "SFBay",
    "South",
)

#: The published level, in feet above MHHW. Part of the filename, and recorded
#: in provenance so a workbook says which surface produced the verdict.
LEVEL_FT = 10.0

FILENAME = "CA_{region}_connectRaster_10_0.tif"

#: 8-bit rasters; 255 is nodata, meaning "not in the ocean-connected extent".
NODATA = 255


@register("tidal_connectivity")
class TidalConnectivitySource(DataSource):
    """Point query against NOAA's ocean-connected inundation extent."""

    source_metadata_key: ClassVar[str] = "noaa_slr_connected_extent"

    def __init__(self, layer_dir: str | Path | None = DEFAULT_LAYER_DIR) -> None:
        self._layer_dir = Path(layer_dir) if layer_dir is not None else None
        self._datasets: list | None = None

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def _paths(self) -> list[Path]:
        if self._layer_dir is None:
            return []
        return [self._layer_dir / FILENAME.format(region=r) for r in REGIONS]

    def is_available(self) -> bool:
        return bool(self._paths()) and all(p.exists() for p in self._paths())

    def is_offline_ready(self) -> bool:
        """Whether an assessment can run this gate without network access.

        Spelled out rather than inherited. ``fema_nfhl`` shipped without this
        override and its offline skip-guard silently failed as a result, which
        is the specific mistake this line exists to not repeat.
        """
        return self.is_available()

    def missing_regions(self) -> list[str]:
        """Regions whose raster is absent — named, so a partial download is
        diagnosable rather than appearing as a blanket "layer unavailable"."""
        if self._layer_dir is None:
            return list(REGIONS)
        return [r for r in REGIONS if not (self._layer_dir / FILENAME.format(region=r)).exists()]

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "layer_dir": str(self._layer_dir) if self._layer_dir else None,
            "level_ft_above_mhhw": LEVEL_FT,
            "vintage": 2022,
            "provider": "NOAA Office for Coastal Management, Sea Level Rise Viewer",
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def _open(self) -> list:
        if self._datasets is not None:
            return self._datasets
        import rasterio

        # GDAL otherwise lists the whole directory on every open, which is
        # wasted work for a fixed set of known filenames.
        os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
        opened = []
        for region in REGIONS:
            path = self._layer_dir / FILENAME.format(region=region) if self._layer_dir else None
            if path is None or not path.exists():
                continue
            try:
                opened.append((region, rasterio.open(path)))
            except Exception as exc:
                # Report rather than swallow: a region that fails to open makes
                # every facility inside it read "not connected", which is the
                # dangerous direction for this gate.
                log.warning("tidal_connectivity: could not open %s (%s): %r", region, path, exc)
        self._datasets = opened
        log.info("tidal_connectivity: opened %d of %d regions", len(opened), len(REGIONS))
        return opened

    def is_tidally_connected(self, lat: float, lon: float) -> bool:
        """True iff the point lies inside NOAA's ocean-connected extent.

        Raises ``FileNotFoundError`` when no region raster is present, so a
        missing layer is loud. Silently answering False would gate out every
        facility in the state and read as "nothing is exposed".
        """
        from rasterio.warp import transform as warp_transform

        datasets = self._open()
        if not datasets:
            raise FileNotFoundError(
                f"no NOAA connected-extent rasters under {self._layer_dir!r}; "
                f"run 'python scripts/acquire_data.py noaa_slr_connected' "
                f"(missing: {', '.join(self.missing_regions())})"
            )

        for region, ds in datasets:
            bounds = ds.bounds
            if not (bounds.left <= lon <= bounds.right and bounds.bottom <= lat <= bounds.top):
                continue
            xs, ys = warp_transform("EPSG:4326", ds.crs, [lon], [lat])
            try:
                value = int(next(iter(ds.sample([(xs[0], ys[0])])))[0])
            except (StopIteration, ValueError, OSError) as exc:
                log.warning(
                    "tidal_connectivity: sample failed in %s at (%.5f, %.5f): %r",
                    region,
                    lat,
                    lon,
                    exc,
                )
                continue
            if value != NODATA:
                return True
        return False
