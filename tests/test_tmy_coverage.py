"""Coverage tests for the climakitae-facing internals of ``tmy.py``.

The existing ``test_weather_library_tmy.py`` suite exercises the pure
pandas reducer (``_aggregate``), the ``_dedup_time_index`` helper, and
``generate`` with ``_build_tmy`` stubbed. It never drives two paths that
only touch climakitae:

* ``_ensure_climakitae_time_dedup_patch`` — the idempotent monkeypatch
  that wraps four climakitae functions so a deterministic
  duplicate-timestamp defect can't fail a TMY run.
* ``TMYGenerator._build_tmy`` — the lazy climakitae import + TMY
  construction that ``generate`` normally has stubbed out.

These tests wrap the *real* climakitae attributes but pre-install
fakes (via ``monkeypatch``) as the functions the patch wraps, so no
network or Cal-Adapt access happens and everything is restored at
teardown. The behavior asserted is the substantive one: after the
patch, the wrapped climakitae functions drop duplicate timestamps
(keeping the first) so the downstream concat/merge can align.
"""

from __future__ import annotations

import climakitae.core.data_interface as _cki
import climakitae.core.data_load as _ckd
import climakitae.explore.typical_meteorological_year as _cktmy
import pandas as pd
import pytest
import xarray as xr

import cal_resilience.weather_library.tmy as tmymod
from cal_resilience.weather_library.tmy import (
    DEFAULT_WRF_SIMULATIONS,
    TMYGenerator,
    simulation_slug,
)


def _ds_with_dup_times() -> xr.Dataset:
    """A dataset whose ``time`` index carries one duplicate timestamp."""
    idx = pd.to_datetime(["2020-01-01", "2020-01-01", "2020-01-02"])
    return xr.Dataset({"t2": ("time", [1.0, 2.0, 3.0])}, coords={"time": idx})


@pytest.fixture
def patch_env(monkeypatch: pytest.MonkeyPatch):
    """Install fakes as the functions the dedup patch will wrap.

    Every attribute the patch reassigns is first set via ``monkeypatch``
    so pytest restores the genuine climakitae functions at teardown even
    though the patch itself reassigns them directly. The module-level
    ``_CLIMAKITAE_TIME_DEDUP_PATCHED`` flag is forced False so the patch
    body runs regardless of whether a prior test already applied it.
    """
    # The production dedup patch wraps ``TMY._load_single_variable``, a
    # climakitae internal. Its name varies across climakitae versions (CI may
    # run a build without it), so these patch-wrapping tests are only
    # meaningful where the attribute exists. Skip elsewhere rather than fail.
    if not hasattr(_cktmy.TMY, "_load_single_variable"):
        pytest.skip("climakitae build lacks TMY._load_single_variable")

    calls: dict[str, int] = {"process": 0, "read": 0, "load": 0}

    def fake_process_dset(ds_name, dset, selections):
        calls["process"] += 1
        return _ds_with_dup_times()

    def fake_read_catalog(selections):
        calls["read"] += 1
        # A falsy-but-not-None selection means "return None" so the
        # None-passthrough branch of the wrapper is exercisable.
        if selections == "return-none":
            return None
        return _ds_with_dup_times()

    def fake_load_single(self, var, units):
        calls["load"] += 1
        return _ds_with_dup_times()

    monkeypatch.setattr(_ckd, "_process_dset", fake_process_dset)
    monkeypatch.setattr(_ckd, "read_catalog_from_select", fake_read_catalog)
    monkeypatch.setattr(_cki, "read_catalog_from_select", fake_read_catalog)
    monkeypatch.setattr(_cktmy.TMY, "_load_single_variable", fake_load_single)
    monkeypatch.setattr(tmymod, "_CLIMAKITAE_TIME_DEDUP_PATCHED", False)

    return calls


def test_ensure_patch_wraps_all_four_targets(patch_env) -> None:
    """After the patch the four climakitae attributes are replaced by
    wrappers (distinct objects) and the module flag flips to True."""
    orig_process = _ckd._process_dset
    orig_read_ckd = _ckd.read_catalog_from_select
    orig_read_cki = _cki.read_catalog_from_select
    orig_load = _cktmy.TMY._load_single_variable

    tmymod._ensure_climakitae_time_dedup_patch()

    assert _ckd._process_dset is not orig_process
    assert _ckd.read_catalog_from_select is not orig_read_ckd
    assert _cki.read_catalog_from_select is not orig_read_cki
    assert _cktmy.TMY._load_single_variable is not orig_load
    assert tmymod._CLIMAKITAE_TIME_DEDUP_PATCHED is True


def test_wrapped_process_dset_dedups_duplicate_timestamps(patch_env) -> None:
    tmymod._ensure_climakitae_time_dedup_patch()

    out = _ckd._process_dset("some_dset", object(), object())

    assert isinstance(out, xr.Dataset)
    assert out.sizes["time"] == 2  # one duplicate dropped
    assert not out.get_index("time").has_duplicates
    # First occurrence kept (value 1.0, not the duplicate's 2.0).
    assert float(out["t2"].isel(time=0)) == 1.0
    assert patch_env["process"] == 1  # the original was actually called


def test_wrapped_read_catalog_dedups_and_logs(patch_env, caplog) -> None:
    tmymod._ensure_climakitae_time_dedup_patch()

    import logging

    with caplog.at_level(logging.WARNING, logger="cal_resilience.weather_library.tmy"):
        out = _ckd.read_catalog_from_select("normal-selection")

    assert out.sizes["time"] == 2
    assert not out.get_index("time").has_duplicates
    # The dedup fired, so it must have logged an auditable WARNING.
    assert any("time-dedup" in rec.message for rec in caplog.records)


def test_wrapped_read_catalog_passes_none_through(patch_env) -> None:
    """The wrapper must short-circuit when climakitae returns None
    (the ``if out is None: return out`` branch), not crash on ``.dims``."""
    tmymod._ensure_climakitae_time_dedup_patch()

    assert _ckd.read_catalog_from_select("return-none") is None


def test_wrapped_load_single_variable_dedups(patch_env) -> None:
    tmymod._ensure_climakitae_time_dedup_patch()

    fake_self = object()
    out = _cktmy.TMY._load_single_variable(fake_self, "Air Temperature at 2m", "K")

    assert out.sizes["time"] == 2
    assert not out.get_index("time").has_duplicates
    assert patch_env["load"] == 1


def test_ensure_patch_is_idempotent_when_flag_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the flag is already True the patch returns immediately and
    leaves climakitae untouched (covers the early-return guard)."""
    sentinel_process = _ckd._process_dset
    monkeypatch.setattr(tmymod, "_CLIMAKITAE_TIME_DEDUP_PATCHED", True)

    tmymod._ensure_climakitae_time_dedup_patch()

    # No wrapping happened — the attribute is the very same object.
    assert _ckd._process_dset is sentinel_process


# ---------------------------------------------------------------------------
# TMYGenerator._build_tmy — the lazy climakitae import + construction that
# generate() normally has stubbed. We fake the TMY class (so no network) and
# spy the dedup patch call (so no real climakitae mutation).
# ---------------------------------------------------------------------------


class _FakeTMY:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs


def test_build_tmy_constructs_climakitae_and_applies_patch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_calls = {"n": 0}

    def spy_patch() -> None:
        patch_calls["n"] += 1

    monkeypatch.setattr(_cktmy, "TMY", _FakeTMY)
    monkeypatch.setattr(tmymod, "_ensure_climakitae_time_dedup_patch", spy_patch)
    # _FakeTMY replaces the class the standard-time patch inspects; that patch
    # has its own tests in test_weather_library_calendar.py.
    monkeypatch.setattr(tmymod, "_ensure_climakitae_standard_time_patch", lambda: None)
    monkeypatch.setattr(tmymod, "_ensure_climakitae_earth_relative_winds", lambda: None)

    gen = TMYGenerator(verbose=True)
    tmy = gen._build_tmy(
        latitude=37.7749,
        longitude=-122.4194,
        period_start=1961,
        period_end=1990,
    )

    assert isinstance(tmy, _FakeTMY)
    assert tmy.kwargs == {
        "start_year": 1961,
        "end_year": 1990,
        "latitude": 37.7749,
        "longitude": -122.4194,
        "verbose": True,
    }
    # The dedup repair must be applied before returning the TMY.
    assert patch_calls["n"] == 1


# ---------------------------------------------------------------------------
# simulation_slug — filename-safe WRF id slug (pure string logic)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sim_id", "expected"),
    [
        ("WRF_EC-Earth3_r1i1p1f1", "ec_earth3"),
        ("WRF_MPI-ESM1-2-HR_r3i1p1f1", "mpi_esm1_2_hr"),
        ("WRF_TaiESM1_r1i1p1f1", "taiesm1"),
        ("WRF_MIROC6_r1i1p1f1", "miroc6"),
    ],
)
def test_simulation_slug_matches_docstring_examples(sim_id: str, expected: str) -> None:
    assert simulation_slug(sim_id) == expected


def test_simulation_slug_covers_all_default_simulations() -> None:
    """Every default WRF id yields a non-empty, filename-safe slug."""
    for sim in DEFAULT_WRF_SIMULATIONS:
        slug = simulation_slug(sim)
        assert slug
        assert slug == slug.lower()
        assert "-" not in slug and "." not in slug


def test_simulation_slug_without_wrf_prefix_or_realisation_suffix() -> None:
    """A bare id (no ``WRF_`` prefix, no ``_r<n>i<n>p<n>f<n>`` suffix) is only
    lowercased + separator-normalised."""
    assert simulation_slug("Custom-Model.v2") == "custom_model_v2"


# ---------------------------------------------------------------------------
# _aggregate — percentile ('p<N>') path (pure pandas, no climakitae)
# ---------------------------------------------------------------------------


def _uniform_per_sim(values: list[float]) -> dict[str, pd.DataFrame]:
    """One numeric column, constant per sim, so percentile is predictable."""
    out: dict[str, pd.DataFrame] = {}
    for k, v in enumerate(values):
        out[f"SIM_{k:02d}"] = pd.DataFrame(
            {"Air Temperature at 2m": [v] * 24}, index=pd.RangeIndex(24)
        )
    return out


def test_aggregate_percentile_p17() -> None:
    """'p17' aggregates each (hour, variable) at the 17th percentile."""
    per_sim = _uniform_per_sim([10.0, 20.0, 30.0, 40.0])
    out = TMYGenerator._aggregate(per_sim, method="p17")
    expected = pd.Series([10.0, 20.0, 30.0, 40.0]).quantile(0.17)
    assert out["Air Temperature at 2m"].iloc[0] == pytest.approx(expected)


def test_aggregate_percentile_p83_differs_from_p17() -> None:
    per_sim = _uniform_per_sim([10.0, 20.0, 30.0, 40.0])
    p17 = TMYGenerator._aggregate(per_sim, method="p17")["Air Temperature at 2m"].iloc[0]
    p83 = TMYGenerator._aggregate(per_sim, method="p83")["Air Temperature at 2m"].iloc[0]
    assert p83 > p17


@pytest.mark.parametrize("bad", ["p0", "p100", "p150"])
def test_aggregate_percentile_out_of_range_raises(bad: str) -> None:
    per_sim = _uniform_per_sim([1.0, 2.0])
    with pytest.raises(ValueError, match=r"must be in \(0, 100\)"):
        TMYGenerator._aggregate(per_sim, method=bad)


def test_patch_tolerates_missing_climakitae_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dedup patch degrades gracefully when a wrapped target is absent.

    Simulates a climakitae build that renamed/removed ``TMY._load_single_``
    ``variable`` (the exact version skew that broke CI): the patch must skip
    that target, log, and still complete without raising — not every build
    exposes the same internals. Runs in any environment, including one where
    the attribute is already absent.
    """
    monkeypatch.setattr(tmymod, "_CLIMAKITAE_TIME_DEDUP_PATCHED", False)
    # Register every attribute the patch may reassign so the genuine climakitae
    # functions are restored at teardown even though the patch reassigns them.
    for mod, name in (
        (_ckd, "_process_dset"),
        (_ckd, "read_catalog_from_select"),
        (_cki, "read_catalog_from_select"),
    ):
        if hasattr(mod, name):
            monkeypatch.setattr(mod, name, getattr(mod, name))
    # Remove the fragile target to mimic the CI climakitae build.
    monkeypatch.delattr(_cktmy.TMY, "_load_single_variable", raising=False)

    tmymod._ensure_climakitae_time_dedup_patch()  # must not raise

    assert tmymod._CLIMAKITAE_TIME_DEDUP_PATCHED is True
    # The absent target was left un-wrapped, not fabricated.
    assert not hasattr(_cktmy.TMY, "_load_single_variable")


def _sims_array(names: list[str]) -> xr.DataArray:
    return xr.DataArray(
        [[float(i)] for i in range(len(names))],
        dims=("sim", "time"),
        coords={"sim": names, "time": pd.to_datetime(["2000-01-01"])},
    )


def test_lookalike_simulation_is_dropped_whatever_the_order() -> None:
    """EC-Earth3-Veg contains "ec-earth3"; climakitae's substring match would
    take it for EC-Earth3 whenever it arrives first."""
    names = [
        "wrf_ucla_ec-earth3-veg_historical+ssp370_r1i1p1f1",
        "wrf_ucla_mpi-esm1-2-hr_historical+ssp370_r3i1p1f1",
        "wrf_ucla_ec-earth3_historical+ssp370_r1i1p1f1",
        "wrf_ucla_taiesm1_historical+ssp370_r1i1p1f1",
        "wrf_ucla_miroc6_historical+ssp370_r1i1p1f1",
    ]
    for order in (names, names[::-1]):
        kept, dropped = tmymod.drop_lookalike_simulations(_sims_array(order))
        assert dropped == ["wrf_ucla_ec-earth3-veg_historical+ssp370_r1i1p1f1"]
        assert len(kept["sim"]) == 4
        first_ec = next(s for s in kept["sim"].values if "ec-earth3" in s)
        assert first_ec == "wrf_ucla_ec-earth3_historical+ssp370_r1i1p1f1"


def test_unrelated_and_era5_simulations_are_kept() -> None:
    names = ["wrf_ucla_era5_reanalysis_r1i1p1f1", "wrf_ucla_cesm2_historical_r11i1p1f1"]
    kept, dropped = tmymod.drop_lookalike_simulations(_sims_array(names))
    assert dropped == []
    assert list(kept["sim"].values) == names
    assert tmymod.drop_lookalike_simulations(None) == (None, [])


def test_exact_simulation_patch_filters_every_tmy_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = [
        "wrf_ucla_ec-earth3-veg_historical+ssp370_r1i1p1f1",
        "wrf_ucla_ec-earth3_historical+ssp370_r1i1p1f1",
    ]

    class FakeClimateData:
        def get(self):  # type: ignore[no-untyped-def]
            return _sims_array(names)

    monkeypatch.setattr(_cktmy, "ClimateData", FakeClimateData)
    monkeypatch.setattr(tmymod, "_CLIMAKITAE_EXACT_SIMULATIONS_PATCHED", False)
    tmymod._ensure_climakitae_exact_simulation_match()
    got = _cktmy.ClimateData().get()
    assert list(got["sim"].values) == ["wrf_ucla_ec-earth3_historical+ssp370_r1i1p1f1"]
    assert issubclass(_cktmy.ClimateData, FakeClimateData)


def test_exact_simulation_patch_refuses_a_build_without_climatedata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(_cktmy, "ClimateData", raising=False)
    monkeypatch.setattr(tmymod, "_CLIMAKITAE_EXACT_SIMULATIONS_PATCHED", False)
    with pytest.raises(RuntimeError, match="ClimateData"):
        tmymod._ensure_climakitae_exact_simulation_match()
