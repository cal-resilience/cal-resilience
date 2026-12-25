# Census-tract hazard surface — methods memo

## Decision status

- **Decided:** 2026-10-09, for the statewide tract surface (proposal 0012).
- **Scope:** how a point-based framework assesses **areas**. California 2020
  census tracts first; the rules are written to serve any polygon later
  (parcels, footprints; proposal 0003 Capability A).
- **Supersedes:** the candidate rules sketched in
  [`cal_adapt_data_acquisition.md`](cal_adapt_data_acquisition.md), "Forward
  considerations — polygon-aware applications". That section now points here.

Every decision below is the operative rule for the tract code. Code that departs
from it is a memo question, not a silent change.

## 1. Unit of analysis

- **The 2020 census tract, land only:** TIGER/Line `tl_2020_06_tract`, built
  from its 2020 blocks (`tl_2020_06_tabblock20`). Land is the Census `ALAND20`
  of each block, so water carries no weight without a separate water layer; the
  block land sums to the tract `ALAND` exactly. Areas are measured in EPSG:3310
  (California Albers, equal-area).
- **Blocks kept:** every block with land or residents. The 71 water-only blocks
  with residents (979 people, mostly houseboats) keep their population weight
  and add no land. The 22 water-only tracts have neither and are not assessed.
- **Display only:** the cartographic `cb_2023_06_tract_500k` boundaries.
- **The 3 km cell is the resolution floor.** LOCA2-Hybrid is 1/32° (about
  3.5 × 2.8 km, about 9.6 km²). Many urban tracts are smaller than one cell, so
  neighbouring tracts can share values. **LOCA2 does not resolve urban heat
  islands** or other sub-cell gradients. Every output header says so; it is the
  limitation equity users are most likely to miss.

## 2. Pattern A: indicators first, then aggregate

The order of operations is fixed:

1. compute each indicator **per cell, per run**, on that cell's own daily series;
2. weight cells to the tract, **per run**;
3. collapse runs to one value per GCM (`hazards/_ensemble.py::collapse_to_gcm`;
   `r1i1p1f1`, else the median of that GCM's runs);
4. take ensemble percentiles (`IndicatorResult.from_ensemble`: 17/50/83 + 5/95).

**Never average daily series across cells first.** Threshold counts, heatwave
runs and SPEI fits are nonlinear, so the indicator of an average is not the
average of an indicator. For example, two cells each with 25 days above their own
extreme-heat threshold can average to a series that crosses a pooled threshold
on far fewer days. The bounding-box mean that `cal_adapt_data_acquisition.md`
rejected is rejected here too, and `reduce_to_point` refuses an array with a cell
dimension so it cannot recur silently.

- **Pooled thresholds stay per cell.** The extreme-heat threshold (p98 of
  1961-1990 tasmax) and the wildfire compound thresholds (p85 tasmax / VPD / wind,
  p15 antecedent precipitation) are computed per cell, exactly as at a facility.
  The extreme-heat threshold pools one representative run per GCM. Each compound
  threshold pools **its own variable's ensemble** (tasmax over its 15 GCMs, wind
  over its 11, VPD over the tasmax ∩ hursmin runs), not the 8-9 GCMs that carry
  all four variables, because that is what the facility path does. A tract's
  "days above the threshold" is then the weighted mean of each cell's days above
  *its own* threshold.
- **Drought** fits SPEI-12 per cell and run, on the 1961-1990 calibration of the
  continuous 1961-2099 record. Fitting once is exact: it gives values identical
  (max |Δ| = 0.0) to the facility path's horizon-specific records for every
  overlapping month (3 cells × 62 runs, 2026-10-12). PR 4 keeps that check as a
  regression guard. Hargreaves PET uses the **cell-centre latitude**, as the
  facility path does since dev#384, so every building in a cell has the same
  drought value.
- **Rolling windows restart at each horizon.** The wildfire 180-day antecedent
  precipitation is summed on each horizon's slice, as at a facility, so the first
  days of a horizon are partial sums. Heatwaves are counted per horizon, so an
  event cannot straddle a horizon edge.
- **Runs are selected before reading,** with the same rule as the facility path,
  so the gridded surface reads only the runs that would be kept anyway.
- **The gathered store is checked against an outside product (V11).** Cal-Adapt
  publishes LOCA2-Hybrid by county (STAC `loca2-county`, CC-BY-4.0). Each file
  is the 1/32° grid cut to the county, keeping every cell that touches it, at
  monthly steps: the mean of each month's daily values, in the daily units. It
  is not a county average. So the check is cell by cell. For a fixed sample
  (up to six counties, `tasmax` and `pr`, the first and last run of each array,
  1981-1983 and 2050-2052), the monthly mean of the store's cells must equal the
  file's cells. They come from the same daily stores, so they differ only by
  float32 summation order (about 3e-7 relative in Sacramento). The gate is
  1e-5, provisional: a wrong cell, a shifted day or a unit change (dev#383)
  misses it by orders of magnitude. Runs without a county file (HadGEM3's r2
  and r3) are reported, not compared.
- **Five variables are gathered** (proposal 0012 D5, decided 2026-10-27):
  `tasmax`, `tasmin`, `pr`, `wspeed` and `hursmin`, the inputs of every scored
  indicator. The Penman-Monteith drought companion, which also needs `rsds` and
  `hursmax`, is reported and never scored at a building, and is not computed for
  tracts.
- **Horizons carry explicit ids** (proposal 0012 D10, decided 2026-10-27):
  `baseline_1961_1990`, `mid_2031_2060` and `end_2070_2099`. Tract outputs do not
  use the building labels "current" and "service life", because on a map
  "current" reads as today, and the baseline is 1961-1990. Building outputs are
  unchanged.
- **The gathered daily store is not kept between builds** (proposal 0012 D6,
  decided 2026-10-27). Development builds gather it again from the LOCA2 stores
  (about an hour). The store behind each published surface is archived with its
  manifest, so a published release can be rebuilt exactly.

## 3. Weights

- **Population-weighted is primary.** For each tract and cell, the weight is the
  2020 block population (`POP20`) of the blocks in that tract, split across cells
  by the area of each block falling in each cell. This answers "what climate do
  the tract's residents experience", the question equity users ask.
- **Area-weighted is published alongside.** The weight is the tract land area in
  each cell: each block's `ALAND20`, split across cells by the share of the
  block's polygon in each cell. It answers "what climate is over the tract's land", which matters for
  large rural tracts and land-use questions.
- **Both are reported at every percentile.** `weighting_divergence` marks tracts
  where the two give different categories.
- **Assumptions, stated:** population is spread evenly within a block, and 2020
  residents stand in for future ones.
- **Missing cells:** a cell with no LOCA2 data (over water) is dropped and the
  weights renormalised. `loca2_coverage_pop` and `loca2_coverage_area` report
  the covered share. Below a coverage floor of **0.5** the tract is NA with reason
  `outside_loca2_land_mask` rather than scored on a sliver, unless the
  substitution below rescues it.
- **Below the floor, the facility substitution applies** (proposal 0012 D3,
  decided 2026-10-20). A tract whose own covered share is under 0.5 takes, for
  each of its masked cells, the nearest land cell within one ring (~3 km), the
  same cap as `off_grid_facilities.md`. A tract at or above the floor is never
  substituted, so its value comes only from its own cells. This keeps a
  waterfront building and its tract consistent: both are scored, or neither is.
  - The floor is tested on the tract's own cells. Coverage is reported before and
    after substitution, and a substituted tract is flagged
    `climate_sampling = substituted` with the substitute cell ids and distances.
  - If coverage is still under 0.5 after substitution (no land cell within one
    ring), the tract is NA with reason `outside_loca2_land_mask`.
  - Substitution exists only inside the tract aggregation. The per-cell layer
    keeps masked cells NA, so no cell is ever published carrying another cell's
    values.
  - Substitution is per indicator (D11 below): a variable masked differently
    from `tasmax` takes its own nearest land cell.
- **Coverage is per indicator and per weighting** (proposal 0012 D11, decided
  2026-10-20). A cell counts as covered for an indicator only if it has data for
  every variable that indicator reads, so a variable masked differently from
  `tasmax` cannot inflate coverage. Population coverage is tested for the
  population-weighted value and area coverage for the area-weighted value, so a
  coastal tract with its homes on land and most of its area over water can be
  scored by population and NA by area. Coverage therefore always describes the
  cells behind the value it accompanies.
  - The variable set tested is the hazard's (the per-cell layer's
    `has_data/<hazard>`), the same set a cell is scored from. Where one of a
    hazard's indicators reads fewer variables (extreme cold's
    `days_below_32f` reads only `tasmin`), this is slightly stricter than the
    indicator's own set, and keeps a tract's value consistent with its cells'.
  - A hazard is scored from the indicators that clear the floor. An indicator
    below it is NA, named with its coverage in the hazard's provenance, and
    cannot govern. If no indicator clears the floor, after any substitution,
    the hazard is NA with reason `outside_loca2_land_mask`.
- **No residents:** a tract with zero population falls back to area weights and
  is flagged `weighting_used = area_no_population`.

## 4. Spread within the tract

A tract value is an average, and an average hides hotspots: the main published
criticism of tract-level screening tools. Each tract therefore also reports,
per indicator, the spread of its **per-cell ensemble medians** (proposal 0012
D4, decided 2026-10-20). Each cell's median over GCMs is taken first, then the
spread across the tract's cells:
- the **minimum and maximum across its cells** (cells holding at least 1% of the
  tract's weight);
- the **weighted 90th percentile across cells**, by the inverted-CDF
  definition (no interpolation).

Both use the same weights as the tract value they accompany: population weights
for the primary value, area weights for the area-weighted value alongside (and
for a tract that fell back to area, `area_no_population`). Each tract value and
its spread therefore describe one distribution, so the minimum, the value and
the maximum stay in order, and a hotspot on unpopulated land appears in the
area-weighted spread, where it belongs, rather than vanishing from it.

The spread is therefore reproducible from the published per-cell layer and the
tract × cell weights alone. It describes geography, not model disagreement,
which the likely range and agreement already report. Masked cells are not in
the spread, and substituted cells (§3) are not either, so it only describes cells
inside the tract that have data.

Spread is reported, never scored. The full **per-cell layer** is itself a primary
deliverable, with the tract × cell and block × cell weights, so anyone can
re-aggregate to block groups or their own boundaries.

## 5. Categories

- **Pattern A tracts use the existing bands, unchanged**
  (`config/thresholds.yaml`), applied to the tract p50 (and p17 / p83 / p5 / p95).
  The hazard category is the worst of that hazard's scored indicators, as at a
  facility.
- **The bands are not refit for tracts.** They were fitted to building
  distributions, so tract category shares may differ. Refitting would make tract
  and building categories incomparable. The tract shares are published in the run
  memo instead.
  - Checked in tract-run-001 against all land cells: heat and drought match
    their stated baselines. Compound fire weather's land-wide median is 9.4 days
    against 11.2 at buildings; the bands were kept
    ([`wildfire_methodology.md`](wildfire_methodology.md), "Baseline for the
    bands").
- **Every category carries its governing metric**
  (`scoring/metric.py`: `governing_*`, co-governing ties, bands), exactly as for
  buildings.

## 6. Pattern B/C: shares, reported

For FHSZ, FEMA flood zones, tsunami, sea-level rise and earthquake (and landslides from v1.1), a
tract has a **share of its population and of its land area in each hazard class**,
not a single class. In v1 these shares are **reported and not scored**: no
California or federal guidance says what share of a tract in a zone makes it
"high", and inventing one is a decision for its own memo.

- **Engine:** zones are dissolved by class with a precedence order (e.g. very
  high, then high, then moderate), so overlapping zones are not double counted.
  Unmapped land is counted as its own class.
- **FHSZ** (proposal 0012 PR 7a): very high, then high, then moderate; land in
  no zone is `non_classified`, the class a building there gets. The layer pairs
  the 2024 SRA maps (all three classes) with the 2011 LRA layer (very high
  only), so in local responsibility areas `non_classified` includes land that
  newer LRA maps class high or moderate. The tract shares carry the building
  layer's vintage, and say so.
- **Tsunami:** the CGS emergency-planning layer tiles each of the 20 mapped
  counties into a hazard area and the rest; land in a county it does not map is
  `unmapped`, not outside the hazard.
- **Flood:** the local NFHL layer holds Special Flood Hazard Areas only, which
  cannot tell "mapped, outside the SFHA" from "never mapped". **FIRM panel
  coverage** (`S_FIRM_PAN`) is required, and `nfhl_mapped_share` is reported, so
  unmapped land never reads as 0% flood.
  - Classes (proposal 0012 PR 7b), in precedence: `sfha_coastal_v` (V, VE) and
    `sfha_riverine_a` (every A zone), the building indicators' split; then
    `undetermined_d` (zone D, studied with the hazard undetermined, which a
    building reads as outside the SFHA); then `mapped_outside_sfha` (inside an
    effective FIRM panel, printed or not); land outside every panel is
    `unmapped`. `nfhl_mapped_share` is one minus the `unmapped` share.
  - The 0.2%-annual-chance zone is not separated: like the building hazard, it
    counts as outside the SFHA.
- **Sea-level rise:** NOAA ocean-connected inundation extents at 1-10 ft above
  MHHW, a share reported per level. This differs from the facility method
  (elevation against an OPC projection), and the difference is stated.
  - Classes (proposal 0012 PR 7c): `first_connected_<k>ft`, land the extent
    first reaches at *k* ft, for *k* = 1-10; land outside the 10 ft extent is
    `not_connected_10ft`. The share reached at *k* ft or lower is the sum of
    the classes up to *k*. No projection or horizon is attached: which level a
    horizon reaches is a scenario choice left to the reader.
  - Today's water is not land. The 0 ft extent (today's MHHW: open water,
    tidal channels and flats) is taken out of each block before its fractions
    are computed, so residents are not spread over the bay. A block at least
    99% inside it is `below_mhhw_today`.
  - The extents are ~3 m rasters, counted per pixel. A block straddling two
    NOAA regions takes the larger fraction at each level, so where regions
    overlap nothing counts twice; at a seam with no overlap the block is
    undercounted by the part in the other region.
  - Connectivity is NOAA's, at present-day topography: land behind a levee
    reads as connected or not as NOAA's analysis has it, and levee failure is
    not modelled (`sea_level_rise.md`, *Limitations*).
- **Earthquake** (proposal 0012 D9, decided 2026-10-27): the USGS **2018** NSHM
  gridded hazard curves for site class BC (Vs30 760 m/s, 0.05°; Rukstales and
  Petersen 2019), interpolated log-log to 2% in 50 years (about a 2,475-year
  return period), weighted like Pattern A. 2018 is the model behind the
  building values (`earthquake_indicator_choice.md`, *Model vintage*), so a
  tract and its buildings share one model. The tract value is the
  uniform-hazard PGA (`pgauh`), not the capped ASCE `pgam` used for buildings,
  and is higher near major faults where the cap applies.
  - Built in proposal 0012 PR 7d. `ln(pgauh)` is interpolated bilinearly
    between grid nodes. At the 2,148 building sites cached from the ASCE 7-22
    service this matches the service's `pgauh` to within its 0.01 g rounding
    (largest difference 0.0052 g), and every site falls in the same band.
    Nearest-node values differ by up to 0.2 g.
  - Each block takes the mean of the surface on a 0.0025° grid (~250 m) over
    the pixel centres it holds, or the value at its representative point if it
    holds none. `tract_earthquake.csv` carries `pgauh_g` (weighted by
    residents), `pgauh_g_area` (by land) and the lowest and highest block
    value carrying weight. A tract without residents reads its area values,
    flagged `area_no_population`.
  - `tract_shares.csv` (overlay `nshm_pga`) carries the share in each building
    band, applied unchanged: `pga_ge_0.40g`, `pga_0.10_0.40g`, `pga_lt_0.10g`.
  - Neither is scored. The bands separate little in California: most of the
    state is at or above 0.40 g.
- **Landslides are deferred to v1.1** (D9). The CGS Map Sheet 58 susceptibility
  map is published as a map service only; no downloadable raster was found.

## 7. Wildfire at the tract

The tract wildfire category comes from **compound fire-weather days only**
(`scoring_path = compound_only`), with FHSZ shares reported beside it. Near-field
(0-500 m) exposure is a building concept (`wildfire_methodology.md`, Indicator 2)
and is not computed for tracts. This category is therefore **not the same** as a
building's wildfire category (the worst of FHSZ, near field and compound), and
outputs say so. The compound indicator keeps its
reduced-ensemble disclosure (8 GCMs under SSP3-7.0; `ensemble_handling.md`
decision 3).

## 8. Water supply at the tract

A tract is served by several utilities, or by none (self-supplied, domestic
wells). The tract result is a **distribution, not a score**:
- each block is assigned to the water-utility service area (SABL) containing it,
  preferring the most specific of any overlapping areas, or to "no service area";
  - **Tiers, as for a building:** the block's representative point is placed
    with the facility tiers in the facility order. That is a SABL area containing
    the point, then the nearest SABL area within the building cap (500 m), then a
    DWR i07 small system containing the point.
  - **Overlaps:** a potable area beats a recycled-water or zero-population
    boundary, as for a building. After that the smallest area wins, tie-broken
    by PWSID.
  - **Difference from buildings:** a building takes the first potable area its
    spatial index returns. Where potable areas overlap, a block and a building
    at the same point can therefore name different utilities. The PR 8 slice
    reports how often.
- each utility is assessed once, with the building method;
  - `assess_utility` is the facility path after the point lookup, so every
    building on a utility gets that utility's outcome.
- the tract reports the **share of its population** by utility outcome (high /
  medium / low) and by not-assessed group
  (`water_supply/na_reasons.py::NA_GROUPS`);
  - **Per horizon,** with area shares alongside.
  - **Two further classes:** `no_service_area`, split out of
    `no_reliable_match`, is mostly self-supplied homes and domestic wells.
    `unscored` is a mapped utility whose model returned no value.
- a population-weighted expected deficit is reported only where the assessed
  share of the population exceeds a floor, because averaging a runoff deficit
  with SGMA groundwater bands is not meaningful.
  - **Who it covers:** only the residents of utilities scored on the runoff
    deficit (B2).
  - **How it is computed:** averaged per GCM over the GCMs every contributing
    utility carries, then the 17/50/83 bracket is taken over GCMs.
  - **The floor:** those residents must be at least 0.5 of the tract, the
    Pattern A coverage floor.
- **Outputs:**
  - `tract_water_supply.csv` holds the shares;
  - `tract_water_supply_values.csv` holds the assessed, surface and groundwater
    shares of residents, the deficit, and the largest utility;
  - `water_utilities.csv` has one row per utility and horizon.

## 9. Vulnerability context

- **Joined unchanged on the 2020 GEOID:** CalEnviroScreen 5.0 (OEHHA, 2026), the
  2026 SB 535 designation (CalEPA), and CDC SVI 2022. Each source's release date,
  tract vintage, licence and checksum are recorded.
  - **PR 9 versions:** CalEnviroScreen 5.0 final (2026-07-01), SB 535 2026 final
    (September 2026), SVI 2022 and ACS 2020-2024 5-year B03002. All four are on
    2020 tracts, and every ID each lists is a 2020 tract.
  - **ACS source:** the Census Bureau's table-based Summary File for B03002
    (one national file, pinned by sha256), not the Data API, so a run needs no
    key and the input is fixed. Counts and MOEs travel unchanged; shares, share
    MOEs (the Census proportion formula), and each estimate's coefficient of
    variation `<group>_cv` with a class `<group>_reliability`, are derived.
  - **Reliability classes (decided 2026-11-24):** high where the CV is at most
    0.12, medium up to 0.40, low above, following Esri's ACS reliability
    classes rather than a cutoff of the framework's own. The CV itself is
    published, so users can apply any other line. A zero estimate has no CV and
    is classed `zero_estimate`: an ACS zero carries a wide MOE and is no more
    reliable than a small count. At tract scale most estimates for the smaller
    groups are low (e.g. 74% of non-Hispanic Black estimates, 97% of AIAN); that
    is the ACS sample, not the choice of line.
  - **Configuration:** `config/area_context.yaml` names the columns carried.
  - **SVI terms:** the download page states no licence; CDC's policy for its
    materials makes SVI public domain, asks that the source be credited, and
    asks for a statement that the use implies no endorsement by CDC, ATSDR,
    HHS or the US Government. The dataset README carries the ATSDR citation
    and that statement, and `tract_context_sources.csv` the licence line.
  - **CalEnviroScreen and SB 535 terms:** data.ca.gov states no licence but
    "No restrictions on public use"; CalEPA's conditions of use treat its
    information as public domain unless otherwise indicated, and OEHHA's add
    disclaimers only (as is, no warranty, no endorsement). The README credits
    OEHHA and CalEPA and states that the use implies no endorsement by them or
    the State.
  - **Blanks:** a tract a publisher does not list is blank, never zero.
    SB 535 lists only designated tracts.
  - **HPI 3.0 (joined 2026-12):** the Public Health Alliance of Southern
    California's Healthy Places Index 3.0, carried unchanged: the overall
    score, percentile, quartile and least-healthy-quartile flag, and the score
    and percentile of each of its eight policy action areas (`hpi3_*`).
    - **Geography:** HPI 3.0 is built on 2010 tracts. The values come from the
      publisher's own file on 2020 tracts (version 2025-01-06), so the
      crosswalk is theirs, not the framework's; every ID it lists is a 2020
      tract. HPI is blank for 339 tracts.
    - **Terms:** redistributed with the publisher's written consent, as
      context only. HPI is under the publisher's non-commercial terms, not the
      dataset licence, so it is written to its own file,
      `tract_context_hpi.csv`, with `tract_context_hpi_NOTICE.txt` beside it:
      the publisher's citation, their copyright and terms notice, and the note
      that use does not imply endorsement. Its columns are never in
      `tract_context.csv`.
    - **Source file:** not downloadable. It comes through the publisher's data
      request form (2020 geography) and is pinned by sha256 in
      `config/sources.yaml`.
  - **Not yet joined:** CCHVI is published through an application, with no
    direct file.
- **A lens only on 2010 tracts** (CCHVI, to be verified) would take a
  crosswalk through the Census 2020-2010 relationship file, using block
  population. The dominant source tract's values would be carried with a
  `crosswalk_quality` flag, never averaged.
- **No lens is preferred, combined with a hazard, or re-derived,** and the
  framework builds no vulnerability index of its own.
- **CalEnviroScreen's published critiques are stated, not adjudicated:**
  - race was removed after version 1.1, although research argues it independently
    predicts cumulative burden;
  - tract averaging masks hotspots;
  - urban bias and rural data gaps;
  - judgement-based indicator weighting.
- **ACS race and ethnicity (decided 2026-10-10): included as plain context.**
  - **What:** tract counts and shares from the most recent ACS 5-year release on
    2020 tracts (table B03002, Hispanic or Latino origin by race), with the vintage
    recorded.
  - **Margins of error travel with every estimate,** with its coefficient of
    variation and a reliability class. Small tracts have wide error bars, and
    dropping the MOE would overstate precision.
  - **Why:** it answers the race critique of CalEnviroScreen with data, not
    commentary, and researchers can examine hazard and composition together
    without a second download.
  - **Same rule as every lens:** never combined with a hazard, never used as a
    weight, never used to rank or to set a category.
  - **Caveat:** some state programs are constrained in how they may use race in
    decisions. These columns are research context, and how they are used is the
    user's responsibility, stated in the output header.

## 10. What a reader must not do with this surface

- **Combine hazards.** The outputs are one hazard per file by design.
- **Read 3 km values as street level.**
- **Treat a Pattern B/C share as a category.**
- **Treat vulnerability context as part of a hazard rating.**

## References

- `cal_adapt_data_acquisition.md` (single-nearest-cell, and the polygon sketch
  this memo supersedes);
- `ensemble_handling.md` (decisions 1-4);
- `scoring/metric.py` (governing metric);
- `water_supply_drought.md`;
- `extreme_heat_thresholds.md`;
- `drought_spei.md`;
- proposal 0011 (DGS gate for any per-building overlay);
- proposal 0012 (scope and phases);
- `docs/validation/tract_surface_sacramento.md` (the Sacramento County check
  against the building path, PR 6);
- OEHHA, CalEnviroScreen 5.0 (July 2026);
- CalEPA, Designation of Disadvantaged Communities (2026);
- US Census Bureau, 2020 TIGER/Line and P.L. 94-171.
