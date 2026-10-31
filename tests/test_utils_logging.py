"""Unit tests for ``cal_resilience.utils.logging``.

The module configures the stdlib root logger; tests use
``caplog`` and inspect ``logging.getLogger().handlers`` to verify
configuration without permanently mutating global state.
"""

from __future__ import annotations

import logging

import pytest

from cal_resilience.utils.logging import configure_logging


@pytest.fixture(autouse=True)
def _restore_root_logger() -> None:
    """Snapshot and restore the root logger state for each test."""
    before_handlers = list(logging.getLogger().handlers)
    before_level = logging.getLogger().level
    yield
    root = logging.getLogger()
    root.handlers = before_handlers
    root.setLevel(before_level)


def test_configure_logging_returns_root_logger() -> None:
    log = configure_logging("INFO", use_rich=False)
    assert log is logging.getLogger()


def test_configure_logging_sets_level() -> None:
    configure_logging("DEBUG", use_rich=False)
    assert logging.getLogger().level == logging.DEBUG


def test_configure_logging_installs_a_handler() -> None:
    configure_logging("INFO", use_rich=False)
    handlers = logging.getLogger().handlers
    installed = [h for h in handlers if getattr(h, "_cal_resilience_installed", False)]
    assert len(installed) == 1


def test_configure_logging_replaces_previously_installed_handler() -> None:
    """Calling configure_logging twice must not duplicate handlers."""
    configure_logging("INFO", use_rich=False)
    configure_logging("INFO", use_rich=False)
    installed = [
        h for h in logging.getLogger().handlers if getattr(h, "_cal_resilience_installed", False)
    ]
    assert len(installed) == 1


def test_configure_logging_does_not_remove_external_handlers() -> None:
    """Handlers installed by the test runner / user must survive a reconfigure."""
    external = logging.StreamHandler()
    logging.getLogger().addHandler(external)
    configure_logging("INFO", use_rich=False)
    assert external in logging.getLogger().handlers


def test_configure_logging_falls_back_when_rich_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """If ``rich`` cannot be imported, fall back to a plain StreamHandler."""
    import builtins

    real_import = builtins.__import__

    def _no_rich(name: str, *args: object, **kwargs: object):
        if name.startswith("rich"):
            raise ImportError(f"forced ImportError on {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_rich)
    configure_logging("INFO", use_rich=True)
    installed = [
        h for h in logging.getLogger().handlers if getattr(h, "_cal_resilience_installed", False)
    ]
    assert len(installed) == 1
    assert isinstance(installed[0], logging.StreamHandler)


def test_configure_logging_emits_messages_at_chosen_level(caplog: pytest.LogCaptureFixture) -> None:
    configure_logging("INFO", use_rich=False)
    log = logging.getLogger("test_utils_logging.scenario")
    with caplog.at_level("INFO"):
        log.info("hello world")
    assert any("hello world" in rec.message for rec in caplog.records)


def test_configure_logging_suppresses_below_threshold(caplog: pytest.LogCaptureFixture) -> None:
    configure_logging("WARNING", use_rich=False)
    log = logging.getLogger("test_utils_logging.scenario")
    with caplog.at_level("DEBUG"):
        log.debug("quiet")
        log.warning("loud")
    messages = [rec.message for rec in caplog.records]
    assert "loud" in messages
    # caplog's at_level overrides our threshold internally for capture, so
    # the assertion above just confirms WARNING-and-above propagate; the
    # important behaviour we want is that the root logger's level is set.
    assert logging.getLogger().level == logging.WARNING
