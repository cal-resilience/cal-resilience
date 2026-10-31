"""Point-based site-selection ranking (v0.1.5 prototype).

Ranks candidate sites from a :class:`~cal_resilience.pipeline.PortfolioAssessment`
for the everyday "which of these sites carries the least climate risk" question.

The ranking is a transparent **tally** — the count of hazards a candidate scores
``high`` on (``medium`` count as tiebreak) — **not** a composite or weighted
multi-hazard risk score. cal-resilience does not produce a composite score at
v0.1: "high" means different things across hazards, so they are never summed
into one number (see the "Cross-hazard consistency" principle). The full
per-hazard matrix is always reported alongside the rank, and ``rank_by`` offers
an explicit single-hazard ordering instead.

**Both horizons, honestly.** For a hazard that actually projects over the
building's design life (the Pattern-A ensemble hazards + sea-level rise), the
``current`` (present-day) and ``service_life`` (end-of-design-life) scores are
both shown as ``current→service_life`` so the analyst can see how the risk
*changes*. A hazard that does **not** project — the static current-day agency
layers (wildfire FHSZ, FEMA flood zones, CGS landslides, USGS seismic, tsunami),
flagged ``horizon_invariant`` by the assessor — is shown as a **single value**,
because its two horizons are structurally identical and a ``high→high`` arrow
would falsely imply a projection was run. The static/projected split is read
from each hazard result's ``horizon_invariant`` metadata, not hard-coded here.

**Unassessed hazards are named, not dropped.** A hazard the pipeline could not
score for a candidate — a not-yet-implemented stub (e.g. wildfire smoke), or
sea-level rise on a bare coordinate whose county is unknown (the coastal gate
needs a county) — is surfaced as ``n/a`` with a reason, never silently omitted
and never counted toward the high/medium tally.

This is the point-based precursor to the v0.4 polygon-aware Capability A
(proposal 0003 v2); it reuses the existing hazard pipeline unchanged.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from cal_resilience.hazards.base import HazardResult, ScoreLevel
from cal_resilience.pipeline import PortfolioAssessment

# Ordinal rank of a per-hazard category, used only for the ranking horizon's
# ``high``/``medium`` tally and the optional single-hazard ``rank_by`` ordering —
# never summed across hazards.
LEVEL_ORDER: dict[str, int] = {"NA": 0, "low": 1, "medium": 2, "high": 3}

# The two LEED horizon columns shown for every hazard.
HORIZONS = ("current", "service_life")

# Display token for a hazard that could not be assessed for a candidate.
UNASSESSED_DISPLAY = "n/a"


def _county_unresolved(county: str | None) -> bool:
    """True when a facility's county is blank or a placeholder (e.g. the
    ``"(coordinate candidate)"`` stand-in a bare ``--lat/--lon`` candidate gets),
    as opposed to a real California county name."""
    c = (county or "").strip()
    return not c or c.startswith("(")


def _projects(result: HazardResult | None) -> bool:
    """True when a hazard varies across horizons (Pattern-A ensemble hazards,
    coastal sea-level rise) — i.e. its ``current`` and ``service_life`` can
    differ. A hazard projects when **any** of its indicators is not
    ``horizon_invariant`` — this covers pure-ensemble hazards *and* hybrids
    (e.g. wildfire: a static FHSZ indicator plus a projecting compound-triggering
    one). Only a hazard whose every indicator is ``horizon_invariant`` is
    static. Unknown results default to projecting (the conservative choice)."""
    if result is None or not result.indicator_results:
        return True
    return any(
        not ir.source_metadata.get("horizon_invariant", False) for ir in result.indicator_results
    )


def _county_gated_unresolved(result: HazardResult | None, county: str | None) -> bool:
    """True when a hazard short-circuited on the coastal-connectivity county gate
    *because the county was unknown*, not because the site is genuinely inland.

    Sea-level rise records ``coastal_connectivity="not_tidal_county"`` when it
    gates a facility to ``not_exposed``. Combined with an unresolved county that
    means "we could not tell whether this coordinate is coastal", so the honest
    answer is *not assessed* rather than a falsely reassuring *not exposed*. A
    real inland county (e.g. ``"Fresno"``) is resolved, so this returns False and
    the genuine ``not_exposed`` stands."""
    if result is None or not _county_unresolved(county):
        return False
    return any(
        ir.source_metadata.get("coastal_connectivity") == "not_tidal_county"
        for ir in result.indicator_results
    )


def _stub_reason_label(reason: str) -> str:
    """Human label for a pipeline failure reason recorded against a hazard."""
    if reason == "stub":
        return "not yet implemented"
    if reason == "not registered":
        return "hazard not registered"
    return f"not assessed ({reason})"


@dataclass
class CandidateResult:
    """One candidate site's per-hazard scores (both horizons) and its rank."""

    bldg_id: str
    name: str
    latitude: float | None
    longitude: float | None
    # hazard_id -> {"current": level, "service_life": level}
    hazard_scores: dict[str, dict[str, ScoreLevel]]
    n_high: int  # count of high hazards at the ranking horizon (assessed only)
    n_medium: int  # count of medium hazards at the ranking horizon (assessed only)
    # hazard_id -> whether the hazard projects (horizon-variant) for this candidate
    projects: dict[str, bool] = field(default_factory=dict)
    # hazard_id -> reason string, for hazards that could not be assessed
    unassessed: dict[str, str] = field(default_factory=dict)
    rank: int = 0

    def score(self, hazard_id: str, horizon: str) -> ScoreLevel:
        """The candidate's score for one hazard at one horizon (``"NA"`` if absent)."""
        return self.hazard_scores.get(hazard_id, {}).get(horizon, "NA")  # type: ignore[return-value]

    def display(self, hazard_id: str) -> str:
        """The console/CSV cell for one hazard: ``n/a`` when unassessed, a single
        value when static, or ``current→service_life`` when it projects."""
        if hazard_id in self.unassessed:
            return UNASSESSED_DISPLAY
        if self.projects.get(hazard_id, True):
            return f"{self.score(hazard_id, 'current')}→{self.score(hazard_id, 'service_life')}"
        # Static hazard: both horizons are identical — show one value.
        return str(self.score(hazard_id, "service_life"))


def hazard_ids(results: list[CandidateResult]) -> list[str]:
    """Stable, sorted union of the hazard ids seen across candidates, including
    hazards that were unassessed (so they still appear as a named column)."""
    seen: set[str] = set()
    for r in results:
        seen.update(r.hazard_scores)
        seen.update(r.unassessed)
    return sorted(seen)


def rank_candidates(
    assessment: PortfolioAssessment,
    *,
    score_key: str = "service_life",
    rank_by: str | None = None,
) -> list[CandidateResult]:
    """Rank candidate sites lowest-risk first, capturing both horizons.

    Default: sort by the count of ``high``-scored hazards at the ranking horizon
    (``score_key``), then ``medium`` count, then name — a tally, not a composite
    score, so rank 1 is the site with the fewest material high-risk hazards.
    ``rank_by`` overrides to order by a single hazard's score at that horizon.
    ``score_key`` is the ranking horizon (``"service_life"`` default, or
    ``"current"``); both horizons are always captured on each result. Hazards
    that could not be assessed for a candidate (not-yet-implemented stubs, or
    sea-level rise on a county-unknown coordinate) are recorded on
    ``CandidateResult.unassessed`` and excluded from the high/medium tally.
    Raises ``ValueError`` when ``rank_by`` is not among the assessed hazards.
    """
    # Hazards the pipeline skipped entirely never reach a facility's leed_row;
    # recover them from the per-(facility, hazard) failure log so they can be
    # surfaced as named "not assessed" columns rather than silently vanishing.
    stub_by_facility: dict[str, dict[str, str]] = {}
    for bldg_id, hazard_id, reason in assessment.failures:
        stub_by_facility.setdefault(bldg_id, {})[hazard_id] = reason

    results: list[CandidateResult] = []
    for fa in assessment.facilities:
        result_by_hazard = {r.hazard_id: r for r in fa.hazard_results}
        hazard_scores: dict[str, dict[str, ScoreLevel]] = {}
        projects: dict[str, bool] = {}
        unassessed: dict[str, str] = {}
        for h, row in fa.leed_row.items():
            hazard_scores[h] = {hz: row.get(hz, "NA") for hz in HORIZONS}  # type: ignore[misc]
            result = result_by_hazard.get(h)
            projects[h] = _projects(result)
            if _county_gated_unresolved(result, fa.facility.county):
                unassessed[h] = "county unknown (SLR gate needs a county)"
        # Hazards skipped before scoring (stubs / registry gaps).
        for h, reason in stub_by_facility.get(fa.facility.bldg_id, {}).items():
            if h not in hazard_scores:
                unassessed.setdefault(h, _stub_reason_label(reason))

        assessed = [h for h in hazard_scores if h not in unassessed]
        results.append(
            CandidateResult(
                bldg_id=fa.facility.bldg_id,
                name=fa.facility.bldg_name or fa.facility.bldg_id,
                latitude=fa.facility.latitude,
                longitude=fa.facility.longitude,
                hazard_scores=hazard_scores,
                n_high=sum(1 for h in assessed if hazard_scores[h].get(score_key) == "high"),
                n_medium=sum(1 for h in assessed if hazard_scores[h].get(score_key) == "medium"),
                projects=projects,
                unassessed=unassessed,
            )
        )

    if rank_by is not None:
        present = hazard_ids(results)
        if rank_by not in present:
            raise ValueError(
                f"--rank-by hazard {rank_by!r} is not among the assessed hazards: {present}"
            )
        results.sort(
            key=lambda r: (LEVEL_ORDER.get(r.score(rank_by, score_key), 0), r.n_high, r.name)
        )
    else:
        results.sort(key=lambda r: (r.n_high, r.n_medium, r.name))

    for i, r in enumerate(results, start=1):
        r.rank = i
    return results


# One-line key explaining the per-hazard cell notation, appended under the table.
LEGEND = (
    "key: a→b = projected (changes over the design life) · single value = static "
    "current-day layer (not projected) · n/a = not assessed"
)


def render_table(results: list[CandidateResult]) -> str:
    """Console table; each hazard cell is ``current→service_life`` (projected),
    a single value (static), or ``n/a`` (unassessed). A legend line follows."""
    hids = hazard_ids(results)
    rows: list[list[str]] = [["rank", "candidate", "#high", "#med", *hids]]
    for r in results:
        rows.append(
            [
                str(r.rank),
                r.name,
                str(r.n_high),
                str(r.n_medium),
                *[r.display(h) for h in hids],
            ]
        )
    widths = [max(len(row[c]) for row in rows) for c in range(len(rows[0]))]
    table = "\n".join(
        "  ".join(cell.ljust(widths[c]) for c, cell in enumerate(row)) for row in rows
    )
    return f"{table}\n\n{LEGEND}"


def unassessed_notes(results: list[CandidateResult]) -> list[str]:
    """One line per (candidate, unassessed hazard) explaining why it was skipped."""
    notes: list[str] = []
    for r in results:
        for hazard_id, reason in sorted(r.unassessed.items()):
            notes.append(f"{hazard_id} not assessed for {r.name}: {reason}")
    return notes


def write_csv(results: list[CandidateResult], path: str | Path) -> Path:
    """Write the ranked comparison — a ``<hazard>_current`` + ``<hazard>_service_life``
    column pair per hazard, plus a ``<hazard>_projects`` flag, alongside
    rank/#high/#med. Unassessed hazards write ``n/a`` for both horizons."""
    hids = hazard_ids(results)
    hazard_cols: list[str] = []
    for h in hids:
        hazard_cols.extend(f"{h}_{hz}" for hz in HORIZONS)
        hazard_cols.append(f"{h}_projects")
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "rank",
                "candidate",
                "bldg_id",
                "latitude",
                "longitude",
                "n_high",
                "n_medium",
                *hazard_cols,
            ]
        )
        for r in results:
            hazard_cells: list[object] = []
            for h in hids:
                if h in r.unassessed:
                    hazard_cells.extend([UNASSESSED_DISPLAY, UNASSESSED_DISPLAY, ""])
                else:
                    projects = r.projects.get(h, True)
                    hazard_cells.extend(
                        [
                            r.score(h, "current"),
                            r.score(h, "service_life"),
                            "yes" if projects else "no",
                        ]
                    )
            writer.writerow(
                [
                    r.rank,
                    r.name,
                    r.bldg_id,
                    r.latitude,
                    r.longitude,
                    r.n_high,
                    r.n_medium,
                    *hazard_cells,
                ]
            )
    return out
