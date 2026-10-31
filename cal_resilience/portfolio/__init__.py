"""Load, validate, and geocode facility portfolios."""

from __future__ import annotations

from cal_resilience.portfolio.loader import load_property_list
from cal_resilience.portfolio.schema import Facility, Portfolio

__all__ = ["Facility", "Portfolio", "load_property_list"]
