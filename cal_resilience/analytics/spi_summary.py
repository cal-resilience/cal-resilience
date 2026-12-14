"""Portfolio-level summary analytics (proposal 0006 capability 4).

26,152 SPI facilities cannot be reviewed one at a time. This module rolls a
:class:`~cal_resilience.pipeline.PortfolioAssessment` up into per-hazard
distributions grouped by a facility dimension — the owning agency
(``Facility.organization``), the ``county``, the ``property_type``, or the whole
portfolio — so a reviewer can see, e.g., "how many of CDCR's structures score
``high`` on wildfire" at a glance.

**Per hazard, never a composite.** Every roll-up is computed independently for
each hazard and reported in its own row. cal-resilience does not assert a
composite multi-hazard score at v0.1 — "high" means different things across
hazards, so they are never summed or averaged into a single index (see
the "Cross-hazard consistency" principle). A dashboard row is a per-hazard
count of ``low``/``medium``/``high`` facilities, nothing more.

**Horizon.** Distributions are computed at one horizon (``service_life`` by
default, the forward-looking end-of-design-life view; ``current`` for the
present-day baseline). The static current-day hazards (flooding, landslides,
earthquake, tsunami) are horizon-invariant, so their two horizons are identical
— the horizon choice moves the Pattern-A ensemble hazards, wildfire's compound
fire-weather part and coastal sea-level rise.

It reuses the scores the pipeline already produces (``FacilityAssessment.
leed_row``) and groups by fields already on ``Facility``; it introduces no new
hazard or assessment logic. First-PR scope is a single assessed agency; a
statewide roll-up waits on the v0.2 cloud path.
"""

from __future__ import annotations

import csv
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from cal_resilience.analytics.site_screening import HORIZONS
from cal_resilience.pipeline import PortfolioAssessment
from cal_resilience.portfolio.schema import Facility

# The categorical exposure levels, worst-first for display. ``NA`` collects
# facilities where the hazard was absent/unassessed for that facility.
LEVELS: tuple[str, ...] = ("high", "medium", "low", "NA")

# The facility dimensions a roll-up can group by.
_DIMENSIONS: dict[str, Callable[[Facility], str]] = {
    "agency": lambda f: f.organization or "(unknown agency)",
    "county": lambda f: f.county or "(unknown county)",
    "property-type": lambda f: f.property_type or "(unknown type)",
    "all": lambda f: "all",
}


@dataclass
class DistributionRow:
    """One (group, hazard) cell: the per-level facility counts and the total."""

    group: str
    hazard: str
    counts: dict[str, int] = field(default_factory=dict)
    total: int = 0

    def count(self, level: str) -> int:
        return self.counts.get(level, 0)

    def pct(self, level: str) -> float:
        """Percent of the group's facilities at ``level`` (0.0 when empty)."""
        return 100.0 * self.count(level) / self.total if self.total else 0.0


def dimensions() -> tuple[str, ...]:
    """The dimension keys accepted by :func:`distribution` / the CLI."""
    return tuple(_DIMENSIONS)


def _hazard_ids(assessment: PortfolioAssessment) -> list[str]:
    """Stable, sorted union of hazard ids seen across the assessed facilities."""
    seen: set[str] = set()
    for fa in assessment.facilities:
        seen.update(fa.leed_row)
    return sorted(seen)


def distribution(
    assessment: PortfolioAssessment,
    *,
    by: str = "agency",
    horizon: str = "service_life",
) -> list[DistributionRow]:
    """Per-hazard level counts grouped by a facility dimension.

    ``by`` is one of :func:`dimensions` (``"agency"`` / ``"county"`` /
    ``"property-type"`` / ``"all"``). ``horizon`` is ``"service_life"`` (default)
    or ``"current"``. Returns one :class:`DistributionRow` per (group, hazard),
    sorted by group then hazard. Each group's ``total`` is its facility count, so
    a facility missing a hazard is counted under ``NA`` (never dropped, never
    summed across hazards). Raises ``ValueError`` for an unknown ``by`` or
    ``horizon``.
    """
    if by not in _DIMENSIONS:
        raise ValueError(f"unknown group dimension {by!r}; choose one of {dimensions()}")
    if horizon not in HORIZONS:
        raise ValueError(f"unknown horizon {horizon!r}; choose one of {HORIZONS}")

    key_of = _DIMENSIONS[by]
    hazard_ids = _hazard_ids(assessment)

    # group -> facility count, and group -> hazard -> level -> count
    group_totals: dict[str, int] = {}
    tallies: dict[str, dict[str, dict[str, int]]] = {}
    for fa in assessment.facilities:
        group = key_of(fa.facility)
        group_totals[group] = group_totals.get(group, 0) + 1
        hazard_map = tallies.setdefault(group, {})
        for hazard_id in hazard_ids:
            level = fa.leed_row.get(hazard_id, {}).get(horizon, "NA")
            if level not in LEVELS:
                level = "NA"
            level_map = hazard_map.setdefault(hazard_id, {})
            level_map[level] = level_map.get(level, 0) + 1

    rows: list[DistributionRow] = []
    for group in sorted(group_totals):
        for hazard_id in hazard_ids:
            counts = tallies.get(group, {}).get(hazard_id, {})
            rows.append(
                DistributionRow(
                    group=group,
                    hazard=hazard_id,
                    counts={lvl: counts.get(lvl, 0) for lvl in LEVELS},
                    total=group_totals[group],
                )
            )
    return rows


def _dim_header(by: str) -> str:
    return {"property-type": "type", "all": "portfolio"}.get(by, by)


def render_table(rows: list[DistributionRow], *, by: str = "agency") -> str:
    """Aligned console table: one line per (group, hazard) with level counts and
    the ``%high`` share. Groups with no facilities are omitted."""
    header = [_dim_header(by), "hazard", "n", "high", "med", "low", "na", "%high"]
    table_rows: list[list[str]] = [header]
    for r in rows:
        table_rows.append(
            [
                r.group,
                r.hazard,
                str(r.total),
                str(r.count("high")),
                str(r.count("medium")),
                str(r.count("low")),
                str(r.count("NA")),
                f"{r.pct('high'):.0f}%",
            ]
        )
    widths = [max(len(row[c]) for row in table_rows) for c in range(len(header))]
    return "\n".join(
        "  ".join(cell.ljust(widths[c]) for c, cell in enumerate(row)) for row in table_rows
    )


def write_csv(rows: list[DistributionRow], path: str | Path, *, by: str = "agency") -> Path:
    """Write the roll-up as a CSV: one row per (group, hazard) with per-level
    counts, the total, and the ``high``/``medium`` percentages."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                _dim_header(by),
                "hazard",
                "n_facilities",
                "n_high",
                "n_medium",
                "n_low",
                "n_na",
                "pct_high",
                "pct_medium",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.group,
                    r.hazard,
                    r.total,
                    r.count("high"),
                    r.count("medium"),
                    r.count("low"),
                    r.count("NA"),
                    f"{r.pct('high'):.1f}",
                    f"{r.pct('medium'):.1f}",
                ]
            )
    return out
