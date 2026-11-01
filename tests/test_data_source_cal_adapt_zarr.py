"""Tests for cal_resilience.data_sources._cal_adapt_zarr.

Synthetic CSV fixture throughout - no live network access required.
The fixture mirrors a tiny but representative slice of cae-zarr.csv:
two GCMs x one historical + one ssp370 x two variables (tasmax,
pr) x daily-d03 + a few other rows representing other tables /
grids that the index should not return for the framework's
default lookups.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from cal_resilience.data_sources._cal_adapt_zarr import (
    DEFAULT_LOCA2_ACTIVITY_ID,
    DEFAULT_LOCA2_GRID_LABEL,
    DEFAULT_LOCA2_TABLE_ID,
    EXPERIMENT_ID_MAP,
    ZarrCatalog,
    ZarrSpec,
    filter_specs,
    loca2_hybrid_simulation_label,
    translate_experiment_id,
)


@pytest.fixture
def toy_catalog_csv(tmp_path: Path) -> Path:
    """Write a representative cae-zarr.csv slice to a temp path."""
    rows = [
        # Two GCMs, two variables, two scenarios, daily-d03 (the
        # cal-resilience hazard library's primary axes).
        (
            "LOCA2",
            "ACCESS-CM2",
            "historical",
            "r1i1p1f1",
            "day",
            "tasmax",
            "d03",
            "s3://cadcat/loca2/ucsd/access-cm2/historical/r1i1p1f1/day/tasmax/d03/",
        ),
        (
            "LOCA2",
            "ACCESS-CM2",
            "historical",
            "r1i1p1f1",
            "day",
            "pr",
            "d03",
            "s3://cadcat/loca2/ucsd/access-cm2/historical/r1i1p1f1/day/pr/d03/",
        ),
        (
            "LOCA2",
            "ACCESS-CM2",
            "ssp370",
            "r1i1p1f1",
            "day",
            "tasmax",
            "d03",
            "s3://cadcat/loca2/ucsd/access-cm2/ssp370/r1i1p1f1/day/tasmax/d03/",
        ),
        (
            "LOCA2",
            "ACCESS-CM2",
            "ssp370",
            "r1i1p1f1",
            "day",
            "pr",
            "d03",
            "s3://cadcat/loca2/ucsd/access-cm2/ssp370/r1i1p1f1/day/pr/d03/",
        ),
        (
            "LOCA2",
            "EC-Earth3",
            "historical",
            "r1i1p1f1",
            "day",
            "tasmax",
            "d03",
            "s3://cadcat/loca2/ucsd/ec-earth3/historical/r1i1p1f1/day/tasmax/d03/",
        ),
        (
            "LOCA2",
            "EC-Earth3",
            "ssp370",
            "r1i1p1f1",
            "day",
            "tasmax",
            "d03",
            "s3://cadcat/loca2/ucsd/ec-earth3/ssp370/r1i1p1f1/day/tasmax/d03/",
        ),
        # EC-Earth3 has multiple realisations - two member ids.
        (
            "LOCA2",
            "EC-Earth3",
            "ssp370",
            "r2i1p1f1",
            "day",
            "tasmax",
            "d03",
            "s3://cadcat/loca2/ucsd/ec-earth3/ssp370/r2i1p1f1/day/tasmax/d03/",
        ),
        # Monthly-tabled and yrmax rows that the daily lookup must
        # NOT pick up.
        (
            "LOCA2",
            "ACCESS-CM2",
            "historical",
            "r1i1p1f1",
            "mon",
            "tasmax",
            "d03",
            "s3://cadcat/loca2/ucsd/access-cm2/historical/r1i1p1f1/mon/tasmax/d03/",
        ),
        (
            "LOCA2",
            "ACCESS-CM2",
            "historical",
            "r1i1p1f1",
            "yrmax",
            "tasmax",
            "d03",
            "s3://cadcat/loca2/ucsd/access-cm2/historical/r1i1p1f1/yrmax/tasmax/d03/",
        ),
        # WRF row - different activity. Daily lookup against LOCA2
        # must skip it.
        (
            "WRF",
            "ACCESS-CM2",
            "historical",
            "r1i1p1f1",
            "day",
            "t2",
            "d03",
            "s3://cadcat/wrf/ucla/access-cm2/historical/r1i1p1f1/day/t2/d03/",
        ),
    ]
    df = pd.DataFrame(
        rows,
        columns=[
            "activity_id",
            "source_id",
            "experiment_id",
            "member_id",
            "table_id",
            "variable_id",
            "grid_label",
            "path",
        ],
    )
    out = tmp_path / "cae-zarr.csv"
    df.to_csv(out, index=False)
    return out


# ----------------------------------------------------------------------
# translate_experiment_id
# ----------------------------------------------------------------------


class TestTranslateExperimentId:
    @pytest.mark.parametrize(
        "input_,expected",
        [
            ("ssp3-7.0", "ssp370"),
            ("ssp370", "ssp370"),
            ("ssp245", "ssp245"),
            ("ssp2-4.5", "ssp245"),
            ("ssp5-8.5", "ssp585"),
            ("ssp585", "ssp585"),
            ("historical", "historical"),
            # Case insensitivity + whitespace tolerance
            ("SSP3-7.0", "ssp370"),
            (" ssp370 ", "ssp370"),
        ],
    )
    def test_known_scenarios(self, input_: str, expected: str) -> None:
        assert translate_experiment_id(input_) == expected

    @pytest.mark.parametrize(
        "input_,expected",
        [
            ("Historical Climate", "historical"),
            ("SSP 3-7.0", "ssp370"),
            ("SSP 2-4.5", "ssp245"),
            ("SSP 5-8.5", "ssp585"),
        ],
    )
    def test_climakitae_ui_labels_round_trip(self, input_: str, expected: str) -> None:
        assert translate_experiment_id(input_) == expected

    def test_unknown_scenario_raises(self) -> None:
        with pytest.raises(KeyError, match="unknown scenario"):
            translate_experiment_id("rcp45")
        with pytest.raises(KeyError):
            translate_experiment_id("")


# ----------------------------------------------------------------------
# ZarrCatalog: construction
# ----------------------------------------------------------------------


class TestZarrCatalogConstruction:
    def test_loads_from_local_path(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        assert cat.size == 10  # the fixture has 10 rows

    def test_repr_includes_count(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        assert repr(cat) == "ZarrCatalog(stores=10)"

    def test_missing_columns_raise(self, tmp_path: Path) -> None:
        """A CSV without the required columns must fail loudly."""
        bad = tmp_path / "bad.csv"
        bad.write_text("a,b,c\n1,2,3\n")
        with pytest.raises(ValueError, match="missing required columns"):
            ZarrCatalog(str(bad))


# ----------------------------------------------------------------------
# ZarrCatalog.resolve
# ----------------------------------------------------------------------


class TestZarrCatalogResolve:
    def test_resolves_single_store(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        url = cat.resolve(
            activity_id="LOCA2",
            source_id="ACCESS-CM2",
            experiment_id="ssp370",
            member_id="r1i1p1f1",
            table_id="day",
            variable_id="tasmax",
            grid_label="d03",
        )
        assert url == "s3://cadcat/loca2/ucsd/access-cm2/ssp370/r1i1p1f1/day/tasmax/d03/"

    def test_table_id_distinguishes_day_from_mon(self, toy_catalog_csv: Path) -> None:
        """day and mon Zarr stores must resolve to different URLs."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        day = cat.resolve(
            activity_id="LOCA2",
            source_id="ACCESS-CM2",
            experiment_id="historical",
            member_id="r1i1p1f1",
            table_id="day",
            variable_id="tasmax",
            grid_label="d03",
        )
        mon = cat.resolve(
            activity_id="LOCA2",
            source_id="ACCESS-CM2",
            experiment_id="historical",
            member_id="r1i1p1f1",
            table_id="mon",
            variable_id="tasmax",
            grid_label="d03",
        )
        assert day != mon
        assert "/day/" in day
        assert "/mon/" in mon

    def test_unknown_spec_raises_keyerror(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        with pytest.raises(KeyError, match="no Zarr store"):
            cat.resolve(
                activity_id="LOCA2",
                source_id="DOES-NOT-EXIST",
                experiment_id="ssp370",
                member_id="r1i1p1f1",
                table_id="day",
                variable_id="tasmax",
                grid_label="d03",
            )

    def test_wrong_activity_misses(self, toy_catalog_csv: Path) -> None:
        """LOCA2-spec resolve must not accidentally return a WRF row."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        # The WRF row in the fixture has variable_id='t2', not in our LOCA2 set
        with pytest.raises(KeyError):
            cat.resolve(
                activity_id="LOCA2",
                source_id="ACCESS-CM2",
                experiment_id="historical",
                member_id="r1i1p1f1",
                table_id="day",
                variable_id="t2",
                grid_label="d03",
            )


# ----------------------------------------------------------------------
# ZarrCatalog.list_simulations
# ----------------------------------------------------------------------


class TestZarrCatalogListSimulations:
    def test_lists_all_sources_for_axes(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        sims = cat.list_simulations(
            activity_id="LOCA2",
            experiment_id="ssp370",
            table_id="day",
            variable_id="tasmax",
            grid_label="d03",
        )
        # 1 ACCESS-CM2 r1 + 1 EC-Earth3 r1 + 1 EC-Earth3 r2 = 3 specs
        assert len(sims) == 3
        sources = {s.source_id for s in sims}
        assert sources == {"ACCESS-CM2", "EC-Earth3"}

    def test_ordering_is_deterministic(self, toy_catalog_csv: Path) -> None:
        """Same axes must always yield the same order so downstream
        ensemble concat is reproducible."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        sims1 = cat.list_simulations(
            activity_id="LOCA2",
            experiment_id="ssp370",
            table_id="day",
            variable_id="tasmax",
            grid_label="d03",
        )
        sims2 = cat.list_simulations(
            activity_id="LOCA2",
            experiment_id="ssp370",
            table_id="day",
            variable_id="tasmax",
            grid_label="d03",
        )
        assert [s.path for s in sims1] == [s.path for s in sims2]

    def test_excludes_other_table_ids(self, toy_catalog_csv: Path) -> None:
        """The day-table list must not include monthly or yrmax stores."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        sims = cat.list_simulations(
            activity_id="LOCA2",
            experiment_id="historical",
            table_id="day",
            variable_id="tasmax",
            grid_label="d03",
        )
        for s in sims:
            assert s.table_id == "day"

    def test_empty_when_no_match(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        sims = cat.list_simulations(
            activity_id="LOCA2",
            experiment_id="ssp245",
            table_id="day",
            variable_id="tasmax",
            grid_label="d03",
        )
        assert sims == []


# ----------------------------------------------------------------------
# ZarrCatalog.list_sources
# ----------------------------------------------------------------------


def test_list_sources_returns_unique_ids(toy_catalog_csv: Path) -> None:
    cat = ZarrCatalog(str(toy_catalog_csv))
    sources = cat.list_sources(
        activity_id="LOCA2",
        experiment_id="ssp370",
        table_id="day",
        variable_id="tasmax",
        grid_label="d03",
    )
    assert sources == ["ACCESS-CM2", "EC-Earth3"]


# ----------------------------------------------------------------------
# Helpers: simulation label + filter_specs
# ----------------------------------------------------------------------


def test_simulation_label_matches_climakitae_convention() -> None:
    """The simulation label must match what climakitae's CalAdaptSource
    fetch returns so downstream hazard code is unchanged."""
    spec = ZarrSpec(
        activity_id="LOCA2",
        source_id="ACCESS-CM2",
        experiment_id="ssp370",
        member_id="r1i1p1f1",
        table_id="day",
        variable_id="tasmax",
        grid_label="d03",
    )
    assert loca2_hybrid_simulation_label(spec) == "LOCA2_ACCESS-CM2_r1i1p1f1"


def test_filter_specs_subsets_by_source(toy_catalog_csv: Path) -> None:
    cat = ZarrCatalog(str(toy_catalog_csv))
    sims = cat.list_simulations(
        activity_id="LOCA2",
        experiment_id="ssp370",
        table_id="day",
        variable_id="tasmax",
        grid_label="d03",
    )
    # Constrain to one GCM
    only_ec = filter_specs(sims, sources=["EC-Earth3"])
    assert {s.source_id for s in only_ec} == {"EC-Earth3"}
    assert len(only_ec) == 2  # r1 + r2

    # No filter -> input unchanged
    assert filter_specs(sims, sources=None) == list(sims)


# ----------------------------------------------------------------------
# Default constants
# ----------------------------------------------------------------------


def test_default_constants_match_framework_axes() -> None:
    assert DEFAULT_LOCA2_ACTIVITY_ID == "LOCA2"
    assert DEFAULT_LOCA2_TABLE_ID == "day"
    assert DEFAULT_LOCA2_GRID_LABEL == "d03"
    assert "ssp3-7.0" in EXPERIMENT_ID_MAP
    assert EXPERIMENT_ID_MAP["ssp3-7.0"] == "ssp370"


# ----------------------------------------------------------------------
# fetch_point_via_zarr — mocked xr.open_zarr
# ----------------------------------------------------------------------


import numpy as np  # noqa: E402
import xarray as xr  # noqa: E402

from cal_resilience.data_sources import _cal_adapt_zarr as zarr_module  # noqa: E402
from cal_resilience.data_sources._cal_adapt_zarr import (  # noqa: E402
    fetch_point_via_zarr,
)


def _synthetic_zarr_dataset(
    *,
    variable_id: str,
    start_year: int,
    end_year: int,
    cell_lat: float = 37.78,
    cell_lon: float = -122.42,
    base_value_k: float = 290.0,
) -> xr.Dataset:
    """Tiny synthetic Zarr-store-shaped Dataset for tests.

    Mirrors the LOCA2-Hybrid Zarr layout: one variable on
    ``(time, lat, lon)`` with daily cadence and a small spatial
    window covering the requested cell. No simulation/member dim
    on the per-store ``Dataset`` (per-GCM ensemble is one store
    per GCM, not a per-store dim).
    """
    times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    lats = np.array([cell_lat - 0.03125, cell_lat, cell_lat + 0.03125])
    lons = np.array([cell_lon - 0.03125, cell_lon, cell_lon + 0.03125])
    arr = np.full((len(times), len(lats), len(lons)), base_value_k, dtype=float)
    return xr.Dataset(
        {
            variable_id: xr.DataArray(
                arr,
                dims=("time", "lat", "lon"),
                coords={"time": times, "lat": lats, "lon": lons},
                attrs={"units": "K", "synthetic": True},
            )
        }
    )


def _make_open_zarr_stub(
    base_values_per_path: dict[str, float] | None = None,
    base_year_per_path: dict[str, tuple[int, int]] | None = None,
):
    """Return a stub for xr.open_zarr that produces synthetic stores.

    The stub keys per-path values so different specs get distinguishable
    data — the tests can assert that simulation A vs B have different
    underlying numbers at the same cell.
    """

    def _open_zarr(path, storage_options=None, consolidated=False):
        del storage_options, consolidated
        # Pull variable_id from the URL — third-from-last path segment
        # in cae paths: .../day/<variable_id>/d03/
        parts = path.rstrip("/").split("/")
        variable_id = parts[-2]
        base_value = (base_values_per_path or {}).get(path, 290.0)
        start_year, end_year = (base_year_per_path or {}).get(path, (1990, 1990))
        return _synthetic_zarr_dataset(
            variable_id=variable_id,
            start_year=start_year,
            end_year=end_year,
            base_value_k=base_value,
        )

    return _open_zarr


class TestFetchPointViaZarr:
    def test_returns_time_simulation_dataarray(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        monkeypatch.setattr(zarr_module.xr, "open_zarr", _make_open_zarr_stub())
        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
        assert isinstance(result, xr.DataArray)
        assert set(result.dims) == {"time", "simulation"}
        assert result.dims[0] == "time"  # transpose puts time first
        assert result.dims[1] == "simulation"
        # Two GCMs publish historical tasmax in the toy fixture
        assert int(result.sizes["simulation"]) == 2

    def test_simulation_labels_match_convention(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        monkeypatch.setattr(zarr_module.xr, "open_zarr", _make_open_zarr_stub())
        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp370",
            start_year=2020,
            end_year=2020,
        )
        labels = set(result.coords["simulation"].values.tolist())
        # Toy fixture: ACCESS-CM2 r1, EC-Earth3 r1, EC-Earth3 r2 under ssp370
        assert labels == {
            "LOCA2_ACCESS-CM2_r1i1p1f1",
            "LOCA2_EC-Earth3_r1i1p1f1",
            "LOCA2_EC-Earth3_r2i1p1f1",
        }

    def test_pretty_scenario_id_translates_to_short_code(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ssp3-7.0 and ssp370 produce identical results."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        monkeypatch.setattr(zarr_module.xr, "open_zarr", _make_open_zarr_stub())
        a = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp3-7.0",
            start_year=2020,
            end_year=2020,
        )
        b = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp370",
            start_year=2020,
            end_year=2020,
        )
        assert int(a.sizes["simulation"]) == int(b.sizes["simulation"])
        assert sorted(a.coords["simulation"].values.tolist()) == sorted(
            b.coords["simulation"].values.tolist()
        )

    def test_sources_kwarg_filters_ensemble(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        monkeypatch.setattr(zarr_module.xr, "open_zarr", _make_open_zarr_stub())
        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp370",
            start_year=2020,
            end_year=2020,
            sources=["EC-Earth3"],
        )
        labels = set(result.coords["simulation"].values.tolist())
        assert labels == {
            "LOCA2_EC-Earth3_r1i1p1f1",
            "LOCA2_EC-Earth3_r2i1p1f1",
        }

    def test_per_simulation_values_distinct(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Different per-store base values should land in different
        ensemble members."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        # Make ACCESS-CM2 hot, EC-Earth3 cool, EC-Earth3 r2 in between
        per_path = {
            "s3://cadcat/loca2/ucsd/access-cm2/ssp370/r1i1p1f1/day/tasmax/d03/": 300.0,
            "s3://cadcat/loca2/ucsd/ec-earth3/ssp370/r1i1p1f1/day/tasmax/d03/": 280.0,
            "s3://cadcat/loca2/ucsd/ec-earth3/ssp370/r2i1p1f1/day/tasmax/d03/": 290.0,
        }
        # Each store needs to publish data for the year we'll fetch.
        per_year = {path: (2020, 2020) for path in per_path}
        monkeypatch.setattr(
            zarr_module.xr,
            "open_zarr",
            _make_open_zarr_stub(per_path, per_year),
        )
        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp370",
            start_year=2020,
            end_year=2020,
        )
        # Take the mean over time per simulation; should match base values
        per_sim_means = result.mean(dim="time").to_dataframe(name="value").reset_index()
        access = per_sim_means.set_index("simulation").loc["LOCA2_ACCESS-CM2_r1i1p1f1", "value"]
        ec1 = per_sim_means.set_index("simulation").loc["LOCA2_EC-Earth3_r1i1p1f1", "value"]
        ec2 = per_sim_means.set_index("simulation").loc["LOCA2_EC-Earth3_r2i1p1f1", "value"]
        assert access == pytest.approx(300.0)
        assert ec1 == pytest.approx(280.0)
        assert ec2 == pytest.approx(290.0)

    def test_year_window_truncates_time_axis(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Fetching 2020 from a 2015-2030 store yields just 365 days."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        # Each per-path stub publishes 2015-2030
        per_year = {
            "s3://cadcat/loca2/ucsd/access-cm2/ssp370/r1i1p1f1/day/tasmax/d03/": (2015, 2030),
            "s3://cadcat/loca2/ucsd/ec-earth3/ssp370/r1i1p1f1/day/tasmax/d03/": (2015, 2030),
            "s3://cadcat/loca2/ucsd/ec-earth3/ssp370/r2i1p1f1/day/tasmax/d03/": (2015, 2030),
        }
        monkeypatch.setattr(
            zarr_module.xr, "open_zarr", _make_open_zarr_stub(base_year_per_path=per_year)
        )
        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp370",
            start_year=2020,
            end_year=2020,
        )
        # 2020 is a leap year — proleptic_gregorian conversion gives 366
        assert int(result.sizes["time"]) in {365, 366}

    def test_no_specs_for_axes_raises_valueerror(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        # Toy fixture has no ssp245 stores
        with pytest.raises(ValueError, match="no Zarr stores match"):
            fetch_point_via_zarr(
                cat,
                variable="tasmax",
                lat=37.78,
                lon=-122.42,
                scenario="ssp245",
                start_year=2020,
                end_year=2020,
            )

    def test_unknown_scenario_raises_keyerror(self, toy_catalog_csv: Path) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        with pytest.raises(KeyError, match="unknown scenario"):
            fetch_point_via_zarr(
                cat,
                variable="tasmax",
                lat=37.78,
                lon=-122.42,
                scenario="rcp85",
                start_year=2020,
                end_year=2020,
            )

    def test_nearest_cell_selection(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A request lat/lon offset from the cell center still resolves
        via .sel(method='nearest')."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        monkeypatch.setattr(zarr_module.xr, "open_zarr", _make_open_zarr_stub())
        # Request a cell offset; the synthetic store has cell centers at
        # 37.78 and 37.78 ± 0.03125. (37.79, -122.43) is closer to (37.78,
        # -122.42) than to either of the offset cells.
        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.79,
            lon=-122.43,
            scenario="ssp370",
            start_year=2020,
            end_year=2020,
        )
        assert int(result.sizes["simulation"]) == 3


# ----------------------------------------------------------------------
# Regression: 2026-05-04 timestamp-floor fix for cross-sim alignment
# ----------------------------------------------------------------------


def _synthetic_zarr_dataset_with_time_offset(
    *,
    variable_id: str,
    start_year: int,
    end_year: int,
    hour_of_day: int,
    cell_lat: float = 37.78,
    cell_lon: float = -122.42,
    base_value_k: float = 290.0,
) -> xr.Dataset:
    """Synthetic Zarr-store-shaped Dataset whose timestamps land at a
    specified hour of day (0..23). Mimics the per-sim time-of-day
    convention that drove the production-cache 50-percent-NaN bug
    discovered on 2026-05-04: each LOCA2-Hybrid simulation publishes
    daily values but the time-of-day after ``convert_calendar`` varies
    by source GCM (some 00:00, some 12:00, etc.)."""
    days = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    times = days + pd.Timedelta(hours=hour_of_day)
    lats = np.array([cell_lat - 0.03125, cell_lat, cell_lat + 0.03125])
    lons = np.array([cell_lon - 0.03125, cell_lon, cell_lon + 0.03125])
    arr = np.full((len(times), len(lats), len(lons)), base_value_k, dtype=float)
    return xr.Dataset(
        {
            variable_id: xr.DataArray(
                arr,
                dims=("time", "lat", "lon"),
                coords={"time": times, "lat": lats, "lon": lons},
                attrs={"units": "K", "synthetic": True},
            )
        }
    )


def _make_open_zarr_stub_mixed_hours(hour_per_path: dict[str, int]):
    """Stub for xr.open_zarr where each path returns data at a path-
    specific hour-of-day. Defaults to noon for unmapped paths."""

    def _open_zarr(path, storage_options=None, consolidated=False):
        del storage_options, consolidated
        parts = path.rstrip("/").split("/")
        variable_id = parts[-2]
        return _synthetic_zarr_dataset_with_time_offset(
            variable_id=variable_id,
            start_year=1990,
            end_year=1990,
            hour_of_day=hour_per_path.get(path, 12),
        )

    return _open_zarr


class TestTimestampFloorAlignsAcrossSims:
    """Regression for the 2026-05-04 50-percent-NaN bug.

    Pre-fix, ``fetch_point_via_zarr`` concatenated per-sim arrays via
    ``xr.concat(..., join='outer')``. When sims published daily values
    at different times-of-day (e.g. ACCESS-CM2 at 00:00 vs EC-Earth3
    at 12:00), the outer-join doubled the row count: every real day
    had two timestamps, half of them NaN. Catalina-style edge-of-domain
    cells where no two sims shared a timestamp ended up 100-percent
    NaN, silently producing zero-valued indicators downstream.

    Post-fix, every per-sim time index is floored to ``D`` (midnight)
    before concat, then concat uses ``join='exact'``. Result: one row
    per real day, no NaN padding, no silent failure.
    """

    def test_no_nan_inflation_when_sims_have_different_times_of_day(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cat = ZarrCatalog(str(toy_catalog_csv))
        # Get the actual S3 paths this query will hit, then deliberately
        # configure them with mismatched times-of-day per sim.
        specs = cat.list_simulations(
            activity_id=zarr_module.DEFAULT_LOCA2_ACTIVITY_ID,
            experiment_id="historical",
            variable_id="tasmax",
            table_id=zarr_module.DEFAULT_LOCA2_TABLE_ID,
            grid_label=zarr_module.DEFAULT_LOCA2_GRID_LABEL,
        )
        assert len(specs) >= 2, "toy fixture should publish 2+ historical tasmax sims"
        hour_per_path = {specs[0].path: 0, specs[1].path: 12}
        if len(specs) > 2:
            hour_per_path[specs[2].path] = 6
        monkeypatch.setattr(
            zarr_module.xr, "open_zarr", _make_open_zarr_stub_mixed_hours(hour_per_path)
        )

        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
        # 1990 is non-leap = 365 days. Pre-fix: 2 * 365 = 730 rows with 50% NaN.
        # Post-fix: exactly 365 rows, zero NaN.
        assert (
            int(result.sizes["time"]) == 365
        ), f"timestamp-floor not applied — got {int(result.sizes['time'])} rows, expected 365"
        arr = np.asarray(result.values)
        assert not np.isnan(arr).any(), "post-fix output must have zero NaN"

    def test_timestamps_are_at_midnight_after_floor(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every output timestamp must be at 00:00 (the floor-of-day),
        regardless of the per-sim source timestamps."""
        cat = ZarrCatalog(str(toy_catalog_csv))
        specs = cat.list_simulations(
            activity_id=zarr_module.DEFAULT_LOCA2_ACTIVITY_ID,
            experiment_id="historical",
            variable_id="tasmax",
            table_id=zarr_module.DEFAULT_LOCA2_TABLE_ID,
            grid_label=zarr_module.DEFAULT_LOCA2_GRID_LABEL,
        )
        hour_per_path = {specs[0].path: 9, specs[1].path: 15}
        monkeypatch.setattr(
            zarr_module.xr, "open_zarr", _make_open_zarr_stub_mixed_hours(hour_per_path)
        )

        result = fetch_point_via_zarr(
            cat,
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
        times = result.coords["time"].values
        for t in times[:10]:
            ts = pd.Timestamp(t)
            assert ts.hour == 0
            assert ts.minute == 0
            assert ts.second == 0


# ----------------------------------------------------------------------
# Live-S3 integration (slow)
# ----------------------------------------------------------------------


@pytest.mark.slow
def test_fetch_point_via_zarr_live_s3_integration() -> None:
    """End-to-end: real ZarrCatalog from cae-zarr.csv + a 1-year fetch
    against actual cadcat S3. Skips by default; runs with `-m slow`.

    Targets one GCM via ``sources=`` to keep the test bounded. ``sources``
    filters on ``source_id`` only, so every ACCESS-CM2 member comes back
    (three in LOCA2-Hybrid historical), not just r1i1p1f1 (#26).
    """
    cat = ZarrCatalog()  # live URL
    result = fetch_point_via_zarr(
        cat,
        variable="tasmax",
        lat=37.7793,
        lon=-122.4193,
        scenario="historical",
        start_year=1990,
        end_year=1990,
        sources=["ACCESS-CM2"],
    )
    assert isinstance(result, xr.DataArray)
    assert "time" in result.dims
    assert "simulation" in result.dims
    sims = [str(v) for v in result.coords["simulation"].values]
    assert sims, "the ACCESS-CM2 filter returned no simulation"
    assert all(v.startswith("LOCA2_ACCESS-CM2_") for v in sims), sims
    assert len(set(sims)) == len(sims), sims
    # 1990 is not a leap year; expect 365 days
    assert int(result.sizes["time"]) in {365, 366}
    # Values should look like Kelvin
    assert float(result.min()) > 240.0
    assert float(result.max()) < 320.0


# --------------------------------------------------------------------------- #
# Thread/metadata behaviour under the livelock fix (#158)
# --------------------------------------------------------------------------- #
class TestConsolidatedMetadata:
    """Every cadcat LOCA2 store publishes ``.zmetadata``. Opening with
    ``consolidated=False`` discarded it and paid per-array metadata GETs on all
    ~62 stores of an ensemble fetch."""

    def test_opens_consolidated_by_default(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[bool | None] = []

        def _spy(path, storage_options=None, consolidated=False):
            seen.append(consolidated)
            return _make_open_zarr_stub()(path, storage_options, consolidated)

        monkeypatch.setattr(zarr_module.xr, "open_zarr", _spy)
        fetch_point_via_zarr(
            ZarrCatalog(str(toy_catalog_csv)),
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
        assert seen, "no stores were opened"
        assert all(c is True for c in seen), f"expected consolidated opens, got {set(seen)}"

    def test_falls_back_when_store_lacks_consolidated_metadata(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A catalog addition without ``.zmetadata`` must degrade in speed, not
        fail the fetch."""
        attempts: list[bool | None] = []
        stub = _make_open_zarr_stub()

        def _no_consolidated(path, storage_options=None, consolidated=False):
            attempts.append(consolidated)
            if consolidated:
                raise KeyError(".zmetadata")
            return stub(path, storage_options, consolidated)

        monkeypatch.setattr(zarr_module.xr, "open_zarr", _no_consolidated)
        result = fetch_point_via_zarr(
            ZarrCatalog(str(toy_catalog_csv)),
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
        assert isinstance(result, xr.DataArray)
        assert True in attempts and False in attempts, "should try consolidated, then fall back"


class TestThreadBudget:
    """The livelock was thread accumulation around zarr's single global event
    loop, not an fsspec wedge — so the defaults must stay bounded."""

    def test_default_concurrency_is_at_the_measured_knee(self) -> None:
        # 62-store ensemble fetch, single process: 1 -> 613.8s, 4 -> 373.9s,
        # 12 -> 354.0s at 103 threads. 12 buys 5% over 4 for 2.6x the threads.
        assert zarr_module.ZARR_FETCH_CONCURRENCY == 4

    def test_zarr_global_pool_is_bounded(self) -> None:
        """Left unset, zarr builds its pool with ``max_workers=None`` —
        ``min(32, cpu_count + 4)`` threads per process, on top of the caller
        threads."""
        zarr = pytest.importorskip("zarr")
        zarr_module._bound_zarr_thread_pool()
        assert zarr.config.get("threading.max_workers", None) == zarr_module.ZARR_POOL_MAX_WORKERS


# --------------------------------------------------------------------------- #
# Store-major multi-point fetch (#189)
# --------------------------------------------------------------------------- #
class TestFetchPointsViaZarr:
    """Opening each store once and selecting many points must be
    indistinguishable from N single-point fetches. If it is not, the prefetch
    cannot use it -- the whole value is that the cache files come out the same."""

    def test_matches_single_point_exactly(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from cal_resilience.data_sources._cal_adapt_zarr import fetch_points_via_zarr

        monkeypatch.setattr(zarr_module.xr, "open_zarr", _make_open_zarr_stub())
        cat = ZarrCatalog(str(toy_catalog_csv))
        pts = [(37.78, -122.42), (37.78 + 0.03125, -122.42), (37.78, -122.42 - 0.03125)]
        kw = dict(variable="tasmax", scenario="historical", start_year=1990, end_year=1990)

        singles = [fetch_point_via_zarr(cat, lat=la, lon=lo, **kw) for la, lo in pts]
        multi = fetch_points_via_zarr(cat, points=pts, **kw)

        assert len(multi) == len(pts)
        for one, many in zip(singles, multi, strict=True):
            assert many.dims == one.dims
            assert many.shape == one.shape
            assert list(many.simulation.values) == list(one.simulation.values)
            np.testing.assert_allclose(many.values, one.values)

    def test_opens_each_store_once_regardless_of_point_count(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The entire point of #189. Cell-major opened every store per cell --
        statewide, 2.07M opens against 1,365 distinct stores."""
        from cal_resilience.data_sources._cal_adapt_zarr import fetch_points_via_zarr

        opens: list[str] = []
        stub = _make_open_zarr_stub()

        def counting(path, storage_options=None, consolidated=False):
            opens.append(path)
            return stub(path, storage_options, consolidated)

        monkeypatch.setattr(zarr_module.xr, "open_zarr", counting)
        cat = ZarrCatalog(str(toy_catalog_csv))
        pts = [(37.78, -122.42), (37.81, -122.42), (37.78, -122.45), (37.75, -122.39)]
        fetch_points_via_zarr(
            cat,
            points=pts,
            variable="tasmax",
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
        n_stores = len(set(opens))
        assert len(opens) == n_stores, (
            f"{len(opens)} opens for {n_stores} stores across {len(pts)} points "
            "-- each store must be opened exactly once"
        )

    def test_batching_does_not_change_the_result(
        self, toy_catalog_csv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Batching bounds memory, so it must be invisible in the output."""
        from cal_resilience.data_sources._cal_adapt_zarr import fetch_points_via_zarr

        monkeypatch.setattr(zarr_module.xr, "open_zarr", _make_open_zarr_stub())
        cat = ZarrCatalog(str(toy_catalog_csv))
        pts = [(37.78, -122.42), (37.81, -122.42), (37.78, -122.45), (37.75, -122.39)]
        kw = dict(variable="tasmax", scenario="historical", start_year=1990, end_year=1990)

        whole = fetch_points_via_zarr(cat, points=pts, batch=99, **kw)
        split = fetch_points_via_zarr(cat, points=pts, batch=2, **kw)

        assert len(whole) == len(split) == len(pts)
        for a, b in zip(whole, split, strict=True):
            np.testing.assert_allclose(a.values, b.values)
            assert a.dims == b.dims

    def test_empty_points_is_not_an_error(self, toy_catalog_csv: Path) -> None:
        from cal_resilience.data_sources._cal_adapt_zarr import fetch_points_via_zarr

        assert (
            fetch_points_via_zarr(
                ZarrCatalog(str(toy_catalog_csv)),
                points=[],
                variable="tasmax",
                scenario="historical",
                start_year=1990,
                end_year=1990,
            )
            == []
        )
