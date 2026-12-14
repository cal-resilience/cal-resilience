# Portfolio analytics — per-hazard exposure roll-ups (proposal 0006 capability 4)

## Decision status

- **Decided**: 2026-07 for v0.2 (SPI portfolio extensions, proposal 0006
  capability 4). First landing is single-agency scope; statewide roll-ups wait
  on the v0.2 cloud path.
- **Scope**: `cal-resilience analyze agency-dashboard` /
  `cal-resilience analyze portfolio-summary` — summarize an assessed portfolio's
  per-hazard exposure, grouped by a facility dimension.

This memo is written for contributors and methods reviewers.

## What it does

26,152 SPI facilities cannot be reviewed one at a time. These commands run the
scoped portfolio through the existing hazard pipeline (exactly as `assess` and
`screen-sites` do — `resolve_default_scope` → `resolve_portfolio` →
`Pipeline.assess_portfolio`) and roll the resulting per-hazard LEED scores up
into a distribution: for each group and each hazard, the count and percent of
facilities at `low` / `medium` / `high` (and `NA` where a hazard was absent for
a facility). No new hazard or assessment logic is introduced — only an
aggregation layer (`cal_resilience/analytics/spi_summary.py`).

Grouping dimensions (`--by`, or the fixed `agency` of `agency-dashboard`):

- **agency** — `Facility.organization` (the owning state agency)
- **county** — `Facility.county`
- **property-type** — `Facility.property_type`
- **all** — the whole portfolio as one group

## The central convention — per hazard, never a composite

cal-resilience does **not** produce a composite multi-hazard risk score at v0.1
(the "Cross-hazard consistency" principle): "high" means different things across
hazards, so they are never summed, weighted, or averaged into a single index.
Every roll-up here is therefore **per hazard** — a dashboard row is one hazard's
low/medium/high counts for one group, and the module never combines hazards.
This is the same discipline the site-screening ranking follows (a tally, not a
composite; see [`site_screening.md`](site_screening.md)).

## Horizon

Distributions are computed at one horizon — `service_life` (default, the
forward-looking end-of-design-life view) or `current` (present-day baseline),
via `--horizon`. The static current-day hazards (flooding, landslides,
earthquake, tsunami) are horizon-invariant, so their two horizons are identical
(wildfire is a hybrid: only its compound fire-weather part projects);
the horizon choice only moves the Pattern-A ensemble hazards and coastal
sea-level rise (see [`site_screening.md`](site_screening.md) "Score basis" for
which hazards project).

## Usage

```
# per-hazard exposure counts by agency, written to CSV
cal-resilience analyze agency-dashboard --agency DSH -o reports/dsh.csv

# the same, grouped by county (or property-type, or the whole portfolio)
cal-resilience analyze portfolio-summary --agency CDCR --by county -o out.csv

# present-day baseline instead of the design-life horizon
cal-resilience analyze portfolio-summary --portfolio spi --agency DSH \
    --by all --horizon current
```

## County choropleth

`cal-resilience analyze county-map` puts one of the county roll-up columns on a
map: a California county choropleth shading each county by the **percent of its
facilities scoring `high`** on a single chosen hazard. It resolves and assesses
the scoped portfolio exactly as `agency-dashboard` does, reuses
`spi_summary.distribution(by="county")` (no re-aggregation), joins the counties
to US Census Cartographic Boundary polygons, and renders.

**One hazard per map — never a composite.** A choropleth shades each county by a
single scalar, so it must show exactly one hazard's `%high`; a blended
"county risk index" would be exactly the cross-hazard composite the framework
declines to assert (the "Cross-hazard consistency" principle). The command
therefore **requires `--hazard`** — there is no all-hazard map, and no county is
ever assigned a combined score.

```
# choropleth of one hazard's %high by county (PNG)
cal-resilience analyze county-map --agency CDCR --hazard wildfire \
    -o reports/cdcr_wildfire.png

# same data as a GeoJSON FeatureCollection for any GIS / web map
cal-resilience analyze county-map --agency CDCR --hazard wildfire \
    -o reports/cdcr_wildfire.geojson --horizon current
```

Details:

- **Boundaries, fetched once.** County polygons come from the Census 2023
  Cartographic Boundary counties (1:500k), filtered to California
  (`STATEFP == "06"`) and cached under `data/interim/` (gitignored). The fetch
  and the geopandas/matplotlib imports are lazy — inside the command, never on
  the import path.
- **Defensive join.** SPI county strings are upper-case (`"SAN DIEGO"`); the
  Census layer is title-case with a `" County"` suffix. Names are normalized
  (upper-case, suffix-stripped, whitespace-collapsed) before joining, and any
  assessment county with no matching polygon is logged and reported, not
  silently dropped. Facilities with no county (`(unknown county)`) cannot be
  placed and are omitted with a log line.
- **Output format follows the suffix.** A `.png` output (default) renders the
  choropleth; a `.geojson` output writes a `FeatureCollection` with one feature
  per matched county carrying `pct_high` / `n_high` / `n_facilities` — consumable
  by any GIS or web map without the plotting stack.
- **Optional dependency surface.** The choropleth needs `geopandas` +
  `matplotlib`; the GeoJSON export needs only `geopandas` for the boundary read.
  Both stay out of the core analytics path (`spi_summary`).

## Limitations

- **Single-agency first.** The first landing operates on one assessed agency
  (e.g. DSH's 5 hospitals); a full 26K-facility statewide roll-up needs the v0.2
  cloud path and is out of scope here — no prefetch is built into this command.
- **Counts, not a risk index.** The output answers "how many facilities score
  high on each hazard," not "an overall portfolio risk number" — that would
  require the cross-hazard weighting the framework deliberately does not assert.
- **Choropleth is one hazard, per map.** The `analyze county-map` choropleth
  (above) maps a single hazard's `%high` by county; it never blends hazards into
  a per-county index. Its geopandas/matplotlib dependency stays lazy and off the
  core analytics (`spi_summary`) path.
- **`NA` is honest, not dropped.** A facility missing a hazard (e.g. a
  not-yet-implemented stub, or SLR on a county-unknown coordinate) is counted
  under `NA` for that hazard rather than silently excluded, so group totals stay
  the group's facility count across every hazard row.
