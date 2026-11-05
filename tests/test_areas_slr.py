"""Sea-level-rise shares per tract (proposal 0012 PR 7c; ``areas/slr.py``).

Synthetic NOAA-style rasters in EPSG:4269, 100 x 100 pixels of 0.001 deg over
lon [-120, -119.9], lat [34.9, 35]. The level at which a pixel is first
connected depends on its column only:

    columns  0-9    0 ft (today's MHHW: open water)
    columns 10-19   1 ft
    columns 20-29   3 ft
    columns 30-89   never (outside the 10 ft extent)
    columns 90-99   2 ft

Blocks are whole pixels and do not overlap, so each fraction is exact:

    X  columns 0-39,   rows 0-49     today 1/4; of the rest: 1 ft, 3 ft, not, 1/3 each
    Y  columns 0-9,    rows 50-99    wholly today's water
    Z  columns 50-59,  rows 0-99     never connected
    O  columns 90-109, rows 0-99     half outside the raster: 2 ft 1/2, not 1/2
"""

from __future__ import annotations

import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from cal_resilience.areas.slr import (
    BELOW_TODAY,
    FILENAME,
    LEVELS_FT,
    REMAINDER,
    SLR,
    block_cumulative,
    block_fractions,
    layer_files,
    slr_shares,
)

X0, Y1, PX, N = -120.0, 35.0, 0.001, 100
FIRST = np.full(N, 255, dtype=np.uint8)
FIRST[0:10], FIRST[10:20], FIRST[20:30], FIRST[90:100] = 0, 1, 3, 2


def _write_region(d: Path, region: str, first=FIRST) -> None:
    import rasterio
    from rasterio.transform import from_origin

    for k in LEVELS_FT:
        row = np.where(first <= k, 1, 255).astype(np.uint8)
        with rasterio.open(
            d / FILENAME.format(region=region, level=k),
            "w",
            driver="GTiff",
            width=N,
            height=N,
            count=1,
            dtype="uint8",
            crs="EPSG:4269",
            transform=from_origin(X0, Y1, PX, PX),
            nodata=255,
        ) as dst:
            dst.write(np.tile(row, (N, 1)), 1)


def _cols(c0: int, c1: int, r0: int = 0, r1: int = N):
    return box(X0 + c0 * PX, Y1 - r1 * PX, X0 + c1 * PX, Y1 - r0 * PX)


def _blocks() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {
            "GEOID20": ["X", "Y", "Z", "O"],
            "tract_geoid": ["06001000100", "06001000200", "06001000100", "06001000300"],
            "POP20": [100, 0, 300, 50],
            "ALAND20": [1e6, 0.0, 1e6, 1e6],
        },
        geometry=[_cols(0, 40, 0, 50), _cols(0, 10, 50, N), _cols(50, 60), _cols(90, 110)],
        crs="EPSG:4269",
    )


@pytest.fixture
def layer(tmp_path) -> Path:
    _write_region(tmp_path, "A")
    return tmp_path


def _frac(f: pd.DataFrame, block: str) -> dict:
    return f[block == f.GEOID20].set_index("class").frac.round(9).to_dict()


def test_fractions_exclude_todays_water_and_follow_the_first_level(layer) -> None:
    b = _blocks()
    f = block_fractions(b, block_cumulative(b, layer, window=32, regions=("A",)))
    third = round(1 / 3, 9)
    assert _frac(f, "X") == {
        "first_connected_1ft": third,
        "first_connected_3ft": third,
        REMAINDER: third,
    }
    assert _frac(f, "Y") == {BELOW_TODAY: 1.0}
    assert _frac(f, "Z") == {REMAINDER: 1.0}
    assert _frac(f, "O") == {"first_connected_2ft": 0.5, REMAINDER: 0.5}
    assert np.allclose(f.groupby("GEOID20").frac.sum(), 1.0)


def test_the_window_size_does_not_change_the_counts(layer) -> None:
    b = _blocks()
    small = block_cumulative(b, layer, window=7, regions=("A",))
    whole = block_cumulative(b, layer, window=4096, regions=("A",))
    assert np.allclose(small, whole)


def test_overlapping_regions_are_not_counted_twice(layer) -> None:
    _write_region(layer, "B")
    b = _blocks()
    one = block_cumulative(b, layer, window=32, regions=("A",))
    two = block_cumulative(b, layer, window=32, regions=("A", "B"))
    assert np.allclose(one, two)


def test_a_level_is_never_below_the_level_under_it(tmp_path) -> None:
    """A pixel connected at 1 ft but missing from the 2 ft raster still counts
    from 1 ft up: classes come from the lowest level holding the pixel."""
    import rasterio

    _write_region(tmp_path, "A")
    p = tmp_path / FILENAME.format(region="A", level=2)
    with rasterio.open(p, "r+") as r:
        a = r.read(1)
        a[:, 10:20] = 255
        r.write(a, 1)
    b = _blocks()
    f = block_fractions(b, block_cumulative(b, tmp_path, window=32, regions=("A",)))
    assert _frac(f, "X")["first_connected_1ft"] == round(1 / 3, 9)


def test_shares_cover_every_class_and_sum_to_one(layer) -> None:
    s = slr_shares(_blocks(), layer, window=32, regions=("A",))
    assert set(s["class"]) == set(SLR.all_classes)
    assert (s.hazard_id == "sea_level_rise").all() and (s.overlay_id == "slr").all()
    sums = s.groupby("tract_geoid")[["pop_share", "area_share"]].sum()
    assert np.allclose(sums.loc[["06001000100", "06001000300"]], 1.0)
    # T1: X (100 residents) a third at 1 ft, Z (300) never
    t1 = s[s.tract_geoid == "06001000100"].set_index("class")
    assert t1.pop_share["first_connected_1ft"] == pytest.approx(100 / 3 / 400)
    assert t1.area_share["first_connected_1ft"] == pytest.approx(1 / 6)


def test_a_missing_raster_is_named(tmp_path) -> None:
    _write_region(tmp_path, "A")
    (tmp_path / FILENAME.format(region="A", level=4)).unlink()
    with pytest.raises(FileNotFoundError, match=r"CA_A_connectRaster_4_0\.tif"):
        layer_files(tmp_path, ("A",))


def test_the_script_hashes_every_listed_raster(tmp_path) -> None:
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("tov", root / "scripts/tract_overlays.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    yaml_path = tmp_path / "sources.yaml"
    yaml_path.write_text(
        "sources:\n  s:\n    download:\n      files:\n"
        "        - {target: d/b.tif}\n        - {target: d/a.tif}\n"
    )
    (tmp_path / "a.tif").write_bytes(b"a")
    (tmp_path / "b.tif").write_bytes(b"b")
    h = mod.raster_sha256("s", tmp_path, yaml_path)
    (tmp_path / "b.tif").write_bytes(b"c")
    assert mod.raster_sha256("s", tmp_path, yaml_path) != h


def test_every_level_and_region_is_listed_in_sources_yaml() -> None:
    import yaml

    from cal_resilience.data_sources.tidal_connectivity import REGIONS

    root = Path(__file__).resolve().parents[1]
    reg = yaml.safe_load((root / "config/sources.yaml").read_text())["sources"]
    listed = {
        Path(f["target"]).name
        for sid in SLR.source_ids
        for f in reg[sid]["download"]["files"]
        if f.get("sha256")
    }
    assert listed == {FILENAME.format(region=r, level=k) for r in REGIONS for k in LEVELS_FT}


_SLR_DIR = Path("data/interim/noaa_slr")
_BLOCKS_CACHE = Path("data/interim/census_blocks_2020/blocks.geoparquet")


@pytest.mark.slow
@pytest.mark.skipif(
    not (_BLOCKS_CACHE.exists() and _SLR_DIR.exists()),
    reason="needs the NOAA rasters and the census block cache",
)
def test_real_blocks_wholly_in_one_level_agree_with_the_rasters_at_a_point() -> None:
    """Marin County (``SLR_XCHECK_COUNTY`` to change): for blocks with no
    water today lying (to pixel rounding) wholly in one class, the lowest level
    whose raster holds an interior point is that class, and the facility gate
    agrees on the 10 ft extent."""
    import rasterio
    import shapely

    from cal_resilience.areas.census import load_blocks
    from cal_resilience.areas.weights import AREA_CRS
    from cal_resilience.data_sources.tidal_connectivity import TidalConnectivitySource

    try:
        layer_files(_SLR_DIR)
    except FileNotFoundError:
        pytest.skip("needs every NOAA level")
    county = os.environ.get("SLR_XCHECK_COUNTY", "041")
    b = load_blocks(columns=["GEOID20", "tract_geoid", "POP20", "ALAND20", "geometry"])
    b = b[b.tract_geoid.str[2:5] == county].reset_index(drop=True)
    cum = block_cumulative(b, _SLR_DIR)
    f = block_fractions(b, cum)
    dry = set(b.GEOID20[cum[:, 0] == 0])
    whole = f[(f.frac > 0.98) & f.GEOID20.isin(dry)]
    inner = b.to_crs(AREA_CRS).geometry.buffer(-10).to_crs(4326)
    gate = TidalConnectivitySource(_SLR_DIR)
    files = layer_files(_SLR_DIR)
    rng = np.random.default_rng(0)

    def lowest_level(lon: float, lat: float) -> int | None:
        found = []
        for paths in files.values():
            for k, p in enumerate(paths):
                with rasterio.open(p) as r:
                    x0, y0, x1, y1 = r.bounds
                    if not (x0 <= lon <= x1 and y0 <= lat <= y1):
                        break
                    if int(next(r.sample([(lon, lat)]))[0]) == 1:
                        found.append(k)
                        break
        return min(found) if found else None

    checked = 0
    for cls in (*SLR.classes[1:], REMAINDER):
        ids = whole[whole["class"] == cls].GEOID20.to_numpy()
        for g in rng.choice(ids, size=min(15, len(ids)), replace=False):
            poly = inner[(g == b.GEOID20).to_numpy()].iloc[0]
            if poly.is_empty:
                continue
            p = shapely.point_on_surface(poly)
            got = lowest_level(p.x, p.y)
            want = None if cls == REMAINDER else int(cls.split("_")[-1][:-2])
            assert got == want, (g, cls, got)
            assert gate.is_tidally_connected(p.y, p.x) == (want is not None), g
            checked += 1
    assert checked > 50
