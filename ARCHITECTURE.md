# Cal Resilience — Architecture & Roadmap

## Preface

This document is the intellectual backbone of the project. It explains why
the code is shaped the way it is, how the pieces fit together, and where
the project is headed between now and v1.0.

Three audiences share this file:

- **Sponsor (facilities / sustainability practitioner)**: read §1, §2,
  §6, and §7. That covers the problem, the scientific framework, the
  roadmap to a publishable assessment, and the decisions that need your
  sign-off.
- **USF undergraduate collaborators (GIS / Python)**: read §2 and §3 to
  orient, then §4 for the worked example of adding a new hazard. §5 tells
  you which limitations affect your work.
- **Yale postgraduate collaborators (climate science)**: read §2 first
  for the framework vocabulary as we use it, then §5 and §7 — the
  limitations and open design decisions are where your research
  background is most needed.
- **Maintainer**: read everything. §3 is the contract.

All jargon in this document is defined in the glossary in §8. This file
gives the durable architectural picture; see `CHANGELOG.md` for release
history.

## 1. The problem

A resilience screening for any California building portfolio has to
answer three questions for every building it covers. First, which
climate-driven and non-climate natural hazards is the building exposed
to today and over its remaining service life? Second, how serious is
that exposure relative to the building's sensitivity and adaptive
capacity? Third, can the answer be reproduced on demand from versioned
inputs? These questions apply whether the portfolio is public,
institutional, private, or commercial — a university trying to plan a
campus resilience budget, a REIT underwriting climate risk on a
commercial office portfolio, and a state agency preparing a
sustainability roadmap all ask the same thing.

Cal Resilience is built against the **DGS State Property Inventory
(SPI)** as its primary v0.1 portfolio source. SPI covers ~26,000
California state structures across ~107 agencies and 58 counties, with
DGS-curated coordinates served by a public ArcGIS REST endpoint.
Property types span the full ~30-category SPI taxonomy from purpose-
built office to specialised institutional facilities, construction
years from the 1890s to current, and CalAdapt's full California climate
range. A single methodology that survives that range will survive
most building portfolios in California. The architecture is
portfolio-agnostic: any input matching the schema works — the SPI
adapter and the general property-list workbook loader (CSV / GeoJSON /
XLSX / Parquet) are both clearly labelled.

The reference point matters because two California state agencies have
published comparable assessments. The **California Department of
Corrections and Rehabilitation (CDCR)** issued a Sustainability
Roadmap in 2023 that reports projected climate metrics (heat days,
precipitation extremes, wildfire severity, hectares burned) against a
1961–1990 baseline, for every CDCR institution, under RCP 8.5 from the
4th California Climate Change Assessment. The **Department of State
Hospitals (DSH)** published an equivalent roadmap in 2024–25. Both
CDCR and DSH appear in SPI as parent banners (resolved via
`config/agency_groups.yaml`), so the framework can be benchmarked
directly against the published roadmap cells without an external
portfolio bridge. Once calibrated against those known-good outputs,
the same pipeline runs against any California building portfolio.

Between the first site-specific engineering study and the broad state-
agency screening there is a spectrum of assessment depth. The **Arup
Universal Taxonomy for Natural Hazard and Climate Risk and Resilience
Assessments** (Arup 2024) formalises three levels:

- **Risk Class 1 — basic screening.** Portfolio-wide. Moderate spatial
  resolution. Generic indicators. Appropriate for triage, portfolio
  comparison, and shaping which facilities to escalate.
- **Risk Class 2 — detailed site-specific assessment.** Facility-level.
  Local topography. Hazard-specific modelling (hydrology, fuels). Used
  for capital project scoping.
- **Risk Class 3 — engineering / quantitative.** Component-level
  fragility curves, finish-floor elevations, structural analysis. Used
  for final design decisions and insurance.

This framework targets **Class 1** for any California building
portfolio. A Class 1 output should point a facilities team at which
buildings need a Class 2 study; it cannot replace one. The Class 1 /
Class 2 boundary in this framework follows **Tier 1 / Tier 2 data
availability** — whether building-level detail is on hand for a given
facility — not portfolio-versus-site context. A candidate-site
screening (planned v0.4) is also Class 1 work; what separates Class 1
from Class 2 is data depth, not user role.
[`docs/scope.md`](docs/scope.md) is the canonical scope statement;
[`docs/architecture/tier_2_schema.md`](docs/architecture/tier_2_schema.md)
is the v0.2 plan for moving facilities from Class 1 to Class 2 when
building-detail data becomes available.

## 2. Scientific framework

Four external bodies of work meet in this package.

### LEED v5 Climate Resilience Assessment

LEED v5 is the current USGBC rating system for Building Design +
Construction (BD+C), Interior Design + Construction (ID+C), and Building
Operations + Maintenance (O+M); see the [USGBC credit
library](https://www.usgbc.org/credits/leed-v5). In LEED v5 BD+C the
**Climate Resilience Assessment** is a prerequisite — every registered
BD+C project completes it regardless of whether the optional Climate
Resilience credit that builds on the assessment is pursued. See the
[LEED v5 BD+C Reference Guide](https://www.usgbc.org/leed/v5) for the
prerequisite text; coverage in ID+C and O+M varies, so practitioners
should consult their rating system's credit list.

The assessment lists 16 natural hazards and asks the project team to
score each on seven columns: Current Hazard Level, Service-Life Hazard
Level, Exposure, Sensitivity, Adaptive Capacity, Risk Rating, and
Potential Impact. Values are LEED's `NA / low / medium / high`. The
template covers both climate-driven hazards (extreme heat, flooding,
sea-level rise, wildfire, and so on) and **non-climate natural
hazards** (earthquake, tsunami, landslides). The "Climate" in the
template's name is slightly misleading — a compliant resilience plan
must address all 16 regardless of whether they are climate-driven. The
template expects narrative justification for any score. Our output
workbook fills the template mechanically where possible and leaves the
narrative fields for a human reviewer.

In v0.1 the framework populates **four of the seven columns** —
Current, Service Life, Exposure, and Risk — from public hazard data
evaluated at facility coordinates. The remaining three columns
(Sensitivity, Adaptive Capacity, Potential Impact) require building-
level information not present in a portfolio property list and are
populated with the placeholder string `requires_site_assessment` until
v0.2 introduces a Tier 2 building-detail schema (see
[`docs/scope.md`](docs/scope.md) for the boundary statement and
[`docs/architecture/tier_2_schema.md`](docs/architecture/tier_2_schema.md)
for the v0.2 plan). Placeholder cells render with italic-grey font in
the workbook so a reader visually distinguishes Class 1 evidence from
Class 2 placeholders.

### Arup Universal Taxonomy

The [Arup taxonomy](https://www.arup.com/insights/a-universal-taxonomy-for-natural-hazard-and-climate-risk-and-resilience-assessments/)
(Arup 2024) adds a pair of meta-ratings on top of whichever scoring scheme
a project uses: a **Risk Class 0–3** grading the depth of the hazard
analysis, and a **Resilience Class 0–3** grading the depth of the
resilience / adaptation analysis. The taxonomy exists because clients
routinely compare assessments whose underlying depth is wildly different.
Every result this framework produces is stamped `risk_class=1`; the
resilience class is left to a future extension that would cover adaptive
measures.

### California's 5th Climate Change Assessment via Cal-Adapt

California's 5th Climate Change Assessment (CA5) is the 2024–2025
scientific release coordinated by the California Natural Resources Agency
and delivered through the [Cal-Adapt Analytics
Engine](https://analytics.cal-adapt.org) and its Python client
[`climakitae`](https://github.com/cal-adapt/climakitae). CA5 publishes
**downscaled** global climate model output — meaning coarse 100 km GCM
grids have been translated onto California-scale grids (3 km) through
either statistical methods (**LOCA2-Hybrid**, daily, 15 GCMs) or
dynamical methods (**WRF**, hourly, 8 GCMs). Downscaling gives local
climate change enough spatial detail to compare neighbouring valleys,
not just neighbouring states.

**Shared Socioeconomic Pathways (SSPs)** are the CMIP6 emissions
trajectories. SSP3-7.0 is the middle-of-the-upper-range scenario, roughly
consistent with current policies implemented but not strengthened. It is
commonly used by California state agencies for multi-decadal planning
work; the state's
[Integrated Climate Adaptation and Resiliency Program (ICARP)](https://lci.ca.gov/climate/icarp/)
recommends evaluating across a range of scenarios depending on asset
service life and risk tolerance. SSP3-7.0 is this framework's default;
SSP2-4.5 is available for optimistic sensitivity, and SSP5-8.5 for
tail-risk sensitivity.

### CDCR and DSH reporting convention

Both the [CDCR 2023
Roadmap](https://green.ca.gov/Documents/CDCR/2023_CDCR_Sustainability_Roadmap_Executive_Revision_FINAL.pdf) and the
[DSH 2024–25 Roadmap](https://green.ca.gov/Documents/DSH/2024-25%20DSH%20Final%20Sustainability%20Roadmap_Signed_Accessibility_Passed.pdf) report
three horizons: a historical baseline of 1961–1990, a mid-century
projection of 2031–2060, and an end-century projection of 2070–2099.
The metrics they surface are a superset of this framework's indicators:
annual mean daily maximum temperature, days above a facility-local
Extreme Heat Threshold (EHT, the 98th percentile of 1961–1990 daily
maxima), heating and cooling degree days (HDD / CDD base 65 °F),
maximum one-day precipitation, projected sea-level rise, FHSZ class,
and modelled hectares burned. Matching this convention is not about
copying a format; it is about letting a reader who already recognises
the CDCR table read the cal-resilience output without retraining.

### Dataflow

A single facility's data flows from the portfolio source (SPI via the
DGS REST endpoint, or a user-supplied property-list workbook via
`--portfolio <path>`) through geocoding (skipped for SPI's pre-geocoded points), then into
data-source adapters and hazard assessors in parallel, and finally
through the LEED v5 scorer into an Excel workbook. The Mermaid diagram below renders natively in GitHub; a
plain-text fallback follows.

```mermaid
flowchart TD
  A[Property List .xlsx] --> B[Portfolio.loader]
  B --> C[Facility Pydantic model]
  C --> D[Nominatim geocoder + Parquet cache]
  D --> E[Geocoded Facility]
  E --> F[Pipeline]
  F --> G1[CalAdaptSource<br/>climakitae + NetCDF cache]
  F --> G2[CalFireFhszSource<br/>GeoParquet]
  F --> G3[FemaNfhlSource<br/>offline + REST]
  F --> G4[OpcSlrSource<br/>YAML + DEM]
  F --> G5[CgsTsunamiSource<br/>GeoParquet]
  G1 --> H[HazardAssessor plugins]
  G2 --> H
  G3 --> H
  G4 --> H
  G5 --> H
  H --> I[HazardResult + IndicatorResult]
  I --> J[LEED v5 scorer]
  J --> K[Excel workbook + CSV + GeoJSON]
```

Plain text fallback: Property List → loader → Facility → geocoder →
Pipeline → (CalAdapt | CalFire | FEMA | OPC | CGS) → HazardAssessor →
HazardResult → LEED v5 scorer → workbook.

## 3. Code architecture

The package is laid out in concentric layers: configuration at the
outside, domain models next, then external-world adapters, then the
plug-in hazard modules, then the scorer, then the orchestrator. Each
layer names the file a new contributor should open first.

### Configuration as code-adjacent YAML

Six YAML files under `config/` hold every threshold, scenario, hazard
metadata entry, sensitivity default, source citation, and sea-level-
rise projection the framework uses. `cal_resilience/config.py` loads
them into validated [Pydantic](https://docs.pydantic.dev) models
(`AppConfig`, `HazardsConfig`, `ScenariosConfig`, `ThresholdsConfig`,
`SourcesConfig`). Pydantic is a runtime type-checker for Python data
structures — a class whose fields are checked when the object is
constructed, with clear errors if the shape is wrong.

Values live in YAML, not Python, for two reasons. First, calibration
decisions are reviewable without diffing analytics code. Second,
non-developers — a climate scientist reviewing thresholds — can edit
them without touching Python. **Read first:** `config.py`.

### Portfolio as a Pydantic-validated domain model

`Facility` and `Portfolio` in `cal_resilience/portfolio/schema.py`
wrap the raw property list in typed classes. A `DataFrame` would have
been shorter, but an untyped DataFrame silently loses a record when the
source workbook renames a column. The Pydantic model fails loudly. The
loader in `portfolio/loader.py` tolerates header row placement shifts
and renamed columns; the geocoder in `portfolio/geocoder.py` wraps
Nominatim behind a Parquet cache so the 8-minute first-run geocoding
becomes instant thereafter. Three rows in the reference property list
fail Pydantic validation at load time — `bldg_id` values `SITE-19`,
`SITE-14`, and `SITE-15`, each with `NaN` in a required field such as
`property_type` or `managing_party`. These are source-data quality items
for the property-list maintainer, not code items; the loader logs
each skip and continues. **Read first:** `portfolio/schema.py`.

### DataSource adapters: one class per external world

`cal_resilience/data_sources/base.py` defines an abstract
`DataSource` with `is_available()` and `describe()`. Every external
feed (Cal-Adapt, CAL FIRE FHSZ, FEMA NFHL, OPC SLR projections, CGS
tsunami hazard areas) is a subclass. They register via the decorator in
`data_sources/registry.py` and are looked up by string key. That
indirection matters for three concrete reasons. First, provider
substitution is local: when California's 6th Assessment arrives, only
`cal_adapt.py` changes and every hazard keeps working. Second, tests
replace the real source with a ten-line mock — `_MockCalAdapt` in
`tests/test_pipeline.py` returns a synthetic `tasmax` DataArray so the
pipeline runs without network. Third, provenance is uniform: every
`IndicatorResult` carries the same `source_metadata` dict shape no
matter which adapter produced it, so the Excel writer stamps citations
consistently across hazards. **Read first:** `data_sources/base.py`.

### Hazard plugins: the registry pattern

`cal_resilience/hazards/base.py` defines `HazardAssessor`,
`IndicatorResult`, and `HazardResult`. A hazard is a subclass of
`HazardAssessor` that registers itself with `@register("hazard_id")`
and implements `assess(facility, horizons) -> HazardResult`. A new
hazard does not require edits to the pipeline, the CLI, or the scorer:
adding `wildfire.py` under this pattern needs zero changes to
`pipeline.py`. The only shared surface is the frozen dataclass it
returns. That pattern matters because the 16 LEED hazards have nothing
in common scientifically — `extreme_heat.py` computes an annual
percentile from a daily Kelvin timeseries while `tsunami.py` does a
point-in-polygon test on a static shapefile — and forcing them into a
common inheritance hierarchy beyond the result type would create
coupling without benefit. **Read first:** `hazards/extreme_heat.py`,
then `hazards/wildfire.py`. They are the two reference implementations
covering the two shapes hazards take in this framework (see below).

#### Three hazard shapes the framework supports (Patterns A / B / C)

Hazards in the LEED v5 set come in three scientifically distinct
shapes. The plug-in system supports all three through the same
`IndicatorResult` / `HazardResult` types. A new hazard picks the
shape that matches its underlying data — the pipeline is shape-
agnostic; the distinction surfaces only in the rendered output and
in the per-percentile category fields. Ten reference modules cover
the three patterns as of Round 4 (April 2026), with one Pattern A
stub (`wildfire_smoke`) deferred to v0.2 pending external PM2.5
data integration:

* **Pattern A — Continuous, ensemble-driven.** The indicator is a
  number (days per year, degree-days, max wind speed) computed per
  GCM ensemble member from a climate projection.
  `IndicatorResult.ensemble` carries the per-member values;
  `p17` / `p50` / `p83` percentiles are derived;
  `HazardResult.ensemble_agreement[horizon]` is one of `robust` /
  `likely` / `contested` based on the cross-GCM category consensus.
  The reference is `extreme_heat.py`. Future Pattern-A hazards
  (`drought`, `high_wind`, `extreme_cold`, `wildfire_smoke`, plus the
  planned `hectares_burned` indicator on `wildfire`) follow the same
  shape.
* **Pattern B — Deterministic, categorical (point-in-polygon, multi-
  class).** The indicator is a class string returned by a single
  geographic lookup against a static layer published by an
  authoritative agency. There is no ensemble. The classification has
  several gradations (`non_classified` / `moderate` / `high` /
  `very_high` for FHSZ; `low` / `moderate` / `high` / `very_high`
  for landslide susceptibility) or carries multiple indicators
  worst-of combined (V/VE coastal + A/AE riverine for FEMA flood
  zones, where each indicator is binary but the hazard's combined
  rating is multi-class). `IndicatorResult.ensemble` is `None`;
  per-percentile category fields on the `HazardResult` collapse to
  the same deterministic class; `IndicatorResult.source_metadata`
  carries `deterministic_categorical=True`; the LEED writer renders
  the agreement column as `robust (deterministic)`. References:
  `wildfire.py` (FHSZ + multi-ring exposure), `landslides.py` (CGS
  Map Sheet 58), `flooding.py` (FEMA NFHL coastal V/VE +
  riverine A/AE), and `earthquake.py` (USGS NSHM 2018 PGA via ASCE 7-22 at
  2%/50yr — a Pattern B variant where the indicator is a
  *continuous numeric* value rather than a categorical class
  string, but classified into low/medium/high by a NumericThreshold
  rather than a categorical lookup).
* **Pattern C — Deterministic-spatial (point-in-polygon, binary
  or near-binary).** Same shape as Pattern B but with a *single*
  binary indicator per horizon, sometimes horizon-variant. The
  underlying source is a single yes/no envelope or a numeric
  threshold against a horizon-specific projection. The reference
  is `tsunami.py` (boolean CGS hazard area; horizon-invariant);
  `sea_level_rise.py` is the horizon-variant variant (compares
  ground elevation against an OPC-projected mean sea level + surge
  buffer that *does* differ by year). The same
  `deterministic_categorical=True` flag and `robust (deterministic)`
  rendering apply. The planned liquefaction sub-indicator on
  `earthquake` (Round 4) is expected to follow this shape.

Patterns B and C share the same machinery (categorical lookup, no
ensemble, `deterministic_categorical=True`); we name them separately
because their LEED scoring tables differ — Pattern B has
`low/medium/high` gradations across many classes, Pattern C usually
has only two outcomes (`low` / `high`). The walkthrough notebooks
spell out the distinction at
[`notebooks/02_wildfire_hazard_walkthrough.ipynb`](notebooks/02_wildfire_hazard_walkthrough.ipynb)
(B), [`notebooks/03_sea_level_rise_walkthrough.ipynb`](notebooks/03_sea_level_rise_walkthrough.ipynb)
(C, horizon-variant),
[`notebooks/04_tsunami_hazard_walkthrough.ipynb`](notebooks/04_tsunami_hazard_walkthrough.ipynb)
(C, horizon-invariant), and
[`notebooks/05_landslides_hazard_walkthrough.ipynb`](notebooks/05_landslides_hazard_walkthrough.ipynb)
(B, raster-source).

The architecture is meant to keep this taxonomy stable as the
remaining six stubs get implemented over Phase B.

### Scoring separation

`cal_resilience/scoring/leed_v5.py` is a separate module from the
hazards for deliberate reasons. The same `HazardResult` can be scored
into a LEED v5 row, a CDCR-style roadmap table, an Arup-extended
report, or a custom portfolio composite. Keeping the scorer downstream
of the hazard lets the team add new output formats without rewriting
science code. `scoring/excel_writer.py` is a second, pure-I/O module
that turns a list of LEED rows into a workbook. It falls back to a
minimal layout if the official LEED v5 template `.xlsx` is not
supplied. **Read first:** `scoring/leed_v5.py`.

### Pipeline and CLI: the public surface

`cal_resilience/pipeline.py`'s `Pipeline.assess_portfolio` is the one
function 95% of users will call. It iterates facilities × hazards,
catches `NotImplementedError` on stubs and logs them as failures,
collects results into a `PortfolioAssessment` dataclass, and exposes
`to_leed_workbook`, `to_summary_csv`, and `to_geojson`. The CLI in
`cal_resilience/cli.py` (Typer framework,
[typer.tiangolo.com](https://typer.tiangolo.com)) wraps the same three
operations behind `geocode`, `assess`, and `summarize` subcommands.
**Read first:** `pipeline.py`.

## 4. Extension patterns

Three worked examples follow the same shape: files to touch, diff
sketch, tests to add.

### 4.1 Add a new hazard — wildfire

Wildfire is the best starting point because its data source
(`CalFireFhszSource`) and threshold config (`wildfire.fhsz_class` in
`config/thresholds.yaml`) are in place.

**Files to touch**

- `cal_resilience/hazards/wildfire.py` (replace the stub)
- `tests/test_hazard_wildfire.py` (new file)
- `tests/test_hazard_stubs.py` (remove `wildfire` from `STUB_IDS`)

**Diff sketch for `wildfire.py`**

Start from the stub. Replace the `StubHazard` base with `HazardAssessor`.
Set `required_sources = ["calfire_fhsz", "cal_adapt"]`. In `__init__`,
fetch both sources via `get_source(name)`. In `assess(facility, horizons)`,
call `calfire_source.classify(facility.latitude, facility.longitude)` to
get the FHSZ class as a string; classify it via `self.classify("fhsz_class",
fhsz_value)`. For the `hectares_burned` indicator, fetch modelled annual
burn area from Cal-Adapt within a 10 km bounding box around the point and
aggregate per year. Build one `IndicatorResult` per (indicator, horizon),
aggregate the indicators to a single hazard score by taking the worst of
the per-indicator classifications, and return a `HazardResult` with
`risk_class=1`.

**Tests**

One unit test with a mocked `CalFireFhszSource` that returns
`"very_high"` and asserts the hazard returns `current_score="high"`. One
unit test with a synthetic Cal-Adapt burn-area series. One
`@pytest.mark.slow` test that hits real data for one Sierra facility.

### 4.2 Add a new data source — USGS NSHM

The USGS 2023 [National Seismic Hazard
Model](https://www.usgs.gov/programs/earthquake-hazards/national-seismic-hazard-model)
publishes peak ground acceleration (PGA) with a 2% probability of
exceedance in 50 years, as a raster.

**Files to touch**

- `cal_resilience/data_sources/usgs_nshm.py` (new)
- `config/sources.yaml` (add the `usgs_nshm` entry — already stubbed)
- `tests/test_data_source_usgs_nshm.py` (new)

**Diff sketch**

Subclass `DataSource`. Set `source_metadata_key = "usgs_nshm"`. Take an
optional `raster_path` in `__init__`. Implement `is_available()` as a
file-exists check. Implement `describe()` to return the vintage and
path. Add a `pga_at_point(lat, lon) -> float` method using `rioxarray`
to sample the nearest pixel, converting to g. Decorate the class with
`@register("usgs_nshm")`. Once the source exists, replace the
`earthquake.py` stub using the same pattern as the wildfire example.

**Tests**

One unit test with a synthetic GeoTIFF placed in `tmp_path` that
asserts `pga_at_point` returns the expected value. One integration
test (`slow`-marked) that downloads the real raster and samples one
California point.

### 4.3 Recalibrate extreme-heat thresholds

The current numbers in `config/thresholds.yaml` under `extreme_heat`
bracket CDCR Roadmap ranges. A climate scientist reviewing against the
[California Heat Assessment Tool](https://www.cal-heat.org) (CHAT) may
want different cutoffs.

**Files to touch**

- `config/thresholds.yaml`
- `tests/fixtures/extreme_heat_regression.json` (new, optional)
- `tests/test_hazard_extreme_heat.py` (adjust one assertion)

**Diff sketch**

Edit `thresholds.yaml` under `extreme_heat.days_above_threshold`,
`heatwave_count`, and `cdd_65f`. Add an inline comment citing the CHAT
source and its California-specific rationale. Add a regression fixture
with expected scores for three reference facilities. Update the
extreme-heat test to assert against the new thresholds. No Python code
changes.

## 5. Known limitations and where they bite

**"Climate" in the LEED template name is a mild misnomer.** The LEED v5
Climate Resilience Assessment covers earthquake, tsunami, and
landslides in the same 16-hazard grid as climate-driven hazards. The
"Cal Resilience" product name is deliberately broader than "Cal
Climate" to match that scope. *Most affected:* audiences who read the
LEED template name literally and expect only climate coverage. *What
to do:* writers name both categories ("climate and natural-hazard
resilience") whenever the product is introduced.

**Screening depth (Class 1 only).** The 3 km spatial resolution and
generic indicators are appropriate for triage across hundreds of
buildings. They are not appropriate for a design decision on one
building. *Most affected:* the sponsor, when tempted to read a cell of
the output workbook as a facility-specific result. *What to do:*
sponsor escalate every high-risk cell to a Class 2 study before
capital action.

**Threshold calibration.** The low/medium/high cutoffs in
`config/thresholds.yaml` are first-order defaults seeded from CDCR and
DSH roadmap ranges, OPC 2024 SLR scenarios, ASCE 7 wind categories,
and US Drought Monitor SPEI cut-offs. No climate scientist has signed
them off. *Most affected:* Yale postgraduate collaborators, who are
asked to validate these before Phase C. *What to do:* Yale postgrads
review and sign off on `thresholds.yaml` during Phase B (see §6).

**Class 1 / Class 2 boundary explicit in v0.1.** The framework
populates four LEED columns (Current, Service Life, Exposure, Risk)
from public hazard data evaluated at facility coordinates. The
remaining three columns (Sensitivity, Adaptive Capacity, Potential
Impact) require Tier 2 building-detail data — operational pattern,
HVAC sizing and condition, retrofit history, business-continuity
status, finish-floor elevations, fragility-mapping inputs — that
the portfolio property list does not carry. Inferring those columns
from era-and-property-type heuristics produces something less
trustworthy than an honest placeholder, so v0.1 emits the literal
string `requires_site_assessment` for all three columns. v0.2 will
introduce a `FacilityDetail` schema (specified in
[`docs/architecture/tier_2_schema.md`](docs/architecture/tier_2_schema.md))
that, when populated for a facility, lets the framework answer
columns 5-7 with proper provenance. *Most affected:* a reviewer who
reads the placeholder as a missing feature rather than a deliberate
scope position. *What to do:* point reviewers at
[`docs/scope.md`](docs/scope.md); the placeholder is the right
answer at Class 1.

**Geocoding ambiguity.** Nominatim returns a single point for addresses
shared by multiple buildings. A complex with a courthouse plus a
jail plus parking at one address inherits a single set of coordinates.
*Most affected:* USF collaborators working on site-specific hazards.
*What to do:* USF undergrads swap Nominatim for a commercial geocoder
or a rooftop-centroid dataset; the `Geocoder` protocol is ready.

**Wildfire indicator structural limits.** The wildfire hazard
combines an at-point FHSZ classification with a multi-ring
exposure indicator. Both rest on CAL FIRE's current FHSZ map, with
all the structural limitations that map inherits: no terrain-aware
(slope-aware) weighting, no wind directionality (Diablo / Santa
Ana), and no urban-fabric discounting (paved buffers and non-
combustible surfaces don't reduce the score). Ocean exclusion was
**added 2026-04-25** as a v1.5 fix — multi-ring rings are now
clipped to the Census 2023 California land polygon before area
fractions are computed, so coastal facilities no longer have ocean
inflating their ring denominators. The connected-component
land-mask refinement remains a documented future enhancement (it
matters only for island facilities whose rings would reach
mainland California; the Catalina-to-mainland distance of ~35 km
sits just outside the current 20 km largest ring, so this isn't
triggered for the Round 1 prototype set). The 20 km search radius
for the multi-ring indicator misses smoke-only exposure at 20–50
km — Riverside-style cases where the nearest very_high SRA is 30
km out in the San Bernardino mountains. The future
`wildfire_smoke` hazard is the right architectural answer to that
gap (smoke and flame operate on fundamentally different physical
scales). *Most affected:* LRA-city buildings with mid-range
smoke exposure. *What to do:* Yale postgrads review the
`multi_ring_exposure` calibration during Phase B; USF undergrads
implement `wildfire_smoke.py` and `hectares_burned` in Phase C.

**4th vs 5th Assessment mismatch.** CDCR Roadmap numbers were computed
against 4th Assessment LOCA projections; this framework uses the 5th
Assessment via climakitae. Numeric comparisons are valid in trend terms
only. *Most affected:* the sponsor, when comparing our output to CDCR's.
*What to do:* Yale postgrads implement the `cal_adapt_legacy` adapter
in Phase C (see §6).

**Tipping-point and tail-risk treatment.** The J.P. Morgan *Tipping
Points* framing (J.P. Morgan 2026) is acknowledged and SSP5-8.5 is
selectable, but no dedicated tipping-point indicator surfaces in the
output. *Most affected:* the sponsor, for tail-risk communication with
executive audiences. *What to do:* Yale postgrads add a tipping-point
column in Phase D.

**GCM ensemble handling — decided 2026-04-22.** The original
implementation averaged silently across the CMIP6 ensemble members
Cal-Adapt returned. v0.1 now propagates the full ensemble: p17, p50,
and p83 categories plus an agreement flag reach the LEED workbook.
See "Communicating uncertainty in a categorical output" below for
the decision record and
[`docs/methods/ensemble_handling.md`](docs/methods/ensemble_handling.md)
for full rationale. *Most affected:* anyone reading earlier drafts
of this document where this was an open question. *What to do:*
nothing further at v0.1; the decision is amendable via
`config/ensemble.yaml` if Yale methods review surfaces refinements
during Phase B.

**SPEI methodology choices for the drought hazard.** Round 2's
drought hazard uses the Standardized Precipitation Evapotranspiration
Index (Vicente-Serrano et al. 2010) at 12-month scale, fitted with
Pearson Type III against the 1961-1990 calibration window. PET is
estimated via Hargreaves-Samani from daily tmin / tmax. Three
limitations carry through: PET via Hargreaves overestimates in humid
coastal climates (modest bias for California's Mediterranean
regime); SPEI's water balance does not model snowpack-driven
hydrology (relevant for Sierra facilities — winter precipitation is
treated as immediately available); the 12-month aggregation masks
intra-monthly precipitation patterns. Distribution choice: the
upstream `climate-indices` package as of 2.4 ships Pearson Type III
and Gamma but not log-logistic (Vicente-Serrano's original
recommendation); the Phase B Yale methods review can revisit if a
log-logistic implementation is preferred, either by contributing
back to upstream or vendoring a fit. *Most affected:* Sierra-
adjacent facilities and any reviewer who reads the Round 2 drought
results without the methodology context. *What to do:* document the
choices in [`docs/methods/drought_spei.md`](docs/methods/drought_spei.md);
the v0.2 enhancement plan covers snow-modified SPEI and multi-scale
reporting (3-month, 12-month, 24-month side by side).

**High-wind hazard reports daily mean, not 3-second gust.** Round 2's
`high_wind` hazard uses Cal-Adapt's `wspeed` variable (10 m daily
mean) rather than peak gust. ASCE 7 design wind speeds — used for
structural sizing — are 3-second peak gust values; typical gust-to-
mean ratios are 1.5-1.7 over open terrain and higher over complex
terrain. The framework's indicator therefore captures **trend and
exposure** over time, not design-load compliance. A facility flagged
high under `annual_max_daily_wind` is one whose sustained windiness
is increasing and exceeds typical California daily-mean wind; a
Class 2 wind study using WRF-hourly output (which Cal-Adapt also
publishes for a smaller 4-GCM ensemble) or a site-specific
micrometeorological survey is required before any structural design
decision. *Most affected:* any reader who interprets the indicator
as ASCE 7-aligned. *What to do:* the caveat is recorded prominently
in the hazard's docstring, in
[`docs/methods/wind_variable_choice.md`](docs/methods/wind_variable_choice.md),
and on every IndicatorResult's `source_metadata.caveat`. The v0.3
WRF-hourly path adds a gust-factor approximation to complement the
daily-mean indicator.

**FEMA NFHL is current-state mapping.** Round 3's flooding hazard
uses FEMA's National Flood Hazard Layer to determine SFHA
membership at facility coordinates. The mapping is **not
horizon-aware**: climate-driven changes to flood frequency /
intensity (more atmospheric rivers driving riverine A; sea-level
rise expanding coastal V) are not reflected in the v0.1 indicator.
All three horizon results equal the at-point classification. The
framework's separate `sea_level_rise` hazard captures the
SLR-expanding-coastal-V piece; the climate-driven precipitation
intensification gap is deferred to v0.2 per
[proposal 0003 v2](docs/proposals/0003-future-weather-library-and-site-screening.md)
(continuous-precipitation indicator from Cal-Adapt). Additional v0.1
limitations: polygon-only (no depth or velocity at design event,
even though STATIC_BFE is preserved in the GeoParquet); coverage
vintage varies by California county; one polygon (OBJECTID
23180704) was unfetchable from FEMA's REST endpoint and is omitted
from the v0.1 California layer (recorded count: 44,960 of 44,961).
*Most affected:* facilities along atmospheric-river-prone river
corridors and coastal facilities near the SLR-expansion edge of
existing V zones. *What to do:* the limitation is recorded in the
hazard's docstring, in
[`docs/hazards/flooding.md`](docs/hazards/flooding.md), and on
every IndicatorResult's `source_metadata.limitation`. v0.2 adds the
continuous-precipitation indicator that closes the riverine
intensification gap.

### Communicating uncertainty in a categorical output

**Decided for v0.1** (2026-04-22). The full decision, rationale, and
alternatives live in
[`docs/methods/ensemble_handling.md`](docs/methods/ensemble_handling.md);
this section records the outcome.

The LEED v5 template is a categorical `NA / low / medium / high` grid
with no native column for model uncertainty. v0.1 reports the
**median-ensemble category** in the native LEED columns so the
workbook still satisfies LEED compliance at face value, and adds two
Arup-extended columns per hazard:

- **Ensemble Range** renders `[p17_cat, p50_cat, p83_cat]` — the
  category triplet across the IPCC AR6 "likely range" percentiles.
- **Ensemble Agreement** renders `robust` (p17, p50 and p83 in one
  category), `likely` (they span two adjacent categories), or `contested`
  (low to high).

The Portfolio Summary sheet adds two counts per hazard: "High (robust
+ likely)" and "High (any member)". Strict-LEED exports can drop the
Arup-extended columns without touching the native cell values.

Alternatives considered (twin workbooks, narrative-only) are
documented in the methods memo and remain fallbacks if Phase B review
or a LEED-strict compliance audit rules them in.

## 6. Roadmap

cal-resilience uses semantic versioning (`v0.x.y`) for release
planning. The full roadmap covering v0.1.0 through v0.4+ — including
version scopes, dependencies, current status, methodology research
backlog, and external engagement — is documented in
[`docs/ROADMAP.md`](docs/ROADMAP.md).

The roadmap aligns with the framework's original four-phase
development plan: Phase A → pre-v0.1.0 (foundation, complete);
Phase B → v0.1.0 (hazard library scaffold, closed 2026-04-28
by run 007a); Phase C → v0.3 (peer review and pilot publication,
per [`docs/proposals/0004-phase-c-publication-plan.md`](docs/proposals/0004-phase-c-publication-plan.md));
Phase D → v0.4+ (generalisation to other California state
portfolios). Status indicators in `docs/ROADMAP.md` reflect the
current state of each work item; effort estimates are in
contributor-weeks of focused work rather than calendar dates.

## 7. Open design decisions

1. **GCM ensemble strategy.** ~~Open~~ **Decided for v0.1 on 2026-04-22**
   — full ensemble propagation: p17 / p50 / p83 per IPCC AR6 "likely
   range", equal weight per GCM, all 15 LOCA2-Hybrid models included,
   with per-percentile categories and an agreement flag (`robust` /
   `likely` / `contested`) surfaced on the workbook. The methods memo
   at [`docs/methods/ensemble_handling.md`](docs/methods/ensemble_handling.md)
   records the rationale, alternatives, and the six secondary questions
   (including the hot-model subset) that remain open for Phase B Yale
   methods review. All four knobs live in `config/ensemble.yaml`, so
   amending the decision is a YAML edit.
2. **Scenario publication.** Current default: SSP3-7.0 only. Tradeoff:
   SSP5-8.5 side by side adds tail-risk context for executive audiences
   but doubles compute time. Code supports either.
3. **Portfolio scope.** Current default: every facility in the
   requested SPI agency (or every row in a user-supplied portfolio
   workbook), including leased. Owned-only is a one-line filter. Tradeoff:
   leased facilities are often where the operator has least capital
   control, so including them raises the visible risk surface but
   dilutes actionable signal.
4. **Output format.** Current default: LEED v5 seven-column output
   (six native + `potential_impact`). Tradeoff: Arup-extended adds
   `risk_class` and resilience columns at the cost of deviating from the
   official template.
5. **Source attribution.** Current default: per-cell `source_metadata`
   kept in-memory; workbook writes a single footer citing CA5 and
   Cal-Adapt. Tradeoff: per-cell footnotes clutter the workbook but
   strengthen auditability.
6. **Redistribution of the four reference PDFs** (CDCR 2023, DSH 2024–25,
   Arup 2024, J.P. Morgan 2026). Currently these live only in an
   external data directory outside the repo. Tradeoff: redistribution
   needs licence review.

## 8. Glossary

**ASCE 7** — American Society of Civil Engineers standard for minimum
design loads on buildings. The source of common wind-pressure thresholds
(~40 m/s) referenced in the high-wind hazard.

**CDD (cooling degree days)** — Annual sum of max(0, daily_temp − base),
with base typically 65 °F. Proxy for building cooling load. The EHT-
proxy for HVAC sizing.

**climakitae** — The Python client for the Cal-Adapt Analytics Engine.
Resolves an intake-esm catalog against AWS S3 and returns `xarray`
DataArrays.

**CGS tsunami hazard area** — Polygons published by the California
Geological Survey (2021) identifying areas that could flood in a
credible tsunami event.

**Cal-Adapt Analytics Engine** — The online platform delivering
California's 5th Climate Change Assessment downscaled outputs. See
[`analytics.cal-adapt.org`](https://analytics.cal-adapt.org).

**Downscaling** — Translating coarse global climate model output
(~100 km grid) to regional resolution (3 km here) via statistical or
dynamical methods.

**EHT (Extreme Heat Threshold)** — The 98th percentile of daily maximum
temperature over a facility's 1961–1990 baseline. A facility-local
threshold; what counts as "extreme" depends on local climate.

**Ensemble** — The set of different GCM runs used to bracket model
uncertainty. CMIP6 includes dozens; CA5 uses 15 for LOCA2-Hybrid and
8 for WRF.

**FHSZ (Fire Hazard Severity Zone)** — CAL FIRE's zoned polygon layer
classifying land into Moderate / High / Very High hazard categories.

**GCM (General Circulation Model)** — A global climate model that
simulates atmospheric physics at ~100 km resolution. Downscaling turns
its output into regional projections.

**HDD (heating degree days)** — The heating counterpart to CDD:
annual sum of max(0, base − daily_temp), base 65 °F.

**LEED v5** — The current USGBC green-building rating system. Its
Climate Resilience Assessment is mandatory for BD+C projects.

**LOCA2-Hybrid** — The statistical downscaling method used for daily
Cal-Adapt outputs. 15 GCMs (14 under SSP3-7.0), several runs for some, one vote per GCM, at 3 km resolution.

**MSL (mean sea level)** — The datum against which SLR projections are
stated. OPC 2024 uses the year-2000 MSL.

**NetCDF** — Self-describing binary file format standard in climate
science; what climakitae returns and what the cache writes.

**NFHL (National Flood Hazard Layer)** — FEMA's authoritative flood-
zone GIS dataset; accessed here as both an offline GeoParquet and a
live ArcGIS REST service.

**OPC** — California Ocean Protection Council. Publishes the state's
SLR planning guidance; the 2024 update is the current source.

**Parquet** — Columnar binary format used for the geocode cache and
for intermediate DataFrame storage.

**Pydantic** — Python runtime validation library. `AppConfig` and
`Facility` are Pydantic models.

**RCP** — Representative Concentration Pathway. The CMIP5 emissions
scenario naming convention superseded by SSPs in CMIP6. RCP 8.5 is
the 4th Assessment analogue of SSP5-8.5.

**Resilience Class** — The Arup taxonomy's depth grade for resilience
analysis (0–3). Not yet used by this framework.

**Risk Class** — The Arup taxonomy's depth grade for hazard analysis
(0–3). This framework stamps `risk_class=1` on every output.

**SFHA (Special Flood Hazard Area)** — FEMA's "1% annual chance" flood
zone. Zone codes A, AE, AH, AO, V, VE all qualify.

**SLR (sea-level rise)** — Projected rise relative to a baseline MSL.
OPC 2024 publishes it in feet.

**SSP (Shared Socioeconomic Pathway)** — The CMIP6 emissions scenario
naming convention. SSP3-7.0 is our default.

**Typer** — The Python CLI framework used for `cal_resilience/cli.py`.
Built on Click.

**USGS NSHM** — U.S. Geological Survey National Seismic Hazard Model.
Source for PGA values in the earthquake hazard.

**WRF (Weather Research and Forecasting)** — The dynamical downscaling
method used for hourly Cal-Adapt output. 8 GCMs × 1 run each.

**xarray** — Python library for labelled N-dimensional arrays. The
common currency for all climate data in this framework.
