"""Tests for the DWR SGMA/B118 groundwater adapter (v0.4, R8 #105)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cal_resilience.data_sources._dwr_sgma import DwrSgmaSource, SgmaBasin, _basin_from


def test_priority_to_band() -> None:
    assert SgmaBasin("5-021.65", "SAC", "High").band == "high"
    assert SgmaBasin("x", None, "Medium").band == "medium"
    assert SgmaBasin("x", None, "Low").band == "low"
    assert SgmaBasin("x", None, "Very Low").band == "low"
    assert SgmaBasin("x", None, None).band == "NA"


def test_adjudicated_basin_band_floored_at_medium() -> None:
    # Adjudicated basins are exempt from SGMA prioritization (often "Very Low")
    # but stressed-but-managed -> band floored at medium, never escalated to high.
    assert SgmaBasin("8-002.01", "CHINO", "Very Low", adjudicated=True).band == "medium"
    assert SgmaBasin("x", None, "Low", adjudicated=True).band == "medium"
    assert SgmaBasin("x", None, "Medium", adjudicated=True).band == "medium"
    assert SgmaBasin("x", None, "High", adjudicated=True).band == "high"  # not capped down
    assert SgmaBasin("x", None, None, adjudicated=True).band == "medium"  # known-stressed
    # Non-adjudicated Very Low stays low.
    assert SgmaBasin("x", None, "Very Low", adjudicated=False).band == "low"


def test_load_adjudicated_from_config(tmp_path) -> None:
    from cal_resilience.data_sources._dwr_sgma import _load_adjudicated

    p = tmp_path / "adj.yaml"
    p.write_text('adjudicated_basins:\n  "8-002.01": "Chino"\n  "6-044": "Antelope Valley"\n')
    adj = _load_adjudicated(p)
    assert adj == {"8-002.01": "Chino", "6-044": "Antelope Valley"}
    assert _load_adjudicated(tmp_path / "missing.yaml") == {}  # absent -> empty


def test_basin_from_qualified_field_names() -> None:
    # The SGMA join layer returns fully-qualified field names.
    attrs = {
        "atlas_wmas.SDE.i08_B118_CA_GroundwaterBasins.Basin_Subbasin_Number": "5-021.65",
        "atlas_wmas.SDE.i08_B118_CA_GroundwaterBasins.Basin_Subbasin_Name": "SAC - SOUTH AMERICAN",
        "atlas_wmas.SDE.i08_SGMA_2019_Basin_Prioritization.Priority": "High",
    }
    b = _basin_from(attrs)
    assert b is not None
    assert b.basin_number == "5-021.65" and b.priority == "High" and b.band == "high"


def test_basin_from_plain_field_names() -> None:
    b = _basin_from(
        {"Basin_Subbasin_Number": "6-065", "Basin_Subbasin_Name": "COTTONWOOD", "Priority": "Low"}
    )
    assert b is not None and b.band == "low"


def test_basin_from_none_without_basin() -> None:
    assert _basin_from({"Priority": "High"}) is None  # no basin number


def test_offline_lookup(tmp_path: Path) -> None:
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import box

    layer = tmp_path / "sgma.geoparquet"
    gdf = gpd.GeoDataFrame(
        {
            "Basin_Subbasin_Number": ["5-021.65"],
            "Basin_Subbasin_Name": ["SAC - SOUTH AMERICAN"],
            "Priority": ["High"],
            "geometry": [box(-121.6, 38.4, -121.3, 38.7)],
        },
        crs="EPSG:4326",
    )
    gdf.to_parquet(layer)
    src = DwrSgmaSource(layer_path=layer, allow_live_query=False)
    basin = src.basin_at(38.58, -121.49)
    assert basin is not None and basin.basin_number == "5-021.65"
    assert src.groundwater_band(38.58, -121.49) == "high"
    # Outside all basins -> None / NA (a hard-rock upland).
    assert src.basin_at(0.0, 0.0) is None
    assert src.groundwater_band(0.0, 0.0) == "NA"


def test_priority_for_basin_offline(tmp_path: Path) -> None:
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import box

    layer = tmp_path / "sgma.geoparquet"
    gdf = gpd.GeoDataFrame(
        {
            "Basin_Subbasin_Number": ["5-021.65", "5-022.01"],
            "Basin_Subbasin_Name": ["SAC - SOUTH AMERICAN", "SAC - COSUMNES"],
            "Priority": ["High", "Medium"],
            "geometry": [box(-121.6, 38.4, -121.3, 38.7), box(-121.3, 38.4, -121.0, 38.7)],
        },
        crs="EPSG:4326",
    )
    gdf.to_parquet(layer)
    src = DwrSgmaSource(layer_path=layer, allow_live_query=False)
    # Resolved by basin number (identity), independent of any facility coordinate.
    b = src.priority_for_basin("5-022.01")
    assert b is not None and b.priority == "Medium" and b.band == "medium"
    assert src.priority_for_basin("9-999") is None  # unknown basin number


def test_priority_for_basin_no_data_returns_none() -> None:
    src = DwrSgmaSource(layer_path=None, allow_live_query=False)
    assert src.priority_for_basin("5-021.65") is None


def test_no_data_returns_none() -> None:
    src = DwrSgmaSource(layer_path=None, allow_live_query=False)
    assert src.basin_at(38.5, -121.5) is None


def test_describe_serialisable() -> None:
    import json

    json.dumps(DwrSgmaSource().describe())


# --------------------------------------------------------------------------- #
# Pattern-C corroboration: observed decline + InSAR subsidence (R8 #105)
# --------------------------------------------------------------------------- #
def _corr_source(tmp_path, trends=None, subs=None) -> DwrSgmaSource:
    """A source wired to synthetic offline corroboration caches (no live/GIS)."""
    import pandas as pd

    gw = tmp_path / "gw.parquet"
    ins = tmp_path / "insar.parquet"
    pd.DataFrame(
        trends
        or [
            # basin, slope_ft_per_yr (neg = declining), n_wells, start, end
            {
                "basin_number": "5-022.08",
                "slope_ft_per_yr": -3.1,
                "n_wells": 42,
                "start_year": 2005,
                "end_year": 2024,
            },  # steep decline
            {
                "basin_number": "5-021.65",
                "slope_ft_per_yr": -0.4,
                "n_wells": 30,
                "start_year": 2005,
                "end_year": 2024,
            },  # stable
        ]
    ).to_parquet(gw)
    pd.DataFrame(
        subs
        or [
            {"basin_number": "5-022.09", "rate_ft_per_yr": -0.25},  # high subsidence
            {"basin_number": "5-021.65", "rate_ft_per_yr": -0.01},  # negligible
        ]
    ).to_parquet(ins)
    return DwrSgmaSource(layer_path=None, allow_live_query=False, gw_levels_path=gw, insar_path=ins)


def test_gw_level_trend_and_subsidence_read_from_cache(tmp_path) -> None:
    src = _corr_source(tmp_path)
    t = src.gw_level_trend("5-022.08")
    assert t is not None and t.slope_ft_per_yr == pytest.approx(-3.1) and t.n_wells == 42
    assert t.is_declining_steep is True
    assert src.gw_level_trend("5-021.65").is_declining_steep is False
    s = src.subsidence_for_basin("5-022.09")
    assert s is not None and s.is_high is True
    assert src.subsidence_for_basin("5-021.65").is_high is False
    assert src.gw_level_trend("9-999") is None  # unknown basin


def test_corroboration_escalates_on_steep_decline(tmp_path) -> None:
    src = _corr_source(tmp_path)
    band, prov = src.corroborated_band(SgmaBasin("5-022.08", "Kings", "Medium"))
    assert band == "high"  # medium escalated by the steep decline
    assert prov["gw_corroboration_escalated"] is True
    assert prov["gw_band_precorroboration"] == "medium"


def test_corroboration_escalates_on_subsidence(tmp_path) -> None:
    src = _corr_source(tmp_path)
    band, prov = src.corroborated_band(SgmaBasin("5-022.09", "Westside", "Low"))
    assert band == "medium"  # low escalated one step by high subsidence
    assert prov["subsidence_ft_per_yr"] == pytest.approx(-0.25)


def test_corroboration_does_not_escalate_when_stable(tmp_path) -> None:
    src = _corr_source(tmp_path)
    band, prov = src.corroborated_band(SgmaBasin("5-021.65", "Sac", "medium".title()))
    assert band == "medium"  # stable well + negligible subsidence -> unchanged
    assert prov["gw_corroboration_escalated"] is False


def test_corroboration_never_exceeds_high_or_touches_na(tmp_path) -> None:
    src = _corr_source(tmp_path)
    # Already-high basin with a steep decline stays high (ceiling).
    band, _ = src.corroborated_band(SgmaBasin("5-022.08", "Kings", "High"))
    assert band == "high"
    # No B118 basin (NA) is never escalated, even with a steep-decline record.
    band_na, prov = src.corroborated_band(SgmaBasin("5-022.08", "Kings", None))
    assert band_na == "NA" and prov["gw_corroboration_escalated"] is False


def test_corroboration_degrades_without_caches() -> None:
    # No caches wired -> signals are None and the band passes through unescalated.
    src = DwrSgmaSource(
        layer_path=None, allow_live_query=False, gw_levels_path=None, insar_path=None
    )
    assert src.gw_level_trend("5-022.08") is None
    band, prov = src.corroborated_band(SgmaBasin("5-022.08", "Kings", "Medium"))
    assert band == "medium" and prov["gw_corroboration_escalated"] is False


def test_corroboration_caches_present_reports_absence(tmp_path) -> None:
    src = DwrSgmaSource(
        layer_path=None,
        allow_live_query=False,
        gw_levels_path=tmp_path / "none.parquet",
        insar_path=tmp_path / "none2.parquet",
    )
    assert src.corroboration_caches_present() is False


def test_corroboration_caches_present_when_one_loads(tmp_path) -> None:
    assert _corr_source(tmp_path).corroboration_caches_present() is True
