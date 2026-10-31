# Cal Resilience — Methods documentation index

This directory contains the methodology documentation for cal-
resilience's design choices. Each document explains a specific
methodology — what cal-resilience does, why this approach was
chosen, what alternatives were considered, and what limitations
apply.

The intended audience is methodologically literate readers:
external methods reviewers, contributors investigating specific
design choices, and framework users who want to understand the
basis for cal-resilience's outputs.

For higher-level documentation, see:

* [`README.md`](../../README.md) — project overview
* [`docs/scope.md`](../scope.md) — Class 1 / Class 2 / Class 3
  boundary statement
* [`ARCHITECTURE.md`](../../ARCHITECTURE.md) — system architecture
  (§3 covers the three hazard-shape patterns the methods docs
  feed)
* [`docs/methodology.md`](../methodology.md) — the higher-level
  methodology overview that frames how the documents in this
  directory fit together
* [`docs/proposals/`](../proposals/) — design proposals and
  decisions that produced specific methodology choices
* `docs/literature_review.md` — the cross-decision evidence base:
  where per-memo citations live, the completed Block 9 water-supply
  review (including its null results), and the Blocks that open
  `methods-review` issues are meant to fill

## Documents in this directory

Grouped by theme. Word counts approximate; refer to each doc for
the authoritative version.

### Climate data methodology

#### [ensemble_handling.md](ensemble_handling.md) — ~1,650 words

Cal-resilience's full ensemble propagation methodology for the
Pattern A (continuous-ensemble) hazards. Covers the 17/50/83
percentile bracket convention (aligned with IPCC AR6 "likely
range"), the agreement classifier (`robust` / `likely` /
`contested`), the rationale for full ensemble propagation versus
simpler approaches like ensemble mean, and the four configuration
knobs in `config/ensemble.yaml`. The single most-load-bearing
methodology document for any reader evaluating cal-resilience's
treatment of climate uncertainty.

#### [tmy_methodology.md](tmy_methodology.md) — ~2,700 words

The TMY-via-climakitae methodology used by Capability B's EPW
generation (the v0.1.x California weather files deliverable).
Covers the four bias-adjusted WRF models (EC-Earth3, MPI-ESM1-2-HR,
TaiESM1, MIROC6), median ensemble aggregation, the TMY3-style
weighted-month algorithm, and an explicit methodology comparison
with WeatherShift's morphing approach. Also documents the Title 24
climate-zone framing (5 zones in v0.1: CZ 3 Oakland, CZ 9
Burbank, CZ 12 Sacramento, CZ 13 Fresno, CZ 16 Blue Canyon) and
the single-SSP scope adjustment (ssp3-7.0 only) imposed by Cal-
Adapt's WRF catalog.

#### [weather_library_methodology.md](weather_library_methodology.md) — ~2,250 words

Supplement to [tmy_methodology.md](tmy_methodology.md) answering the
two questions external reviewers ask first about the California
Future Weather Library. **Bridge defensibility**: what a
`warming_level` TMY represents and why it is an acceptable stand-in
for the SSP2-4.5 / SSP5-8.5 mid-century EPWs that Cal-Adapt's WRF
catalog does not publish (the IPCC AR6 warming-level proxy,
proposal 0003 v2 Q5). **Bias-correction exposure**: a per-variable
table of what is and is not bias-corrected at the EPW output, and
which user decisions that affects (proposal 0003 v2 Q2). Also
records the known LOCA2 frontal-precipitation low bias.

#### [degree_days.md](degree_days.md) — ~1,450 words

How cal-resilience computes Heating and Cooling Degree Days (HDD /
CDD) in-framework rather than pulling pre-computed values: the
NOAA daily-mean method used for CEC fixture validation, the base-
temperature choices for the LEED workbook hazards (ASHRAE 65 °F),
and the Tier 2 / Class 2 capability that exposes user-configurable
base temperatures. The methods companion to the extreme-heat and
extreme-cold degree-day indicators.

### Hazard-specific methodology

#### [water_supply_drought.md](water_supply_drought.md) — ~2,000 words

The v0.3 water-supply drought methodology — the second,
source-attributed drought indicator, scored at a facility's
water source (the Sierra watershed its utility draws from)
rather than at the facility coordinate. Documents the
facility → PWSID (SABL) → source-basin (UWMP map) → Noah-MP
runoff chain, and — the load-bearing choice — the expected-impact
"B2" multi-source combination rule (share-weighted sum over
modelled basins in units of total supply, imports surfaced as an
explicit unassessed fraction, a lower bound on true risk) with
the A/B1/C/D alternatives it was chosen against. Provisional
thresholds, KGE model-skill bands, and the R1-R7 follow-up items
(tracking dev#98) are all recorded. Parallel to — not a replacement
for — the retained SPEI-12 climatic indicator below. Its Block 9
calibration verdicts are in the companion memo below.

#### [water_supply_drought_calibration.md](water_supply_drought_calibration.md) — ~2,100 words

The Block 9 (Q9.1-Q9.8) literature verdicts on the water-supply
drought thresholds, KGE bands, and B2 combination rule. The
headline is a null result: no California agency has codified SWE
or runoff drought thresholds, no published KGE cutoff defines
"acceptable" skill, and no methodology validates B2 — so the
provisional choices are confirmed as defensible screening
conventions with a re-stated basis rather than replaced. Records
the few surgical amendments (30th-percentile SWE cutoff, KGE
bands as descriptive not accept/reject, a Sierra reservoir-inflow
high-bias flag, non-calibrated-basin retention) and re-characterises
the groundwater and imported-water deferrals as structural
coverage gaps. Calibration companion to the design memo above.

#### [extreme_heat_thresholds.md](extreme_heat_thresholds.md) — ~900 words

Why the local-relative heat indicator's bands (`days_above_threshold`) were
recalibrated from 10 / 20 to 15 / 30 days (twice and four times the
by-construction baseline). The change is multiplicative, so the additive bands
saturated end-century (88.9% `high`) and set the heat score through worst-of.
Drought's fitting criterion is applied, and the memo states what the
recalibration does not change: the absolute indicators still band most
facilities `high` at end-century.

#### [drought_spei.md](drought_spei.md) — ~1,600 words

The SPEI methodology for the drought hazard. Documents the
Pearson Type III distribution choice (NIDIS-aligned operational
practice) versus the Vicente-Serrano log-logistic recommendation
and the Stagge GEV recommendation, plus the Hargreaves-Samani PET
methodology. Acknowledges that no published California-specific
goodness-of-fit study exists for SPEI — see open issue dev#1
(California-specific SPEI distribution goodness-of-fit assessment)
for the v0.2 research path.

#### [projected_eto_dataset.md](projected_eto_dataset.md) — ~1,100 words

What the projected reference-ETo dataset (dev#257) can and cannot
claim, and the source for the documentation that ships with it.
Three effects sit between a projected value and a CIMIS
observation, none of them an error: LOCA2-driven ETo runs ~5.5%
high, this dataset computes daily where CIMIS publishes an hourly
sum (-0.046 mm/day the other way), and the validation covers the
95 stations DWR republished in ASCE form rather than the full
network. Also records the 9-of-15 GCM ensemble and that ETo is
not ETa. Read this before using or citing that dataset.

#### [wind_variable_choice.md](wind_variable_choice.md) — ~700 words

The high_wind hazard's choice of daily-mean 10m wind speed
(`wspeed`) as the indicator variable. Includes the explicit
caveat about daily-mean vs 3-second-gust distinction (relevant for
ASCE 7 design conformance) and the v0.2-v0.3 enhancement path
toward gust-aware indicators using the Cal-Adapt WRF hourly
catalog.

#### [earthquake_indicator_choice.md](earthquake_indicator_choice.md) — ~860 words

The earthquake hazard's choice of the ASCE 7-22 design PGA
(`pgam` from the USGS designmaps endpoint) versus the strict
2%-in-50-years uniform-hazard PGA (`pgauh`). Explains the
deterministic-cap methodology, why both `pgauh` and `pga84th`
travel through provenance for transparency, and the legacy
nshmp-haz-ws → designmaps endpoint reconnaissance story.

#### [wildfire_methodology.md](wildfire_methodology.md) — ~3,900 words

The wildfire hazard methodology in two deliberately separated
parts. **What v0.1 ships**: a CAL FIRE FHSZ at-point classification
plus a 0–500 m near-field exposure score in three Beverly tiers
(deterministic, horizon-invariant; it replaced the 0–20 km multi-ring
score, dev#375), with compound fire-weather days combined worst-of. **What v0.2 targets**: compound-triggering
(multi-variable concurrent exceedance per the compound climate-
extremes literature), building-scale 0–500 m exposure framing, and
a Pattern A continuous-ensemble `hectares_burned` indicator on a
Cal-Adapt fire-area projection. Records cal-resilience's stated
methodological position beyond the LEED minimum.

#### [wildfire_smoke_data.md](wildfire_smoke_data.md) — ~1,050 words

The reconnaissance memo documenting why wildfire_smoke is deferred
to v0.2: Cal-Adapt's Analytics Engine catalog has no PM2.5 / smoke
product as of 2026-04-26. Surveys v0.2 candidate sources (a future
Cal-Adapt smoke product, EPA AirNow historical, NOAA HYSPLIT
operational, hypothetical WRF chem-aware downscaling) and
records that no wildfire indicator proxies smoke since the 0–20 km
rings were retired.

**[sea_level_rise.md](sea_level_rise.md)** — the coastal-connectivity gate: how
the framework decides whether the ocean can reach a facility at all, before
comparing its elevation against a projection. Covers why a county allowlist was
not enough (Los Angeles County qualifies because it touches the Pacific at San
Pedro, so facilities 41 km inland passed), the NOAA ocean-connected extent that
replaced it, and the three vertical datums that meet at this hazard. Read this
before interpreting any `not_exposed` in the SLR column.

### Cross-cutting

**[off_grid_facilities.md](off_grid_facilities.md)** — what happens when a
facility's LOCA2 cell carries no data at all. About 1% of a real portfolio: a
coordinate over water snaps to a masked cell, and every Pattern A hazard is
affected. Covers the capped nearest-land-cell substitution, why the cap is a
methodological claim rather than a tuning knob, why the substitute moves the
climate sampling point but **not** the parcel-scale overlays, and what the
`climate_sampling` columns mean. Read this before interpreting any `NA` in a
Pattern A column.

**[nasa_power_assessment.md](nasa_power_assessment.md)** — why NASA POWER is
read as a cross-check and never as a hazard input. Its meteorology is ~55 km and
its solar ~100 km against the ~3 km LOCA2 grid the framework scores on, so the
exclusion is structural: no hazard imports the adapter and a test enforces it.
Records the three things POWER *is* good for — an independent check on the LOCA2
inputs (dev#247), measuring the FAO-56 10 m to 2 m wind adjustment (POWER publishes
both heights), and an independent `EVPTRNS` — plus the two limitations that are
deliberately not worked around. Records why POWER's first-party MCP server is
worth attaching for exploration but not for the pipeline, the POWER team's
2026-09-22 description of their forthcoming 25 km CMIP6 product, and what would
have to be true for any of it to become a scoring input.

#### [tract_surface.md](tract_surface.md) — ~1,500 words

How the framework assesses areas: the rules for the statewide census-tract
hazard surface (proposal 0012), and for any polygon later.
- **Pattern A:** indicators per cell and run, then weighted to the tract, with
  population-weighted values primary and area-weighted alongside. Daily series
  are never averaged first.
- **Pattern B/C:** class shares, reported and not scored.
- **Within-tract spread** is reported against the tract-averaging critique.
- **Tract categories** use the existing bands, unchanged.
- **Water supply:** a population distribution by utility outcome.
- **Vulnerability context** (CalEnviroScreen 5.0, SB 535 2026, CDC SVI, HPI,
  CCHVI) is joined unchanged, never combined or endorsed.
- **Limit:** the 3 km / no-urban-heat-island resolution floor.

### Portfolio sources

#### [portfolio_sources.md](portfolio_sources.md) — ~2,600 words

The built-in portfolio input paths cal-resilience supports out
of the box: DGS State Property Inventory (SPI, ~26,000 California
state structures across 107 agencies — the primary path) and a
user-supplied locations file (CSV / GeoJSON /
Excel with coords-or-geocode geography). Judicial-branch facilities are
reachable through SPI like any other state agency. Documents the shared
`resolve_portfolio` seam, the SPI-as-default config knob
(`config/portfolio.yaml`), the agency-aggregation layer
(`config/agency_groups.yaml`), the two resolution strategies
(`literal` vs `prefix`), framework-prefixed bldg_ids
(`SPI-{rpn}-{sn}`, `USER-{id}`), the three structural
patterns that determine cell-deduplication speedup per agency
(campus-clustered, geographically-spread, mixed), and the Studio Lab
tractability projection per agency. The operative methods companion
to proposal 0005 v2.

### LEED workbook scoring

#### [tier2_leed_columns.md](tier2_leed_columns.md) — ~2,000 words

How LEED v5 workbook columns 5-7 (Sensitivity, Adaptive Capacity,
Potential Impact) are derived from Tier 2 `FacilityDetail` records
(delivered across PRs dev#59–dev#63, replacing the
`requires_site_assessment` placeholder). Documents the per-column
rule — Sensitivity as **worst-of** the §2 operational drivers;
Adaptive Capacity as a **two-tier** MAX of generic weakest-link
protective dimensions and a hazard-specific hardening best-of; and
Potential Impact as a **hybrid** formula base (service-life × sensitivity,
reduced by adaptive capacity) escalated worst-of by §9 incidents and §2
essential-services criticality — plus the detail-gating and conservative
worst-of-family philosophy (never overstate resilience), the driver
tables summarized from the three `calibratable: true` config YAMLs, the
"hazard-set value wins; pipeline fills a gap" precedence and 5→6→7
ordering, and the remaining follow-ups (sensitivity §3/§4/§5 drivers,
§10 completed-intervention boost, provenance badges, and
`potential_impact` not yet in template-mode `TEMPLATE_COLS`).

#### [site_screening.md](site_screening.md) — ~700 words

How the v0.1.5 point-based site-selection prototype
(`cal-resilience screen-sites`) ranks candidate building sites by
climate risk. Documents the ranking convention — a **transparent tally**
(count of `high`-scored hazards, `medium` as tiebreak), explicitly **not**
a composite multi-hazard score (which the framework does not assert at
v0.1) — the `--rank-by <hazard>` single-hazard override, the always-shown
per-hazard matrix, the `service_life` (end-of-design-life) score basis, and
the point-based-only scope (polygon-aware Capability A is v0.4).

#### [portfolio_analytics.md](portfolio_analytics.md) — ~600 words

How the `analyze agency-dashboard` / `analyze portfolio-summary` commands
roll an assessed portfolio up into **per-hazard exposure distributions**
grouped by agency, county, property type, or the whole portfolio (proposal
0006 capability 4). Documents the count/percent convention — every row is a
single hazard's low/medium/high counts, explicitly **not** a composite
score — the `service_life`/`current` horizon choice, the `NA`-is-not-dropped
rule, and the single-agency-first scope (statewide waits on the v0.2 cloud
path).

### Data acquisition methodology

#### [cal_adapt_data_acquisition.md](cal_adapt_data_acquisition.md) — ~1,500 words

cal-resilience's spatial methodology for Cal-Adapt LOCA2-Hybrid
data: **single-nearest-cell sampling at the published 1/32° (~3
km) grid resolution**. Documents the migration away from the
pre-Architecture-D bbox-and-mean pattern (an emergent behavior
that arose from coupling climakitae's regional-subset API with
cal-resilience's unweighted spatial-mean helper) and the
v0.1.0-boundary cache rebuild that consolidated the warm cache
under the canonical methodology. Forward considerations sketch
how polygon-aware applications in v0.3 should approach
cell-to-polygon aggregation: cosine-weighted area mean / worst-
case-per-cell / centroid-sampling for Pattern A, percentage of
polygon area in hazard zone for Pattern B/C.

#### [loca2_bias_exposure.md](loca2_bias_exposure.md) — ~950 words

Names the documented biases of the LOCA2-Hybrid fields the hazards
actually read, and which hazard is exposed to each — modelled on
the weather-library per-variable table. PresRat is the only
bias-correction layer; `pr` carries the atmospheric-river low bias
(Baek 2024), temperature agrees with an independent reanalysis, and
the apparent solar/humidity coastal gaps are point-vs-areal scale
artifacts, not field biases. The one large ETo bias is a *convention*
exposure — the FAO-56 10 m→2 m wind adjustment — not a LOCA2 field
bias. A statement of exposure, not a correction (issue dev#247).

#### [fema_nfhl_acquisition.md](fema_nfhl_acquisition.md) — ~1,050 words

The FEMA NFHL acquisition story for California flooding data.
Documents the OBJECTID-batched pagination strategy that was
required when the standard `resultOffset` paged query failed with
intermittent HTTP 500 responses, the multi-pass deferred-retry
loop (up to 6 passes, 30-150 s waits), and the single omitted
polygon (OBJECTID 23180704) that refused all retrieval attempts
and is documented as a known v0.1 data gap. Important for
reproducibility and any future cache invalidation work.

## Suggested reading paths

```mermaid
flowchart TD
    Q{"who are you?"}

    Q -->|"reviewing the methodology"| R1["docs/scope.md<br/>Class 1 / 2 / 3 boundary"]
    R1 --> R2["ensemble_handling<br/>every Pattern A depends on it"]
    R2 --> R3["the hazard memos in scope"]
    R3 --> R4["tier2_leed_columns"]
    R4 --> R5["literature_review"]

    Q -->|"working on a hazard"| H1["docs/hazards/{hazard}.md"]
    H1 --> H2["this directory's memo<br/>for that hazard"]
    H2 --> H3["cal_resilience/hazards/{hazard}.py"]
    H3 --> H4["the walkthrough notebook"]

    Q -->|"taking a research question"| C1["contributor_research_workflow"]
    C1 --> C2["the relevant Block<br/>in literature_review"]
    C2 --> C3["the memo under question"]
    C3 --> C4["open methods-review issues"]

    Q -->|"running the framework"| U1["portfolio_sources"]
    U1 --> U2["cal_adapt_data_acquisition"]
    U2 --> U3["tier2_leed_columns"]

    style Q fill:#1f4e5f,color:#fff
```

For different reader interests, here are recommended entry
points:

**Methods reviewer (e.g., external reviewer evaluating
cal-resilience methodology):**

1. [`docs/scope.md`](../scope.md) — Class 1 / Class 2 / Class 3
   boundary
2. [ensemble_handling.md](ensemble_handling.md) — ensemble
   propagation approach (every Pattern A hazard depends on this)
3. Hazard-specific docs in this directory for hazards relevant to
   the review focus
4. [tier2_leed_columns.md](tier2_leed_columns.md) — how the Class 2
   workbook columns 5-7 are derived from Tier 2 facility detail
5. `docs/literature_review.md` — cross-decision evidence, and an
   index of which memo carries the citations for a given choice

**Contributor working on a specific hazard:**

1. The hazard's domain doc at `docs/hazards/{hazard}.md`
2. The hazard's methods doc in this directory (if present)
3. The implementation at `cal_resilience/hazards/{hazard}.py`
4. The hazard's walkthrough notebook at
   `notebooks/*_{hazard}_walkthrough.ipynb`

**Contributor investigating a methodology research question:**

1. [`contributor_research_workflow.md`](contributor_research_workflow.md) — the
   workflow for methodology research issues
2. The relevant Block in `docs/literature_review.md`
   (forthcoming) that surfaced the question
3. The methods doc(s) covering the methodology in question
4. Open GitHub issues tagged `methods-review` —
   <https://github.com/cal-resilience/cal-resilience/labels/methods-review>
5. [`CONTRIBUTING.md`](../../CONTRIBUTING.md) for the general
   development workflow that frames methodology-specific guidance

**Framework user understanding output:**

1. [`README.md`](../../README.md) for project overview
2. [`docs/scope.md`](../scope.md) for what cal-resilience does and
   doesn't do
3. Hazard domain docs at [`docs/hazards/`](../hazards/) for the
   specific hazards in your output

## Conventions

Methods docs follow consistent conventions for ease of navigation:

* **Audience and prerequisites** stated near the top
* **Methodology description** explaining what cal-resilience does
* **Justification** explaining why this approach was chosen, with
  citations where applicable
* **Limitations** explicitly acknowledging known gaps
* **References** to academic literature, agency documentation,
  and related cal-resilience documents
* **Implementation reference** pointing to the relevant
  `cal_resilience/` module(s)

Cross-references between docs use relative links. Citations
follow standard academic format with DOI links where available.

## Adding a new methods document

When adding a new methods doc, please:

1. Follow the structural convention above (audience, methodology,
   justification, limitations, references, implementation).
2. Add an entry to this README in the appropriate section,
   matching the format and length of existing entries.
3. Link bidirectionally with related docs (e.g., the hazard's
   domain doc at `docs/hazards/`, the hazard's source adapter
   docstring in `cal_resilience/data_sources/`).
4. Cite academic literature where applicable.

For methodology research that produces a new methods doc as a
contributor deliverable, see
[`contributor_research_workflow.md`](contributor_research_workflow.md)
in this directory and [`CONTRIBUTING.md`](../../CONTRIBUTING.md)
at the repo root for the general development workflow.
