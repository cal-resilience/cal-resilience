"""Tier 2-specific exceptions."""

from __future__ import annotations


class Tier2Error(Exception):
    """Base class for Tier 2-related errors."""


class Tier2ConfigError(Tier2Error):
    """Raised when Tier 2 configuration is missing or invalid.

    Most common cause: ``CAL_RESILIENCE_DETAILS_DIR`` not set when
    a caller tries to load Tier 2 records from disk.
    """


class Tier2ParseError(Tier2Error):
    """Raised when a Tier 2 YAML file cannot be parsed or validated."""
