"""Console logging configuration.

Centralises log formatting so every entry point (CLI, notebooks, scripts,
pytest) renders the same way. Rich is preferred for local runs because it
colourises log levels and adds tracebacks with locals; the configuration
falls back to stdlib logging if Rich is unavailable so unit tests and CI
remain dependency-light.
"""

from __future__ import annotations

import logging
from typing import Literal

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_DEFAULT_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def configure_logging(level: str = "INFO", *, use_rich: bool = True) -> logging.Logger:
    """Configure the root logger for the process.

    Parameters
    ----------
    level
        Threshold level name (e.g. ``"INFO"``, ``"DEBUG"``).
    use_rich
        If True and ``rich`` is importable, install the Rich log handler. If
        False or Rich is unavailable, fall back to a plain ``StreamHandler``.

    Returns
    -------
    logging.Logger
        The configured root logger, so callers may attach additional handlers.

    Notes
    -----
    Calling this function multiple times is safe — it removes any handlers
    it previously installed before adding new ones, which avoids duplicate
    log lines in notebook reloads.
    """
    root = logging.getLogger()
    root.setLevel(level)

    # Strip any handlers this function previously installed so repeated calls
    # from notebooks / tests do not accumulate duplicates.
    for handler in list(root.handlers):
        if getattr(handler, "_cal_resilience_installed", False):
            root.removeHandler(handler)

    handler: logging.Handler
    if use_rich:
        try:
            from rich.logging import RichHandler

            handler = RichHandler(
                show_time=True,
                show_level=True,
                show_path=False,
                markup=False,
                rich_tracebacks=True,
            )
            handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
        except ImportError:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter(_DEFAULT_FORMAT))
    else:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(_DEFAULT_FORMAT))

    handler.setLevel(level)
    handler._cal_resilience_installed = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    return root
