"""Coverage test for ``BridgeTMYGenerator._build_tmy``.

The existing ``test_weather_library_bridge_tmy.py`` suite stubs
``_build_tmy`` to observe the call surface, so the real body of
``_build_tmy`` — the lazy climakitae import, the shared dedup-patch
call, and the warming-level TMY construction — is never executed.

This drives that body directly with a fake climakitae ``TMY`` class
(so no network / Cal-Adapt access) and a spy for the dedup patch (so
no real climakitae mutation), asserting the warming-level parameter
contract that distinguishes the bridge path from the year-range path.
"""

from __future__ import annotations

import climakitae.explore.typical_meteorological_year as _cktmy
import pytest

import cal_resilience.weather_library.tmy as tmymod
from cal_resilience.weather_library.bridge_tmy import BridgeTMYGenerator


class _FakeTMY:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs


def test_build_tmy_constructs_warming_level_and_applies_patch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_calls = {"n": 0, "standard_time": 0}

    def spy_patch() -> None:
        patch_calls["n"] += 1

    def spy_standard_time() -> None:
        patch_calls["standard_time"] += 1

    monkeypatch.setattr(_cktmy, "TMY", _FakeTMY)
    # The bridge path imports the patch helper from tmy by name, so patch it
    # on the tmy module where the from-import resolves.
    monkeypatch.setattr(tmymod, "_ensure_climakitae_time_dedup_patch", spy_patch)
    monkeypatch.setattr(tmymod, "_ensure_climakitae_standard_time_patch", spy_standard_time)
    monkeypatch.setattr(tmymod, "_ensure_climakitae_earth_relative_winds", lambda: None)

    gen = BridgeTMYGenerator(verbose=False)
    tmy = gen._build_tmy(latitude=32.95, longitude=-115.55, warming_level=2.1)

    assert isinstance(tmy, _FakeTMY)
    # Warming-level parameterisation, NOT start_year/end_year — the defining
    # difference of the bridge generator's climakitae call surface.
    assert tmy.kwargs == {
        "warming_level": 2.1,
        "latitude": 32.95,
        "longitude": -115.55,
        "verbose": False,
    }
    assert "start_year" not in tmy.kwargs
    # The shared dedup repair and standard-time patch apply on the bridge
    # path too.
    assert patch_calls["n"] == 1
    assert patch_calls["standard_time"] == 1
