"""Unit tests for the ``cal_resilience.data_sources.base.DataSource`` ABC.

These tests exercise the abstract-method contract via a minimal
concrete subclass and verify the documented invariants:

* abstract methods cannot be skipped,
* class attributes ``name`` and ``source_metadata_key`` are
  available on instances,
* ``describe()`` returns a serialisable dict.

Concrete data sources have their own integration tests
(test_data_source_*.py); this file is only about the ABC.
"""

from __future__ import annotations

import pytest

from cal_resilience.data_sources.base import DataSource

# ---------------------------------------------------------------------------
# A minimal compliant subclass we can instantiate
# ---------------------------------------------------------------------------


class _StubSource(DataSource):
    name = "stub"
    source_metadata_key = "stub_source"

    def __init__(self, *, available: bool = True) -> None:
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "vintage": "test",
        }


def test_subclass_can_instantiate() -> None:
    src = _StubSource()
    assert isinstance(src, DataSource)
    assert src.name == "stub"
    assert src.source_metadata_key == "stub_source"


def test_subclass_is_available_returns_bool() -> None:
    assert _StubSource(available=True).is_available() is True
    assert _StubSource(available=False).is_available() is False


def test_subclass_describe_returns_dict() -> None:
    d = _StubSource().describe()
    assert isinstance(d, dict)
    assert d["source_metadata_key"] == "stub_source"


def test_describe_payload_is_json_serialisable() -> None:
    """The describe payload is embedded in IndicatorResult; must round-trip."""
    import json

    payload = _StubSource().describe()
    assert json.loads(json.dumps(payload)) == payload


# ---------------------------------------------------------------------------
# Abstract-method contract
# ---------------------------------------------------------------------------


def test_cannot_instantiate_abc_directly() -> None:
    with pytest.raises(TypeError, match="abstract"):
        DataSource()  # type: ignore[abstract]


def test_subclass_missing_describe_cannot_instantiate() -> None:
    class _MissingDescribe(DataSource):
        name = "broken"
        source_metadata_key = "broken"

        def is_available(self) -> bool:
            return True

    with pytest.raises(TypeError, match="abstract"):
        _MissingDescribe()  # type: ignore[abstract]


def test_subclass_missing_is_available_cannot_instantiate() -> None:
    class _MissingAvailable(DataSource):
        name = "broken"
        source_metadata_key = "broken"

        def describe(self) -> dict:
            return {}

    with pytest.raises(TypeError, match="abstract"):
        _MissingAvailable()  # type: ignore[abstract]


# ---------------------------------------------------------------------------
# Class-attribute defaults
# ---------------------------------------------------------------------------


def test_default_class_attributes_are_empty_strings() -> None:
    """A subclass that forgets to set ``name`` falls back to ''."""

    class _NoName(DataSource):
        def is_available(self) -> bool:
            return True

        def describe(self) -> dict:
            return {}

    src = _NoName()
    assert src.name == ""
    assert src.source_metadata_key == ""
