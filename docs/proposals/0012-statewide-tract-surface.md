# Proposal 0012 — Statewide census-tract climate-hazard surface

| | |
|---|---|
| Status | Draft (2026-10-09; revised 2026-10-16) |
| Date | 2026-10-09 |
| Target release | After M2 (public source release); its own dataset DOI |
| Target effort | 11-15 contributor-weeks across the PRs below; EC2 about $50-90 for the programme, $8-14 per full rebuild |
| Prerequisites | statewide-run-017 (governing metric, one vote per GCM, drought on corrected precipitation); pinned input layers (dev#277); `docs/methods/tract_surface.md` (the method this proposal implements) |
| Author | cal-resilience contributors |
| Cross-references | Proposal 0003 (Capability A, polygon-aware screening), proposal 0006 (capability 5, building footprints), proposal 0011 (public atlas and its DGS gate); `docs/methods/tract_surface.md`, `ensemble_handling.md`, `cal_adapt_data_acquisition.md` (forward considerations, polygon-aware), `water_supply_drought.md` |

## Summary

Assess **every California census tract (2020 geography, ~9,100) as a polygon**
for the framework's climate hazards under SSP3-7.0, and publish the result as an
open, citable surface. It is aimed first at **equity organisations and
researchers**, who work at the tract level: CalEnviroScreen 5.0 and the 2026 SB
535 disadvantaged-community designation, the Healthy Places Index, CDC SVI and
CDPH CCHVI are all tract-based. Proposition 4 (2024 climate bond) requires at
least 40% of its funds to benefit disadvantaged, severely disadvantaged and
vulnerable communities, which are identified at this scale.

It is also the first concrete step of the polygon work deferred in proposal 0003
(Capability A) and proposal 0006 (capability 5). Tracts are the first polygon
type. The same aggregation machinery later serves parcels and building
footprints.

## Why a new surface, given the tools that exist

Several tract-level tools exist. None of them publishes what this one does, and
this one must not duplicate what they do well.

| Tool | Tract | Climate projections | What this surface adds | What it must not duplicate |
|---|---|---|---|---|
| CalEnviroScreen 5.0 (OEHHA, 2026) / SB 535 (CalEPA, 2026) | yes (2020) | none | projected climate hazard beside pollution burden | its scores and DAC designation: joined, never re-derived |
| Healthy Places Index (climate module) | yes | CMIP5-era exposure tags | the full hazard set, ensemble brackets, published bands | the HPI index |
| CDPH CCHVI | yes | limited, CMIP5-era | projected multi-hazard exposure with uncertainty | the vulnerability indicators |
| CHAT (heat-health events) | yes | heat only (CCA4) | the non-heat hazards | heat-health event modelling |
| Vulnerable Communities Platform (state, Oct 2025) | yes | 2050 only | 2070-2099, per-model brackets, water-supply source | its community-vulnerability layer |
| CMRA (NOAA / USGS) | yes | LOCA, national | California LOCA2-Hybrid at 3 km, compound fire weather, water supply | national exposure summaries |
| Cal-Adapt Analytics Engine | aggregation toolkit | LOCA2 | a published, *scored* surface with bands | raw-variable access |
| FEMA National Risk Index | yes | **none** (the Future Risk Index was withdrawn in 2025) | projections at all | expected-annual-loss modelling |

**What is distinct:**
- the Fifth Assessment LOCA2-Hybrid under SSP3-7.0 (the Caltrans 2026 CCVRA
  technical report cites research suggesting it "may represent a more plausible
  high-end emissions pathway for risk assessments");
- one vote per climate model, with 17/50/83 and 5/95 brackets;
- every category published with its **governing metric, bands and co-governing
  ties**;
- compound wildfire fire weather;
- **water-supply drought traced to each tract's drinking-water utilities**, which
  no other tool does;
- a **3 km per-cell layer with the weights to re-aggregate it**;
- open source, reproducible, and published with a DOI.

**What it will never be:** a composite or multi-hazard score, a ranking across
hazards, or a vulnerability index of our own. The cross-hazard-consistency
principle applies at the tract exactly as it does at the building.

## Vulnerability context: plural, joined, never endorsed

Vulnerability is context supplied by its publishers, joined on the 2020 tract
GEOID and carried unchanged:
- CalEnviroScreen 5.0 and the 2026 SB 535 designation;
- CDC SVI 2022;
- HPI and CCHVI, which are likely on 2010 tracts (to be verified). If so, they
  take a block-population crosswalk with a quality flag;
- ACS 5-year race and ethnicity composition (counts, shares and margins of error;
  table B03002), as plain context. Decided 2026-10-10; see `tract_surface.md` §9.

No lens is preferred, none is combined with a hazard, and none is re-derived.

CalEnviroScreen's published critiques are stated, not adjudicated:
- race excluded since version 1.1;
- tract averaging that masks hotspots;
- urban bias and rural data gaps;
- judgement-based weighting.

The tract-averaging critique applies to our own surface too. It is answered by
design: the per-cell layer is a primary deliverable, and every tract reports the
spread across its cells (`tract_surface.md`).

## Scope

**In:**
- **Pattern A** (extreme heat, extreme cold, drought SPEI, high wind, wildfire
  compound fire weather):
  - per-cell, per-run indicators for every California land cell;
  - population-weighted (primary) and area-weighted tract values;
  - categories on the existing bands, with governing metrics and within-tract
    spread.
- **Pattern B/C** (FHSZ, flood zones, tsunami, sea-level rise, earthquake;
  landslides from v1.1): **share of tract population and area in each hazard class**,
  reported in v1 and not scored.
- **Water supply:** the share of each tract's population by utility outcome, and
  by not-assessed reason.
- **Vulnerability context** joins, as above.
- **Optional state-asset overlay:** counts of SPI facilities per tract by agency.
  Per-building listings fall under the proposal 0011 DGS gate.

**Out:**
- other scenarios (SSP3-7.0 only);
- the Penman-Monteith drought companion (reported-only, and it would double I/O);
- the building near-field (0-500 m) wildfire exposure at tract level (dev#375);
- any categories for Pattern B/C shares until a share-band methods decision.

## Outputs

Every output carries the run id, framework commit and DOI.

| File | Content |
|---|---|
| `tracts.parquet` | GeoParquet, full tract geometry, all attributes |
| `tracts_<hazard>.geojson` | **one hazard per file**, simplified geometry, 15-40 MB each; one-hazard-at-a-time enforced by structure |
| `tract_summary.csv` | one row per tract × hazard: categories, `governing_*` fields, coverage, scoring path |
| `tract_indicators.parquet` | long table: every indicator, role, both weightings, spread |
| `tract_context.csv` | the joined vulnerability lenses, unchanged |
| `cell_indicators.zarr`, `cells.parquet` | the per-cell layer (values, categories, governing metric) |
| `weights_tract_cell.parquet`, `weights_block_cell.parquet` | re-aggregation weights |
| PMTiles | the atlas tract layer (proposal 0011) |

## Phases

Revised 2026-10-16. The first draft had ten PRs and reached real data only at
PR 6. The plan below splits the large PRs and gets a real Sacramento heat result
about three weeks in, before generalising to every hazard.

| PR | Content | Gate |
|---|---|---|
| 0 | This proposal and `docs/methods/tract_surface.md` | review |
| 1 | Geography: 2020 tracts and blocks (land from block `ALAND20`); LOCA2 cell polygons; tract × cell and block × cell weights. **Merged (dev#377).** | weights sum to tract population and land |
| 2a | **Refactor, no behaviour change, heat first:** array-native heat kernels, the shared scorer, the `reduce_to_point` cell guard, the time normaliser | facility outputs **byte-identical** to `main` (decided) |
| 3 | Gather: one read per (variable, selected run) of a California slab into a local land-cell store; a `cache_store` builder from the per-cell cache for local work | gathered series equal the warm per-cell cache, bit for bit, for the Sacramento facility cells |
| 4a | Engine for heat, and per-cell scoring | cell values equal the facility path at facility cells |
| 5a | Minimal aggregation (population weights, heat). **Checkpoint S1: first real tract result, Sacramento extreme heat** | timing and memory extrapolated statewide |
| 2b | Remaining kernels: cold, wind, drought, compound fire weather | byte-identical, as 2a |
| 4b | Engine for every Pattern A hazard, including SPEI-12 | regression parity per hazard |
| 5b | Full aggregation and writers | output schema |
| 6 | **Validation report: Sacramento County**, every gate | cell parity against the facility pipeline |
| 7a-c (7d) | Pattern B/C overlays: FHSZ, tsunami and flood first (flood with FIRM panel coverage), then sea-level rise and earthquake (landslide in v1.1, D9) | share totals |
| 8 | Water supply per tract, through a utility-level entry point | utility outcomes equal the building method |
| 9 | Vulnerability-context joins | GEOID coverage |
| 10 | EC2 runner, statewide run, run memo, release with DOI, atlas tract layer | the run-verification checklist |

**The byte-identical gate holds within one pinned environment.** numpy SIMD
paths and bottleneck can change the last float32 bit across CPUs and library
versions, so the gate's golden files are generated and checked in the same
environment. A ≤ 2-ulp or category-identical fallback is used only with the
maintainer's explicit sign-off.

## Cost

Revised 2026-10-16 from measured store metadata.

- **Variables: 5, not 7.** `tasmax`, `tasmin`, `pr`, `wspeed` and `hursmin`.
  The Penman-Monteith companion is out of scope, so `rsds` and `hursmax` drop
  out.
- **Selected runs:** 17 historical / 14 SSP3-7.0 for `tasmax`, `tasmin` and
  `pr`; 13/10 for `wspeed`; 15/12 for `hursmin`. That is 143 stores, about 4×
  fewer than reading every run and selecting afterwards.
- **Local store:** about **617 GB** uncompressed (continuous 1961-2099,
  43,490 land cells, float32), and an estimated **250-370 GB** compressed.
  Packing to 16-bit integers would roughly halve it, but is a methods
  decision.
- **Read from the public LOCA2 bucket:** about 0.77 TB ± 25% (est.), about
  20,700 requests.
- **Storage between rebuilds:** re-gather for development (about 1 hour, about
  $2). Only the release snapshot is archived with its manifest, at about $7 a
  month.
- **Compute:** drought dominates, at about 2.1 s per cell (about 25 core-hours
  statewide, so 1.2-1.5 h on 32 vCPU). A full rebuild takes about 4-7 hours:
  gather, engine, aggregation, overlays, water supply and context.
- **Per full rebuild:** about $8-14 on demand (m6id.8xlarge). Spot is about
  60-70% less.
- **Effort:** about 11-15 contributor-weeks for 0012 alone.

## Findings since the first draft

- **Drought precipitation units (fixed).** The facility drought hazard fed
  precipitation into SPEI in kg m⁻² s⁻¹ as if it were mm/day, 86,400× too small,
  in runs 012-016. It was fixed with a re-swept calibration (dev#383-dev#386) and
  statewide-run-017. Drought is scored at the tract like every other Pattern A
  hazard.
- **Drought PET uses the cell-centre latitude.** This is the same in both paths
  since the fix, so a cell's drought value no longer depends on which building
  in it was assessed first.
- **SPEI fit once over 1961-2099 is exact.** It gives values identical (max
  |Δ| = 0.0) to fits on 1961-2060 and 1961-1990 for every overlapping month,
  checked on 3 cells × 62 runs. The engine fits once per cell and run.
- **Behaviours the engine must copy exactly, or parity fails:**
  - the float32 temperature chain;
  - the antecedent precipitation (30 days then, 180 since 2026-12-03) rolled on each horizon slice;
  - compound thresholds pooled over each variable's own ensemble;
  - heatwaves counted per horizon;
  - the extreme-heat threshold pooled over one representative run per GCM;
  - HadGEM3 as a baseline-only model in drought.

  The methods memo states the compound pooling explicitly.

## Decisions

**Decided:**
- **D1/D2:** drought units and latitude, done (above).
- **D8:** the PR 2 gate is strict byte-identical within a pinned environment.
- **D3** (2026-10-20): option (c). Masked cells are dropped and the weights renormalised; a tract below the 0.5 floor falls back to the facility one-ring substitution, flagged and reported (`tract_surface.md` §3).
- **D4** (2026-10-20): option (i), the range and population-weighted p90 of the per-cell ensemble medians (`tract_surface.md` §4).
- **D11** (2026-10-20): the coverage floor is applied per weighting and per indicator; a hazard is scored from the indicators that clear it (`tract_surface.md` §3).
- **D5** (2026-10-27): five variables (`tasmax`, `tasmin`, `pr`, `wspeed`, `hursmin`); Penman-Monteith is not computed for tracts (`tract_surface.md` §2).
- **D6** (2026-10-27): the gathered store is gathered again for development builds; only the store behind a published surface is archived, with its manifest (`tract_surface.md` §2).
- **D10** (2026-10-27): explicit horizon ids `baseline_1961_1990`, `mid_2031_2060`, `end_2070_2099` in tract outputs (`tract_surface.md` §2).

- **D9** (2026-10-27): earthquake is in v1, from the 2018 NSHM gridded hazard curves (the model behind the building values); landslides are deferred to v1.1, since no downloadable MS58 raster was found (`tract_surface.md` §6).

No decision remains open.

## Risks and gates

- **Resolution.** LOCA2 is 3 km and does not resolve urban heat islands. Many
  urban tracts are smaller than a cell. This is the most likely misreading by
  equity users, so it is stated in every output header.
- **Bands.** The existing bands were fitted to building distributions. They are
  applied unchanged so tract and facility categories stay comparable; the shift
  is disclosed, not refit.
- **Pattern B/C data gaps:**
  - the flood layer is SFHA-only, so FIRM panel coverage (`S_FIRM_PAN`, not
    yet acquired) is needed to tell "mapped, not SFHA" from "unmapped";
  - landslide needs the MS58 raster (only a per-point identify cache exists);
  - sea-level rise uses NOAA connected-extent levels, unlike the facility
    elevation method, and only the 10 ft rasters are acquired: 1-9 ft need
    nine more per region;
  - earthquake uses gridded uniform-hazard PGA (not yet acquired), unlike the
    facility `pgam`.
- **Misuse.** Users may build composites from per-hazard outputs. No
  cross-hazard columns are shipped, and the documentation says so.
- **Release gate.** Tract surfaces describe areas, not buildings, so the proposal
  0011 DGS gate applies only to any per-building overlay. The release still needs
  the M2 public flip.
