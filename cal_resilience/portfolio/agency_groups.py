"""Parent-agency aggregation for SPI Agency strings.

California's State Property Inventory (SPI) lists agencies at the
institution level: CDCR appears as 25+ rows (one per prison), DSH as 5
rows (one per hospital), CSU as ~23 rows (one per campus). Users
naturally think in parent-agency terms ("CDCR", "DSH", "the UC system"),
not in per-institution SPI strings. This module bridges that gap so
``cal-resilience assess --agency CDCR`` resolves to all 25+ CDCR
institutions without the caller knowing the exact SPI Agency strings.

The aggregation is configured in :data:`DEFAULT_AGENCY_GROUPS_PATH`
(``config/agency_groups.yaml``). Each banner declares a *strategy*:

* ``literal`` — the resolver returns ``institutions`` verbatim. Used for
  banners with stable institution lists (UC, Caltrans, single-row
  agencies).
* ``prefix`` — the resolver returns every SPI Agency string from a live
  snapshot that ``startswith(match)``. ``institutions`` becomes a
  fallback list used when no live snapshot is available. Used for
  banners whose member institutions evolve (CDCR adds and renames
  prisons over time).

See ``docs/proposals/0005-spi-repositioning.md`` §"config/agency_groups.yaml"
for the proposal context, and ``config/agency_groups.yaml`` for the
default banner inventory.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

log = logging.getLogger(__name__)

Strategy = Literal["literal", "prefix"]

# The default path is resolved relative to the package root so the
# library works when imported from any working directory. Tests that
# want to point at a different YAML pass an explicit path to
# :func:`load_agency_groups`.
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT = _PACKAGE_ROOT.parent
DEFAULT_AGENCY_GROUPS_PATH: Path = _REPO_ROOT / "config" / "agency_groups.yaml"


@dataclass(frozen=True)
class AgencyGroup:
    """A parent-banner aggregation of SPI Agency strings.

    Attributes
    ----------
    name
        The banner identifier (``"CDCR"``, ``"DSH"``, ``"CSU"``, ...).
    strategy
        ``"literal"`` returns :attr:`institutions` verbatim;
        ``"prefix"`` returns SPI Agency strings matching the prefix in
        ``match`` at runtime (with :attr:`institutions` as fallback).
    match
        Prefix string used by the ``"prefix"`` strategy. ``None`` for
        ``"literal"`` groups.
    institutions
        Institution list. For ``"literal"`` groups this is the
        authoritative member set; for ``"prefix"`` groups it is the
        offline / cache-cold fallback.
    """

    name: str
    strategy: Strategy
    match: str | None
    institutions: tuple[str, ...]


class AgencyGroupsError(ValueError):
    """Raised when ``agency_groups.yaml`` is malformed."""


def load_agency_groups(path: str | Path | None = None) -> dict[str, AgencyGroup]:
    """Load and validate the agency-groups YAML.

    Parameters
    ----------
    path
        Optional override; defaults to :data:`DEFAULT_AGENCY_GROUPS_PATH`.

    Returns
    -------
    dict[str, AgencyGroup]
        Banner name -> AgencyGroup. The banner-name lookup is
        case-sensitive (matches the YAML keys exactly). The resolver
        layers a case-insensitive fallback on top — see
        :func:`resolve_agency`.

    Raises
    ------
    FileNotFoundError
        If the YAML file does not exist.
    AgencyGroupsError
        If a banner is missing required fields or declares an unknown
        strategy.
    """
    yaml_path = Path(path) if path is not None else DEFAULT_AGENCY_GROUPS_PATH
    if not yaml_path.exists():
        raise FileNotFoundError(f"agency_groups.yaml not found at {yaml_path}")
    with yaml_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise AgencyGroupsError(
            f"{yaml_path}: top-level YAML must be a mapping of banner -> group spec"
        )
    groups: dict[str, AgencyGroup] = {}
    for name, spec in raw.items():
        if not isinstance(spec, dict):
            raise AgencyGroupsError(f"{yaml_path}: banner {name!r} must be a mapping")
        strategy = spec.get("strategy")
        if strategy not in {"literal", "prefix"}:
            raise AgencyGroupsError(
                f"{yaml_path}: banner {name!r} has unknown strategy {strategy!r} "
                f"(expected 'literal' or 'prefix')"
            )
        match_str = spec.get("match")
        if strategy == "prefix" and not match_str:
            raise AgencyGroupsError(
                f"{yaml_path}: banner {name!r} uses strategy='prefix' "
                f"but is missing required 'match' field"
            )
        institutions_raw = spec.get("institutions", []) or []
        if not isinstance(institutions_raw, list):
            raise AgencyGroupsError(f"{yaml_path}: banner {name!r}.institutions must be a list")
        institutions = tuple(str(s) for s in institutions_raw)
        if strategy == "literal" and not institutions:
            raise AgencyGroupsError(
                f"{yaml_path}: banner {name!r} uses strategy='literal' " f"but has no institutions"
            )
        groups[name] = AgencyGroup(
            name=name,
            strategy=strategy,
            match=match_str if strategy == "prefix" else None,
            institutions=institutions,
        )
    return groups


def resolve_agency(
    name: str,
    groups: dict[str, AgencyGroup],
    *,
    available_agencies: Sequence[str] | None = None,
) -> list[str]:
    """Resolve a banner name (or literal SPI Agency string) to SPI strings.

    Resolution order:

    1. Banner-name lookup (case-insensitive) in ``groups``.

       * For a ``"literal"`` group, return the group's institutions.
       * For a ``"prefix"`` group, return every entry of
         ``available_agencies`` that ``startswith(group.match)``.
         If ``available_agencies`` is ``None``, fall back to the
         group's documented institutions list.

    2. Otherwise treat ``name`` as a literal SPI Agency substring;
       return ``[name]`` so the downstream loader's case-insensitive
       substring filter handles it.

    Parameters
    ----------
    name
        The user-supplied agency name. Matched case-insensitively
        against banner names; passed through unchanged if no banner
        matches.
    groups
        The banner inventory from :func:`load_agency_groups`.
    available_agencies
        Live SPI Agency strings (typically from
        :meth:`SpiSource.list_agencies`). Required for ``"prefix"``
        strategy to discover new institutions; ``None`` triggers
        fallback to the YAML's documented institutions list.

    Returns
    -------
    list[str]
        Resolved SPI Agency strings, or a single-element list
        containing the original ``name`` if it isn't a banner.
    """
    banner_by_key = {k.lower(): v for k, v in groups.items()}
    group = banner_by_key.get(name.lower())
    if group is None:
        return [name]
    if group.strategy == "literal":
        return list(group.institutions)
    # prefix strategy
    if available_agencies is not None:
        discovered = [a for a in available_agencies if a.startswith(group.match or "")]
        if discovered:
            return sorted(discovered)
        log.warning(
            "agency_groups: banner %r prefix=%r matched 0 live agencies; "
            "falling back to documented institutions",
            group.name,
            group.match,
        )
    return list(group.institutions)


__all__ = [
    "DEFAULT_AGENCY_GROUPS_PATH",
    "AgencyGroup",
    "AgencyGroupsError",
    "Strategy",
    "load_agency_groups",
    "resolve_agency",
]
