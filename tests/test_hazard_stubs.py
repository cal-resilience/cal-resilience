"""Tests for the hazard stubs.

Each stub must:

* Register with a unique ``hazard_id`` when imported.
* Raise ``NotImplementedError`` from :meth:`assess` so CI stays red until
  somebody actually fills it in.

The single-parametrised test below enforces both properties at once.
"""

from __future__ import annotations

import pytest

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.hazards import load_builtin_hazards, registry
from cal_resilience.portfolio.schema import Facility

HAZARD_MODULES = [
    "cal_resilience.hazards.extreme_heat",
    "cal_resilience.hazards.extreme_cold",
    "cal_resilience.hazards.drought",
    "cal_resilience.hazards.flooding",
    "cal_resilience.hazards.wildfire",
    "cal_resilience.hazards.wildfire_smoke",
    "cal_resilience.hazards.landslides",
    "cal_resilience.hazards.sea_level_rise",
    "cal_resilience.hazards.tsunami",
    "cal_resilience.hazards.earthquake",
    "cal_resilience.hazards.high_wind",
]


@pytest.fixture()
def loaded_registry() -> None:
    """Guarantee every bundled hazard is registered before a test runs.

    We reload the modules if the registry is missing any of them — a
    prior test's autouse fixture may have wiped entries since Python
    caches imported modules.
    """
    import importlib

    load_builtin_hazards()
    expected = {m.rsplit(".", 1)[-1] for m in HAZARD_MODULES}
    if not expected.issubset(set(registry.all())):
        registry.clear()
        for name in HAZARD_MODULES:
            importlib.reload(importlib.import_module(name))


@pytest.fixture()
def cfg() -> AppConfig:
    return load_config()


@pytest.fixture()
def facility() -> Facility:
    return Facility(
        bldg_id="T-001",
        bldg_name="test",
        address="1 Main St",
        city="Sacramento",
        county="Sacramento",
        latitude=38.58,
        longitude=-121.49,
    )


STUB_IDS = [
    "wildfire_smoke",
]
# Hazards that are now fully implemented and so must NOT raise
# NotImplementedError. Add to this list as more stubs get filled in.
IMPLEMENTED_IDS = [
    "extreme_heat",
    "wildfire",
    "sea_level_rise",
    "tsunami",
    "landslides",
    "drought",
    "extreme_cold",
    "high_wind",
    "flooding",
    "earthquake",
]


def test_all_stubs_register(loaded_registry: None) -> None:
    registered = set(registry.all())
    missing = [h for h in STUB_IDS if h not in registered]
    assert not missing, f"missing registrations: {missing}"
    for hid in IMPLEMENTED_IDS:
        assert hid in registered, f"implemented hazard {hid!r} not registered"
    # We expect 11 hazards total (implemented + stubs)
    all_expected = [*STUB_IDS, *IMPLEMENTED_IDS]
    assert len([h for h in all_expected if h in registered]) == 11


@pytest.mark.parametrize("hazard_id", STUB_IDS)
def test_stub_raises_not_implemented(
    loaded_registry: None, cfg: AppConfig, facility: Facility, hazard_id: str
) -> None:
    hazard = registry.get(hazard_id, cfg)
    with pytest.raises(NotImplementedError):
        hazard.assess(facility, cfg.default_horizon_specs())
