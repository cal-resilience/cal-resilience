# Site-selection screening — point-based candidate ranking (v0.1.5)

## Decision status

- **Decided**: 2026-07 for v0.1.5 (point-based prototype).
- **Scope**: `cal-resilience screen-sites` — rank candidate building sites by
  climate risk to answer "which of these locations carries the least risk."
  Point-based only (single lat/lon, or a CSV / GeoJSON-Point / Excel file of
  candidates). Polygon-aware site screening (Capability A) is deferred to v0.4
  (proposal 0003 v2); this is its precursor.

This memo is written for contributors and methods reviewers.

## What it does

`screen-sites` reuses the existing hazard pipeline unchanged: each candidate
becomes a one-facility `Portfolio` (or is loaded from a file via the shared
`resolve_portfolio`), is run through `Pipeline.assess_portfolio`, and its
per-hazard LEED scores are compared across candidates. No new hazard or
assessment logic is introduced — only a ranking + comparison layer
(`cal_resilience/analytics/site_screening.py`).

## Ranking convention — a tally, not a composite score

cal-resilience does **not** produce a composite multi-hazard risk score at v0.1
(the "Cross-hazard consistency" principle): "high" means different things across
hazards, so they are never summed or weighted into a single number. Ranking
candidate sites therefore uses a **transparent tally**, not a composite:

- **Default** — rank by the **count of hazards a candidate scores `high` on**,
  with the `medium` count as a tiebreak, then name. Rank 1 is the site with the
  fewest material high-risk hazards. This is a plain count of independent flags,
  explicitly not a normalized or weighted risk index.
- **`--rank-by <hazard>`** — order candidates by a **single** hazard's score
  instead (no cross-hazard aggregation at all). Use this when one hazard
  dominates the siting decision.
- The **full per-hazard matrix is always shown** alongside the ranking (console
  table and the `--output` CSV), so the reader sees every candidate's score on
  every hazard, not just the summary count.

**The tally is a coarse first cut by construction (dev#253).**
- **Measured resolution.** Measured on statewide-run-015 (26,285 facilities), it
  has about **4.4 effective values** (exponential of the tally's entropy), and
  the three most common counts hold 83% of facilities.
- **Saturation is not the cause.** Dropping the most saturated columns makes it
  *coarser*: without extreme heat, wildfire and earthquake it falls to 3.0
  effective values. A saturated column still separates the minority it does not
  flag, so removing it loses information.
- **Use the tally to shortlist, not to order.** A count of eleven binary flags
  cannot rank finely without weighting hazards, which is the composite score
  this framework rules out. Use the per-hazard matrix and `--rank-by <hazard>`
  to discriminate within the shortlist.

## Score basis — both horizons, only where a projection exists

Both the **`current`** (present-day) and **`service_life`** (end-of-design-life)
score are captured for every hazard, so the analyst can see how each risk
*changes* over the building's design life. But this only makes sense for hazards
that **actually project** over horizons — and half of them do not:

| Projects over horizons (shown `current→service_life`) | Static current-day layer (shown as a single value) |
|---|---|
| extreme_heat, extreme_cold, drought, high_wind (Pattern A ensemble) | flooding (FEMA NFHL) |
| wildfire (compound fire-weather days projected; FHSZ and the 0–500 m score static) | landslides (CGS), earthquake (USGS NSHM), tsunami |
| sea_level_rise (OPC projections, when the county is known) | |

The static hazards set `horizon_invariant` on their result metadata: their
`current` and `service_life` are structurally identical, so the console shows a
**single value** rather than a `high→high` arrow that would falsely imply a
projection was run. The renderer reads that metadata — it is not hard-coded. A
one-line legend under the table states the notation, and the `--output` CSV adds
a `<hazard>_projects` flag beside each `<hazard>_current`/`<hazard>_service_life`
pair.

Two consequences worth stating to a decision-maker: **flooding is *not*
climate-adjusted** here, and **wildfire only partly**: FEMA flood zones and FHSZ
are current-day maps, so a site that climate change will make wetter still shows
a flat present-day flood score, and wildfire changes only through projected fire
weather, never through the fire hazard zone (LOCA2's frontal-precipitation low bias compounds this
for flooding). And **earthquake never projects by design** (no future seismic
projection in the framework). The `current→service_life` framing is truthful
only for the projecting hazards above.

The **ranking** basis defaults to `service_life` — the forward-looking horizon
appropriate to a long-lived siting decision; `--score current` ranks on today's
baseline instead. (`risk` in the LEED output currently equals `service_life`.)

## Unassessed hazards are named, not dropped

A hazard the pipeline could not score for a candidate is surfaced explicitly as
`n/a` with a reason (listed under the table and echoed by the CLI), never
silently omitted:

- **Not-yet-implemented stubs** — `wildfire_smoke` has no Cal-Adapt PM2.5 source
  yet (deferred to v0.2). The pipeline records it as a `stub` skip; the screen
  reports it as "not yet implemented" rather than dropping the column.
- **sea_level_rise on a county-unknown coordinate** — the coastal-connectivity
  gate needs a county to decide tidal exposure. A bare `--lat/--lon` candidate
  carries no county, so SLR is reported **`not assessed` (county unknown)** — it
  is *not* recorded as a reassuring `not_exposed`, which would falsely tell an
  analyst a coastal site is safe from sea-level rise. A candidate file that
  supplies a real county is assessed normally; a genuinely inland county (e.g.
  Fresno) keeps its true `not_exposed`. Reverse-geocoding the county from the
  coordinate so coastal candidates project properly is deferred future work.

Unassessed hazards are excluded from the high/medium ranking tally.

## Usage

```
# single candidate
cal-resilience screen-sites --lat 34.05 --lon -118.24 --name "LA candidate" \
    --hazard wildfire --hazard flooding -o rank.csv

# a file of candidates, default flag-count ranking
cal-resilience screen-sites --candidates sites.csv -o rank.csv

# order by one hazard instead
cal-resilience screen-sites --candidates sites.csv --rank-by wildfire
```

## Limitations

- **Point-based, not polygon-aware.** A candidate is a single coordinate; there
  is no footprint or parcel geometry. Footprint-aware analysis is v0.4
  Capability A (proposal 0003 v2).
- **No composite score by design.** The tally answers "how many high risks" and
  "which single hazard is worst," not "an overall risk number" — that would
  require a cross-hazard weighting the framework deliberately does not assert at
  v0.1.
- **Tier 1 screening.** Uses the same Class-1 hazard scores as `assess`; it does
  not incorporate Tier 2 building detail (a candidate site has no building yet).
- **Half the hazards are static, not projected** (see "Score basis" above):
  wildfire, flooding, landslides, earthquake, and tsunami are current-day agency
  layers with no future projection, so their design-life column equals their
  present-day column. flooding and wildfire in particular are *not*
  climate-adjusted.
- **sea_level_rise needs a county.** Bare-coordinate candidates report SLR as
  `not assessed` until a county is supplied (or reverse-geocoding lands); the
  screen deliberately does not emit a false `not_exposed` for them.
