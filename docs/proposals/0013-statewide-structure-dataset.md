# Proposal 0013 — Statewide structure-level hazard dataset (FEMA USA Structures)

| | |
|---|---|
| Status | Draft (2026-10-10; revised 2026-10-16) |
| Date | 2026-10-10 |
| Target release | After the proposal 0012 statewide tract run; its own dataset DOI |
| Target effort | 8-11 contributor-weeks across nine PRs; B/C overlays run locally, about $3-10 per rebuild if EC2 is used |
| Prerequisites | For the Pattern A join only: proposal 0012 PR 4 (per-cell layer) and its PR 6 cell-parity gate; PR 8 (water supply per utility). Everything else proceeds now. Pinned input layers (dev#277); the 0–500 m wildfire exposure (dev#375); a review gate (below) |
| Author | cal-resilience contributors |
| Cross-references | Proposal 0003 (Capability A, polygon-aware screening), proposal 0006 (capability 5, building footprints), proposal 0011 (public atlas, DGS notice gate), proposal 0012 (tract surface); `docs/methods/wildfire_methodology.md` (Commitment 2), `earthquake_indicator_choice.md`, `fema_nfhl_acquisition.md`, `water_supply_drought.md`, `tract_surface.md` |

## Summary

Assess **every California structure in FEMA's USA Structures inventory** for the
framework's hazards, and publish the result as an open, joinable dataset keyed
by the structure's identifier and its 2020 census tract. FEMA's 2025-09-13
California deliverable of USA Structures maps **11,978,450** structures larger
than 450 sq ft. Esri's republication states CC BY 4.0; FEMA's own metadata
states no use constraints (licence below).

This is a third view of one engine, not a new hazard model:

| Product | Unit | Proposal |
|---|---|---|
| Facility screening | a point (SPI or user portfolio) | existing pipeline |
| Tract surface | a 2020 census tract (area) | 0012 |
| **Structure dataset** | **a building footprint** | **this proposal** |

The dataset is for **planners, researchers and equity organisations** working
across many buildings: safety-element and hazard-mitigation planning, counts of
residential structures by hazard per tract, and studies that need the whole
building stock in one table. It is **not a consumer property score.**

## Why structures, not parcels

No open, current, statewide, redistributable parcel layer exists for
California (assessed 2026-10-10):

- **CEC "Parcelization" (2026).** A 90 m raster whose cells hold the *count* of
  parcels within half a mile (Int16, 1–245), not parcel identifiers. It covers
  about 140,000 km² (roughly a third of California's land), limited to land
  screened for solar potential. Sacramento, San Francisco, downtown Los Angeles
  and Fresno are NoData. Parcel outlines cannot be recovered from it.
- **UC Davis Information Center for the Environment, 2014.** 51 of 58
  counties, parcel number only, about twelve years old, with no successor
  collection.
- **Regrid "Data With Purpose".** Free for research and nonprofits, but not
  redistributable.
- **County assessors.** Current, but 58 sets of terms, many "reference only / no
  resale".
- **CAL FIRE California Land Ownership (May 2026).** Public and conservation
  land only (private land excluded), ownership areas rather than parcels, no
  APN. Useful as context (below), not as a parcel base.

A structure inventory is the better unit anyway. The framework's
location-specific hazards (flood zone, fire hazard severity zone, tsunami,
landslide, sea-level rise, wildfire exposure) are about **buildings**, and the
wildfire methods memo's Commitment 2 is explicitly building-scale.

### Why USA Structures rather than Microsoft Building Footprints

Proposal 0006 capability 5 named Microsoft Building Footprints. For a
*published* statewide dataset, USA Structures is preferred:

| | USA Structures (FEMA / ORNL) | Microsoft Building Footprints |
|---|---|---|
| Licence | **CC BY 4.0** (Esri view); no constraints stated (FEMA metadata) | **ODbL** (share-alike for derived databases) |
| California structures | 11,978,450 (> 450 sq ft; 2025-09-13 deliverable) | 11,542,912 |
| Occupancy class | yes (`OCC_CLS`, `PRIM_OCC`) | no |
| Census tract | yes (`CENSUSCODE`, 2020 tracts) | no |
| Maintained by | FEMA / ORNL; California deliverables 2023-01, 2023-07, 2025-09 | Microsoft, legacy release |

The share-alike terms of ODbL would bind the published dataset; CC BY 4.0 needs
attribution only. Occupancy class is what lets the dataset separate residential
from other structures. (Proposal 0006 described Microsoft Building Footprints as
"~130 million California polygons under CC-BY"; the licence is ODbL and the
California count is 11.5 million. That text is corrected alongside this
proposal.)

## What exists, and what this adds

| Tool | What it does | What this adds | What it must not duplicate |
|---|---|---|---|
| Cal-Adapt Climate Metrics Map; Local Climate Change Snapshot (CMIP5 era) | location lookup of climate variables (heat days, fire weather, precipitation) | hazard categories with governing metric and bands; compound fire weather, SPEI, water supply; all buildings in one table | raw-variable lookup: link to it |
| Cal OES MyHazards | address lookup of today's earthquake, flood, fire and tsunami zones | projections beside the zones, in one record, for every structure | single-address lookup |
| Natural Hazard Disclosure reports | statutory zones at the point of sale | nothing for transactions; this is not a disclosure product | disclosure |
| First Street (commercial) | proprietary property scores, flood depth modelling, financial loss | open method and code, California data, likely ranges, no composite | flood hydraulics, loss, a 1–10 score |
| FEMA National Risk Index | county and tract expected annual loss, no projections | projections at building scale | loss modelling |

**What is distinct:** a downloadable, joinable dataset rather than a lookup
screen; climate projections and parcel-scale overlays in one row; every
category with its governing metric, bands and co-governing ties; 17/50/83 and
5/95 brackets; water-supply drought traced to the serving utility; open source
with a DOI.

**What it will never be:** a single property score, a ranking of structures, a
composite across hazards, an expected-loss or insurance figure, or a flood-depth
estimate. The cross-hazard-consistency principle applies per structure exactly
as it does per facility and per tract.

## Data

**USA Structures, California: the 2025-09-13 deliverable** (decision D1),
downloaded from FEMA's bucket
(`Partners/ORNL/USA_Structures/California/Deliverable20250913CA.zip`,
2,190,645,592 bytes, one FileGDB plus its metadata). The sha256 is computed by
us, because the S3 ETags are multipart. The file is pinned like every other input
layer (dev#277), never read from the live feature service (the SABL lesson, dev#378).

- **Vintage.** The first draft's counts came from the Esri federal-data view,
  which still serves the **2023-07-28** deliverable (10,931,401 structures).
  The 2025 deliverable has 11,978,450 (+9.6%), updated geometry for significant
  parts of the state, `B_CODE`, and `POP_*` estimates.
- **Occupancy and source,** measured on the 2023 view, to be re-profiled on
  2025 in PR 1:
  - residential 9,842,574; commercial 337,367; unclassified 183,388;
    agriculture 157,047; industrial 146,099; education 123,183; government
    70,750; assembly 42,893; utility and miscellaneous 28,100;
  - source ORNL 6,041,457 ("Automated"), NGA 4,889,944 ("Unverified").
- **Imagery age.** Footprints in cities can be about 15 years old. In downtown
  Sacramento, 96.5% are NGA footprints from 2011 imagery. The metadata gives
  an imagery span of 2004-2024. Post-imagery construction (including the
  post-2017 ADU wave) is missing, and buildings destroyed after their imagery
  date (Camp Fire 2018, the January 2025 Los Angeles fires) are still present.
  These are flagged (D7).
- **`CENSUSCODE` is the 2020 tract.** It matched the containing 2020 tract
  for 6,924 of 6,924 sampled structures.
- **The published LAT/LON is the footprint centroid.** 1.6% of centroids fall
  outside their own footprint and are flagged.
- **Fields documented "not currently populated":** `OUTBLDG`, `SEC_OCC`,
  `H_ADJ_ELEV`, `L_ADJ_ELEV`. Outbuildings cannot be identified, so detached
  garages over 450 sq ft are counted, probably as residential. Outputs therefore
  say **"structures", never "homes" or "dwellings"**.
- **Fields carried** (an explicit allow-list, enforced by a test): `UUID`,
  `BUILD_ID`, `OCC_CLS`, `PRIM_OCC`, `SQMETERS`, `CENSUSCODE`, `FIPS`,
  `IMAGE_DATE`, `SOURCE`, `VAL_METHOD`, and the vintage.
- **Never published:** address fields (`PROP_*`), `USNG`, `IMAGE_NAME`,
  `REMARKS`, and the `POP_*` model estimates of residents per building
  (internal QA only, D8).
- **Licence.** Esri's republication states CC BY 4.0; FEMA's deliverable
  metadata states no constraints. Written confirmation is requested from FEMA
  and recorded in `config/sources.yaml`. Until then the dataset is attributed
  as CC BY 4.0, the stricter reading.

**CAL FIRE California Land Ownership** (May 2026; 57,404 polygons; `Own_Level`,
`Own_Agency`, `Own_Group`): a context tag, "structure on public or
conservation land", and the owning level. Its redistribution terms must be
confirmed with CAL FIRE before any derived geometry is published (D9, dev#380).

## Method (to be written as `docs/methods/structure_surface.md`)

- **Pattern A** (heat, cold, drought, wind, wildfire compound fire weather):
  the structure takes the per-run indicators of the LOCA2 cell holding its
  footprint centroid, from the proposal 0012 per-cell layer. There is no new
  climate computation. `areas/grid.cell_index` (0012 PR 1) is identical to the
  facility path's point-to-cell snap, so a structure and a facility at the same
  spot get the same values.
  - **Off-grid cells** take the facility rule, the capped one-ring
    substitution of `off_grid_facilities.md`, so coastal structures are not
    left without Pattern A values.
  - Every Pattern A field is labelled **cell-scale (3 km)**. On average about
    250 structures share a cell, and many more in cities.
- **Pattern B/C at the structure.**
  - **Classification:** at the centroid, for parity with the facility path,
    with a `footprint_intersects_<zone>` flag beside each class (D2).
  - **Predicates:** run in EPSG:4326, as every facility adapter does, with no
    geometry repair on the predicate path.
  - **Engine:** a shared vector overlay with the spatial index on the
    structure points and prepared hazard polygons. Measured at about 1 s per
    million points per layer, single core, so the vector overlays run in
    minutes on a laptop.
  - **Shared module:** this engine and the layer normalisation (class
    precedence, FIRM panels, MS58, NSHM grids) are a shared module built here
    and consumed by 0012 PR 7. 0013 does not wait for it.
- **Hazards that need an offline replacement.** At the facility, three hazards
  call a web service per point. That cannot be done for 12 million
  structures:
  - **Landslide:** the CGS MS58 susceptibility raster, sampled at the centroid.
  - **Earthquake:** `pgam` from the USGS Seismic Design Geodatabase grids
    (DOI 10.5066/P9I0R4O6, 0.05°). The design-maps service interpolates the
    uniform-hazard and 84th-percentile grids and takes the deterministic cap.
    That method is reproduced and checked against the cached facility points
    before use. Site-class caveats as in `earthquake_indicator_choice.md`.
  - **Sea-level rise:** the facility method (NOAA connected-extent gate, then
    ground elevation against the OPC projection) with elevation from a DEM
    (D5). It is checked against the cached elevation points. This is the
    facility method, not 0012's per-level extent shares.

  Each replacement has a stated parity tolerance in the memo.
- **Flood:** FIRM panel coverage is a **reported** field, `nfhl_panel_status`.
  The facility path maps "no SFHA polygon" to zone X and `low`. Making unmapped
  land NA for structures only would break parity, so that change, if wanted,
  is made in both paths together (D6).
- **Wildfire:** FHSZ class at the centroid, the **0–500 m near-field exposure**
  (`wildfire_methodology.md`, Indicator 2; dev#375) and compound fire weather from
  the cell, combined worst-of exactly as at a facility.
  - The near-field term is implemented once for both paths. It is the
    expensive B/C layer (tier clipping per structure), so it may run on EC2.
  - The retired 0–20 km rings are never computed.
- **Water supply:** the utility serving the centroid, with the **facility
  rule**:
  1. SABL contained (potable first);
  2. else the nearest potable area within 500 m;
  3. else DWR i07 small systems.

  The result is taken from the per-utility assessment the facility and tract
  paths already compute. `tract_surface.md` §8 says "most specific of any
  overlapping areas", which differs. The rule is settled on proposal 0012 so
  the three paths agree.
- **Joins:** the 2020 tract (`CENSUSCODE`, checked against the 0012 tract
  polygons), county, and the CAL FIRE ownership tag.
- **Tract roll-ups:** counts of structures by occupancy class and hazard
  category per tract, joined to the 0012 surface.

## Outputs

Every output carries the run id, framework commit, USA Structures vintage and
DOI. Proposed granularity (D3): **per-structure attributes keyed by `UUID`,
with no footprint geometry** (users join FEMA's pinned file), and no per-home
Pattern A category columns. Pattern A is a reference to the cell, whose values
live in the 0012 per-cell layer.

| File | Content |
|---|---|
| `structures/<county_fips>.parquet` | per structure: `UUID`, vintage, occupancy, tract, `(cell_i, cell_j)`, B/C classes and `governing_*` fields, footprint-intersects flags, imagery year, destroyed-after-imagery flag |
| `tract_structure_counts.csv` | structures per tract by occupancy class × hazard × category |
| PMTiles | tract and cell layers for the atlas (proposal 0011), not per-structure pop-ups |

Estimated published size: about 0.5-1 GB of Parquet.

## Phases

| PR | Content | Effort |
|---|---|---|
| 0 | This proposal and `docs/methods/structure_surface.md` | 1 week |
| 1 | Acquisition and profiling: the pinned 2025 deliverable, county-partitioned; vintage, field coverage, imagery-year map, `CENSUSCODE` check; licence query to FEMA | 1 week |
| 2 | Assignment: structure → cell (with off-grid substitution), tract, utility; ownership tag | 1.5 weeks |
| 3 | Shared layer module and the vector B/C engine (flood with panel status, FHSZ, tsunami) | 1.5 weeks |
| 4 | Raster and grid layers: MS58, the NSHM design grids, the sea-level-rise DEM, each checked against cached facility points | 2 weeks |
| 5 | **Validation slice: Sacramento County**, and the SPI engine-parity gate (below) | 1 week |
| 6 | Pattern A and water-supply join (after 0012 PR 4 / PR 6 and PR 8) | 1 week |
| 7 | Wildfire near-field exposure at the structure | 1-2 weeks |
| 8 | Writers, roll-ups, statewide run, run memo, release behind the gate | 1 week |

PRs 0-5 and 7 do not depend on 0012 PRs 4, 7 or 8.

## Validation

- **SPI engine parity (hard gate).**
  - The structure engine runs **in point mode** on the 5,825 unique SPI
    coordinates, with the same pinned layer vintages as a statewide run.
  - **Must agree exactly:** FHSZ class, flood category, tsunami, PWSID and match
    method, cell, and climate sampling.
  - **Must agree within the PR 4 tolerances:** landslide class, `pgam`,
    sea-level rise.
  - This tests the engine, not the footprints.
- **Why not "SPI structures matched to a footprint".** The first draft's gate
  is ill-posed:
  - SPI's 26,285 structures sit on only 5,825 unique coordinates, up to 561
    at one point;
  - 32% of them are under 450 sq ft, below the inventory's floor;
  - a matched footprint's occupancy cannot identify state property: in
    downtown Sacramento the matches were 44 residential, 21 government and 19
    commercial.
- **Footprint-match diagnostic (reported, not a gate).** It uses SPI
  coordinates carrying exactly one structure of at least 450 sq ft.
  - Match: a containing footprint, else the nearest within 10 m.
  - Measured at about 80-90% in downtown Sacramento, lower in parks and rural
    areas.
  - Reports where the footprint's classification differs from the point's, as
    a sensitivity, not an error.
- **Sacramento County slice:**
  - hand checks on zone edges;
  - centroid against any-part deltas per layer (feeds D2);
  - the imagery-year distribution;
  - structures inside post-imagery fire perimeters;
  - occupancy mix against Census housing units;
  - measured timings.
- **Tract reconciliation with 0012:**
  - structures per tract sum to the inventory;
  - every tract code is a 0012 tract;
  - the residential share in each zone per tract correlates with 0012's
    population share (outliers reported).
- **Schema and privacy tests:** the column allow-list; no `PROP_*` or `POP_*`
  columns; no SPI identifiers; suppressed structures absent everywhere.

## Cost

- **Effort:** about 8-11 contributor-weeks. The first draft's 3-5 did not
  include replacing the three per-point web services, or the parity work.
- **Compute:** the vector overlays take minutes locally. If EC2 is used (for
  disk, or the near-field wildfire term), an r6id.4xlarge-class instance for
  2-4 hours costs about $3-10 per rebuild, on top of the 0012 rebuild.
- **Data:** about 2.2 GB of structures, about 2 GB MS58, the NSHM grids
  (small), and DEMs for the tidal zone (likely 5-15 GB). Working disk is about
  30-40 GB.
- **Calendar:** add the three-week proposal 0011 notice window and the
  institution review, which has no fixed length.

## Risks and gates

- **Precision illusion.** Pattern A values are identical for every structure in
  a 3 km cell. Each output and atlas view says so; Pattern A fields carry the
  cell id.
- **Flood wording.** A FEMA flood zone is a regulatory line, not a risk
  estimate. Outputs say "not in a FEMA flood zone (regulatory; not a risk
  estimate)", never "low flood risk". Pluvial (rainfall) flooding is listed as
  **not assessed**.
- **Property-value sensitivity.** In November 2025 Zillow removed First Street's
  scores from listings after the California Regional MLS challenged the flood
  model. A free per-building dataset will draw the same scrutiny, and could be
  quoted as an official-looking rebuttal of other models. Mitigations: no
  addresses, no owner data, no single score, no ranking, the wording above, and
  the gate below.
- **Data quality.** Footprints are machine-extracted, and 4.9 million (2023
  view) are "Unverified". City footprints can be from 2011 imagery. Structures
  under 450 sq ft are missing, which can include small ADUs, tiny homes,
  single-wide mobile homes and farmworker or informal housing. That gap falls on
  equity users' populations, and every output header names it.
- **Per-home sensitivity.** A footprint plus residential occupancy plus a
  hazard class is effectively a per-home record that anyone can join to
  addresses, and CC BY cannot restrict insurer or listing-site use. The
  per-structure information that is genuinely new is small: the cell value and
  joins of public regulatory layers. So the proposal publishes references, not
  per-home category columns (D3).
- **Licences.** USA Structures attributed as CC BY 4.0 in every output, pending
  FEMA's confirmation. CAL FIRE ownership terms to be confirmed.

**Gate: review before anything is public.** Development proceeds privately.
Before release:
1. the proposal 0011 notice (three weeks to name sites to withhold or
   aggregate) covers structures at SPI sites. Occupancy class cannot identify
   state property, so suppression is geometric (D11): structures within a
   buffer of a site's SPI points, plus manual outlines for large campuses. The
   published dataset carries no SPI identifiers;
2. a review of per-building publication for private property, by an institution
   prepared to host or endorse the dataset (to be identified);
3. the M2 public flip.

A Zenodo record cannot be withdrawn, so the DOI is minted only after the gate.

## Decisions

| ID | Decision | Recommendation |
|---|---|---|
| D1 | Vintage: 2025-09-13 (11,978,450) or 2023-07-28 (10,931,401, the Esri view) | 2025-09-13 |
| D2 | B/C classification geometry: centroid with footprint flags; point-on-surface; any part | centroid, with `footprint_intersects_*` flags |
| D3 | Publication granularity: (a) everything with geometry; (b) residential aggregated; (c) per-structure attributes by `UUID`, no geometry, no per-home Pattern A categories | (c), plus tract counts |
| D4 | Wildfire before the near-field term exists | moot once dev#375 merges: the near field is implemented once for both paths |
| D5 | Sea-level-rise elevation: NOAA SLR DEMs; 3DEP 1/3 arc-second; a pinned elevation-service pull for the gated subset | NOAA DEMs, checked against the cached points |
| D6 | FIRM panel status: reported only, or NA for unmapped (both paths) | reported only |
| D7 | Destroyed or new structures | flag |
| D8 | `POP_*` estimates | internal QA only |
| D9 | CAL FIRE ownership tag | defer until its licence is confirmed (dev#380) |
| D10 | Track split | develop B/C now; release nothing until Pattern A and water supply are joined |
| D11 | Suppression geometry for SPI sites | convex hull of a site's SPI points plus 100 m; manual outlines for large campuses |
| D12 | Hosting or endorsing institution | to be identified |

## Out of scope

- parcels and APNs (no open statewide source; users can join their own parcels);
- flood depth, pluvial flooding, fire spread, structure loss or insurance cost;
- building vulnerability (construction, defensible space, CBC §7A compliance);
- scenarios other than SSP3-7.0;
- the per-SPI-facility polygon work of proposal 0006 capability 5, which can
  reuse PR 1-3 here but stays a separate decision.
