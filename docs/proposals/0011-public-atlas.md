# Proposal 0011 — Public atlas: statewide map and a page per SPI building

| | |
|---|---|
| Status | Draft (2026-10-05) |
| Date | 2026-10-05 |
| Target release | After M2 (public source release) and the current statewide run's dataset DOI (statewide-run-020) |
| Target effort | 3-5 contributor-weeks, plus a three-week DGS notice period |
| Prerequisites | the current statewide run published with a Zenodo DOI (proposal 0010 Phase 3); **notice to DGS (gate, below)** |
| Author | cal-resilience contributors |
| Cross-references | dev#254 (raw indicator values to the dashboard), dev#347 (dashboard requirements from the run-014 review), dev#355 (reduced-ensemble disclosure), dev#353 (coordinate checks), dev#279 (water-supply coverage); `docs/methods/ensemble_handling.md`, `docs/methods/portfolio_sources.md`, `docs/methods/water_supply_drought.md` |

## Summary

Publish each statewide run as a **public atlas**: an interactive statewide map
and a static page for every State Property Inventory (SPI) building, generated
entirely from the release files. There is no server and no database. Each
release rebuilds the site, and every page cites the dataset version it came
from.

The map grows out of a dashboard prototype already built against run 014
(dev#347). The per-building page is new. It is the unit a facility manager, a LEED
project team or a journalist will actually open.

**No per-building output in this proposal is published before DGS, the SPI
publisher, has had notice and three weeks to name sites to withhold** (see the
gate below).

## Motivation

The framework's outputs today are a workbook, CSVs and a GeoJSON. They are
complete and auditable, but only to someone who already knows how to open them.
The people the screening is for (agency facility staff, sustainability leads,
LEED teams, the public) need two things the files do not give them:

1. **A map that respects the method.** One hazard at a time, never a composite
   (the cross-hazard-consistency principle). NA is visibly different from
   `low`. The horizon is labelled in years. Reduced ensembles and
   not-assessed reasons are on the map, not in a side file.
2. **A stable, citable page per building** that a reader can link to, cite and
   act on, and that states what the screening is not.

State agencies are directed to factor current and future climate conditions
into planning and investment decisions (Executive Order B-30-15; OPR,
*Planning and Investing for a Resilient California*). A consistent screening of
the whole inventory gives their facility staff a common starting point.

## Scope

### 1. Statewide map

- MapLibre GL with a single [PMTiles](https://docs.protomaps.com/pmtiles/)
  archive built from the release GeoJSON. About 26k points is a small file,
  hosted as a static asset.
- **One hazard at a time**, selected from a list. There is no combined layer,
  no "overall risk" and no ranking across hazards.
- A **horizon toggle**: 1961–1990 baseline, mid-century (2031–2060) and end of
  century (2070–2099), labelled in years rather than "service life".
- **NA styled distinctly** (e.g. hatched grey), never as a light shade of `low`.
  A water-supply legend by `water_supply_na_group`, with a denominator caption
  ("scored N of M").
- **Reduced-ensemble badge** on hazards whose `reduced_ensemble_<hazard>` is
  true (high wind, wildfire compound fire weather).
- **Drought at the facility and drought at the water source** as two separate
  layers (`drought_at_facility`, `drought_at_water_source`), never merged.

### 2. A page per building (`/building/<bldg_id>`)

| Section | Content |
|---|---|
| Header | Name, agency, county, a mini-map; the run id and the dataset DOI |
| Per hazard (one card each) | Category today and at end of century; the likely-range bar (17 / 50 / 83) shown as a bar, not a point; the plain-language indicator behind the category ("days above 100 °F: 12 → 38 per year"); model agreement; `ensemble_gcms` (the number of models behind the score, with the reduced-ensemble marker) |
| Water supply | Utility and PWSID, source basins, the source-drought result and its horizon (projection vs current conditions), or the plain-language not-assessed reason |
| What this is and is not | Risk Class 1 screening, not a design basis; links to the methods memos; the next step a Class 2 study would take for that hazard (e.g. a site class for deep-basin seismic sites) |
| Downloads | The building's JSON; its LEED v5 workbook sheet as a starting point for a project team |
| Report a problem | A link to a pre-filled issue. A wrong coordinate becomes a `manual_coordinates.yaml` entry, so public review feeds the data checks (dev#353) |

There are no composite charts. A radar or "risk profile" across hazards would
imply a combined score, which the framework does not compute.

### 3. Build and hosting

- A Python + Jinja generator reads the release files (`statewide.geojson`,
  `statewide_summary.csv`, `statewide_indicators.csv`) and writes the site:
  about 26k small HTML pages, one JSON per building, and the PMTiles archive.
  The site fits GitHub Pages limits.
- The site lives in its own repository, so the framework repository stays a
  methods-and-code repository. The site is regenerated per release: run-016 is
  a rebuild, not a redesign.
- Every page carries the run id, the dataset DOI and the framework commit. A
  screenshot of one page must stand on its own.

## Gate: notice to the SPI publisher before per-building results are public

A **published hazard profile per building** is a new combination of public
data. For some agencies it may not be appropriate at building level:
correctional facilities, state hospitals, the Military Department, CHP and
similar sites. A Zenodo record cannot be withdrawn once published.

Before any per-building output is published:

1. **Notify DGS,** the SPI publisher, with the dataset, the methods and what
   will be published where, and allow **three weeks** to:
   - name agencies or structure types to **withhold or aggregate** (e.g. shown
     only at county level);
   - state an attribution preference for derived per-building data.
2. **Apply anything flagged** as a **suppression list in configuration**,
   versioned with the site, so a withheld building is withheld in every output
   published: map, page, JSON and the bulk dataset alike. The list is
   `config/publication_suppressions.yaml`, applied to a release's files by
   `scripts/apply_publication_suppressions.py`. A withheld building leaves every
   per-building output and is still counted in county and statewide totals.
3. **Publish when the window closes.**
4. **Record** in this proposal and in the release's run memo when notice was
   given, and which agencies or structure types were withheld or aggregated.

The same gate covers the per-building **statewide dataset release** (the GitHub
Release and the Zenodo DOI). It publishes the same per-building profiles in
bulk.

The gate is on per-building outputs, not on the framework. The code, the
methods and **county-level aggregates** (counts of buildings per category, with
no per-building rows, identifiers or coordinates) are outside it and are
published with the M2 public source release. Notice is given on the day of
that release, so the publisher can read the methods and the code during the
window. Per-building outputs stay unpublished until it closes.

**Record (step 4).** statewide-run-020: notice given to DGS on 2026-12-13, the day
the repository went public and `statewide-run-020-aggregates` was published. The
window runs to 2027-01-15, longer than three weeks because of the holidays.
Withheld or aggregated: none so far.

## Risks

- **Misreading screening as design.** Every page states the classification
  level and links the methods. The likely range is shown, not just the
  median.
- **Version drift.** A page without its dataset version is uncitable and
  misleading after the next run. The run id and DOI go in every header.
- **Sensitive sites.** Covered by the notice to DGS and the suppression list.
- **Licensing.** SPI is published with "no restrictions on public use" and no
  formal licence; the notice asks DGS for an attribution preference. Framework
  outputs are CC-BY-4.0.

## Out of scope

- Any composite or cross-hazard score, ranking or "overall risk" view.
- Live queries or a backend. The site is static, generated from a release.
- Portfolios other than SPI. User-supplied portfolios stay a local workflow.
