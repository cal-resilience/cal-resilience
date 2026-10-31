#!/usr/bin/env python3
"""Build a local USGS 3DEP elevation DEM covering a portfolio's coastal sites.

Completes the ``CAL_RESILIENCE_DEM_PATH`` workflow: PR #79 taught
``OpcSlrSource`` to read ground elevation from a local GeoTIFF (falling
back to per-point EPQS web calls only when no DEM is present), but left
nothing to *build* that DEM. This script acquires one, so sea-level-rise
assessment for a whole portfolio runs from local elevation with no
per-facility network calls.

What it does
------------
1. Resolves a portfolio through the shared resolver
   (:func:`cal_resilience.portfolio.resolve.resolve_portfolio`), so both
   ``--portfolio spi --agency NAME`` and ``--portfolio <file path>`` work
   exactly as they do for ``cal-resilience assess``.
2. Keeps only facilities whose ``county`` is in
   :data:`cal_resilience.hazards.sea_level_rise.CA_TIDAL_COUNTIES` — SLR
   only needs elevation in the tidally-connected counties, and the SLR
   hazard short-circuits every other county to ``not_exposed`` anyway.
   If no facility falls in a tidal county, the script exits early with a
   clear message.
3. Groups the surviving facilities into **one tile per county** (the
   bounding box of that county's geocoded facilities plus a small buffer,
   ~0.02deg by default). One tile per county avoids a single enormous,
   mostly-empty raster spanning far-apart coastal clusters (e.g. Del
   Norte to San Diego).
4. Fetches each county tile as a GeoTIFF from the USGS 3DEP ImageServer
   ``exportImage`` endpoint at ~1 arc-second (30 m) resolution, capped at
   ``--max-px`` pixels per side so a large county falls back to coarser
   resolution instead of requesting an unreasonable raster.
5. Mosaics the county tiles into one sparse ``.vrt`` via ``gdalbuildvrt``.
   Elevation stays in metres (3DEP default); ``OpcSlrSource`` converts to
   feet, so no conversion happens here.
6. Prints the exact ``CAL_RESILIENCE_DEM_PATH=<vrt>`` line to export.

Usage examples::

    # An SPI agency (banner or literal Agency string), the primary path.
    python scripts/build_portfolio_dem.py --portfolio spi --agency DSH

    # A judicial-branch portfolio the neutral way (an ordinary SPI agency).
    python scripts/build_portfolio_dem.py --portfolio spi \\
        --agency "JUDICIAL COUNCIL OF CALIFORNIA"

    # A user-supplied locations file (geocoded parquet / csv / geojson / xlsx).
    python scripts/build_portfolio_dem.py --portfolio ./my_sites.csv

    # Then point the SLR hazard at the mosaic and assess with no EPQS calls:
    export CAL_RESILIENCE_DEM_PATH=data/interim/dem/portfolio_dem.vrt
    cal-resilience assess --portfolio spi --agency DSH -o out.xlsx
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from shutil import which

from cal_resilience.hazards.sea_level_rise import CA_TIDAL_COUNTIES
from cal_resilience.portfolio.resolve import PortfolioResolutionError, resolve_portfolio
from cal_resilience.portfolio.schema import Facility

log = logging.getLogger("build_portfolio_dem")

# USGS 3DEP ImageServer export endpoint. Validated manually: returns a
# single-band F32 GeoTIFF in EPSG:4326, elevation in metres. bbox is
# lon_min,lat_min,lon_max,lat_max; size is width,height in pixels.
EXPORT_URL_TEMPLATE = (
    "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/"
    "ImageServer/exportImage?bbox={xmin},{ymin},{xmax},{ymax}&bboxSR=4326"
    "&size={w},{h}&imageSR=4326&format=tiff&pixelType=F32"
    "&noDataInterpretation=esriNoDataMatchAny"
    "&interpolation=RSP_BilinearInterpolation&f=image"
)

DEFAULT_OUT = Path("data/interim/dem/portfolio_dem.vrt")
DEFAULT_RESOLUTION_ARCSEC = 1.0
DEFAULT_MAX_PX = 4000
# Buffer added on every side of a county's facility bbox, in degrees.
# ~0.02deg is roughly 2 km at California latitudes — enough that a
# facility right at the tile edge still has DEM coverage around it (the
# nearest-pixel lookup and any storm-surge context need a small margin).
COUNTY_BBOX_BUFFER_DEG = 0.02


# --------------------------------------------------------------------------- #
# Pure geometry helpers (unit-tested; no network, no gdal)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class BBox:
    """A geographic bounding box in EPSG:4326 degrees (lon/lat)."""

    xmin: float  # min longitude
    ymin: float  # min latitude
    xmax: float  # max longitude
    ymax: float  # max latitude


@dataclass(frozen=True)
class CountyTile:
    """One county's DEM tile: its bbox, pixel dimensions, and facility count."""

    county: str
    bbox: BBox
    width_px: int
    height_px: int
    n_facilities: int


def tidal_facilities(facilities: list[Facility]) -> list[Facility]:
    """Return only the geocoded facilities whose county is tidally connected.

    Filters to :data:`CA_TIDAL_COUNTIES` (the SLR coastal-connectivity
    gate) and drops any facility without coordinates — a tile cannot be
    computed without lat/lon. County matching is whitespace-trimmed and
    case-insensitive so ``"los angeles"`` and ``"Los Angeles "`` both hit.
    """
    tidal_lower = {c.lower() for c in CA_TIDAL_COUNTIES}
    kept: list[Facility] = []
    for f in facilities:
        county = (f.county or "").strip()
        if county.lower() in tidal_lower and f.has_coordinates:
            kept.append(f)
    return kept


def group_by_county(facilities: list[Facility]) -> dict[str, list[Facility]]:
    """Group facilities by their (trimmed) county name, preserving first-seen order."""
    groups: dict[str, list[Facility]] = {}
    for f in facilities:
        county = (f.county or "").strip()
        groups.setdefault(county, []).append(f)
    return groups


def facilities_bbox(facilities: list[Facility], buffer_deg: float = COUNTY_BBOX_BUFFER_DEG) -> BBox:
    """Return the buffered bounding box of a non-empty facility list.

    The box is the min/max of the facilities' longitudes and latitudes,
    expanded by ``buffer_deg`` on every side. A single facility (or a
    cluster of co-located ones) yields a square tile ``2 * buffer_deg`` on
    a side rather than a degenerate zero-area box.
    """
    if not facilities:
        raise ValueError("facilities_bbox requires at least one facility")
    lons = [float(f.longitude) for f in facilities]  # type: ignore[arg-type]
    lats = [float(f.latitude) for f in facilities]  # type: ignore[arg-type]
    return BBox(
        xmin=min(lons) - buffer_deg,
        ymin=min(lats) - buffer_deg,
        xmax=max(lons) + buffer_deg,
        ymax=max(lats) + buffer_deg,
    )


def pixel_size(
    bbox: BBox,
    resolution_arcsec: float = DEFAULT_RESOLUTION_ARCSEC,
    max_px: int = DEFAULT_MAX_PX,
) -> tuple[int, int]:
    """Compute ``(width, height)`` pixels for a bbox at a target resolution.

    Width/height are ``round(span_deg * 3600 / resolution_arcsec)`` —
    i.e. the count of ``resolution_arcsec``-wide cells spanning the box —
    then clamped to ``[1, max_px]``. The cap means a large county falls
    back to coarser-than-requested resolution instead of asking the
    ImageServer for an unreasonably large raster.
    """
    if resolution_arcsec <= 0:
        raise ValueError("resolution_arcsec must be positive")
    if max_px < 1:
        raise ValueError("max_px must be >= 1")
    cells_per_deg = 3600.0 / resolution_arcsec
    width = round((bbox.xmax - bbox.xmin) * cells_per_deg)
    height = round((bbox.ymax - bbox.ymin) * cells_per_deg)
    width = max(1, min(max_px, width))
    height = max(1, min(max_px, height))
    return width, height


def plan_county_tiles(
    facilities: list[Facility],
    *,
    buffer_deg: float = COUNTY_BBOX_BUFFER_DEG,
    resolution_arcsec: float = DEFAULT_RESOLUTION_ARCSEC,
    max_px: int = DEFAULT_MAX_PX,
) -> list[CountyTile]:
    """Plan one :class:`CountyTile` per tidal county in ``facilities``.

    This is the whole tiling decision as a pure function: filter to tidal
    counties, group by county, and compute each county's buffered bbox and
    pixel dimensions. Returns an empty list if no facility is in a tidal
    county. Tiles are ordered by county name for deterministic output.
    """
    kept = tidal_facilities(facilities)
    tiles: list[CountyTile] = []
    for county, county_facilities in group_by_county(kept).items():
        bbox = facilities_bbox(county_facilities, buffer_deg=buffer_deg)
        width, height = pixel_size(bbox, resolution_arcsec=resolution_arcsec, max_px=max_px)
        tiles.append(
            CountyTile(
                county=county,
                bbox=bbox,
                width_px=width,
                height_px=height,
                n_facilities=len(county_facilities),
            )
        )
    tiles.sort(key=lambda t: t.county)
    return tiles


def export_url(tile: CountyTile) -> str:
    """Build the USGS 3DEP ``exportImage`` GeoTIFF URL for a county tile."""
    return EXPORT_URL_TEMPLATE.format(
        xmin=tile.bbox.xmin,
        ymin=tile.bbox.ymin,
        xmax=tile.bbox.xmax,
        ymax=tile.bbox.ymax,
        w=tile.width_px,
        h=tile.height_px,
    )


def _county_slug(county: str) -> str:
    """Filesystem-safe slug for a county name (``"San Luis Obispo"`` -> ``san_luis_obispo``)."""
    return "_".join(county.strip().lower().split())


# --------------------------------------------------------------------------- #
# Side-effecting steps (network + gdal; not unit-tested)
# --------------------------------------------------------------------------- #
def _fetch_tile(tile: CountyTile, dest: Path) -> None:
    """Download one county tile's GeoTIFF to ``dest`` from USGS 3DEP."""
    url = export_url(tile)
    dest.parent.mkdir(parents=True, exist_ok=True)
    log.info(
        "fetching %s tile (%d facilities, %dx%d px) -> %s",
        tile.county,
        tile.n_facilities,
        tile.width_px,
        tile.height_px,
        dest,
    )
    # Trusted USGS host; the URL is built from our own template, not user input.
    urllib.request.urlretrieve(url, dest)


def _resolve_gdalbuildvrt() -> str:
    """Locate the ``gdalbuildvrt`` binary on PATH (i.e. from the active env)."""
    found = which("gdalbuildvrt")
    if found:
        return found
    raise FileNotFoundError(
        "gdalbuildvrt not found on PATH. Install GDAL (e.g. `conda install "
        "gdal`) or activate the cal-resilience environment before running "
        "this script."
    )


def _build_vrt(tiles: list[Path], out_vrt: Path) -> None:
    """Mosaic the county GeoTIFF tiles into one sparse VRT via gdalbuildvrt."""
    gdalbuildvrt = _resolve_gdalbuildvrt()
    out_vrt.parent.mkdir(parents=True, exist_ok=True)
    cmd = [gdalbuildvrt, "-overwrite", str(out_vrt), *[str(t) for t in tiles]]
    log.info("mosaicking %d tile(s) -> %s", len(tiles), out_vrt)
    # Trusted binary invoked with our own fixed arg list (no shell, no user input).
    subprocess.run(cmd, check=True)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--portfolio",
        required=True,
        help=(
            "Portfolio source: 'spi' (DGS State Property Inventory, requires "
            "--agency) or a filesystem path to a portfolio file (geocoded "
            ".parquet, or a .csv/.geojson/.xlsx locations file). Same values "
            "as `cal-resilience assess --portfolio`."
        ),
    )
    parser.add_argument(
        "--agency",
        help=(
            "SPI agency banner (CDCR, DSH, CSU, UC, ...) or literal SPI Agency "
            "string. Required when --portfolio spi. A judicial-branch portfolio "
            'is reachable as an ordinary agency: --agency "JUDICIAL COUNCIL OF '
            'CALIFORNIA".'
        ),
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help=f"Output VRT mosaic path (default {DEFAULT_OUT}).",
    )
    parser.add_argument(
        "--resolution-arcsec",
        type=float,
        default=DEFAULT_RESOLUTION_ARCSEC,
        help=(
            f"Target DEM resolution in arc-seconds (default "
            f"{DEFAULT_RESOLUTION_ARCSEC:g} ~ 30 m). Larger counties are capped "
            "by --max-px and fall back to coarser resolution."
        ),
    )
    parser.add_argument(
        "--max-px",
        type=int,
        default=DEFAULT_MAX_PX,
        help=(
            f"Maximum pixels per tile side (default {DEFAULT_MAX_PX}). Caps the "
            "ImageServer request so a large county does not ask for an "
            "unreasonably large raster."
        ),
    )
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    try:
        portfolio = resolve_portfolio(args.portfolio, agency=args.agency)
    except PortfolioResolutionError as exc:
        log.error("%s", exc)
        return 2

    facilities = list(portfolio)
    log.info("loaded %d facilities from %r", len(facilities), args.portfolio)

    tiles = plan_county_tiles(
        facilities,
        resolution_arcsec=args.resolution_arcsec,
        max_px=args.max_px,
    )
    if not tiles:
        log.warning(
            "no facilities in a tidal county (%d tidal counties defined); "
            "sea-level-rise needs elevation only in tidally-connected counties, "
            "so there is nothing to build. Nothing written.",
            len(CA_TIDAL_COUNTIES),
        )
        return 1

    total_covered = sum(t.n_facilities for t in tiles)
    log.info(
        "planning %d county tile(s) covering %d coastal facilities",
        len(tiles),
        total_covered,
    )

    tile_dir = args.out.parent / "tiles"
    tile_paths: list[Path] = []
    for tile in tiles:
        dest = tile_dir / f"{_county_slug(tile.county)}.tif"
        _fetch_tile(tile, dest)
        tile_paths.append(dest)

    _build_vrt(tile_paths, args.out)

    # Summary + the exact export line to copy.
    print()
    print(f"Built portfolio DEM mosaic: {args.out}")
    print(f"  {len(tiles)} county tile(s), {total_covered} coastal facility(ies) covered:")
    for tile in tiles:
        print(
            f"    - {tile.county}: {tile.n_facilities} facility(ies), "
            f"{tile.width_px}x{tile.height_px} px"
        )
    print()
    print("Point the sea-level-rise hazard at this mosaic with:")
    print(f"  export CAL_RESILIENCE_DEM_PATH={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
