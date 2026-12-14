# Roadmap

This document describes cal-resilience's development trajectory: what is built and
released, what is in flight, and the near-term milestones. It exists so that
contributors, methodology reviewers, and external collaborators have clarity on the
state of the framework and how work items depend on each other.

Effort estimates are in contributor-weeks of focused work; calendar timing depends
on contributor availability and is not committed here. Geographic expansion beyond
California is scoped separately in
[`ROADMAP_v2_v3_GEOGRAPHIC.md`](ROADMAP_v2_v3_GEOGRAPHIC.md); v0.x through v1.x
remains California-only.

## What cal-resilience is

cal-resilience is an open-source California building-portfolio resilience screening
framework. It produces LEED v5 climate-resilience workbook outputs for facility
portfolios, with hazards covering temperature extremes, drought, wildfire, flooding,
sea level rise, tsunami, landslides, high wind, and earthquake (wildfire smoke
deferred). The methodology aligns with Arup's Universal Taxonomy for Natural Hazard
and Climate Risk and Resilience Assessments at Risk Class 1 (basic risk screening)
for portfolio screening and Risk Class 2 (enhanced risk assessment) for the Tier 2
framework.

The framework operates on California state-owned and -leased buildings via the DGS
State Property Inventory (SPI) as the primary portfolio source. Any other portfolio
can be supplied via `--portfolio <path>` (CSV / GeoJSON / XLSX / Parquet), and a
single SPI agency is selected with `--agency`. Climate data comes from Cal-Adapt's 5th Assessment LOCA2-Hybrid
downscaling (1/32° ≈ 3 km) read directly from S3 (Architecture D).

## Glossary

**Pattern A — Continuous, ensemble-driven.** Hazards driven by per-GCM daily climate
variables from the Cal-Adapt LOCA2-Hybrid 15-GCM ensemble. The ensemble structure is
preserved through the whole pipeline (fetch → indicator → percentile reduction →
categorical scoring), then a `robust`/`likely`/`contested` agreement label is
computed from cross-GCM consensus. Reference: `extreme_heat.py`. Others: drought,
extreme_cold, high_wind, plus the wildfire_smoke stub.

**Pattern B — Deterministic, categorical.** Hazards from authoritative agency static
layers — a geographic lookup returns a class or threshold-classified value, no
ensemble. References: wildfire (CAL FIRE FHSZ and the 0–500 m score, combined
worst-of with its ensemble-driven compound fire-weather days), landslides (CGS Map Sheet 58),
flooding (FEMA NFHL), earthquake (USGS NSHM 2018 PGA, via ASCE 7-22).

**Pattern C — Deterministic, spatial (binary).** Single binary indicators per
horizon. Same machinery as Pattern B with reduced output. References: tsunami,
sea_level_rise.

**Ensemble convention.** The standard bracket is 17/50/83 (primary) with a 5/95
overlay, per [`methods/ensemble_handling.md`](methods/ensemble_handling.md). The
choice of median vs 83rd percentile as the headline value is an open methodology
question for the Phase C publication review.

**Risk Class 1 / Class 2.** Arup taxonomy. Class 1 (basic screening) is the primary
portfolio output; Class 2 (enhanced assessment) is the Tier 2 target.

**Tier 2 framework.** Facility-specific assessment infrastructure at Risk Class 2 —
building age, square footage, structure type, ownership, site elevation, and other
characteristics beyond what location alone provides.

**Capability A / Capability B** (proposal 0003 v2). **Capability B = California
Future Weather Library** — published EPW files on Title 24 climate zones (released,
see below). **Capability A = polygon-aware site screening** — v0.4 work; the
point-based `screen-sites` prototype handles the practical case meanwhile.

## Released

The framework is pre-release: the package version is 0.1.0, and no source release has
been tagged yet. Releases to date are the published data libraries and the pinned input
layers; the public source release is the next code milestone (see M2 below).

**Hazard library + scoring (v0.1.0 scope).** Eleven scored hazards across Patterns A/B/C:
extreme_heat, extreme_cold, drought, high_wind (A); wildfire, landslides, flooding,
earthquake (B); sea_level_rise, tsunami (C); plus water-supply drought, scored in
parallel to drought. LEED v5 workbook with low/medium/high scoring. Three horizons
(1961–1990, 2031–2060, 2070–2099) under SSP3-7.0. *(wildfire_smoke remains a stub —
see M6.)*

**Tier 2 framework + LEED columns 5-7.** Schema, storage, registry, inference, and the
detail-driven Sensitivity / Adaptive Capacity / Potential Impact columns derived from
`FacilityDetail` records, with per-cell provenance/confidence badges. See
[`methods/tier2_leed_columns.md`](methods/tier2_leed_columns.md).

**SPI as primary portfolio** (proposal 0005). ~26,000 state structures, 107 agencies,
`--agency`-first scoping with banner-aware resolution and an agency menu default. See
[`methods/portfolio_sources.md`](methods/portfolio_sources.md).

**Architecture D data acquisition.** Direct `xr.open_zarr` against `s3://cadcat/` at
LOCA2-Hybrid native resolution, single-nearest-cell. climakitae (1.6) retained as the
WRF/hourly fallback. See [`methods/cal_adapt_data_acquisition.md`](methods/cal_adapt_data_acquisition.md).

**Portfolio analytics.** `analyze agency-dashboard` / `analyze portfolio-summary` /
`analyze county-map` roll an assessed portfolio into per-hazard exposure
distributions (never a composite score). See
[`methods/portfolio_analytics.md`](methods/portfolio_analytics.md).

**Site-screening prototype.** `screen-sites` ranks candidate sites by a transparent
high-risk-flag tally (with `--rank-by <hazard>`), not a composite score. See
[`methods/site_screening.md`](methods/site_screening.md).

**California Future Weather Library (Capability B).** Published — `weather-library-v0.1.2`,
207 EPWs (65 cities × 3 horizons × SSP3-7.0, plus Slate-C mid-century SSP2-4.5 / 5-8.5
warming-level bridges), GitHub Release + **Zenodo DOI 10.5281/zenodo.24637942**
(CC-BY-4.0). TMY-on-WRF via climakitae; 4-model median. See
[`methods/tmy_methodology.md`](methods/tmy_methodology.md) and
[`methods/weather_library_methodology.md`](methods/weather_library_methodology.md).

**Projected reference-ETo library.** Published — `eto-library-v0.2.0`, daily ASCE-EWRI
ETo at CIMIS station locations from LOCA2-Hybrid, GitHub Release + **Zenodo DOI
10.5281/zenodo.22906386** (CC-BY-4.0). See
[`methods/projected_eto_dataset.md`](methods/projected_eto_dataset.md).

**Statewide runs.** Full-state assessment runs (run memos in
[`prototype_runs/`](prototype_runs/)) serve as empirical baselines and validation
gates. Run 020 is published as county, building-type and statewide aggregates
(`statewide-run-020-aggregates`); its per-building files are not published yet (see M2 below).

**ETo driver-validation program.** A cross-check track validating the LOCA2 inputs to
the projected-ETo chain against independent references: NASA POWER (temperature,
solar, humidity, wind), then CIMIS **measured** station data as ground truth. The
ground-truth attribution (109-station CIMIS run) **reversed** the earlier POWER-based
reading — the FAO-56 10 m→2 m wind adjustment is accurate against measured 2 m wind
(≈0% mean ETo effect), and the ETo high bias is instead a composite of warm, high-solar,
and dry input biases. The memo errata are in
[`methods/projected_eto_dataset.md`](methods/projected_eto_dataset.md) §1 and
[`methods/nasa_power_assessment.md`](methods/nasa_power_assessment.md), with
per-hazard exposure in [`methods/loca2_bias_exposure.md`](methods/loca2_bias_exposure.md).
Follow-ups remain as a validation backlog (see below).

**Water-supply drought (scored; refinement in M3).** A source-attributed water-supply drought hazard
parallel to SPEI-12, built on Cal-Adapt Noah-MP basin runoff, SWRCB SABL service
areas, and a curated UWMP source-basin map (proposal 0007). The v0.3 methodology
(Block 9 verdicts, B2 share-weighted combination, SGMA groundwater band) has landed in
[`methods/water_supply_drought.md`](methods/water_supply_drought.md) and
[`methods/water_supply_drought_calibration.md`](methods/water_supply_drought_calibration.md);
refinement continues (proposal 0008, M3 below).

## Near-term milestones

The milestones below are in execution order. The public source release (**M2**)
waited on the drought work in **M1**: the drought column had to rank correctly before
the framework went public, so the first published statewide assessment carries a
working drought index rather than a saturated one. That work is done
(since statewide-run-017). M2 published the code, the methods and county-level aggregates of
the current statewide run, statewide-run-020, on 2026-12-13; the per-building results
follow after the notice window to the SPI publisher (proposal 0011). Remaining milestones are prioritized by
value to the core product and by what unblocks external accountability. Versions are
used loosely; the package is v0.1.0 and the source release coincides with M2.

### M1 — Restore ranking discrimination (the drought gate for the public release)

The drought column once returned `high` for every California facility (dev#248),
collapsing the site-screening tally to ~3 effective values across 26,206 facilities
(dev#253). The dev#275 recalibration (SPEI cutoff −2.0, horizon-fraction thresholds 0.50 /
0.85) resolved the saturation **operationally** — run 014 reports 2,865 `low` / 10,680
`medium` / 12,661 `high`, with the 1961–1990 baseline still 100% `low`. This milestone
converts that provisional fix into a **defensible** one before the public release:
decide whether the primary drought indicator is Hargreaves-Samani PET at the −2.0 cutoff
(status quo, fitted thresholds) or Penman-Monteith PET at the standard −1.0 cutoff
(literature-preferred; PM validated against CIMIS this cycle), using the existing
`diagnose_pm_vs_hargreaves` comparison; confirm the site-screening tally recovered
(dev#253); add the continuous-SPEI presentation layer (dev#248); and re-run and publish the
statewide assessment. The PM comparison requires a statewide prefetch of
`rsds`/`hursmin`/`hursmax`/`wspeed` (EC2) — the Hargreaves inputs alone are cached today.

**Status:** a units defect (dev#383) invalidated the drought column of runs 012–016:
precipitation entered SPEI 86,400× too small. Fixed in dev#384; re-swept on corrected
values ([run 019](prototype_runs/019_drought_resweep.md)): **cutoff −1.5, bands
0.13 / 0.27**, Hargreaves still primary on ensemble grounds (15 GCMs against
Penman-Monteith's 8–9). Ensemble weighting (dev#355) and the coordinate check (dev#353)
are fixed. **statewide-run-020 is the current statewide run**
([run 024 memo](prototype_runs/024_statewide_run_020.md)). It adds the mid-century
horizon (2031–2060) to statewide-run-019
([run 023 memo](prototype_runs/023_statewide_run_019.md)), whose results it repeats
unchanged. Run-019 keeps run-018's
building-scale (0–500 m) wildfire exposure and pinned input layers
([run 022 memo](prototype_runs/022_statewide_run_018.md)) and corrects six method defects
found before the public release: cooling degree days on the daily mean, Hargreaves PET on
the right day of year, the wildfire fuel-dryness test, wildfire overlays at off-grid
buildings, the OPC 2024 sea-level table and the ensemble agreement rule. Run-018 is
superseded for wildfire, drought, extreme heat and sea-level rise; runs 015–017 are
superseded throughout. The drought gate for M2 is met.
Remaining: publish the per-building results (GitHub Release, then the Zenodo DOI) when
the notice window of proposal 0011 closes; the notice was given with the M2 release on
2026-12-13. Then the presentation layer. **Effort:** 2-4 contributor-weeks. **Spec:** proposal 0010.
**Research:** #1 (SPEI goodness-of-fit), #3 (SSP3-7.0 threshold cross-validation).

### M2 — Public source release

The repository went public with a release of **county-level aggregates** of
statewide-run-020: counts of buildings per category, by county and hazard, and no
per-building rows. Repository hygiene was completed first (secret scan clean across
history, no private working-dir references, SECURITY.md + CITATION.cff present, stale
branches removed). Notice went to the SPI publisher the same day (proposal 0011). The
per-building results and their Zenodo record are published when the notice window
closes, without any building the publisher asks to withhold or aggregate. Still to
come: the v0.1.0 source tag, and the now-public repository URL as a related identifier
on the Zenodo records of the two data libraries (metadata edit, DOIs unchanged).

**Status:** repository public and county-level aggregates published on 2026-12-13
([`statewide-run-020-aggregates`](https://github.com/cal-resilience/cal-resilience/releases/tag/statewide-run-020-aggregates)).
Still to do: the per-building results and their Zenodo record after the notice window
(January 2027), the v0.1.0 source tag, and the Zenodo related-identifier edit.

### M3 — Water-supply refinement (largest active workstream)

Proposal 0008. Resolve the method/documentation divergence in dev#250 (the shipped column
is ~81% SGMA groundwater band rather than the documented B2 method), close the coverage
gaps in dev#277/dev#279 (~14.7k facilities across unmapped PWSIDs), and fix the statewide
prefetch out-of-memory (dev#266; statewide runs 019 and 020 completed and scored water
supply wherever a utility is mapped, so it no longer blocks a full-state run). Share-provenance and honest
coverage surfacing are part of the same track.

**Status:** in flight. **Effort:** 4-6 contributor-weeks.

### M4 — Dual-path cloud architecture (reproducibility)

The EC2 (us-west-2) path is operational and in use for statewide and large-basin runs.
This milestone adds the SageMaker Studio Lab path (free, zero-AWS-account, ~99% of
agencies), cell-deduplication review (1,528 unique cells across 26,152 facilities), a
Docker image at GHCR, and `--cloud-path` ergonomics. The OOM fix (dev#266) lives here too.
Makes statewide runs reproducible for external reviewers — a Phase C enabler. See
[`cloud_architecture.md`](cloud_architecture.md).

**Measured since the architecture was written.** The cloud-architecture case rests on
two pre-measurement figures: the 18-day residential-fiber prefetch of the early prototype portfolio and a
~12 h Caltrans projection. Both predate the store-major prefetch transpose (dev#189,
a measured 13.5× speedup). On EC2 (m6i.4xlarge, 8 workers;
[run 008](prototype_runs/008_statewide.md)):

| run | prefetch | note |
|---|---|---|
| Caltrans | **4.9 h** cold | projected ~12 h |
| statewide | 11 h 51 m | 39% of cell-specs already cached from Caltrans; assessment a further 1 h 37 m |
| statewide, warm cache | ~1 h end to end | runs 017 and 018 |

This weakens the reason given for Path 2: Caltrans was the one agency projected to
exceed Studio Lab's 8 h daily limit. The question is **left open deliberately**. The
4.9 h is an EC2 time on 8 workers, Studio Lab has 2 vCPU, and nobody has yet run Studio
Lab to measure its side of the comparison. Whether full-state rebuilds alone justify
maintaining a second path, or whether Studio Lab plus a documented "full-state needs
EC2" note is enough, is a maintainer decision to take once that measurement exists.

**Status:** EC2 path done; Studio Lab + Docker + dedup queued. **Effort:** 1-2
contributor-weeks.

### M5 — Phase C publication (external accountability)

Proposal 0004, four parallel tracks: (1) **methods review** — six items including the
GCM ensemble strategy (median vs 83rd), threshold calibration, site-screening
confidence convention, EPW aggregation, and tipping-point treatment; (2) **crosswalk
validation** against the CDCR 2023 and DSH 2024-25 roadmaps; (3) **LA County pilot**
(reference facilities through the full hazard library + `screen-sites` + Future Weather
Library EPWs); (4) **preprint** (EarthArXiv → target journal). The public launch (M2)
and the ETo ground-truth rigor are direct inputs.

**Status:** drafted. **Effort:** 10-14 contributor-weeks, splittable across tracks.
**Prerequisite:** methods-review track gates the others.

### M6 — wildfire_smoke, the twelfth hazard

Cal-Adapt carries no PM2.5/smoke variables, so external integration is required. Block 8
research scopes three options: (A) external PM2.5 dataset, (B) fire-weather/activity
proxy, (C) statistical-spatial model. Implementation follows the Block 8 verdict.

**Status:** stub in place; Block 8 prompt drafted, not yet run. **Effort:** 2-4
contributor-weeks after the research decision.

### M7 — Excluded hazards scored (hurricanes, hail, tornadoes, winter storms)

Four hazards are declared `ca_material: false` in `config/hazards.yaml` with no
indicators, and the statewide run reports them as `NA` for all 26,285 facilities. LEED
v5 names all four, so a prose exclusion is not evidence.

**Decision 2026-09-04: implement them as scored hazards, not as exclusion validation.**
The alternative, proving with primary-source data that they are immaterial and closing
the issues, was considered and rejected: a documented `low` is more useful to a
portfolio owner than a documented absence, and the ingestion work is nearly identical
either way. The issue titles still say "exclusion validation"; the scope is
implementation.

| hazard | source | issue |
|---|---|---|
| `hurricanes` | NOAA HURDAT2, E. N. Pacific basin (~5 MB ASCII) | #7 |
| `hail` | NOAA SPC SVRGIS, ≥1" reports since 1955 | #8 |
| `tornadoes` | NOAA SPC SVRGIS, same bundle | #8 |
| `winter_storms` | NCEI Storm Events + Cal-Adapt snow | #9 |

**Taxonomy consequence.** All four sources are historical observation records, not
projections or agency hazard layers, which fits none of Patterns A/B/C cleanly. The
intended resolution is to **extend Pattern B** to admit observational sources and record
the indicator as backward-looking, its horizon columns identical by construction, as
earthquake's already are. A fourth pattern is the alternative and is not preferred: the
glossary states three, and earthquake set the precedent.

**Expected discriminating power, stated before the work so a uniform result does not
read as failure:** hurricanes likely `low` statewide (no E. N. Pacific landfall at
hurricane intensity in the record); hail and tornadoes low but with genuine Central
Valley structure; **winter storms the only one likely to split meaningfully**, and the
hardest, because it needs an elevation-aware treatment rather than a flat frequency.
Alpine Sierra and Cascade facilities face snow loading and pass isolation that
low-elevation sites do not. Sequence `winter_storms` last: the other three establish the
ingestion pattern on simpler cases. `wildfire_smoke`, the fifth `NA` column, is M6, not
this milestone.

**Status:** decided, not started. **Effort:** 2-3 contributor-weeks. **Prerequisites:**
none; the sources are small, public, and independent of the Cal-Adapt path.

## v0.4+ — Generalization

The framework's "production-ready" sequence, after the near-term milestones.

- **Capability A — polygon-aware site screening** (proposal 0003 v2). Pattern A
  centroid/aggregation options, Pattern B/C percentage-in-hazard-zone semantics, and
  per-facility footprint analysis via Microsoft Building Footprints (~130M California
  polygons, CC-BY). Depends on M3/M4 infrastructure and `screen-sites` user feedback.
  Effort: 4-6 weeks.
- **Polygon-aware SPI via MBF** (proposal 0006 capability 5). Match SPI points to MBF
  polygons for sub-grid-cell Pattern B/C assessment. Effort: 2-3 weeks.
- **SPI extensions** (proposal 0006). Tier 2 enrichment from SPI metadata (capability
  3) remaining; agency aliases + cross-portfolio comparison + analytics first-landing
  already shipped.
- **Other agency portfolios** — CDCR, DSH, Caltrans, UC/CSU/CCC — via published lists
  or contributor submission. Effort: 2-4 weeks each.
- **XMY (Extreme Meteorological Year)** — integrate when Cal-Adapt ships XMY files.
- **Belcher morphing for non-California portfolios** — reference: `epwshiftr`. Deferred.
- **R port of the EPW reader/writer** — for R-based methodology reviewers. Deferred.

## Methodology research backlog

Research follows its own pace and informs implementation in a specific milestone.

**Live research issues:** #1 SPEI distribution goodness-of-fit (→ M1); #2 CMIP5-vs-CMIP6
heat comparison (→ M5 crosswalk); #3 SSP3-7.0 threshold cross-validation (→ M1); #4 WRF
bias literature citations; #5 LEED v5 case-study compilation. (Optional SPI alongside SPEI
shipped as a reported, unscored column, dev#256.) #7–#9 are implementation work, tracked
under M7; #10–#14 are the water-supply chain (recharge overlay, attribution
sensitivity, dual-forcing divergence, imports projection), tracked under M3.

**Queued research blocks:** Block 8 — wildfire-smoke architecture (→ M6, prompt drafted);
Block 11 — composite scoring for site selection (→ v0.4 Capability A). *Block 9 (water
supply) is complete — verdicts landed in the water-supply calibration memo.*

**ETo driver-validation follow-ups (validation backlog):** #23 reconcile the ETo
high-bias magnitude (+5.5% matched annual vs +11.8% daily-mean); #21 HRRR 3 km
resolution-matched solar/RH cross-check; #22 MRMS/IMERG observational ground truth for
the LOCA2 frontal/atmospheric-river precip low bias; #20 multi-model NEX-GDDP projected-
rsds cross-check. All validation-track, not scoring inputs.

**Open architectural questions:** GCM ensemble headline (median vs 83rd); Pattern A
polygon aggregation; Pattern B/C polygon overlap semantics; Class 0 vs Class 1 boundary;
tipping-point treatment. The M5 methods-review track produces formal verdicts for the
ensemble and tipping-point questions.

## External engagement

Engagement is documented at the institutional level.

- **Cal-Adapt** — primary data source (Architecture D reads its S3 bucket); TMY/EPW
  methodology mirrors its TMY3-equivalent approach; EPW-output methodology review by a
  Cal-Adapt collaborating co-author.
- **DWR CIMIS** — the station network behind the projected-ETo library and its
  ground-truth validation.
- **Arup** — the Universal Taxonomy the scoring maps to; review sought for LEED v5
  threshold calibration in Phase C.
- **Academic methods review** — climate-science review sought for Phase C (the six
  methods-review items), plus item-specific regional review (coastal/urban microclimate).
- **LEED v5 / USGBC** — standards alignment for the resilience credit category.

## Cross-reference index

- Proposals: [`proposals/`](proposals/) — 0003 v2 (Future Weather Library + Capability
  A), 0004 (Phase C publication), 0005 (SPI repositioning), 0006 (SPI extensions), 0007
  (water supply), 0008 (water-supply refinement), 0009 (surface-source crosswalk), 0010
  (drought ranking / PET-method defensibility, M1), 0011 (public atlas), 0012 (statewide
  census-tract surface), 0013 (statewide structure-level dataset), 0014 (future-climate
  design conditions).
- Cloud architecture: [`cloud_architecture.md`](cloud_architecture.md).
- Methods: [`methods/`](methods/) — per-hazard methodology, the operative source of
  truth for every methodological decision.
- Geographic expansion: [`ROADMAP_v2_v3_GEOGRAPHIC.md`](ROADMAP_v2_v3_GEOGRAPHIC.md).

This roadmap is updated alongside major changes. Between updates, work items move
through their statuses as implementation lands. For questions about a roadmap item or a
methodology-research opportunity, open a repository issue; external methodology
collaboration is welcomed.
