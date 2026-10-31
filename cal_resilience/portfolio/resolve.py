"""Single source of truth for turning a portfolio spec into a Portfolio.

Before this module the resolution logic was duplicated in three places —
``cli.assess`` (the hardcoded SPI default), ``cli._resolve_portfolio``
(spi / file-path dispatch), and ``prefetch_cal_adapt`` (its own spi /
parquet branch). This centralizes all of it so the SPI-as-default
decision and the accepted input formats live in one tested place.

Two entry points:

* :func:`resolve_portfolio` — dispatch an *explicit* spec
  (``"spi"`` or a file path) to a :class:`Portfolio`.
* :func:`resolve_default_scope` — apply the config defaults
  (``default_portfolio`` / ``default_agency``) to the raw CLI flags,
  yielding the effective ``(spec, agency)`` or signaling "no scope"
  so the caller can show its safety prompt.

This module is UI-framework agnostic (it raises
:class:`PortfolioResolutionError`, never ``typer`` errors) so it can be
shared by the Typer CLI and the plain-argparse prefetch script alike.
"""

from __future__ import annotations

import logging
from pathlib import Path

from cal_resilience.portfolio.schema import Portfolio

log = logging.getLogger(__name__)

# File extensions handled by the user-locations loader.
_LOCATION_SUFFIXES = {".csv", ".xlsx", ".xls", ".geojson", ".json"}
# Extensions (plus no-suffix) treated as a geocoded Parquet.
_PARQUET_SUFFIXES = {"", ".parquet"}


class PortfolioResolutionError(ValueError):
    """A portfolio spec could not be resolved (bad flag combination,
    missing env var, unsupported source, ...). Callers translate this
    into their own user-facing error (e.g. ``typer.BadParameter``)."""


def resolve_portfolio(
    spec: str,
    *,
    agency: str | None = None,
    geocode: bool = True,
) -> Portfolio:
    """Resolve an explicit portfolio spec to a :class:`Portfolio`.

    Parameters
    ----------
    spec
        One of:

        * ``"spi"`` — DGS State Property Inventory, filtered by ``agency``
          (banner or literal). ``agency`` is required.
        * a filesystem path — ``.csv`` / ``.xlsx`` / ``.geojson`` load via
          the user-locations loader; anything else (``.parquet`` or no
          suffix) loads via :meth:`Portfolio.from_parquet`.
    agency
        SPI agency banner or literal string. Required for ``spec="spi"``.
    geocode
        Passed to the user-locations loader for address-only rows.

    Raises
    ------
    PortfolioResolutionError
        For an invalid flag combination or an unsupported source.
    FileNotFoundError
        If a Parquet path does not exist (propagated from pandas).
    """
    spec_lower = spec.strip().lower()

    if spec_lower == "spi":
        if not agency:
            raise PortfolioResolutionError(
                "--portfolio spi requires --agency. Use --agency CDCR (etc.) "
                "to scope to a banner, or pass a literal SPI Agency string. "
                "Run `cal-resilience list-agencies` to see the inventory."
            )
        from cal_resilience.portfolio.spi_loader import load_dgs_spi_portfolio

        return load_dgs_spi_portfolio(agency_or_group=agency)

    # Filesystem path: choose the loader by extension.
    path = Path(spec)
    suffix = path.suffix.lower()
    if suffix in _LOCATION_SUFFIXES:
        from cal_resilience.portfolio.locations_loader import load_locations_file

        return load_locations_file(path, geocode=geocode)
    if suffix in _PARQUET_SUFFIXES:
        return Portfolio.from_parquet(path)
    raise PortfolioResolutionError(
        f"unsupported --portfolio value {spec!r}: extension {suffix!r} is not "
        "recognized. Use 'spi', a .parquet portfolio, or a locations "
        "file (.csv / .geojson / .xlsx)."
    )


def resolve_default_scope(
    portfolio_spec: str | None,
    agency: str | None,
    cfg: object,
) -> tuple[str | None, str | None]:
    """Apply config portfolio defaults to the raw CLI flags.

    Returns the effective ``(spec, agency)`` to hand to
    :func:`resolve_portfolio`, or ``(None, None)`` to signal that no
    scope was provided and none is configured — the caller should then
    show its no-scope prompt rather than launch anything.

    Rules (``cfg.portfolio`` supplies the defaults):

    * ``--portfolio`` given → use it verbatim (with ``--agency`` as-is).
    * only ``--agency`` given → source = ``default_portfolio``.
    * neither given → if ``default_agency`` is set, run it under
      ``default_portfolio``; otherwise ``(None, None)`` (prompt).
    """
    portfolio_cfg = getattr(cfg, "portfolio", None)
    default_portfolio = getattr(portfolio_cfg, "default_portfolio", "spi")
    default_agency = getattr(portfolio_cfg, "default_agency", None)

    if portfolio_spec is not None:
        return portfolio_spec, agency
    if agency is not None:
        # --agency only scopes the spi loader. If the configured default is
        # a file source, the agency would be silently ignored.
        if default_portfolio.strip().lower() != "spi":
            log.warning(
                "--agency %r was given but default_portfolio is %r (a file "
                "source); the agency scope does not apply and will be ignored. "
                "Pass --portfolio spi explicitly to scope by agency.",
                agency,
                default_portfolio,
            )
        return default_portfolio, agency
    if default_agency is not None:
        return default_portfolio, default_agency
    return None, None
