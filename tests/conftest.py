"""Shared pytest fixtures for cal-resilience tests.

This file is auto-discovered by pytest. Fixtures defined here are
available to every test module under ``tests/`` without explicit
import.

The headline fixture is :func:`fake_cal_adapt`, which patches
:meth:`cal_resilience.data_sources.cal_adapt.CalAdaptSource.fetch_point_cached`
to return synthetic in-memory data. Tests that exercise the full
CLI / hazard / pipeline path can use this fixture to run in
seconds instead of waiting for Cal-Adapt S3 — reproducible,
deterministic, and offline.

Add ``@pytest.mark.slow`` to tests that genuinely need real
Cal-Adapt data and let CI run them only when ``-m slow`` is
explicitly requested.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.portfolio.schema import Facility, Portfolio

if TYPE_CHECKING:
    from collections.abc import Callable


# ----------------------------------------------------------------------
# No live CDEC in unit tests
# ----------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_live_cdec(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the water-supply hazard off the live CDEC service.

    The hazard attaches the current reservoir storage of a named import (SWP,
    CVP) as context, and looks the CDEC source up in the registry when none
    was injected. The reading changes with the service's state, so two
    assessments in one test could differ. Here only an injected ``cdec`` is
    used; without one the context is the labelled pointer. Tests marked
    ``slow`` keep the live lookup.
    """
    if request.node.get_closest_marker("slow"):
        return
    from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard

    monkeypatch.setattr(WaterSupplyDroughtHazard, "_cdec_source", lambda self: self._cdec or None)


# ----------------------------------------------------------------------
# Synthetic Cal-Adapt data
# ----------------------------------------------------------------------


def _synthetic_daily_temperature(
    variable: str,
    start_year: int,
    end_year: int,
    *,
    n_simulations: int = 5,
    base_temp_k: float = 290.0,
    seasonal_amplitude_k: float = 8.0,
    diurnal_offset_k: float = 5.0,
    noise_amplitude_k: float = 1.0,
    random_seed: int = 42,
) -> xr.DataArray:
    """Synthetic daily-temperature DataArray matching the Cal-Adapt shape.

    Parameters mirror what ``CalAdaptSource.fetch_point_cached`` returns:
    a DataArray with dims ``(simulation, time)`` (or ``(time,
    simulation)`` — kept consistent across this module). Values are
    deterministic given ``random_seed``.

    The signal carries a seasonal sinusoid plus a diurnal offset for
    ``tasmax`` / ``tasmin`` so ``(tasmax + tasmin) / 2`` round-trips
    cleanly to ``base_temp_k + seasonal``. Per-simulation noise lets
    tests exercise ensemble percentile aggregation without all
    simulations collapsing to the same value.
    """
    if start_year > end_year:
        raise ValueError(f"start_year > end_year: {start_year} > {end_year}")

    rng = np.random.default_rng(random_seed)
    times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    n_days = len(times)

    # Seasonal cycle: peak around July (day 200), trough around January.
    day_of_year = np.asarray(times.dayofyear, dtype=float)
    seasonal = seasonal_amplitude_k * np.sin(2 * np.pi * (day_of_year - 80) / 365)

    # Diurnal offset: tasmax > tas > tasmin
    if variable == "tasmax":
        offset = +diurnal_offset_k
    elif variable == "tasmin":
        offset = -diurnal_offset_k
    else:  # 'tas', 'wspeed', or anything else
        offset = 0.0

    sims = [f"SIM_{i:02d}" for i in range(n_simulations)]
    noise = rng.standard_normal((n_simulations, n_days)) * noise_amplitude_k
    arr = base_temp_k + offset + seasonal[None, :] + noise

    return xr.DataArray(
        arr,
        coords={"simulation": sims, "time": times},
        dims=["simulation", "time"],
        attrs={
            "units": "K",
            "long_name": f"Synthetic {variable} for testing",
            "synthetic": True,
        },
    )


@pytest.fixture
def synthetic_daily_temperature() -> Callable[..., xr.DataArray]:
    """Direct access to the synthetic-data generator.

    Useful for unit tests that build the input themselves rather than
    going through ``CalAdaptSource``.
    """
    return _synthetic_daily_temperature


# ----------------------------------------------------------------------
# Fake CalAdaptSource
# ----------------------------------------------------------------------


class FakeCalAdaptSource:
    """In-memory replacement for ``CalAdaptSource.fetch_point_cached``.

    Records every call so a test can assert on what was requested.
    Returns deterministic synthetic data; running the same test twice
    produces byte-identical output.

    Usage:

        def test_something(fake_cal_adapt):
            # Some code that calls CalAdaptSource.fetch_point_cached
            # ...
            assert len(fake_cal_adapt.fetch_calls) >= 1
            # Inspect what was fetched:
            variables = {c['variable'] for c in fake_cal_adapt.fetch_calls}
            assert variables == {'tasmax', 'tasmin'}
    """

    def __init__(self) -> None:
        self.fetch_calls: list[dict] = []

    def fetch_point_cached(
        self,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        *,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> xr.DataArray:
        """Mirror of the real method's signature; returns synthetic data."""
        self.fetch_calls.append(
            {
                "variable": variable,
                "lat": lat,
                "lon": lon,
                "scenario": scenario,
                "start_year": start_year,
                "end_year": end_year,
                "timescale": timescale,
                "downscaling_method": downscaling_method,
            }
        )
        return _synthetic_daily_temperature(
            variable=variable, start_year=start_year, end_year=end_year
        )

    def reset(self) -> None:
        self.fetch_calls = []


@pytest.fixture
def fake_cal_adapt(monkeypatch: pytest.MonkeyPatch) -> FakeCalAdaptSource:
    """Replace ``CalAdaptSource.fetch_point_cached`` with synthetic data.

    Tests opt in by accepting ``fake_cal_adapt`` as a parameter. The
    monkeypatch is automatically reverted when the test ends. The
    fixture instance carries a ``fetch_calls`` list that records every
    fetch attempted, so tests can assert on what the code under test
    actually requested.

    Internals: monkeypatches the *class method* on
    :class:`cal_resilience.data_sources.cal_adapt.CalAdaptSource` so
    every instance of CalAdaptSource — whether constructed in the
    test, in fixture setup, or inside the production code path —
    picks up the fake.
    """
    fake = FakeCalAdaptSource()

    from cal_resilience.data_sources import cal_adapt

    def _fetch_method(_self, *args, **kwargs):
        return fake.fetch_point_cached(*args, **kwargs)

    monkeypatch.setattr(cal_adapt.CalAdaptSource, "fetch_point_cached", _fetch_method)
    return fake


# ----------------------------------------------------------------------
# Toy geocoded Portfolio Parquet (used by Tier 2 + EPW pipeline tests)
# ----------------------------------------------------------------------


@pytest.fixture
def toy_portfolio_parquet(tmp_path: Path) -> Path:
    """Write a single-facility geocoded Portfolio to a tmp Parquet.

    Returns the Path so tests can pass it to the CLI's ``--portfolio``
    flag. Sacramento Capitol-ish coordinates so the fixture lat/lon is
    inside California's WRF / LOCA2 domain if any future test does
    care.
    """
    facility = Facility(
        bldg_id="TEST-001",
        bldg_name="Test Building",
        address="100 Main St",
        city="Sacramento",
        county="Sacramento",
        zip_code="95814",
        latitude=38.5,
        longitude=-121.5,
        geocoding_source="manual",
        geocoding_confidence=1.0,
    )
    pf = Portfolio(facilities=[facility])
    out = tmp_path / "portfolio.parquet"
    pf.to_parquet(out)
    return out
