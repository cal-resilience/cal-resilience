"""Water supply per tract (``areas/water.py``; proposal 0012 PR 8)."""

from __future__ import annotations

from dataclasses import replace

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import xarray as xr
from shapely.geometry import box

from cal_resilience.areas import water
from cal_resilience.areas.aggregate import tract_horizon_id
from cal_resilience.data_sources._dwr_small_systems import DwrSmallSystemsSource
from cal_resilience.data_sources._swrcb_sabl import SwrcbSablSource
from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard
from tests.test_hazard_water_supply import (
    GCMS,
    PILOT_YAML,
    _facility,
    _StubNoah,
    _StubSabl,
    _StubSgma,
)

# Utilities in the shipped config/water_supply_sources.yaml.
LADWP = "CA1910067"  # 0.20 + 0.20 Owens, 0.60 imports
SAC = "CA3410020"  # 1.0 FOL (Folsom)
UNMAPPED = "CA9999999"


@pytest.fixture()
def cfg():
    from cal_resilience import load_config

    return load_config()


@pytest.fixture()
def sources():
    from cal_resilience.data_sources._water_supply_sources import WaterSupplySources

    return WaterSupplySources(path=PILOT_YAML)


# --------------------------------------------------------------------------- #
# assess_utility is the facility path after the point lookup
# --------------------------------------------------------------------------- #
def _hazard(cfg, sources, pwsid, **kw):
    return WaterSupplyDroughtHazard(
        cfg,
        sources=sources,
        sabl=_StubSabl(pwsid),
        noah=_StubNoah({"MtnBishop": 0.5, "MtnBigPine": 0.5, "FOL": 0.3}, {}),
        small_systems=False,
        **kw,
    )


@pytest.mark.parametrize("pwsid", [LADWP, SAC, UNMAPPED])
def test_assess_utility_equals_the_facility_result(cfg, sources, pwsid) -> None:
    hz = _hazard(cfg, sources, pwsid)
    horizons = cfg.default_horizon_specs()
    fac = hz.assess(_facility("F-9"), horizons)
    sabl = hz._sabl.find_water_system(0.0, 0.0)
    util = hz.assess_utility(sabl, horizons, subject_id="F-9")
    assert util == fac
    assert hz.assess_utility(sabl, horizons).facility_bldg_id == pwsid


def test_assess_utility_groundwater_primary(cfg, sources, tmp_path) -> None:
    import yaml

    path = tmp_path / "ws.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "CA0000001": {
                    "utility_name": "gw town",
                    "sources": [{"basin": "5-021.52", "share": 1.0, "kind": "groundwater"}],
                }
            }
        )
    )
    from cal_resilience.data_sources._water_supply_sources import WaterSupplySources

    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=path),
        sabl=_StubSabl("CA0000001"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-021.52": "high"}),
        cal_adapt=False,
        small_systems=False,
    )
    horizons = cfg.default_horizon_specs()
    sabl = hz._sabl.find_water_system(0.0, 0.0)
    assert hz.assess_utility(sabl, horizons, subject_id="F-1") == hz.assess(
        _facility("F-1"), horizons
    )
    out = water._outcome(sabl, hz.assess_utility(sabl, horizons), horizons, hz.classify)
    assert out.signal == water.SIGNAL_GROUNDWATER
    assert set(out.classes.values()) == {"high"}


# --------------------------------------------------------------------------- #
# Blocks to utilities
# --------------------------------------------------------------------------- #
def _sabl_layer(tmp_path, rows) -> SwrcbSablSource:
    gdf = gpd.GeoDataFrame(
        [{k: v for k, v in r.items() if k != "geometry"} for r in rows],
        geometry=[r["geometry"] for r in rows],
        crs="EPSG:4326",
    )
    path = tmp_path / "sabl.geoparquet"
    gdf.to_parquet(path)
    return SwrcbSablSource(layer_path=path, allow_live_query=False)


def _i07_layer(tmp_path, rows) -> DwrSmallSystemsSource:
    gdf = gpd.GeoDataFrame(
        [{"PWSID": p} for p, _ in rows], geometry=[g for _, g in rows], crs="EPSG:4326"
    )
    path = tmp_path / "i07.geoparquet"
    gdf.to_parquet(path)
    return DwrSmallSystemsSource(layer_path=path, allow_live_query=False)


def _sabl_row(pwsid, geom, *, state="Community", pop=1000):
    return {
        "SABL_PWSID": pwsid,
        "WATER_SYSTEM_NAME": pwsid,
        "STATE_CLASSIFICATION": state,
        "POPULATION": pop,
        "VERIFIED_STATUS": "Verified",
        "geometry": geom,
    }


def _blocks(cells, tract="06067000100"):
    """Blocks as small squares at (x, y) lon/lat centres, with residents."""
    rows = []
    for i, (x, y, pop) in enumerate(cells):
        rows.append(
            {
                "GEOID20": f"{tract}{i:04d}",
                "tract_geoid": tract,
                "POP20": pop,
                "ALAND20": 1000.0,
                "geometry": box(x - 0.0001, y - 0.0001, x + 0.0001, y + 0.0001),
            }
        )
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4269")


def test_assignment_tiers_and_precedence(tmp_path) -> None:
    big = box(-121.5, 38.4, -121.3, 38.6)
    small = box(-121.45, 38.45, -121.40, 38.50)
    sabl = _sabl_layer(
        tmp_path,
        [
            _sabl_row("CA_BIG", big),
            _sabl_row("CA_SMALL", small),
            # a recycled-water boundary over everything never wins over potable
            _sabl_row("CA_RECYCLED", box(-121.6, 38.3, -121.2, 38.7), state="Recycled Water"),
        ],
    )
    i07 = _i07_layer(tmp_path, [("CA_I07", box(-120.1, 38.0, -120.0, 38.1))])
    blocks = _blocks(
        [
            (-121.35, 38.55, 10),  # big only (and recycled)
            (-121.42, 38.47, 10),  # inside both potable: smallest wins
            (-121.25, 38.5, 10),  # only the recycled boundary contains it
            (-121.299, 38.8, 10),  # outside all SABL, ~ beyond the recycled box
            (-120.05, 38.05, 10),  # i07 only
            (-119.0, 37.0, 10),  # nothing
        ]
    )
    a = water.assign_blocks(blocks, sabl, i07)
    assert a.pwsid.tolist()[:3] == ["CA_BIG", "CA_SMALL", "CA_RECYCLED"]
    assert a.matched_by.tolist()[:3] == ["contains"] * 3
    assert a.pwsid.iloc[4] == "CA_I07" and a.matched_by.iloc[4] == "i07"
    assert a.pwsid.iloc[5] is None and a.tier.iloc[5] is None


def test_nearest_within_the_facility_cap(tmp_path) -> None:
    area = box(-121.5, 38.4, -121.3, 38.6)
    sabl = _sabl_layer(tmp_path, [_sabl_row("CA_A", area)])
    # ~200 m and ~2 km east of the boundary at 38.5 N (1e-3 deg lon ~ 87 m)
    blocks = _blocks([(-121.3 + 0.0023, 38.5, 5), (-121.3 + 0.023, 38.5, 5)])
    a = water.assign_blocks(blocks, sabl, None)
    assert a.pwsid.tolist() == ["CA_A", None]
    assert a.matched_by.iloc[0] == "nearest"


def test_assignment_matches_the_facility_lookup_without_overlaps(tmp_path) -> None:
    rng = np.random.default_rng(3)
    rows = [
        _sabl_row(f"CA_{i}", box(-121 + 0.1 * i, 38.0, -121 + 0.1 * i + 0.08, 38.08))
        for i in range(5)
    ]
    sabl = _sabl_layer(tmp_path, rows)
    xs = rng.uniform(-121.02, -120.5, 60)
    blocks = _blocks([(x, 38.04, 1) for x in xs])
    a = water.assign_blocks(blocks, sabl, None)
    _, pts = water._representative_points(blocks)
    for p, got in zip(pts, a.pwsid, strict=True):
        f = sabl.find_water_system(p.y, p.x)
        assert (f.pwsid if f else None) == got


# --------------------------------------------------------------------------- #
# Tracts
# --------------------------------------------------------------------------- #
def _setup(tmp_path, cfg, sources, deficits):
    sabl = _sabl_layer(
        tmp_path,
        [
            _sabl_row(LADWP, box(-118.5, 34.0, -118.3, 34.2)),
            _sabl_row(SAC, box(-121.6, 38.5, -121.4, 38.7)),
            _sabl_row(UNMAPPED, box(-120.0, 37.0, -119.8, 37.2)),
        ],
    )
    hz = WaterSupplyDroughtHazard(
        cfg, sources=sources, sabl=sabl, noah=_StubNoah(deficits, {}), small_systems=False
    )
    return sabl, hz


def _run(blocks, sabl, hz, cfg):
    horizons = cfg.default_horizon_specs()
    a = water.assign_blocks(blocks, sabl, None)
    out = water.utility_outcomes(water.utility_features(a, sabl, None), hz, horizons)
    pct = (17, 50, 83)
    return (*water.tract_water(blocks, a, out, horizons, pct), out, horizons)


def test_tract_shares_by_class_and_group(tmp_path, cfg, sources) -> None:
    sabl, hz = _setup(tmp_path, cfg, sources, {"MtnBishop": 0.5, "MtnBigPine": 0.5, "FOL": 0.3})
    blocks = _blocks(
        [
            (-118.4, 34.1, 60),  # LADWP: B2 0.20 -> medium
            (-121.5, 38.6, 30),  # Sacramento: FOL 0.30 -> high
            (-119.9, 37.1, 10),  # not curated -> mapping_in_progress
            (-115.0, 33.0, 0),  # no service area, no residents
        ]
    )
    shares, values, _, horizons = _run(blocks, sabl, hz, cfg)
    end = tract_horizon_id(horizons[-1])
    s = shares[shares.horizon == end].set_index("class").pop_share
    assert set(s.index) == set(water.CLASSES)
    assert s.sum() == pytest.approx(1.0)
    assert s["medium"] == pytest.approx(0.6)
    assert s["high"] == pytest.approx(0.3)
    assert s["mapping_in_progress"] == pytest.approx(0.1)
    assert s[water.NO_SERVICE_AREA] == 0
    area = shares[shares.horizon == end].set_index("class").area_share
    assert area[water.NO_SERVICE_AREA] == pytest.approx(0.25)
    v = values[values.horizon == end].iloc[0]
    assert v.assessed_pop_share == pytest.approx(0.9)
    assert v.surface_pop_share == pytest.approx(0.9)
    assert v.main_pwsid == LADWP and v.main_pwsid_pop_share == pytest.approx(0.6)
    assert v.n_utilities == 3
    # per GCM: (60 * 0.20 + 30 * 0.30) / 90
    assert v.deficit_p50 == pytest.approx((60 * 0.2 + 30 * 0.3) / 90, abs=2e-3)
    assert v.ensemble_gcms == len(GCMS)


def test_deficit_needs_the_floor(tmp_path, cfg, sources) -> None:
    sabl, hz = _setup(tmp_path, cfg, sources, {"FOL": 0.3})
    blocks = _blocks([(-121.5, 38.6, 40), (-119.9, 37.1, 60)])
    _, values, _, horizons = _run(blocks, sabl, hz, cfg)
    v = values[values.horizon == tract_horizon_id(horizons[-1])].iloc[0]
    assert v.surface_pop_share == pytest.approx(0.4)
    assert np.isnan(v.deficit_p50) and v.ensemble_gcms == 0


def test_deficit_is_the_per_gcm_mean(tmp_path, cfg, sources) -> None:
    sabl, hz = _setup(tmp_path, cfg, sources, {"MtnBishop": 0.5, "MtnBigPine": 0.5, "FOL": 0.3})
    blocks = _blocks([(-118.4, 34.1, 1), (-121.5, 38.6, 3)])
    _, values, out, horizons = _run(blocks, sabl, hz, cfg)
    hid = horizons[-1].id
    by = {o.feature.pwsid: o for o in out.values()}
    m = pd.DataFrame(
        {
            p: pd.Series(by[p].deficit[hid].ensemble, index=by[p].deficit[hid].gcm_labels)
            for p in (LADWP, SAC)
        }
    )
    expect = np.percentile((m[LADWP] * 1 + m[SAC] * 3) / 4, [17, 50, 83])
    v = values[values.horizon == tract_horizon_id(horizons[-1])].iloc[0]
    assert [v.deficit_p17, v.deficit_p50, v.deficit_p83] == pytest.approx(expect.tolist())


def test_each_utility_assessed_once(tmp_path, cfg, sources, monkeypatch) -> None:
    sabl, hz = _setup(tmp_path, cfg, sources, {"FOL": 0.3})
    calls = []
    real = hz.assess_utility
    monkeypatch.setattr(hz, "assess_utility", lambda f, h: calls.append(f.pwsid) or real(f, h))
    blocks = _blocks([(-121.5, 38.6, 1), (-121.45, 38.65, 1), (-121.55, 38.55, 1)])
    _run(blocks, sabl, hz, cfg)
    assert calls == [SAC]


def test_utility_key_ignores_the_match() -> None:
    from cal_resilience.data_sources._swrcb_sabl import SablFeature

    f = SablFeature("CA1", "x", None, None, "Verified", None, matched_by="contains")
    assert water._utility_key(f) == water._utility_key(replace(f, matched_by="nearest"))


def test_written_files(tmp_path, cfg, sources) -> None:
    from cal_resilience.areas.writers import (
        README_FILE,
        WATER_SHARES_COLUMNS,
        WATER_SHARES_FILE,
        WATER_UTILITIES_FILE,
        WATER_VALUES_FILE,
        Stamp,
        assert_one_hazard_per_column,
        readme_text,
        write_water,
    )
    from cal_resilience.gridded.engine import HAZARDS

    sabl, hz = _setup(tmp_path, cfg, sources, {"MtnBishop": 0.5, "MtnBigPine": 0.5, "FOL": 0.3})
    blocks = _blocks([(-118.4, 34.1, 6), (-121.5, 38.6, 3), (-119.9, 37.1, 1)])
    shares, values, out, horizons = _run(blocks, sabl, hz, cfg)
    a = water.assign_blocks(blocks, sabl, None)
    utilities = water.utility_table(blocks, a, out, horizons)
    assert len(utilities) == 3 * len(horizons)
    assert utilities.groupby("pwsid").residents.first().to_dict() == {
        LADWP: 6,
        SAC: 3,
        UNMAPPED: 1,
    }
    stamp = Stamp(run_id="r1", framework_commit="abc")
    paths = write_water(tmp_path / "o", shares, values, utilities, stamp, "s" * 64)
    assert set(paths) == {WATER_SHARES_FILE, WATER_VALUES_FILE, WATER_UTILITIES_FILE}
    df = pd.read_csv(paths[WATER_SHARES_FILE], dtype={"tract_geoid": str, "county_fips": str})
    assert tuple(df.columns) == WATER_SHARES_COLUMNS
    assert (df.county_fips == "067").all()
    for p in paths.values():
        assert_one_hazard_per_column(pd.read_csv(p, nrows=0).columns, HAZARDS)
    text = readme_text(stamp, ["h0", "h1", "h2"], [WATER_SHARES_FILE, README_FILE], ["drought"])
    assert "## Water supply" in text and "no_service_area" in text


def test_facility_agreement_flags_overlaps(tmp_path) -> None:
    # Two potable areas overlap: the block takes the smaller; the lookup here
    # stands in for a facility match that took the larger.
    sabl = _sabl_layer(
        tmp_path,
        [
            _sabl_row("CA_BIG", box(-121.5, 38.4, -121.3, 38.6)),
            _sabl_row("CA_SMALL", box(-121.45, 38.45, -121.40, 38.50)),
        ],
    )
    blocks = _blocks([(-121.42, 38.47, 5), (-121.35, 38.55, 5)])
    a = water.assign_blocks(blocks, sabl, None)
    big = sabl.find_water_system(38.55, -121.35)
    agree = water.facility_agreement(blocks, a, lambda lat, lon: big)
    assert agree.block_pwsid.tolist() == ["CA_SMALL", "CA_BIG"]
    assert agree.facility_pwsid.tolist() == ["CA_BIG", "CA_BIG"]
    assert agree.agree.tolist() == [False, True]


# --------------------------------------------------------------------------- #
# Future-recharge prefetch (parallel fetches, same serial assessment)
# --------------------------------------------------------------------------- #
class _RecordingCalAdapt:
    """A cell-cached Cal-Adapt stand-in: records every single-point call and
    whether it was a cache hit; flat pr, drier future."""

    def __init__(self, fail_batches: bool = False):
        self.calls: list[dict] = []
        self.hits: list[bool] = []
        self.batches: list[tuple[str, int]] = []
        self._cache: dict = {}
        self._fail = fail_batches

    @staticmethod
    def _key(variable, lat, lon, scenario, start_year, end_year):
        from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

        return (variable, scenario, start_year, end_year, *snap_to_loca2_cell(lat, lon))

    @staticmethod
    def _series(scenario):
        return xr.DataArray(np.full(120, 2.0 if scenario == "historical" else 1.8), dims="time")

    def fetch_point_cached(self, **kw):
        self.calls.append(kw)
        key = self._key(**kw)
        self.hits.append(key in self._cache)
        return self._cache.setdefault(key, self._series(kw["scenario"]))

    def fetch_points_cached(self, *, variable, points, scenario, start_year, end_year):
        self.batches.append((scenario, len(points)))
        if self._fail:
            raise RuntimeError("store unreachable")
        for lat, lon in points:
            self._cache[self._key(variable, lat, lon, scenario, start_year, end_year)] = (
                self._series(scenario)
            )


_MIXES = {
    "gw_primary": [{"basin": "5-022.01", "share": 1.0, "modelled": False, "kind": "groundwater"}],
    "surface_and_gw": [
        {"basin": "FOL", "share": 0.6, "modelled": True},
        {"basin": "5-022.01", "share": 0.4, "modelled": False, "kind": "groundwater"},
    ],
    "gw_minority": [
        {"basin": "5-022.01", "share": 0.3, "modelled": False, "kind": "groundwater"},
        {"basin": "SWP", "share": 0.7, "modelled": False, "kind": "import"},
    ],
    "imports_only": [{"basin": "SWP", "share": 1.0, "modelled": False, "kind": "import"}],
    "surface_only": [{"basin": "FOL", "share": 1.0, "modelled": True}],
}


def _recharge_hazard(cfg, tmp_path, mix, cal_adapt, pwsid="CA0000001"):
    import yaml

    from cal_resilience.data_sources._water_supply_sources import WaterSupplySources

    path = tmp_path / "ws.yaml"
    path.write_text(yaml.safe_dump({"CA0000001": {"utility_name": "town", "sources": mix}}))
    return WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=path),
        sabl=_StubSabl(pwsid),
        noah=_StubNoah({"FOL": 0.3}, {}),
        sgma=_StubSgma({"5-022.01": "medium"}),
        cal_adapt=cal_adapt,
        small_systems=False,
    )


@pytest.mark.parametrize("mix", sorted(_MIXES))
@pytest.mark.parametrize("pwsid", ["CA0000001", UNMAPPED])
def test_recharge_fetches_are_the_assessments_fetches(cfg, tmp_path, mix, pwsid) -> None:
    ca = _RecordingCalAdapt()
    hz = _recharge_hazard(cfg, tmp_path, _MIXES[mix], ca, pwsid)
    horizons = cfg.default_horizon_specs()
    f = hz._sabl.find_water_system(0.0, 0.0)
    planned = hz.recharge_fetches(f, horizons)
    hz.assess_utility(f, horizons)
    assert planned == ca.calls
    expect_two = pwsid != UNMAPPED and mix in ("gw_primary", "surface_and_gw")
    assert len(planned) == (2 if expect_two else 0)


def test_recharge_fetches_empty_without_cal_adapt_or_future(cfg, tmp_path) -> None:
    hz = _recharge_hazard(cfg, tmp_path, _MIXES["gw_primary"], False)
    horizons = cfg.default_horizon_specs()
    f = hz._sabl.find_water_system(0.0, 0.0)
    assert hz.recharge_fetches(f, horizons) == []
    hz = _recharge_hazard(cfg, tmp_path, _MIXES["gw_primary"], _RecordingCalAdapt())
    assert hz.recharge_fetches(f, [h for h in horizons if h.scenario == "historical"]) == []


def test_recharge_requests_one_per_cell(cfg, tmp_path) -> None:
    from cal_resilience.data_sources._swrcb_sabl import SablFeature

    hz = _recharge_hazard(cfg, tmp_path, _MIXES["gw_primary"], _RecordingCalAdapt())
    f = SablFeature("CA0000001", "town", None, None, "Verified", None, matched_by="contains")
    # two match keys for one utility, and the same utility twice: one cell, two fetches
    features = {("sabl", 0): f, ("sabl", 1): replace(f, matched_by="nearest")}
    reqs = water.recharge_requests(features, hz, cfg.default_horizon_specs())
    assert [r["scenario"] for r in reqs] == ["historical", cfg.default_horizon_specs()[-1].scenario]


def _towns(n):
    from cal_resilience.data_sources._swrcb_sabl import SablFeature

    return {
        ("sabl", i): SablFeature(
            f"CA000000{i}", "town", None, None, "Verified", None, matched_by="contains"
        )
        for i in range(n)
    }


class _SpreadSabl(_StubSabl):
    """A centroid per PWSID, each in its own LOCA2 cell."""

    def centroid_for(self, pwsid):
        return (37.0 + 0.1 * int(pwsid[-1]), -121.0)


def _towns_hazard(cfg, tmp_path, ca, n):
    import yaml

    from cal_resilience.data_sources._water_supply_sources import WaterSupplySources

    path = tmp_path / "ws.yaml"
    mix = _MIXES["gw_primary"]
    path.write_text(
        yaml.safe_dump({f"CA000000{i}": {"utility_name": "t", "sources": mix} for i in range(n)})
    )
    return WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=path),
        sabl=_SpreadSabl("CA0000000"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "medium"}),
        cal_adapt=ca,
        small_systems=False,
    )


def test_prefetch_batches_and_the_assessment_reads_it_back(cfg, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(water, "PREFETCH_CHUNK", 2)
    ca = _RecordingCalAdapt()
    hz = _towns_hazard(cfg, tmp_path, ca, 3)
    horizons = cfg.default_horizon_specs()
    counts = water.prefetch_recharge(_towns(3), hz, horizons, chunk=water.PREFETCH_CHUNK)
    assert counts == {"requests": 6, "failed": 0}
    future = horizons[-1].scenario
    assert ca.batches == [("historical", 2), ("historical", 1), (future, 2), (future, 1)]
    water.utility_outcomes(_towns(3), hz, horizons)
    assert len(ca.calls) == 6 and all(ca.hits)


def test_failed_prefetch_is_counted_and_fetched_again(cfg, tmp_path) -> None:
    ca = _RecordingCalAdapt(fail_batches=True)
    hz = _towns_hazard(cfg, tmp_path, ca, 2)
    horizons = cfg.default_horizon_specs()
    assert water.prefetch_recharge(_towns(2), hz, horizons) == {"requests": 4, "failed": 4}
    water.utility_outcomes(_towns(2), hz, horizons)
    assert len(ca.calls) == 4 and not any(ca.hits)


def test_outcomes_do_not_depend_on_prefetch(cfg, tmp_path) -> None:
    horizons = cfg.default_horizon_specs()
    plain = water.utility_outcomes(
        _towns(3), _towns_hazard(cfg, tmp_path, _RecordingCalAdapt(), 3), horizons
    )
    ca = _RecordingCalAdapt()
    warm = water.utility_outcomes(
        _towns(3), _towns_hazard(cfg, tmp_path, ca, 3), horizons, prefetch=True
    )
    assert plain == warm
    assert ca.batches and all(ca.hits)
    assert {o.result.metadata.get("na_reason") for o in warm.values()} == {None}
