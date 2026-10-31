"""The 2020 census tract and block layers (``tract_surface.md`` section 1).

Built by ``scripts/acquire_data.py census_tracts_2020`` and
``census_blocks_2020`` (``config/sources.yaml``). Both stay in native NAD83
(EPSG:4269); NAD83 and WGS84 differ by a metre or two, far below the 3 km cell.
"""

from __future__ import annotations

from pathlib import Path

TRACTS_PATH = Path("data/interim/census_tracts_2020/tracts.geoparquet")
BLOCKS_PATH = Path("data/interim/census_blocks_2020/blocks.geoparquet")

#: California's 2020 census population (P.L. 94-171). The block layer must sum
#: to it; a different total means a partial or wrong download.
CA_POP_2020 = 39_538_223


def _require(path: Path, source_id: str) -> Path:
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found; build it with: python scripts/acquire_data.py {source_id}"
        )
    return path


def load_tracts(path: Path = TRACTS_PATH):
    """2020 California tracts: GEOID, COUNTYFP, ALAND, AWATER, geometry."""
    import geopandas as gpd

    return gpd.read_parquet(_require(path, "census_tracts_2020"))


def load_blocks(path: Path = BLOCKS_PATH, columns: list[str] | None = None):
    """2020 California blocks with land or residents: GEOID20, tract_geoid,
    POP20, ALAND20, geometry (and the other kept columns)."""
    import geopandas as gpd

    return gpd.read_parquet(_require(path, "census_blocks_2020"), columns=columns)
