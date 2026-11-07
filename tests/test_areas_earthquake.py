"""Earthquake ground shaking per tract (proposal 0012 PR 7d; ``areas/earthquake.py``).

Synthetic hazard curves follow a power law, ``AFE = AFE_2PCT_50YR * (g / p)^-2``,
so log-log interpolation returns the node's ``p`` exactly. On a 2 x 2 node grid
at lon 0 and 1, ``p`` is 0.05 g at lon 0 and 0.8 g at lon 1 (any lat), so
``ln(pga)`` is linear in lon: 0.10 g is crossed at lon 0.25 and 0.40 g at 0.75.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from cal_resilience.areas.earthquake import (
    AFE_2PCT_50YR,
    VALUE_COLUMNS,
    Surface,
    band_classes,
    block_values,
    earthquake_tracts,
    overlay,
    tract_values,
    uniform_hazard,
)
from cal_resilience.areas.overlay import WEIGHTING_AREA_FALLBACK, WEIGHTING_POP
from cal_resilience.areas.writers import (
    EARTHQUAKE_COLUMNS,
    EARTHQUAKE_FILE,
    README_FILE,
    Stamp,
    assert_one_hazard_per_column,
    readme_text,
    write_earthquake,
)
from cal_resilience.gridded.engine import HAZARDS

GM = np.geomspace(0.005, 5.0, 25)
HIGH, MID, LOW = band_classes()


def _curves(nodes) -> pd.DataFrame:
    """``[(lon, lat, p)]`` -> a curve CSV frame whose 2%-in-50 PGA is ``p``."""
    rows = [[lon, lat, *(AFE_2PCT_50YR * (GM / p) ** -2.0)] for lon, lat, p in nodes]
    return pd.DataFrame(rows, columns=["lon", "lat", *(repr(float(g)) for g in GM)])


def _surface() -> Surface:
    return Surface.from_curves(_curves([(0, 0, 0.05), (1, 0, 0.8), (0, 1, 0.05), (1, 1, 0.8)]))


def _blocks() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {
            "GEOID20": ["W", "E", "S", "N"],
            "tract_geoid": ["06001000100", "06001000100", "06001000200", "06001000300"],
            "POP20": [100, 300, 10, 0],
            "ALAND20": [3e6, 1e6, 1e3, 5e5],
        },
        geometry=[
            box(0.0, 0.2, 1.0, 0.4),  # spans every band
            box(0.8, 0.5, 0.9, 0.6),  # wholly high
            box(0.5, 0.5, 0.5005, 0.5005),  # smaller than a pixel
            box(0.1, 0.8, 0.2, 0.9),  # wholly low, no residents
        ],
        crs="EPSG:4269",
    )


def test_log_log_interpolation_recovers_a_power_law_curve() -> None:
    c = _curves([(0, 0, 0.123), (1, 0, 1.7)])
    assert uniform_hazard(c) == pytest.approx([0.123, 1.7], rel=1e-9)


def test_a_curve_that_never_reaches_the_frequency_is_nan() -> None:
    c = _curves([(0, 0, 0.5)])
    c.iloc[0, 2:] = 1e-6  # every frequency below 2% in 50 years
    assert np.isnan(uniform_hazard(c)).all()


def test_the_surface_is_bilinear_in_log_pga() -> None:
    s = _surface()
    assert float(s.at(np.array(0.5), np.array(0.3))) == pytest.approx(np.sqrt(0.05 * 0.8))
    assert float(s.at(np.array(0.25), np.array(0.9))) == pytest.approx(0.10)
    assert np.isnan(s.at(np.array(1.5), np.array(0.5)))


def test_a_block_takes_its_pixels_mean_and_band_fractions() -> None:
    v = block_values(_blocks(), _surface()).set_index("GEOID20")
    w = v.loc["W"]
    assert w[f"frac_{LOW}"] == pytest.approx(0.25, abs=0.01)
    assert w[f"frac_{MID}"] == pytest.approx(0.50, abs=0.01)
    assert w[f"frac_{HIGH}"] == pytest.approx(0.25, abs=0.01)
    # the mean of exp(linear) over lon 0..1
    assert w.pga == pytest.approx((0.8 - 0.05) / np.log(16), rel=0.01)
    assert v.loc["E", f"frac_{HIGH}"] == 1.0
    assert v.loc["N", f"frac_{LOW}"] == 1.0


def test_a_block_smaller_than_a_pixel_takes_its_point_value() -> None:
    v = block_values(_blocks(), _surface()).set_index("GEOID20")
    assert v.loc["S", "pga"] == pytest.approx(np.sqrt(0.05 * 0.8), rel=1e-3)
    assert v.loc["S", f"frac_{MID}"] == 1.0


def test_tract_values_weight_by_residents_and_by_land() -> None:
    b = _blocks()
    vals = block_values(b, _surface())
    t = tract_values(b, vals).set_index("tract_geoid")
    w, e = vals.pga.iloc[0], vals.pga.iloc[1]
    t1 = t.loc["06001000100"]
    assert t1.pgauh_g == pytest.approx((100 * w + 300 * e) / 400)
    assert t1.pgauh_g_area == pytest.approx((3 * w + 1 * e) / 4)
    assert (t1.spread_min_g, t1.spread_max_g) == (pytest.approx(w), pytest.approx(e))
    assert t1.weighting_used == WEIGHTING_POP
    # no residents: the area values stand in, flagged
    t3 = t.loc["06001000300"]
    assert t3.weighting_used == WEIGHTING_AREA_FALLBACK
    assert t3.pgauh_g == pytest.approx(t3.pgauh_g_area)
    assert list(t.reset_index().columns) == list(VALUE_COLUMNS)


def test_band_shares_sum_to_one_in_the_building_bands(tmp_path) -> None:
    path = tmp_path / "curves.csv"
    _curves([(0, 0, 0.05), (1, 0, 0.8), (0, 1, 0.05), (1, 1, 0.8)]).to_csv(path, index=False)
    shares, values = earthquake_tracts(_blocks(), path, bounds=None)
    assert set(shares["class"]) == set(overlay().all_classes) == {HIGH, MID, LOW}
    assert (HIGH, MID, LOW) == ("pga_ge_0.40g", "pga_0.10_0.40g", "pga_lt_0.10g")
    assert (shares.hazard_id == "earthquake").all() and (shares.overlay_id == "nshm_pga").all()
    sums = shares.groupby("tract_geoid")[["pop_share", "area_share"]].sum()
    assert np.allclose(sums, 1.0)
    assert len(values) == 3


def test_the_values_file_is_stamped_and_never_crosses_hazards(tmp_path) -> None:
    b = _blocks()
    values = tract_values(b, block_values(b, _surface()))
    stamp = Stamp(run_id="r1", framework_commit="abc")
    path = write_earthquake(tmp_path, values, stamp, "f" * 64)
    df = pd.read_csv(path, dtype={"tract_geoid": str, "county_fips": str})
    assert path.name == EARTHQUAKE_FILE
    assert list(df.columns) == list(EARTHQUAKE_COLUMNS)
    assert (df.county_fips == "001").all() and (df.run_id == "r1").all()
    assert_one_hazard_per_column(df.columns, HAZARDS)
    text = readme_text(stamp, ["h0", "h1", "h2"], [EARTHQUAKE_FILE, README_FILE], ["extreme_heat"])
    assert "Earthquake ground shaking" in text and "pgam" in text


def test_the_curves_are_listed_with_a_sha256_in_sources_yaml() -> None:
    import yaml

    root = Path(__file__).resolve().parents[1]
    reg = yaml.safe_load((root / "config/sources.yaml").read_text())["sources"]
    (f,) = reg["usgs_nshm_2018_curves"]["download"]["files"]
    assert f["target"].endswith("US_2018_nshmp_hazard_curves_BC_Vs30_760_pga.csv")
    assert len(f["sha256"]) == 64


_CURVES = Path("data/interim/usgs_nshm_2018/US_2018_nshmp_hazard_curves_BC_Vs30_760_pga.csv")
_SERVICE_CACHE = Path("data/interim/usgs_nshm/designmaps_cache.json")


@pytest.mark.slow
@pytest.mark.skipif(
    not (_CURVES.exists() and _SERVICE_CACHE.exists()),
    reason="needs the 2018 hazard curves and the ASCE 7-22 service cache",
)
def test_the_surface_reproduces_the_building_service_pgauh() -> None:
    """At every cached BC building site in California, the surface equals the
    service's ``pgauh`` to within its 0.01 g rounding, and the band agrees."""
    import json

    from cal_resilience.areas.earthquake import CA_BOUNDS, read_curves

    s = Surface.from_curves(read_curves(_CURVES))
    pts, want = [], []
    for key, v in json.loads(_SERVICE_CACHE.read_text()).items():
        coord, site = key.split("|")[:2]
        if site != "site=BC" or v.get("pgauh") is None:
            continue
        lat, lon = map(float, coord.split(","))
        x0, y0, x1, y1 = CA_BOUNDS
        if x0 < lon < x1 and y0 < lat < y1:
            pts.append((lon, lat))
            want.append(v["pgauh"])
    lon, lat = np.array(pts).T
    got = s.at(lon, lat)
    assert len(want) > 1000 and not np.isnan(got).any()
    assert np.abs(got - np.array(want)).max() <= 0.006
    bands = (0.10, 0.40)
    assert (np.digitize(got, bands) == np.digitize(want, bands)).all()
