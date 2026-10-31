"""Registry re-entrancy regression tests.

``load_builtin_hazards`` relies on the ``@register`` decorator, which fires
only on a module's first import. Once a test clears the registry, a plain
re-import is a no-op (the module is cached in ``sys.modules``), so the loader
must re-register explicitly. These tests lock that behaviour in.
"""

from __future__ import annotations

from collections.abc import Generator

import pytest

from cal_resilience.hazards import load_builtin_hazards
from cal_resilience.hazards import registry as hazard_registry


@pytest.fixture(autouse=True)
def _preserve_registry() -> Generator[None, None, None]:
    """Snapshot and restore the registry so these tests don't leak state."""
    saved = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    yield
    hazard_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.update(saved)  # type: ignore[attr-defined]


def test_load_builtin_hazards_is_reentrant_after_clear() -> None:
    # Populate once, then clear as an intervening test would.
    load_builtin_hazards()
    populated = set(hazard_registry.all())
    assert "extreme_heat" in populated

    hazard_registry.clear()
    assert hazard_registry.all() == []

    # The modules are now cached in sys.modules, so the @register side-effect
    # will NOT fire again on import. The loader must re-register regardless.
    load_builtin_hazards()
    assert set(hazard_registry.all()) == populated
    assert "extreme_heat" in hazard_registry.all()


def test_load_builtin_hazards_idempotent_no_duplicates() -> None:
    load_builtin_hazards()
    first = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    # Calling again must not raise ("already registered") nor change anything.
    load_builtin_hazards()
    assert first == hazard_registry._REGISTRY  # type: ignore[attr-defined]


def test_ensure_module_registered_preserves_existing_binding() -> None:
    load_builtin_hazards()
    original = hazard_registry.get_class("extreme_heat")

    # A stand-in registered under the same id must not be displaced by a
    # re-run of the loader (ensure_* uses setdefault, not overwrite).
    class _Sentinel(original):  # type: ignore[misc, valid-type]
        pass

    hazard_registry._REGISTRY["extreme_heat"] = _Sentinel  # type: ignore[attr-defined]
    load_builtin_hazards()
    assert hazard_registry.get_class("extreme_heat") is _Sentinel
