"""NASA POWER is a cross-check, and the tests keep it one.

POWER's meteorology is 0.5 x 0.625 degrees and its solar is 1.0 degree, against
the ~3 km LOCA2 grid the framework scores on. The adapter exists to cross-check
LOCA2's historical fields (#247) and to measure the FAO-56 10 m -> 2 m wind
adjustment -- POWER publishes both WS10M and WS2M, so that adjustment's error
can be measured rather than assumed.

The load-bearing test here is `test_no_hazard_imports_this_source`. Everything
else checks behaviour; that one checks that the behaviour cannot be misused.
A docstring saying "not for scoring" drifts. An import check does not.

Every store is synthetic and lives in tmp_path. Nothing here touches the
network, and nothing depends on a cache the CI runner does not have.
"""

from __future__ import annotations

import ast
import pathlib

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.data_sources._nasa_power import (
    LOCA2_RESOLUTION_DEG,
    POWER_RESOLUTION_DEG,
    POWER_STORES,
    NasaPowerSource,
    PowerCacheMiss,
    PowerCoverageError,
)


@pytest.fixture
def store(tmp_path) -> str:
    """A tiny POWER-shaped Zarr: half-degree lat, five-eighths lon, daily."""
    lat = np.arange(32.0, 42.5, 0.5)
    lon = np.arange(-125.0, -113.0, 0.625)
    time = pd.date_range("2000-01-01", "2001-12-31", freq="D")
    rng = np.random.default_rng(0)
    shape = (len(time), len(lat), len(lon))
    ds = xr.Dataset(
        {
            "T2M": (("time", "lat", "lon"), rng.normal(288.0, 8.0, shape)),
            "WS2M": (("time", "lat", "lon"), rng.gamma(2.0, 1.0, shape)),
            "WS10M": (("time", "lat", "lon"), rng.gamma(2.0, 1.4, shape)),
            "RH2M": (("time", "lat", "lon"), rng.uniform(20.0, 95.0, shape)),
            "T2MDEW": (("time", "lat", "lon"), rng.normal(280.0, 6.0, shape)),
        },
        coords={"time": time, "lat": lat, "lon": lon},
    )
    path = tmp_path / "power_merra2_daily.zarr"
    ds.to_zarr(path, consolidated=True)
    return str(path)


@pytest.fixture
def source(tmp_path, store) -> NasaPowerSource:
    return NasaPowerSource(
        cache_dir=tmp_path / "cache",
        allow_live_query=True,
        stores={"merra2": store},
    )


class TestItReadsAPoint:
    def test_a_point_returns_the_requested_variables(self, source) -> None:
        ds = source.daily_point(["T2M", "WS2M"], 38.5, -121.7, 2000, 2000)
        assert set(ds.data_vars) == {"T2M", "WS2M"}
        assert ds.sizes["time"] == 366  # 2000 is a leap year
        assert np.isfinite(ds.T2M.values).all()

    def test_a_single_variable_may_be_passed_bare(self, source) -> None:
        ds = source.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        assert list(ds.data_vars) == ["T2M"]

    def test_the_year_range_is_honoured(self, source) -> None:
        ds = source.daily_point("T2M", 38.5, -121.7, 2000, 2001)
        assert ds.sizes["time"] == 731
        assert str(ds.time.values[0])[:4] == "2000"
        assert str(ds.time.values[-1])[:4] == "2001"

    def test_available_variables_lists_the_store(self, source) -> None:
        assert set(source.available_variables()) == {
            "T2M",
            "WS2M",
            "WS10M",
            "RH2M",
            "T2MDEW",
        }

    def test_an_unknown_variable_says_what_is_wrong(self, source) -> None:
        """Including the RH bound trap, because that is the one someone
        reaching for ASCE Penman-Monteith inputs will hit first."""
        with pytest.raises(KeyError, match="RH2M_MIN"):
            source.daily_point("RH2M_MIN", 38.5, -121.7, 2000, 2000)

    def test_an_unknown_collection_is_refused(self, source) -> None:
        with pytest.raises(ValueError, match="unknown collection"):
            source.daily_point("T2M", 38.5, -121.7, 2000, 2000, collection="nope")


class TestTheCellItActuallyRead:
    """A POWER cell centre can sit tens of km from the requested point. The
    caller should be able to see that without recomputing it."""

    def test_the_result_records_both_the_request_and_the_cell(self, source) -> None:
        ds = source.daily_point("T2M", 38.6, -121.7, 2000, 2000)
        assert ds.attrs["requested_lat"] == 38.6
        # Grid runs on half-degree steps from 32.0, so 38.6 snaps to 38.5.
        assert ds.attrs["cell_lat"] == pytest.approx(38.5)
        assert ds.attrs["cell_lat"] != ds.attrs["requested_lat"]

    def test_the_resolution_travels_with_the_data(self, source) -> None:
        ds = source.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        assert ds.attrs["power_resolution_deg_lat"] == 0.5
        assert ds.attrs["power_resolution_deg_lon"] == 0.625
        assert ds.attrs["scoring_eligible"] == "false"


class TestTheCacheRaisesRatherThanFetching:
    """The counterpart in cal_adapt returns data on a miss by silently
    live-fetching, and callers there have to gate on an exists() check to
    defend against it. This one fails instead."""

    def test_a_miss_raises_when_live_is_disallowed(self, tmp_path, store) -> None:
        src = NasaPowerSource(
            cache_dir=tmp_path / "empty", allow_live_query=False, stores={"merra2": store}
        )
        with pytest.raises(PowerCacheMiss, match="no cached POWER data"):
            src.daily_point("T2M", 38.5, -121.7, 2000, 2000)

    def test_a_populated_cache_answers_through_the_same_call(self, tmp_path, store) -> None:
        """The positive control. Without it the raise above would also pass for
        an adapter that can never return anything at all."""
        cache = tmp_path / "cache"
        warm = NasaPowerSource(cache_dir=cache, allow_live_query=True, stores={"merra2": store})
        first = warm.daily_point("T2M", 38.5, -121.7, 2000, 2000)

        cold = NasaPowerSource(cache_dir=cache, allow_live_query=False, stores={"merra2": store})
        second = cold.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        assert np.allclose(first.T2M.values, second.T2M.values)

    def test_an_unreadable_cache_entry_is_discarded_not_trusted(self, tmp_path, store) -> None:
        """A truncated NetCDF that reads as a permanent cache hit is #185."""
        cache = tmp_path / "cache"
        src = NasaPowerSource(cache_dir=cache, allow_live_query=True, stores={"merra2": store})
        src.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        written = next(cache.rglob("*.nc"))
        written.write_bytes(b"not a netcdf")

        # Live is allowed, so it refetches rather than raising.
        again = src.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        assert np.isfinite(again.T2M.values).all()

    def test_a_cached_read_never_reaches_the_coverage_manifest(self, tmp_path, store) -> None:
        """Regression (CR-1): coverage_end() is a live manifest fetch, and it
        used to run before the cache read on every call -- so an offline machine
        with a warm cache still stalled on a 30s network timeout. The coverage
        check now lives on the live-fetch branch; a cache hit must return without
        touching the network at all."""
        import urllib.request
        from unittest import mock

        cache = tmp_path / "cache"
        warm = NasaPowerSource(
            cache_dir=cache,
            allow_live_query=True,
            stores={"merra2": store},
            coverage={"merra2": "2001-12-31"},  # override => warming needs no network
        )
        warm.daily_point("T2M", 38.5, -121.7, 2000, 2000)

        cold = NasaPowerSource(cache_dir=cache, allow_live_query=False, stores={"merra2": store})
        with mock.patch.object(
            urllib.request,
            "urlopen",
            side_effect=AssertionError("offline cached read fetched the manifest"),
        ):
            ds = cold.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        assert "T2M" in ds.data_vars

    def test_a_cache_read_failing_with_a_backend_error_is_discarded(
        self, tmp_path, store, monkeypatch
    ) -> None:
        """Regression (CR-3): a corrupt NetCDF can raise a backend-specific type
        (netCDF4 / h5netcdf RuntimeError, etc.), not only OSError/ValueError. Any
        read failure on a disposable cache file must discard it and return None,
        never propagate -- otherwise the #185 permanent-cache-hit trap reopens on
        whichever backend the corrupt file happens to trip."""
        import xarray as xr

        cache = tmp_path / "cache"
        src = NasaPowerSource(cache_dir=cache, allow_live_query=True, stores={"merra2": store})
        src.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        written = next(cache.rglob("*.nc"))

        def boom(*a, **k):
            raise RuntimeError("HDF5 error: truncated file")

        monkeypatch.setattr(xr, "load_dataset", boom)
        # _read_cache keys on the snapped cell (F4), so read it back at the cell.
        clat, clon = src._snap_to_cell(38.5, -121.7, "merra2")
        assert src._read_cache(["T2M"], clat, clon, 2000, 2000, "merra2") is None
        assert not written.exists()  # discarded, not trusted

    def test_no_partial_file_survives_a_write(self, tmp_path, store) -> None:
        cache = tmp_path / "cache"
        src = NasaPowerSource(cache_dir=cache, allow_live_query=True, stores={"merra2": store})
        src.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        assert not list(cache.rglob("*.partial.*"))
        # Control: something WAS written, so the absence above is meaningful.
        assert list(cache.rglob("*.nc"))


class TestTheCacheKeysOnTheCell:
    """F4: the cache keys on the snapped POWER cell, not the raw request, so
    every point inside one ~55 km cell collapses to a single NetCDF and the cell
    the fetch reads is identical to the key."""

    def test_two_points_in_one_cell_share_a_cache_file(self, tmp_path, store) -> None:
        cache = tmp_path / "cache"
        src = NasaPowerSource(cache_dir=cache, allow_live_query=True, stores={"merra2": store})
        src.daily_point("T2M", 38.60, -121.70, 2000, 2000)
        src.daily_point("T2M", 38.55, -121.80, 2000, 2000)  # same 0.5 x 0.625 cell
        files = list(cache.rglob("*.nc"))
        assert len(files) == 1, files

    def test_points_in_different_cells_write_separate_files(self, tmp_path, store) -> None:
        """Control: distinct cells still get distinct files, so the collapse
        above is not just an adapter that writes one file for everything."""
        cache = tmp_path / "cache"
        src = NasaPowerSource(cache_dir=cache, allow_live_query=True, stores={"merra2": store})
        src.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        src.daily_point("T2M", 40.0, -120.0, 2000, 2000)
        assert len(list(cache.rglob("*.nc"))) == 2

    def test_the_original_request_is_still_recorded(self, source) -> None:
        """The snap changes the cache key and the cell read, not the provenance:
        the caller's original request stays on the result."""
        ds = source.daily_point("T2M", 38.61, -121.68, 2000, 2000)
        assert ds.attrs["requested_lat"] == 38.61
        assert ds.attrs["cell_lat"] == pytest.approx(38.5)


class TestTheDataSourceContract:
    def test_offline_readiness_follows_the_cache(self, tmp_path, store) -> None:
        cache = tmp_path / "cache"
        src = NasaPowerSource(cache_dir=cache, allow_live_query=True, stores={"merra2": store})
        assert not src.is_offline_ready()
        src.daily_point("T2M", 38.5, -121.7, 2000, 2000)
        assert src.is_offline_ready()

    def test_live_access_does_not_count_as_offline_ready(self, tmp_path, store) -> None:
        src = NasaPowerSource(
            cache_dir=tmp_path / "none", allow_live_query=True, stores={"merra2": store}
        )
        assert src.is_available()
        assert not src.is_offline_ready()

    def test_listing_variables_needs_live_access(self, tmp_path, store) -> None:
        """Regression (F2): opening the remote Zarr is a network act. On an
        allow_live_query=False source it must be refused, not performed silently
        -- available_variables() previously opened the store regardless of the
        flag, unlike daily_point() which gated correctly."""
        src = NasaPowerSource(
            cache_dir=tmp_path / "c", allow_live_query=False, stores={"merra2": store}
        )
        with pytest.raises(PowerCacheMiss, match="allow_live_query=False"):
            src.available_variables()

    def test_listing_variables_works_when_live_is_allowed(self, source) -> None:
        """Positive control: the refusal above is about the flag, not a store
        that can never be opened."""
        assert "T2M" in source.available_variables()

    def test_it_registers_under_its_name(self) -> None:
        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.data_sources.registry import get_source

        load_builtin_data_sources()
        assert get_source("nasa_power").name == "nasa_power"

    def test_its_metadata_key_resolves_in_the_sources_config(self) -> None:
        import yaml

        with open("config/sources.yaml") as fh:
            sources = yaml.safe_load(fh)["sources"]
        assert NasaPowerSource.source_metadata_key in sources
        assert sources["nasa_power"]["scoring_eligible"] is False


class TestProvenanceStatesTheMismatch:
    def test_describe_carries_only_the_collections_it_fronts(self, source) -> None:
        """CR-5: describe() must report resolutions for the stores THIS instance
        was built with, not the module-level set. The `source` fixture fronts
        merra2 only, so advertising syn1deg/srb here would cite collections it
        rejects with 'unknown collection'."""
        d = source.describe()
        assert d["scoring_eligible"] is False
        assert d["grid_resolution_deg"] == {"merra2": [0.5, 0.625]}
        assert "syn1deg" not in d["grid_resolution_deg"]
        # The framework's own grid, quoted alongside so the gap is visible in
        # any provenance block without going to look it up.
        assert d["loca2_resolution_deg"] == pytest.approx(0.03125)

    def test_describe_reports_every_collection_a_full_source_fronts(self, tmp_path) -> None:
        """Control for CR-5: a default source fronts all three stores, so its
        provenance carries all three resolutions. describe() opens nothing, so
        this needs no network."""
        d = NasaPowerSource(cache_dir=tmp_path / "c", allow_live_query=False).describe()
        assert d["grid_resolution_deg"]["merra2"] == [0.5, 0.625]
        assert d["grid_resolution_deg"]["syn1deg"] == [1.0, 1.0]
        assert d["grid_resolution_deg"]["srb"] == [1.0, 1.0]

    def test_power_really_is_far_coarser(self) -> None:
        """Asserted rather than assumed, because it is the entire reason this
        source is not allowed to score."""
        for res_lat, _ in POWER_RESOLUTION_DEG.values():
            assert res_lat / LOCA2_RESOLUTION_DEG >= 16

    def test_the_real_store_urls_are_anonymous_https(self) -> None:
        for url in POWER_STORES.values():
            assert url.startswith("https://nasa-power.s3.us-west-2.amazonaws.com/")
            assert url.endswith(".zarr")


class TestItCannotBecomeAScoringInput:
    def test_no_hazard_imports_this_source(self) -> None:
        """The structural guarantee. POWER at ~55 km cannot inform a
        building-scale score, and a comment saying so is not enforcement."""
        offenders = []
        for path in pathlib.Path("cal_resilience/hazards").rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                mod = None
                if isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                elif isinstance(node, ast.Import):
                    mod = " ".join(a.name for a in node.names)
                if mod and "_nasa_power" in mod:
                    offenders.append(f"{path}:{node.lineno}")
        assert not offenders, (
            "NASA POWER is a cross-check at ~55 km, not a scoring input at 3 km. "
            f"Imported by: {offenders}"
        )

    def test_the_hazard_config_does_not_name_it(self) -> None:
        import yaml

        with open("config/hazards.yaml") as fh:
            raw = yaml.safe_load(fh)
        assert "nasa_power" not in str(raw)
        # Control: the file does name other sources, so the absence is real.
        assert "cal_adapt" in str(raw)


class TestTheNanTailCannotBeReturnedAsData:
    """The POWER Zarr time axes are pre-allocated and NaN-filled.

    Verified against the real bucket: the daily merra2 axis runs to 2029-12-31
    while `last_available.json` reports real data through 2026-07-31 -- 1,249
    trailing days of nothing. `.sel(time=slice(...))` past the real end returns
    those silently, at full length.

    A validation that compared against that tail would report either perfect
    agreement or none, and neither reads as an error. So the bound comes from
    the manifest, not from `ds.time[-1]`, which is a lie by construction.
    """

    @pytest.fixture
    def tailed(self, tmp_path):
        """A store whose axis runs two years past its real data."""
        lat = np.arange(37.0, 39.5, 0.5)
        lon = np.arange(-122.0, -120.0, 0.625)
        time = pd.date_range("2000-01-01", "2002-12-31", freq="D")
        vals = np.random.default_rng(1).normal(15.0, 5.0, (len(time), len(lat), len(lon)))
        vals[time > pd.Timestamp("2001-06-30")] = np.nan  # the pre-allocated tail
        ds = xr.Dataset(
            {"T2M": (("time", "lat", "lon"), vals)},
            coords={"time": time, "lat": lat, "lon": lon},
        )
        path = tmp_path / "tailed.zarr"
        ds.to_zarr(path, consolidated=True)
        return str(path)

    def test_a_request_past_real_coverage_raises(self, tmp_path, tailed) -> None:
        src = NasaPowerSource(
            cache_dir=tmp_path / "c",
            allow_live_query=True,
            stores={"merra2": tailed},
            coverage={"merra2": "2001-06-30"},
        )
        with pytest.raises(PowerCoverageError, match="2001-06-30"):
            src.daily_point("T2M", 38.0, -121.5, 2000, 2002)

    def test_a_request_ending_in_the_partial_final_year_raises(self, tmp_path, tailed) -> None:
        """Regression (F1): coverage ends mid-year (2001-06-30) and the request
        asks for that whole year through 2001-12-31. The old year-granular check
        (`year(last) < end_year` -> `2001 < 2001` False) let it through and
        returned the Jul-Dec NaN tail as data. A full-date comparison must raise.
        """
        src = NasaPowerSource(
            cache_dir=tmp_path / "c",
            allow_live_query=True,
            stores={"merra2": tailed},
            coverage={"merra2": "2001-06-30"},
        )
        with pytest.raises(PowerCoverageError, match="2001-06-30"):
            src.daily_point("T2M", 38.0, -121.5, 2000, 2001)

    def test_a_request_inside_coverage_returns_finite_data(self, tmp_path, tailed) -> None:
        """The control. Without it the raise above would also pass for an
        adapter that refuses every request."""
        src = NasaPowerSource(
            cache_dir=tmp_path / "c",
            allow_live_query=True,
            stores={"merra2": tailed},
            coverage={"merra2": "2001-06-30"},
        )
        ds = src.daily_point("T2M", 38.0, -121.5, 2000, 2000)
        assert ds.sizes["time"] == 366
        assert np.isfinite(ds.T2M.values).all()

    def test_the_error_explains_why_the_axis_is_longer(self, tmp_path, tailed) -> None:
        src = NasaPowerSource(
            cache_dir=tmp_path / "c",
            allow_live_query=True,
            stores={"merra2": tailed},
            coverage={"merra2": "2001-06-30"},
        )
        with pytest.raises(PowerCoverageError, match="NaN-filled"):
            src.daily_point("T2M", 38.0, -121.5, 2000, 2002)

    def test_without_a_manifest_the_check_is_skipped_not_failed(self, tmp_path, tailed) -> None:
        """Failing closed on a network hiccup would be worse than the tail."""
        src = NasaPowerSource(
            cache_dir=tmp_path / "c",
            allow_live_query=True,
            stores={"merra2": tailed},
            coverage={},  # manifest present but empty -> no bound known
        )
        ds = src.daily_point("T2M", 38.0, -121.5, 2000, 2000)
        assert ds.sizes["time"] == 366


class TestTheStartOfCoverageIsBounded:
    """Symmetric to the NaN-tail guard (F3). Each store has a first real year
    (merra2 1981, syn1deg 2001, srb 1984); a request reaching before it returns
    a silently-shortened series (xarray slices from the axis start), so it is
    refused rather than truncated quietly."""

    def test_a_request_before_the_first_year_raises(self, source) -> None:
        with pytest.raises(PowerCoverageError, match="starts at 1981"):
            source.daily_point("T2M", 38.5, -121.7, 1970, 2000)

    def test_a_request_at_or_after_the_start_is_allowed(self, tmp_path, store) -> None:
        """Control: a start within coverage is not refused. A coverage override
        keeps the tail check network-free so this isolates the start bound."""
        src = NasaPowerSource(
            cache_dir=tmp_path / "c",
            allow_live_query=True,
            stores={"merra2": store},
            coverage={"merra2": "2001-12-31"},
        )
        ds = src.daily_point("T2M", 38.5, -121.7, 2000, 2000)  # 2000 >= 1981
        assert ds.sizes["time"] == 366


class TestSolarIsTwoStoresWithASeam:
    """POWER's *API* presents solar as one 1984-present series. The Zarr does
    not: GEWEX SRB is frozen at 2000-12-31 and CERES SYN1deg starts 2001-01-01.
    Both facts confirmed against the bucket manifest."""

    def test_srb_is_reachable_as_its_own_collection(self) -> None:
        assert "srb" in POWER_STORES
        assert POWER_STORES["srb"].endswith("power_srb_daily_temporal_lst.zarr")

    def test_srb_and_syn1deg_are_separate_never_spliced(self) -> None:
        """A sensor-lineage discontinuity silently concatenated into the middle
        of a trend comparison is how a validation produces a confident wrong
        answer. They are distinct keys; joining them is a caller's decision."""
        assert POWER_STORES["srb"] != POWER_STORES["syn1deg"]
        src = pathlib.Path("cal_resilience/data_sources/_nasa_power.py").read_text()
        assert "never auto-spliced" in src

    def test_both_solar_stores_are_one_degree(self) -> None:
        assert POWER_RESOLUTION_DEG["srb"] == (1.0, 1.0)
        assert POWER_RESOLUTION_DEG["syn1deg"] == (1.0, 1.0)


class TestTheCoverageManifestIsParsedDefensively:
    """`last_available.json` is not uniformly shaped.

    Alongside seven per-collection dicts it carries a scalar `updated`
    timestamp. Calling `.get()` on that raises, and since the parse is wrapped
    in a try/except the failure degrades to "range check skipped" -- quietly
    surrendering the NaN-tail protection. The first version of this parser hit
    exactly that and appeared to work only because `merra2` is parsed before
    `updated` in insertion order.
    """

    def test_a_scalar_entry_does_not_abort_the_parse(self, tmp_path, store) -> None:
        import json
        import urllib.request
        from unittest import mock

        manifest = {
            # deliberately BEFORE merra2, which is what insertion order
            # protected the original bug from
            "updated": "2026-09-22 17:00:15",
            "merra2": {"temporal": {"daily": {"lst": "2026-07-31"}}},
            "syn1deg": {"temporal": {"daily": {"lst": "2026-06-29"}}},
        }

        class _Resp:
            def read(self):
                return json.dumps(manifest).encode()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        src = NasaPowerSource(
            cache_dir=tmp_path / "c", allow_live_query=True, stores={"merra2": store}
        )
        with (
            mock.patch.object(urllib.request, "urlopen", return_value=_Resp()),
            mock.patch.object(json, "load", lambda fh: manifest),
        ):
            assert src.coverage_end("merra2") == "2026-07-31"
            assert src.coverage_end("syn1deg") == "2026-06-29"

    def test_a_failed_manifest_read_is_retried_not_memoized(self, tmp_path, store) -> None:
        """F5: a transient manifest failure returns None for that call but does
        not stick -- the next call retries -- rather than memoising an empty dict
        and disabling the NaN-tail guard for the instance's whole life."""
        import json
        import urllib.request
        from unittest import mock

        src = NasaPowerSource(
            cache_dir=tmp_path / "c", allow_live_query=True, stores={"merra2": store}
        )
        manifest = {"merra2": {"temporal": {"daily": {"lst": "2026-07-31"}}}}

        class _Resp:
            def read(self):
                return json.dumps(manifest).encode()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.object(urllib.request, "urlopen", side_effect=OSError("boom")):
            assert src.coverage_end("merra2") is None  # failed, not memoised
        with (
            mock.patch.object(urllib.request, "urlopen", return_value=_Resp()),
            mock.patch.object(json, "load", lambda fh: manifest),
        ):
            assert src.coverage_end("merra2") == "2026-07-31"  # retried, succeeded

    def test_an_explicit_override_needs_no_network(self, tmp_path, store) -> None:
        """The control: coverage is reachable by a path that cannot fail, so
        the assertions above are about parsing and not about connectivity."""
        src = NasaPowerSource(
            cache_dir=tmp_path / "c",
            allow_live_query=True,
            stores={"merra2": store},
            coverage={"merra2": "2020-12-31"},
        )
        assert src.coverage_end("merra2") == "2020-12-31"
