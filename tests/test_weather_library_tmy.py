"""Unit tests for ``cal_resilience.weather_library.tmy``.

The full ``TMYGenerator.generate`` pipeline runs climakitae's
WRF-backed TMY workflow which is slow and network-bound; these
tests stub the climakitae call (``_build_tmy``) with a deterministic
fake so we can exercise:

* ``ensemble_aggregation`` parameter validation,
* the empty-result error path,
* per-simulation -> aggregated reduction (median + mean),
* shape preservation through the aggregation,
* the ``TMYResult`` dataclass populated correctly.

The pure-pandas ``_aggregate`` static method is tested directly
without any monkeypatching since it has no climakitae dependency.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.weather_library.tmy import (
    DEFAULT_WRF_SIMULATIONS,
    TMYGenerator,
    TMYResult,
    _dedup_time_index,
)

# ---------------------------------------------------------------------------
# _dedup_time_index — the climakitae duplicate-timestamp repair
# ---------------------------------------------------------------------------


def _ds_with_times(times: list[str], values: list[float]) -> xr.Dataset:
    idx = pd.to_datetime(times)
    return xr.Dataset({"t2": ("time", values)}, coords={"time": idx})


def test_dedup_time_index_drops_duplicates_keeping_first():
    ds = _ds_with_times(["2020-01-01", "2020-01-01", "2020-01-02"], [1.0, 2.0, 3.0])
    out, n = _dedup_time_index(ds)
    assert n == 1
    assert out.sizes["time"] == 2
    assert list(out.get_index("time")) == list(pd.to_datetime(["2020-01-01", "2020-01-02"]))
    # First occurrence is kept (value 1.0, not the duplicate's 2.0).
    assert float(out["t2"].isel(time=0)) == 1.0
    # After dedup the index has no duplicates -> the concat align would succeed.
    assert not out.get_index("time").has_duplicates


def test_dedup_time_index_noop_when_unique():
    ds = _ds_with_times(["2020-01-01", "2020-01-02"], [1.0, 2.0])
    out, n = _dedup_time_index(ds)
    assert n == 0
    assert out is ds  # unchanged object


def test_dedup_time_index_no_time_dim():
    ds = xr.Dataset({"x": ("space", [1.0, 2.0])}, coords={"space": [0, 1]})
    out, n = _dedup_time_index(ds)
    assert n == 0
    assert out is ds


# ---------------------------------------------------------------------------
# Fixture helpers — synthetic per-simulation TMY DataFrames
# ---------------------------------------------------------------------------


def _make_tmy_dataframe(*, base: float = 290.0, n_hours: int = 8760) -> pd.DataFrame:
    """Build a 2-column TMY-shaped DataFrame for a single simulation.

    The real climakitae TMY output has ~11 columns (temperature,
    humidity, wind, irradiance components). The aggregation logic
    treats columns generically, so 2 representative columns are
    enough to validate the reducer.
    """
    rng = np.random.default_rng(0)
    index = pd.date_range("1970-01-01", periods=n_hours, freq="h")
    return pd.DataFrame(
        {
            "Air Temperature at 2m": base + rng.standard_normal(n_hours) * 2,
            "Wind speed at 10m": 4.0 + rng.standard_normal(n_hours) * 1,
        },
        index=index,
    )


def _make_per_simulation(*, n_sims: int = 4, base_offset: float = 1.0) -> dict[str, pd.DataFrame]:
    """Build a per-simulation dict where sim k has base = 290 + k * offset.

    Median across sims is therefore predictable: for n=4, the median of
    {290, 291, 292, 293} is 291.5; for n=2 it is the mean of 290 and 291.
    """
    out: dict[str, pd.DataFrame] = {}
    for k, name in enumerate(DEFAULT_WRF_SIMULATIONS[:n_sims]):
        rng = np.random.default_rng(k)
        index = pd.date_range("1970-01-01", periods=24, freq="h")
        out[name] = pd.DataFrame(
            {
                "Air Temperature at 2m": np.full(24, 290.0 + k * base_offset),
                "Wind speed at 10m": np.full(24, 4.0 + k * 0.5),
            },
            index=index,
        )
        # tiny noise so DataFrame indexing has a value to hold
        out[name]["Air Temperature at 2m"] += rng.standard_normal(24) * 1e-9
    return out


# ---------------------------------------------------------------------------
# DEFAULT_WRF_SIMULATIONS — sanity
# ---------------------------------------------------------------------------


def test_default_wrf_simulations_has_four_models() -> None:
    assert len(DEFAULT_WRF_SIMULATIONS) == 4
    # All four are bias-adjusted models with solar variables per the docstring.
    expected = {
        "WRF_EC-Earth3_r1i1p1f1",
        "WRF_MPI-ESM1-2-HR_r3i1p1f1",
        "WRF_TaiESM1_r1i1p1f1",
        "WRF_MIROC6_r1i1p1f1",
    }
    assert set(DEFAULT_WRF_SIMULATIONS) == expected


# ---------------------------------------------------------------------------
# _aggregate — pure-pandas reducer
# ---------------------------------------------------------------------------


def test_aggregate_median_of_four_simulations() -> None:
    per_sim = _make_per_simulation(n_sims=4, base_offset=1.0)
    out = TMYGenerator._aggregate(per_sim, method="median")

    # bases are 290, 291, 292, 293 -> median = 291.5
    assert np.allclose(out["Air Temperature at 2m"].mean(), 291.5, atol=1e-6)
    # wind bases are 4.0, 4.5, 5.0, 5.5 -> median = 4.75
    assert np.allclose(out["Wind speed at 10m"].mean(), 4.75, atol=1e-6)


def test_aggregate_mean_of_four_simulations() -> None:
    per_sim = _make_per_simulation(n_sims=4, base_offset=1.0)
    out = TMYGenerator._aggregate(per_sim, method="mean")
    # mean of {290, 291, 292, 293} = 291.5 (same as median for 4-equally-spaced)
    assert np.allclose(out["Air Temperature at 2m"].mean(), 291.5, atol=1e-6)


def test_aggregate_single_simulation_returns_input_values() -> None:
    """Aggregating one sim must yield that sim's values (median/mean of one).

    Note that under positional-RangeIndex alignment the output index is
    a ``RangeIndex(n)``, not a copy of the per-sim DatetimeIndex, so
    we compare values rather than calling ``assert_frame_equal``.
    """
    per_sim = _make_per_simulation(n_sims=1, base_offset=0.0)
    only = next(iter(per_sim.values()))
    out = TMYGenerator._aggregate(per_sim, method="median")
    np.testing.assert_array_equal(
        out["Air Temperature at 2m"].to_numpy(),
        only["Air Temperature at 2m"].to_numpy(),
    )
    np.testing.assert_array_equal(
        out["Wind speed at 10m"].to_numpy(), only["Wind speed at 10m"].to_numpy()
    )


def test_aggregate_returns_integer_index_with_first_sim_columns() -> None:
    """Output uses positional integer index (not the per-sim
    DatetimeIndex) and preserves the original column order from the
    first simulation. The pandas groupby implementation may return
    either ``RangeIndex`` or ``Int64Index`` depending on the version
    and the input shape; the EPW writer accepts either."""
    per_sim = _make_per_simulation(n_sims=4, base_offset=1.0)
    first = next(iter(per_sim.values()))
    out = TMYGenerator._aggregate(per_sim, method="median")
    assert pd.api.types.is_integer_dtype(out.index.dtype)
    assert len(out) == len(first)
    assert list(out.columns) == list(first.columns)


def test_aggregate_empty_dict_raises() -> None:
    with pytest.raises(ValueError, match="empty per-simulation"):
        TMYGenerator._aggregate({}, method="median")


def test_aggregate_unsupported_method_raises() -> None:
    per_sim = _make_per_simulation(n_sims=2)
    with pytest.raises(ValueError, match="unsupported aggregation method"):
        TMYGenerator._aggregate(per_sim, method="midhinge")


def _make_per_simulation_with_object_columns(
    *, n_sims: int = 4, base_offset: float = 1.0
) -> dict[str, pd.DataFrame]:
    """Build per-sim DataFrames that mix numeric weather variables with
    object-typed metadata columns — the shape climakitae actually produces.

    Climakitae's TMY output carries (at least) one string-typed
    "source_year" / month-tag column that pandas median/mean cannot
    aggregate. The aggregator must filter to numeric columns and pass
    object columns through unchanged from the first simulation.
    """
    per_sim = _make_per_simulation(n_sims=n_sims, base_offset=base_offset)
    for k, name in enumerate(per_sim):
        per_sim[name] = per_sim[name].copy()
        # Per-row source-month tag — different across sims.
        per_sim[name]["source_month_tag"] = [f"sim{k}_h{i:02d}" for i in range(len(per_sim[name]))]
        # An invariant timezone tag that's identical across sims.
        per_sim[name]["tz"] = "America/Los_Angeles"
    return per_sim


def test_aggregate_handles_object_columns_in_real_data_shape() -> None:
    """Regression for the 2026-05-04 smoke-test crash: climakitae returns
    DataFrames with mixed numeric + object dtypes; the aggregator was
    crashing inside ``stacked.groupby(level=1).median()`` with
    ``TypeError: agg function failed [how->median,dtype->object]``."""
    per_sim = _make_per_simulation_with_object_columns(n_sims=4, base_offset=1.0)
    out = TMYGenerator._aggregate(per_sim, method="median")
    # All original columns preserved.
    first = next(iter(per_sim.values()))
    assert list(out.columns) == list(first.columns)
    # Numeric columns aggregated (bases 290, 291, 292, 293 -> median 291.5).
    assert np.allclose(out["Air Temperature at 2m"].mean(), 291.5, atol=1e-6)
    # Object columns carried through from the first simulation unchanged.
    assert (out["tz"] == "America/Los_Angeles").all()
    expected_first_sim_tags = first["source_month_tag"].tolist()
    assert out["source_month_tag"].tolist() == expected_first_sim_tags


def test_aggregate_object_columns_with_mean_method() -> None:
    """Same regression check, but for the 'mean' aggregation path."""
    per_sim = _make_per_simulation_with_object_columns(n_sims=4, base_offset=1.0)
    out = TMYGenerator._aggregate(per_sim, method="mean")
    assert (out["tz"] == "America/Los_Angeles").all()
    assert np.allclose(out["Air Temperature at 2m"].mean(), 291.5, atol=1e-6)


def test_aggregate_truncates_oversize_sims_to_8760() -> None:
    """Regression for the 2026-05-04 second-pass smoke crash:
    climakitae's ``_smooth_month_transition_hours`` produces slightly
    different per-sim row counts (8760 vs 8783 observed). The EPW
    writer demands exactly 8760, so the aggregator truncates."""
    rng = np.random.default_rng(42)
    per_sim: dict[str, pd.DataFrame] = {}
    for k, name in enumerate(DEFAULT_WRF_SIMULATIONS):
        rows = 8783 if k == 2 else 8760
        per_sim[name] = pd.DataFrame(
            {
                "Air Temperature at 2m": rng.standard_normal(rows) + 290.0,
                "tag": [f"sim{k}_h{i}" for i in range(rows)],
            },
            index=pd.RangeIndex(rows),
        )
    out = TMYGenerator._aggregate(per_sim, method="median")
    assert len(out) == 8760
    assert "Air Temperature at 2m" in out.columns
    assert "tag" in out.columns


def test_aggregate_pads_undersize_sim_to_8760() -> None:
    """Regression for the 2026-05-04 third-pass smoke crash:
    climakitae's TMY3 month-selection is non-deterministic between
    runs, and one sim can come out 8759 rows instead of 8760. The
    aggregator must pad short sims with forward-fill so the output
    is exactly 8760 rows even when one sim is short."""
    rng = np.random.default_rng(7)
    per_sim: dict[str, pd.DataFrame] = {}
    for k, name in enumerate(DEFAULT_WRF_SIMULATIONS):
        rows = 8759 if k == 1 else 8760
        per_sim[name] = pd.DataFrame(
            {
                "Air Temperature at 2m": rng.standard_normal(rows) + 290.0,
                "Wind speed at 10m": rng.standard_normal(rows) + 4.0,
                "tag": [f"sim{k}_h{i}" for i in range(rows)],
            },
            index=pd.RangeIndex(rows),
        )
    out = TMYGenerator._aggregate(per_sim, method="median")
    assert len(out) == 8760
    # The padded short sim should have forward-filled its last numeric value
    # at row 8759, so no NaN should appear in numeric columns of the output.
    assert not out["Air Temperature at 2m"].isna().any()
    assert not out["Wind speed at 10m"].isna().any()


def test_aggregate_mixed_undersize_oversize_sims_normalised_to_8760() -> None:
    """Worst case: one sim oversize, one undersize, others canonical.
    Output must still be exactly 8760 rows."""
    rng = np.random.default_rng(99)
    per_sim: dict[str, pd.DataFrame] = {}
    for k, name in enumerate(DEFAULT_WRF_SIMULATIONS):
        if k == 0:
            rows = 8759
        elif k == 2:
            rows = 8783
        else:
            rows = 8760
        per_sim[name] = pd.DataFrame(
            {"Air Temperature at 2m": rng.standard_normal(rows) + 290.0},
            index=pd.RangeIndex(rows),
        )
    out = TMYGenerator._aggregate(per_sim, method="median")
    assert len(out) == 8760
    assert not out["Air Temperature at 2m"].isna().any()


def test_aggregate_with_all_sims_below_8760_uses_longest_count() -> None:
    """If every sim is <8760 (test-fixture case), the aggregator yields
    the longest-sim count rather than padding to 8760 with NaN."""
    per_sim = _make_per_simulation(n_sims=4, base_offset=1.0)  # 24-row sims
    out = TMYGenerator._aggregate(per_sim, method="median")
    assert len(out) == 24


def test_aggregate_all_sims_8759_normalised_to_8760() -> None:
    """Issue #50: on the bridge/warming-level path a broader (CESM2-including)
    ensemble can drop an extra boundary hour on EVERY member, so all members
    come out 8759. The old ``min(8760, max_len)`` target collapsed to 8759 and
    the EPW writer rejected it. A full-year TMY (all members ~8760) must
    normalise UP to exactly 8760 by forward-filling the short tail."""
    rng = np.random.default_rng(50)
    per_sim: dict[str, pd.DataFrame] = {}
    for k, name in enumerate(DEFAULT_WRF_SIMULATIONS):
        per_sim[name] = pd.DataFrame(
            {
                "Air Temperature at 2m": rng.standard_normal(8759) + 290.0,
                "Wind speed at 10m": rng.standard_normal(8759) + 4.0,
                "tag": [f"sim{k}_h{i}" for i in range(8759)],
            },
            index=pd.RangeIndex(8759),
        )
    out = TMYGenerator._aggregate(per_sim, method="median")
    assert len(out) == 8760  # not 8759 — the #50 failure mode
    # Padded tail is forward-filled from real data, not blank/zero.
    assert not out["Air Temperature at 2m"].isna().any()
    assert not out["Wind speed at 10m"].isna().any()
    # The forward-filled last hour equals the prior hour (position 8758).
    assert out["Air Temperature at 2m"].iloc[8759] == pytest.approx(
        out["Air Temperature at 2m"].iloc[8758]
    )


def test_aggregate_all_sims_slightly_short_normalised_to_8760() -> None:
    """A few-hour shortfall (e.g. 8757 on every member) still normalises to
    8760 — the slack tolerance covers a small multi-hour boundary loss."""
    rng = np.random.default_rng(51)
    per_sim = {
        name: pd.DataFrame(
            {"Air Temperature at 2m": rng.standard_normal(8757) + 290.0},
            index=pd.RangeIndex(8757),
        )
        for name in DEFAULT_WRF_SIMULATIONS
    }
    out = TMYGenerator._aggregate(per_sim, method="median")
    assert len(out) == 8760
    assert not out["Air Temperature at 2m"].isna().any()


def test_aggregate_with_only_object_columns_returns_first_sim() -> None:
    """Defensive: if (hypothetically) all columns were object-typed,
    aggregation collapses to the first-sim values without crashing."""
    rng = np.random.default_rng(0)
    index = pd.date_range("1970-01-01", periods=24, freq="h")
    per_sim = {
        f"SIM_{k:02d}": pd.DataFrame(
            {"label": [f"sim{k}_h{i}" for i in range(24)]},
            index=index,
        )
        for k in range(3)
    }
    out = TMYGenerator._aggregate(per_sim, method="median")
    first = next(iter(per_sim.values()))
    assert out["label"].tolist() == first["label"].tolist()
    del rng  # not needed; kept to mirror other test signatures


# ---------------------------------------------------------------------------
# generate — full method with stubbed climakitae
# ---------------------------------------------------------------------------


class _FakeClimakitaeTMY:
    """Stand-in for ``climakitae.explore.typical_meteorological_year.TMY``.

    Holds a fixed ``tmy_data_to_export`` dict; ``generate_tmy()`` is a
    no-op so we don't pay for the real climakitae workflow in tests.
    """

    def __init__(
        self,
        per_simulation: dict[str, pd.DataFrame],
        *,
        start_year: int,
        end_year: int,
        latitude: float,
        longitude: float,
        verbose: bool,
    ) -> None:
        self.start_year = start_year
        self.end_year = end_year
        self.latitude = latitude
        self.longitude = longitude
        self.verbose = verbose
        self.tmy_data_to_export = per_simulation
        self.generate_called = False

    def generate_tmy(self) -> None:
        self.generate_called = True


@pytest.fixture
def stub_tmy_factory(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[_FakeClimakitaeTMY]]:
    """Patch ``TMYGenerator._build_tmy`` to return the configured fake.

    The fixture yields a mutable list to which each generated fake is
    appended so tests can introspect what climakitae would have been
    called with.
    """
    instances: list[_FakeClimakitaeTMY] = []

    def _factory(payload: dict[str, pd.DataFrame]) -> None:
        def _patched(
            self: TMYGenerator,
            latitude: float,
            longitude: float,
            period_start: int,
            period_end: int,
        ) -> _FakeClimakitaeTMY:
            fake = _FakeClimakitaeTMY(
                per_simulation=payload,
                start_year=period_start,
                end_year=period_end,
                latitude=latitude,
                longitude=longitude,
                verbose=self.verbose,
            )
            instances.append(fake)
            return fake

        monkeypatch.setattr(TMYGenerator, "_build_tmy", _patched)

    # Hand the test a callable to choose its payload, plus the captured list.
    yield instances, _factory  # type: ignore[misc]


def test_generate_happy_path(stub_tmy_factory: tuple[list[Any], Any]) -> None:
    instances, install = stub_tmy_factory
    payload = _make_per_simulation(n_sims=4, base_offset=1.0)
    install(payload)

    gen = TMYGenerator()
    result = gen.generate(
        latitude=37.78,
        longitude=-122.41,
        period_start=2031,
        period_end=2060,
    )

    assert isinstance(result, TMYResult)
    assert set(result.simulations_used) == set(payload)
    assert result.aggregation_method == "median"
    # The stub climakitae's generate_tmy() was called.
    assert len(instances) == 1
    assert instances[0].generate_called is True
    # And it received the lat/lon/period the caller passed.
    assert instances[0].latitude == 37.78
    assert instances[0].longitude == -122.41
    assert instances[0].start_year == 2031
    assert instances[0].end_year == 2060

    # aggregated DataFrame has the same shape as the per-sim DataFrames.
    first_per_sim = next(iter(result.per_simulation.values()))
    assert result.aggregated.shape == first_per_sim.shape


def test_generate_passes_verbose_to_climakitae(
    stub_tmy_factory: tuple[list[Any], Any],
) -> None:
    instances, install = stub_tmy_factory
    install(_make_per_simulation(n_sims=2))

    gen = TMYGenerator(verbose=True)
    gen.generate(latitude=0.0, longitude=0.0, period_start=1961, period_end=1990)
    assert instances[0].verbose is True


def test_generate_empty_tmy_data_raises_runtime_error(
    stub_tmy_factory: tuple[list[Any], Any],
) -> None:
    _, install = stub_tmy_factory
    install({})  # climakitae returned nothing

    gen = TMYGenerator()
    with pytest.raises(RuntimeError, match="produced no per-simulation data"):
        gen.generate(latitude=0.0, longitude=0.0, period_start=1961, period_end=1990)


def test_generate_invalid_aggregation_raises_before_climakitae_call(
    stub_tmy_factory: tuple[list[Any], Any],
) -> None:
    """Validation should reject bad aggregation before paying for climakitae."""
    instances, install = stub_tmy_factory
    install(_make_per_simulation(n_sims=2))

    gen = TMYGenerator()
    with pytest.raises(ValueError, match="unsupported ensemble_aggregation"):
        gen.generate(
            latitude=0.0,
            longitude=0.0,
            period_start=1961,
            period_end=1990,
            ensemble_aggregation="midhinge",
        )
    # No climakitae call should have happened.
    assert instances == []


def test_generate_with_mean_aggregation(stub_tmy_factory: tuple[list[Any], Any]) -> None:
    _, install = stub_tmy_factory
    install(_make_per_simulation(n_sims=4, base_offset=1.0))

    gen = TMYGenerator()
    result = gen.generate(
        latitude=0.0,
        longitude=0.0,
        period_start=1961,
        period_end=1990,
        ensemble_aggregation="mean",
    )
    assert result.aggregation_method == "mean"
    # Bases 290, 291, 292, 293 -> mean = 291.5
    assert np.allclose(result.aggregated["Air Temperature at 2m"].mean(), 291.5, atol=1e-6)


# ---------------------------------------------------------------------------
# lapse_rate_adjust + TMYResult cell fields (issue #48)
# ---------------------------------------------------------------------------
from cal_resilience.weather_library.tmy import lapse_rate_adjust  # noqa: E402


def test_lapse_rate_adjust_warms_when_cell_above_town() -> None:
    t = pd.Series([10.0, 12.0, 14.0])
    # cell 1600 m, town 700 m -> town warmer by 6.5*0.9 = 5.85 C
    out = lapse_rate_adjust(t, cell_elevation_m=1600.0, target_elevation_m=700.0)
    assert out.tolist() == pytest.approx([15.85, 17.85, 19.85])


def test_lapse_rate_adjust_cools_when_cell_below_town() -> None:
    t = pd.Series([20.0])
    # cell 50 m, town 1150 m -> town cooler by 6.5*1.1 = 7.15 C
    out = lapse_rate_adjust(t, cell_elevation_m=50.0, target_elevation_m=1150.0)
    assert out.iloc[0] == pytest.approx(20.0 - 7.15)


def test_lapse_rate_adjust_zero_gap_is_identity() -> None:
    t = pd.Series([1.0, 2.0])
    out = lapse_rate_adjust(t, cell_elevation_m=900.0, target_elevation_m=900.0)
    assert out.tolist() == pytest.approx([1.0, 2.0])


def test_lapse_rate_adjust_custom_rate() -> None:
    t = pd.Series([0.0])
    out = lapse_rate_adjust(t, cell_elevation_m=1000.0, target_elevation_m=0.0, rate_c_per_km=5.0)
    assert out.iloc[0] == pytest.approx(5.0)


def test_tmyresult_cell_fields_default_none() -> None:
    r = TMYResult(
        aggregated=pd.DataFrame({"a": [1]}),
        per_simulation={"s": pd.DataFrame({"a": [1]})},
        simulations_used=("s",),
        aggregation_method="median",
    )
    assert r.cell_latitude is None
    assert r.cell_longitude is None
    assert r.cell_elevation_m is None
