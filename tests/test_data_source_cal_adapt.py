"""Unit tests for :mod:`cal_resilience.data_sources.cal_adapt`.

Only the scenario/variable translator and cache plumbing are exercised in
the default (fast) suite. The live-fetch integration test is marked
``slow``; run it explicitly with ``pytest -m slow``.
"""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pytest
import xarray as xr

from cal_resilience.data_sources.cal_adapt import (
    CalAdaptSource,
    snap_to_loca2_cell,
    translate_scenario,
    translate_variable,
)


class TestScenarioTranslation:
    @pytest.mark.parametrize(
        "alias,expected",
        [
            ("ssp3-7.0", "SSP 3-7.0"),
            ("ssp370", "SSP 3-7.0"),
            ("SSP3-7.0", "SSP 3-7.0"),
            ("ssp2-4.5", "SSP 2-4.5"),
            ("ssp245", "SSP 2-4.5"),
            ("ssp5-8.5", "SSP 5-8.5"),
            ("ssp585", "SSP 5-8.5"),
            ("historical", "Historical Climate"),
            ("SSP 3-7.0", "SSP 3-7.0"),  # pass-through
        ],
    )
    def test_translate_known_aliases(self, alias: str, expected: str) -> None:
        assert translate_scenario(alias) == expected

    def test_translate_unknown_raises(self) -> None:
        with pytest.raises(KeyError):
            translate_scenario("rcp8.5-legacy")


class TestVariableTranslation:
    def test_tasmax(self) -> None:
        assert translate_variable("tasmax") == "Maximum air temperature at 2m"

    def test_display_name_passthrough(self) -> None:
        assert translate_variable("Precipitation (total)") == "Precipitation (total)"

    def test_unknown_raises(self) -> None:
        with pytest.raises(KeyError):
            translate_variable("nonexistent_variable")


class TestCalAdaptSourceContract:
    def test_source_metadata_key(self) -> None:
        src = CalAdaptSource(cache_dir=None)
        assert src.source_metadata_key == "cal_adapt_analytics_engine"
        assert src.name == "cal_adapt"

    def test_is_available_returns_bool(self) -> None:
        src = CalAdaptSource(cache_dir=None)
        assert isinstance(src.is_available(), bool)

    def test_describe_has_stable_keys(self) -> None:
        src = CalAdaptSource(cache_dir=None, resolution="9 km")
        meta = src.describe()
        assert meta["source_metadata_key"] == "cal_adapt_analytics_engine"
        assert meta["resolution"] == "9 km"
        assert "assessment" in meta


class TestFetchPointMocked:
    """Climakitae-path tests. Pinned to fetch_backend='climakitae'
    explicitly so they keep exercising the legacy path even after
    direct_s3 became the default in 2026-04-30."""

    def test_fetch_point_translates_variable_and_scenario(self) -> None:
        src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
        fake_result = xr.DataArray(np.arange(10), dims=["time"])
        with patch(
            "climakitae.core.data_interface.get_data", return_value=fake_result
        ) as patched_get_data:
            out = src.fetch_point(
                variable="tasmax",
                lat=38.58,
                lon=-121.49,
                scenario="ssp3-7.0",
                start_year=2031,
                end_year=2060,
            )
        assert out is fake_result
        kwargs = patched_get_data.call_args.kwargs
        assert kwargs["variable"] == "Maximum air temperature at 2m"
        assert kwargs["scenario"] == "SSP 3-7.0"
        assert kwargs["resolution"] == "3 km"
        assert kwargs["timescale"] == "daily"
        assert kwargs["downscaling_method"] == "Statistical"
        assert kwargs["time_slice"] == (2031, 2060)
        lat_lo, lat_hi = kwargs["latitude"]
        lon_lo, lon_hi = kwargs["longitude"]
        assert lat_lo < 38.58 < lat_hi
        assert lon_lo < -121.49 < lon_hi

    def test_fetch_point_raises_on_none(self) -> None:
        src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
        with (
            patch("climakitae.core.data_interface.get_data", return_value=None),
            pytest.raises(RuntimeError),
        ):
            src.fetch_point(
                variable="tasmax",
                lat=0.0,
                lon=0.0,
                scenario="historical",
                start_year=1961,
                end_year=1990,
            )

    def test_fetch_point_unknown_scenario_raises(self) -> None:
        src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
        with pytest.raises(KeyError):
            src.fetch_point(
                variable="tasmax",
                lat=0.0,
                lon=0.0,
                scenario="rcp-something",
                start_year=2031,
                end_year=2060,
            )


class TestFetchPointCached:
    """Cache-plumbing tests pinned to fetch_backend='climakitae' for the
    same reason as TestFetchPointMocked above."""

    def test_cached_second_call_hits_cache(self, tmp_path) -> None:
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="climakitae")
        fake_result = xr.Dataset(
            {"tasmax": (("time",), np.arange(5, dtype="float64"))},
            coords={"time": np.arange(5)},
        )
        calls = {"n": 0}

        def _stub(**kwargs):
            calls["n"] += 1
            return fake_result

        with patch("climakitae.core.data_interface.get_data", side_effect=_stub):
            a = src.fetch_point_cached(
                variable="tasmax",
                lat=38.58,
                lon=-121.49,
                scenario="ssp3-7.0",
                start_year=2031,
                end_year=2032,
            )
            b = src.fetch_point_cached(
                variable="tasmax",
                lat=38.58,
                lon=-121.49,
                scenario="ssp3-7.0",
                start_year=2031,
                end_year=2032,
            )
        assert calls["n"] == 1
        xr.testing.assert_identical(a, b)


@pytest.mark.slow
def test_live_fetch_sacramento_tasmax_one_year() -> None:
    """Real fetch from Cal-Adapt via climakitae. Skipped unless ``-m slow``.

    Pinned to fetch_backend='climakitae' explicitly — the test exists to
    guard against regressions in the legacy path; direct_s3 has its own
    live test via test_fetch_point_via_zarr_live_s3_integration in
    test_data_source_cal_adapt_zarr.py.
    """
    src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
    try:
        result = src.fetch_point(
            variable="tasmax",
            lat=38.58,
            lon=-121.49,
            scenario="ssp3-7.0",
            start_year=2031,
            end_year=2031,
        )
    except Exception as exc:  # pragma: no cover
        pytest.xfail(f"live Cal-Adapt fetch failed: {exc!r}")
        return
    # climakitae returns a DataArray
    assert result is not None
    assert hasattr(result, "dims")
    # Daily data for one year should have 365 or 366 timesteps
    if "time" in getattr(result, "dims", ()):
        assert result.sizes["time"] >= 300


@pytest.mark.slow
def test_live_fetch_sacramento_wspeed_one_year() -> None:
    """Confirm the LOCA2-Hybrid catalog serves daily 10 m wind speed.

    Round 2's high_wind hazard depends on the ``wspeed`` variable
    (display name "Wind speed at 10m"). This test guards against silent
    catalog drift — if Cal-Adapt republishes the wind dataset under a
    different name, the high_wind hazard fails fast in CI rather than
    quietly returning an empty result. Skipped unless ``-m slow``.

    Pinned to fetch_backend='climakitae' for the legacy-path regression.
    """
    src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
    try:
        result = src.fetch_point(
            variable="wspeed",
            lat=38.58,
            lon=-121.49,
            scenario="ssp3-7.0",
            start_year=2031,
            end_year=2031,
        )
    except Exception as exc:  # pragma: no cover
        pytest.xfail(f"live Cal-Adapt wspeed fetch failed: {exc!r}")
        return
    assert result is not None
    assert hasattr(result, "dims")
    if "time" in getattr(result, "dims", ()):
        assert result.sizes["time"] >= 300
    # Sanity range check: daily-mean 10 m wind in California should sit
    # comfortably below 50 m/s (storm-of-record territory) and above 0.
    import numpy as np

    arr = np.asarray(result.values).ravel()
    arr = arr[~np.isnan(arr)]
    if arr.size:
        assert float(arr.min()) >= 0.0
        assert float(arr.max()) < 50.0


# ----------------------------------------------------------------------
# Backend selection (Option D Milestone 3)
# ----------------------------------------------------------------------


class TestFetchBackendSelection:
    """The fetch_backend constructor flag chooses between climakitae
    (default, status quo) and direct_s3 (Option D)."""

    def test_default_backend_is_direct_s3(self) -> None:
        """As of 2026-04-30 the default flipped from climakitae to direct_s3
        after parity validation against the on-disk cell cache."""
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None)
        assert src._fetch_backend == "direct_s3"
        assert src.describe()["fetch_backend"] == "direct_s3"
        assert src.describe()["client"] == "xarray.open_zarr"

    def test_climakitae_backend_advertised_in_describe(self) -> None:
        """The legacy climakitae backend is still selectable for hourly /
        monthly / WRF cases the direct_s3 path doesn't yet cover."""
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
        assert src._fetch_backend == "climakitae"
        assert src.describe()["fetch_backend"] == "climakitae"
        assert src.describe()["client"] == "climakitae"

    def test_direct_s3_backend_advertised_in_describe(self) -> None:
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        assert src._fetch_backend == "direct_s3"
        assert src.describe()["fetch_backend"] == "direct_s3"
        assert src.describe()["client"] == "xarray.open_zarr"

    def test_invalid_backend_raises_valueerror(self) -> None:
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        with pytest.raises(ValueError, match="fetch_backend must be one of"):
            CalAdaptSource(cache_dir=None, fetch_backend="legacy")  # type: ignore[arg-type]

    def test_direct_s3_dispatches_to_fetch_via_zarr(self) -> None:
        """fetch_point with direct_s3 must call fetch_point_via_zarr,
        not the climakitae get_data path."""
        from unittest.mock import patch

        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        sentinel = object()
        with (
            patch(
                "cal_resilience.data_sources._cal_adapt_zarr.fetch_point_via_zarr",
                return_value=sentinel,
            ) as fake_fetch,
            patch("cal_resilience.data_sources._cal_adapt_zarr.ZarrCatalog") as fake_catalog_cls,
        ):
            catalog_instance = fake_catalog_cls.return_value
            got = src.fetch_point(
                variable="tasmax",
                lat=37.7793,
                lon=-122.4193,
                scenario="historical",
                start_year=1990,
                end_year=1990,
            )
        assert got is sentinel
        fake_fetch.assert_called_once()
        # First positional arg is the catalog instance
        call_args = fake_fetch.call_args
        assert call_args.args[0] is catalog_instance
        # Fetch axes pass through correctly
        kwargs = call_args.kwargs
        assert kwargs["variable"] == "tasmax"
        assert kwargs["scenario"] == "historical"
        assert kwargs["start_year"] == 1990
        assert kwargs["end_year"] == 1990

    def test_direct_s3_rejects_non_daily_timescale(self) -> None:
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        with pytest.raises(NotImplementedError, match="timescale='daily' only"):
            src.fetch_point(
                variable="tasmax",
                lat=37.7793,
                lon=-122.4193,
                scenario="historical",
                start_year=1990,
                end_year=1990,
                timescale="hourly",
            )

    def test_direct_s3_rejects_dynamical_downscaling(self) -> None:
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        with pytest.raises(NotImplementedError, match="LOCA2-Hybrid"):
            src.fetch_point(
                variable="tasmax",
                lat=37.7793,
                lon=-122.4193,
                scenario="historical",
                start_year=1990,
                end_year=1990,
                downscaling_method="Dynamical",
            )

    def test_direct_s3_lazy_loads_catalog_only_once(self) -> None:
        """The Zarr catalog is loaded lazily and reused across fetches."""
        from unittest.mock import patch

        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        with (
            patch(
                "cal_resilience.data_sources._cal_adapt_zarr.fetch_point_via_zarr",
                return_value=object(),
            ),
            patch("cal_resilience.data_sources._cal_adapt_zarr.ZarrCatalog") as fake_catalog_cls,
        ):
            # Two fetches, expect a single ZarrCatalog construction.
            src.fetch_point(
                variable="tasmax",
                lat=37.7,
                lon=-122.4,
                scenario="historical",
                start_year=1990,
                end_year=1990,
            )
            src.fetch_point(
                variable="tasmin",
                lat=37.7,
                lon=-122.4,
                scenario="historical",
                start_year=1990,
                end_year=1990,
            )
        assert fake_catalog_cls.call_count == 1

    def test_climakitae_backend_does_not_load_zarr_catalog(self) -> None:
        """The legacy climakitae backend never touches cae-zarr.csv."""
        from unittest.mock import patch

        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
        with (
            patch("cal_resilience.data_sources._cal_adapt_zarr.ZarrCatalog") as fake_catalog_cls,
            patch("climakitae.core.data_interface.get_data", return_value=object()),
        ):
            src.fetch_point(
                variable="tasmax",
                lat=37.7,
                lon=-122.4,
                scenario="historical",
                start_year=1990,
                end_year=1990,
            )
        fake_catalog_cls.assert_not_called()


# ----------------------------------------------------------------------
# Climakitae vs direct_s3 parity (slow)
# ----------------------------------------------------------------------


@pytest.mark.slow
def test_backend_parity_for_one_cell_one_year() -> None:
    """End-to-end: fetch the same (variable, scenario, year, cell) tuple
    via both backends and assert numerical agreement.

    Both paths read the same LOCA2-Hybrid Zarr stores; the only
    differences are the access layer (climakitae intake-esm vs direct
    xr.open_zarr) and the cell-selection strategy (bounding box vs
    nearest). Numerical output should match within tight tolerance
    for any cell whose nearest LOCA2-Hybrid grid point sits inside
    the climakitae bounding box. Skips by default; runs with `-m slow`.
    """
    from cal_resilience.data_sources.cal_adapt import CalAdaptSource

    src_a = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
    src_d = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")

    try:
        a = src_a.fetch_point(
            variable="tasmax",
            lat=37.7793,
            lon=-122.4193,
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
        d = src_d.fetch_point(
            variable="tasmax",
            lat=37.7793,
            lon=-122.4193,
            scenario="historical",
            start_year=1990,
            end_year=1990,
        )
    except Exception as exc:  # pragma: no cover
        pytest.xfail(f"backend parity fetch failed: {exc!r}")
        return

    # Same ensemble: both backends must return the same simulations.
    assert sorted(map(str, a.simulation.values)) == sorted(map(str, d.simulation.values))

    # climakitae returns a lat/lon bounding box (2 x 2 at 1/32 deg, some cells
    # masked); direct_s3 returns the single nearest cell. Flattening both, as
    # this test once did, compared 3 x 70 values against 70 (#26). Instead,
    # each simulation's direct value must be one of its bounding-box cells.
    a_mean = a.mean(dim="time")
    if "scenario" in a_mean.dims:
        a_mean = a_mean.isel(scenario=0, drop=True)
    d_mean = d.mean(dim="time")
    a_mean = a_mean.sel(simulation=d_mean.simulation)
    spatial = [dim for dim in a_mean.dims if dim != "simulation"]
    closest = abs(a_mean - d_mean).min(dim=spatial, skipna=True)
    worst = float(closest.max())
    assert worst < 1e-3, f"backend mismatch {worst:.4f} K - investigate"


class TestFetchWatchdog:
    """The per-fetch wall-clock watchdog turns a hung cold-cell S3 read into a
    prompt TimeoutError so the pipeline records a failure and moves on, instead
    of wedging the whole run (a cache HIT never fetches, so it is never bounded)."""

    def test_slow_fetch_times_out(self) -> None:
        import time

        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_timeout_s=1)

        def _slow(**_kwargs):
            time.sleep(5)  # simulate a hung S3 read

        with (
            patch.object(src, "_fetch_via_zarr", side_effect=_slow),
            pytest.raises(TimeoutError, match="wall-clock"),
        ):
            src.fetch_point("tasmax", 38.0, -121.0, "historical", 1961, 1990)

    def test_zero_timeout_disables_watchdog(self) -> None:
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_timeout_s=0)
        sentinel = object()
        with patch.object(src, "_fetch_via_zarr", return_value=sentinel):
            assert src.fetch_point("tasmax", 38.0, -121.0, "historical", 1961, 1990) is sentinel

    def test_fast_fetch_unaffected(self) -> None:
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=None, fetch_timeout_s=30)
        sentinel = object()
        with patch.object(src, "_fetch_via_zarr", return_value=sentinel):
            assert src.fetch_point("pr", 34.0, -118.0, "ssp3-7.0", 2031, 2060) is sentinel


# --------------------------------------------------------------------------- #
# Cache-write atomicity and self-healing (#185)
# --------------------------------------------------------------------------- #
class TestCacheIntegrity:
    """An interrupted write used to leave a truncated NetCDF at the final cache
    path, and `fetch_point_cached` gates on existence alone -- so the corpse
    read as a valid hit forever and the spec could never recover. Seen in the
    wild as `OSError(-101, 'NetCDF: HDF error')` two runs after the kill that
    caused it."""

    @staticmethod
    def _series() -> xr.DataArray:
        return xr.DataArray(np.arange(10, dtype=float), dims="time", name="tasmax")

    def test_write_is_atomic_and_round_trips(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        from cal_resilience.data_sources.cal_adapt import (
            _load_cached_dataarray,
            _save_cached_dataarray,
        )

        dest = tmp_path / "cell.nc"
        _save_cached_dataarray(self._series(), dest)
        assert dest.exists()
        assert list(_load_cached_dataarray(dest).values) == list(self._series().values)
        # No temp files left behind.
        assert not list(tmp_path.glob("*.partial*"))

    def test_interrupted_write_leaves_no_corpse(self, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """The failure mode that started this: a kill part-way through the write.
        The destination must not exist afterwards, so the next run re-fetches
        instead of reading a truncated file."""
        from cal_resilience.data_sources import cal_adapt as ca

        dest = tmp_path / "cell.nc"
        real_replace = ca.os.replace

        def boom(src, dst):  # simulate a kill landing before the rename
            raise TimeoutError("cal_adapt fetch exceeded wall-clock (hung S3 read)")

        monkeypatch.setattr(ca.os, "replace", boom)
        with pytest.raises(TimeoutError):
            ca._save_cached_dataarray(self._series(), dest)

        assert not dest.exists(), "a partial write must not land at the cache path"
        assert not list(tmp_path.glob("*.partial*")), "temp file must be cleaned up"
        monkeypatch.setattr(ca.os, "replace", real_replace)

    def test_unreadable_cache_is_discarded(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        """Self-healing for files corrupted before the atomic write landed."""
        from cal_resilience.data_sources.cal_adapt import discard_unreadable_cache

        corpse = tmp_path / "truncated.nc"
        corpse.write_bytes(b"\x89HDF\r\n\x1a\n" + b"\x00" * 32)  # header, then nothing
        assert discard_unreadable_cache(corpse) is True
        assert not corpse.exists()

    def test_readable_cache_is_kept(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        from cal_resilience.data_sources.cal_adapt import (
            _save_cached_dataarray,
            discard_unreadable_cache,
        )

        good = tmp_path / "good.nc"
        _save_cached_dataarray(self._series(), good)
        assert discard_unreadable_cache(good) is False
        assert good.exists(), "a valid cache file must never be deleted"


# --------------------------------------------------------------------------- #
# Store-major many-point fetch (#189)
# --------------------------------------------------------------------------- #
def _series(seed: float) -> xr.DataArray:
    return xr.DataArray(
        np.arange(5, dtype="float64") + seed,
        dims=("time",),
        coords={"time": np.arange(5)},
        name="tasmax",
    )


class TestFetchPointsCached:
    """The cache contract is what makes #189 safe to adopt.

    Whichever route produced a cell -- one-at-a-time or store-major -- the file
    on disk and the array returned must be the same, because every reader
    downstream is built on that assumption.
    """

    def test_writes_the_same_cache_files_as_the_single_point_path(self, tmp_path) -> None:
        pts = [(38.58, -121.49), (37.78, -122.42), (34.05, -118.24)]
        kw = dict(variable="tasmax", scenario="ssp3-7.0", start_year=2031, end_year=2032)

        one = CalAdaptSource(cache_dir=tmp_path / "one", fetch_backend="direct_s3")
        with patch.object(CalAdaptSource, "fetch_point", side_effect=lambda *a, **k: _series(a[1])):
            singles = [one.fetch_point_cached(lat=la, lon=lo, **kw) for la, lo in pts]

        many = CalAdaptSource(cache_dir=tmp_path / "many", fetch_backend="direct_s3")
        with patch.object(
            CalAdaptSource,
            "fetch_points",
            side_effect=lambda *a, **k: [_series(p[0]) for p in a[1]],
        ):
            batched = many.fetch_points_cached(points=pts, **kw)

        for a, b in zip(singles, batched, strict=True):
            xr.testing.assert_identical(a, b)

        rel_one = sorted(p.relative_to(tmp_path / "one") for p in (tmp_path / "one").rglob("*.nc"))
        rel_many = sorted(
            p.relative_to(tmp_path / "many") for p in (tmp_path / "many").rglob("*.nc")
        )
        assert rel_one == rel_many, "cache layout diverged between the two routes"
        assert len(rel_many) == len(pts)

    def test_points_in_one_cell_collapse_to_a_single_fetch(self, tmp_path) -> None:
        """CDCR is 3,739 facilities on 38 cells. If this regresses, the
        store-major path is doing 98x the work it needs to."""
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        pts = [(38.5800, -121.4900), (38.5801, -121.4901), (38.5802, -121.4899)]
        asked: list[list[tuple[float, float]]] = []

        def _stub(_self, _var, points, *a, **k):
            asked.append(list(points))
            return [_series(p[0]) for p in points]

        with patch.object(CalAdaptSource, "fetch_points", _stub):
            out = src.fetch_points_cached(
                variable="tasmax",
                points=pts,
                scenario="ssp3-7.0",
                start_year=2031,
                end_year=2032,
            )
        assert len(asked) == 1 and len(asked[0]) == 1, f"expected 1 fetch, got {asked}"
        assert len(out) == 3
        for a in out[1:]:
            xr.testing.assert_identical(out[0], a)
        assert len(list(tmp_path.rglob("*.nc"))) == 1

    def test_only_misses_are_fetched(self, tmp_path) -> None:
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        pts = [(38.58, -121.49), (37.78, -122.42)]
        kw = dict(variable="tasmax", scenario="ssp3-7.0", start_year=2031, end_year=2032)

        with patch.object(CalAdaptSource, "fetch_point", side_effect=lambda *a, **k: _series(a[1])):
            src.fetch_point_cached(lat=pts[0][0], lon=pts[0][1], **kw)

        asked: list[list[tuple[float, float]]] = []

        def _stub(_self, _var, points, *a, **k):
            asked.append(list(points))
            return [_series(p[0]) for p in points]

        with patch.object(CalAdaptSource, "fetch_points", _stub):
            out = src.fetch_points_cached(points=pts, **kw)

        assert asked == [[pts[1]]], "the warm cell should not have been refetched"
        assert len(out) == 2

    def test_unreadable_cache_is_a_miss_not_a_failure(self, tmp_path) -> None:
        """#185, on the store-major path too. A truncated NetCDF from an
        interrupted write must not become a permanent hit."""
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        kw = dict(variable="tasmax", scenario="ssp3-7.0", start_year=2031, end_year=2032)
        path = src.cell_cache_path(
            "tasmax", "ssp3-7.0", 2031, 2032, *snap_to_loca2_cell(38.58, -121.49)
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a netcdf")

        with patch.object(
            CalAdaptSource,
            "fetch_points",
            side_effect=lambda *a, **k: [_series(p[0]) for p in a[1]],
        ):
            out = src.fetch_points_cached(points=[(38.58, -121.49)], **kw)

        assert len(out) == 1
        xr.testing.assert_identical(out[0], _series(38.58))

    def test_empty_points_is_not_an_error(self, tmp_path) -> None:
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        assert (
            src.fetch_points_cached(
                variable="tasmax", points=[], scenario="ssp3-7.0", start_year=2031, end_year=2032
            )
            == []
        )


class TestFetchPoints:
    """Direct cover for the uncached many-point entry point.

    These exist because the first version of this method read a `_backend`
    attribute that does not exist, and every test above patched `fetch_points`
    wholesale -- so the bug survived a green suite and only surfaced on a live
    fetch. Anything that dispatches on the backend needs a test that actually
    reaches the dispatch.
    """

    def test_direct_s3_delegates_to_the_store_major_reader(self, monkeypatch) -> None:
        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        monkeypatch.setattr(CalAdaptSource, "_get_zarr_catalog", lambda self: "CATALOG")
        seen: dict[str, object] = {}

        def _stub(catalog, **kw):
            seen.update(kw)
            seen["catalog"] = catalog
            return [_series(p[0]) for p in kw["points"]]

        monkeypatch.setattr(
            "cal_resilience.data_sources._cal_adapt_zarr.fetch_points_via_zarr", _stub
        )
        pts = [(38.58, -121.49), (37.78, -122.42)]
        out = src.fetch_points("tasmax", pts, "ssp3-7.0", 2031, 2032, batch=7)

        assert len(out) == 2
        assert seen["catalog"] == "CATALOG"
        assert seen["points"] == pts
        assert seen["batch"] == 7

    def test_climakitae_backend_falls_back_to_a_loop(self) -> None:
        """climakitae has no multi-point entry point. Correct, just not faster."""
        src = CalAdaptSource(cache_dir=None, fetch_backend="climakitae")
        pts = [(38.58, -121.49), (37.78, -122.42)]
        with patch.object(
            CalAdaptSource, "fetch_point", side_effect=lambda *a, **k: _series(a[1])
        ) as m:
            out = src.fetch_points("tasmax", pts, "ssp3-7.0", 2031, 2032)
        assert m.call_count == 2
        assert len(out) == 2

    def test_non_daily_raises_the_same_error_as_the_single_point_path(self) -> None:
        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        with pytest.raises(NotImplementedError, match="daily"):
            src.fetch_points(
                "tasmax", [(38.58, -121.49)], "ssp3-7.0", 2031, 2032, timescale="hourly"
            )

    def test_empty_points_is_not_an_error(self) -> None:
        src = CalAdaptSource(cache_dir=None, fetch_backend="direct_s3")
        assert src.fetch_points("tasmax", [], "ssp3-7.0", 2031, 2032) == []
