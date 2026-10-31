"""Data-source registry re-entrancy regression tests.

``load_builtin_data_sources`` relies on the ``@register`` decorator, which
fires only on a module's first import. Once a test clears the registry, a plain
re-import is a no-op (the module is cached in ``sys.modules``), so the loader
must re-register explicitly.

Before the loader did that, an empty registry was **silent**: every
``get_source(...)`` raised ``KeyError`` for the rest of the process, and
``Pipeline.assess_portfolio`` turned that into a per-hazard "not registered"
failure rather than an error. Runs completed with hazards quietly missing.
These tests lock the fix in. The hazard-side equivalents live in
``test_hazard_registry.py``.
"""

from __future__ import annotations

from collections.abc import Generator

import pytest

from cal_resilience.data_sources import load_builtin_data_sources
from cal_resilience.data_sources import registry as ds_registry


@pytest.fixture(autouse=True)
def _preserve_registry() -> Generator[None, None, None]:
    """Snapshot and restore the registry so these tests don't leak state."""
    saved_cls = dict(ds_registry._REGISTRY)  # type: ignore[attr-defined]
    saved_inst = dict(ds_registry._INSTANCES)  # type: ignore[attr-defined]
    yield
    ds_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    ds_registry._REGISTRY.update(saved_cls)  # type: ignore[attr-defined]
    ds_registry._INSTANCES.clear()  # type: ignore[attr-defined]
    ds_registry._INSTANCES.update(saved_inst)  # type: ignore[attr-defined]


def test_load_builtin_data_sources_is_reentrant_after_clear() -> None:
    # Baseline from a *clean* load, not from whatever is in the registry on
    # entry: other test modules register their own sources (test_hazards_base
    # adds "mock_source"), and those cannot come back from a builtin reload, so
    # snapshotting the live registry here would compare unequal sets.
    ds_registry.clear()
    load_builtin_data_sources()
    builtins = set(ds_registry.list_sources())
    assert "cgs_landslide" in builtins

    ds_registry.clear()
    assert ds_registry.list_sources() == []

    # The modules are cached in sys.modules, so @register will NOT fire again
    # on import. The loader must re-register regardless.
    load_builtin_data_sources()
    assert set(ds_registry.list_sources()) == builtins


def test_get_source_works_again_after_clear_and_reload() -> None:
    """The symptom that made this worth fixing: a cleared registry left
    ``get_source`` raising for the rest of the process, which the pipeline
    swallowed into an opaque per-hazard failure."""
    load_builtin_data_sources()
    ds_registry.clear()
    load_builtin_data_sources()
    assert ds_registry.get_class("cgs_landslide") is not None


def test_load_builtin_data_sources_idempotent_no_duplicates() -> None:
    load_builtin_data_sources()
    first = dict(ds_registry._REGISTRY)  # type: ignore[attr-defined]
    # Calling again must not raise ("already registered") nor change anything.
    load_builtin_data_sources()
    assert first == ds_registry._REGISTRY  # type: ignore[attr-defined]


def test_unbuildable_assessor_is_not_reported_as_unregistered() -> None:
    """A hazard whose ``__init__`` raises is a different fault from a typo'd
    ``--hazard`` id, and the failure reason must say which. Both used to be
    collapsed into "not registered" by a bare ``suppress(KeyError)``."""
    from cal_resilience import load_config
    from cal_resilience.hazards import load_builtin_hazards
    from cal_resilience.pipeline import _build_assessors

    load_builtin_hazards()
    load_builtin_data_sources()
    # Landslides resolves cgs_landslide in __init__; an empty source registry
    # makes that raise KeyError.
    ds_registry.clear()

    assessors, unavailable = _build_assessors(["landslides", "no_such_hazard"], load_config())

    assert "landslides" not in assessors
    assert unavailable["no_such_hazard"] == "not registered"
    assert unavailable["landslides"].startswith("assessor unavailable:")
    assert "cgs_landslide" in unavailable["landslides"]


def test_ensure_module_registered_preserves_existing_binding() -> None:
    load_builtin_data_sources()
    original = ds_registry.get_class("cgs_landslide")

    # A stand-in registered under the same name must not be displaced by a
    # re-run of the loader (ensure_* uses setdefault, not overwrite) — this is
    # what lets a test substitute a source and still call the loader.
    class _Sentinel(original):  # type: ignore[misc, valid-type]
        pass

    ds_registry._REGISTRY["cgs_landslide"] = _Sentinel  # type: ignore[attr-defined]
    load_builtin_data_sources()
    assert ds_registry.get_class("cgs_landslide") is _Sentinel
