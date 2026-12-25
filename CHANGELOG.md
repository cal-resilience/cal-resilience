# Changelog

All notable changes to this project are documented here. The format is
loosely based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

References written as `dev#NNN` point to issues and pull requests in the
development tracker, which is not public. This repository's own issue and
pull request numbers start again from `#1`.

## [Unreleased]

Entries from 2026-08-13 onward (dev#176 and later, then this repository's own pull
requests) come first, grouped by what they change for a user. The entries after them predate dev#176.

### Changed (December 2026, before the public flip)

- **Sample sites made non-identifying.** The prototype sites (`SITE-01` to
  `SITE-08`) are given at 0.01° (about 1 km) in docs, notebooks and tests,
  and their build years are dropped from the run 001/002 tables. Stored
  notebook outputs were edited in place, not re-run; no result changed. The
  Tier 2 notebook uses a synthetic `DEMO-01` record, and the SPI test fixtures
  use a synthetic office row. Run memo 022 no longer names individual SPI
  buildings.

### Changed (December 2026)

- **Water-source mapping, part 2** (decisions in `water_supply_drought.md`, "Curation
  decisions for the remaining utilities"):
  - Seven Sonoma Water buyers (Valley of the Moon, North Marin, Santa Rosa, Sonoma,
    Petaluma, Rohnert Park, Windsor) are scored on Dry Creek near Cloverdale (11464500,
    the Lake Sonoma inflow) as a proxy for their Russian River share; Lake Mendocino is
    named as not modelled. Their wells go to the SGMA branch.
  - PCWA Foothill is scored on its Middle Fork American share (FOL, about 38%, PCWA's
    agency-wide UWMP split); the PG&E Drum-Spaulding share is unassessed. Auburn/Bowman,
    Colfax, Alta and Monte Vista, on PG&E water alone, are `surface_no_gage`.
  - New code `source_type_not_modelled` (not covered by the model) for spring and
    desalination systems: Mt. Shasta, Dunsmuir and Santa Catalina.
  - Running Springs and Mammoth CWD, held in part 1, are `groundwater_outside_basins`
    after the eAR / UWMP check.
  - Reject ledger regenerated; rebuilding it on `main` first reproduced it byte for
    byte, so the only change is the 17 utilities removed.
- **Water-source mapping, part 1.** 106 utilities leave "mapping in progress"
  (run 020 state buildings and tract-run-001 residents in brackets):
  - nine SFPUC wholesale customers whose UWMP 2020 seller detail is blank or
    written out in full are curated to Hetch Hetchy (TLG), with their
    Westside or Santa Clara groundwater and recycled shares from UWMP Table 6-8:
    Hayward, Cal Water Bear Gulch, Mid Peninsula and South San Francisco, Daly
    City, North Coast County WD, Purissima Hills, Treasure Island, Mountain View
    (68 buildings, about 615,000 residents). They are now scored;
  - 22 utilities whose seller is traced to imported water (SDCWA, MWD members,
    Zone 7, Calleguas, IID, CCWD, CCWA) are recorded in the not-assessable
    register as `imports_only` (1,476 buildings, about 3.0 million residents);
  - 75 small groundwater systems whose service area overlaps no Bulletin 118
    basin get a new code, `groundwater_outside_basins` ("Wells outside every
    mapped groundwater basin"), in the "not covered by the model" group (1,353
    buildings, mostly state parks, CAL FIRE camps and Caltrans rest areas). Five
    that may be springs or surface systems stay under review.
  The UWMP classifier now reads "State Project Water" and "Table A Allocation"
  as State Water Project imports, and "San Francisco Public Utilities
  Commission" as the SFPUC seller. The reject ledger is regenerated.
  `docs/methods/water_supply_drought.md`, "Why a facility is not assessed".

### Documentation (December 2026)

No result changes.

- **CalEnviroScreen and SB 535 terms.** `config/area_context.yaml` now gives both the
  terms SVI got: public domain (State of California, per CalEPA's conditions of use;
  data.ca.gov: no restrictions on public use), credit OEHHA / CalEPA, provided as is,
  no endorsement. The tract README carries the matching source and no-endorsement
  lines; `tract_surface.md` notes the terms.
- **Water-source and fire-band decisions recorded.** `water_supply_drought.md` gains
  "Curation decisions for the remaining utilities": Dry Creek inflow (11464500) as a
  Lake Sonoma proxy for Sonoma Water's seven buyers; PCWA scored on its Folsom share
  only, with PG&E Drum-Spaulding water unassessed; a new not-modelled reason for
  spring and desalination systems. `wildfire_methodology.md` records that the compound
  fire-weather bands keep the 11.2-day building-location baseline (land-wide median
  9.4 days). Each decision lists when to revisit it. The curation follows in water
  mapping part 2.
- **LOCA2 minimum humidity misses the observed drying trend.** The Fifth
  Assessment Pyregence report (CEC-500-2026-028, Appendix C) finds the
  projections too moist, without the observed long-term decline in relative
  humidity, a trend error bias correction cannot remove. The compound
  fire-weather test reads `hursmin` through VPD against per-cell baseline
  percentiles, so its projected days are likely understated. Recorded in
  `loca2_bias_exposure.md` and `wildfire_methodology.md`; not corrected or
  sized.
- **SVI carries CDC's terms.** The tract dataset README gives the ATSDR
  citation and states that use implies no endorsement by CDC, ATSDR, HHS or
  the US Government; the licence line in `tract_context_sources.csv` says
  public domain under CDC policy.
- **The weather library is framed for screening and comparing periods**, not
  design or Title 24 compliance; sizing and design-day users are pointed to
  single-simulation weather or design conditions. The stale "five zones in
  v0.1" text in `tmy_methodology.md` now gives the 65 locations in all 16
  zones.
- **The statewide gather's memory per worker is documented** (about 9-13 GB:
  one run's slab, held twice during concatenation). 8 workers ran out of
  memory on a 64 GB machine; the statewide example now uses 3, and
  `--workers` says how to size it.

### Added (December 2026)

- **California Healthy Places Index 3.0 joined to the tract context.** The
  Public Health Alliance of Southern California's HPI 3.0 score, percentile,
  quartile and least-healthy-quartile flag, and the score and percentile of
  its eight policy action areas (`hpi3_*`), carried unchanged from the
  publisher's own file on 2020 tracts (they crosswalked HPI 3.0 from 2010
  tracts; the framework applies no crosswalk). Redistributed with the
  publisher's written consent, as context only. HPI is under the publisher's
  non-commercial terms, not the dataset licence, so it is written to its own
  file, `tract_context_hpi.csv`, with `tract_context_hpi_NOTICE.txt` (their
  citation, copyright and terms) beside it, and the tract README says so. The
  file comes by request, not download: `config/sources.yaml` pins it by
  sha256, and `scripts/acquire_data.py` says how to obtain it when it is
  missing. `docs/methods/tract_surface.md` §9.

### Performance (December 2026)

- **The tract water step fetches the future-recharge points in batches.**
  Each groundwater utility's future-recharge proxy (LOCA2 precipitation at its
  SABL centroid, baseline and service-life horizon) was fetched one at a time
  during the assessment, reopening every per-GCM store each time: most of a
  10-hour statewide `scripts/tract_water.py` run. They are now fetched first
  with `fetch_points_cached` (one store-open per store, 200 points per batch),
  and the assessment reads them from the same per-cell cache files.
  `WaterSupplyDroughtHazard.recharge_fetches` lists the calls the assessment
  makes, and a test checks the two match. Outputs are unchanged: Mono County
  run both ways from empty caches gives byte-identical CSVs and cache files,
  in 454 s instead of 1,920 s. `--no-prefetch` keeps the old path. The
  script's progress lines are now line-buffered, so they reach a log as
  they happen.

### Fixed (December 2026)

- **Drought baseline stated correctly, warnings quietened, more import
  resellers recognised.** No result changes.
  - The docs and config comments said the drought indicator starts from a
    6.7% baseline. That is the theoretical share of a standard normal index
    below −1.5; the fitted index measures about 6.0% (statewide median over
    all 43,002 land cells, 10th–90th percentile 5.4–6.6%). The bands stay at
    twice and four times 6.7% (0.13 / 0.27), and every cell is `low` at
    baseline either way. `docs/methods/drought_spei.md`, `docs/hazards/drought.md`.
  - The SPEI and SPI calls no longer print divide-by-zero / invalid-value
    warnings for near-normal months. `climate_indices` fits those with skew
    0.0, a valid fit, and the warning comes from a bound that is NaN and so
    never applied; the output is unchanged.
  - The UWMP classifier recognises more resellers of imported water (West
    Basin, Western MWD, IEUA, Water Facilities Authority, Zone 7, IID, KCWA,
    SGPWA, CCWA, Mojave Water Agency, CCWD). This affects the next source
    sweep, not scoring. "USBR" is left out on purpose: Reclamation also runs
    local projects such as Cachuma.

- **Context values are now the publisher's exact numbers.** `read_lens` parsed
  numbers with `pandas.to_numeric`, which can misread the last digit of a
  15-17 digit value (up to about 7 parts in 10^13; e.g. 349 of 63,903 HPI
  values checked). Values are now parsed exactly; `to_numeric` only decides
  whether a column is numeric.

- **Indicator Bands sheet lists only bands that set a category** (2026-12-14).
  It listed every block in `config/thresholds.yaml`, including seven indicators
  no assessor classifies: `spei_12mo` and `consecutive_dry_days` (drought),
  the snowpack companion `april1_swe_percentile`, `extreme_precip_1day` and the
  zone-code map `fema_sfha` (flooding), `hectares_burned` (wildfire) and
  `smoke_days`. A reader could take them for scored bands. The bands stay in
  the config; only the legend changes. No result changes.
- **Hazard pages and methods memos brought in line with the code**
  (2026-12-14). `docs/hazards/drought.md` gave the old SPEI cutoff (−1.0) and
  bands (20% / 30%); `high_wind.md` the pre-May bands (20 / 30 m/s);
  `earthquake.md` the 2023 seismic model and site amplification as future
  work. In the memos: the drought cutoff in "The chosen indicator"
  (`drought_spei.md`), the worked example, overlay and configuration text in
  `ensemble_handling.md`, and the drought and wildfire rows of
  `loca2_bias_exposure.md`. No result changes.
- **Wildfire memo describes the shipped method** (2026-12-14). The overview,
  the combined-rating and LEED sections, and the first limitation of
  `docs/methods/wildfire_methodology.md` still called compound fire weather
  future work and wildfire scores climate-invariant. They now describe the
  rating as the worst of the fire hazard zone, the 0–500 m score and compound
  fire-weather days, and explain why the `high` group is the same at
  1961–1990 and mid-century. `docs/hazards/wildfire.md` gains a "How to read
  the wildfire column" section. No result changes.
- **Sea-level-rise provenance names the elevation source used** (#83). It
  recorded the default DEM path even when no DEM was there and the elevation
  came from USGS EPQS. Provenance now carries `elevation_source` (`dem` or
  `usgs_epqs`) and gives `dem_path` only when the DEM was read. Scores are
  unchanged.
- **Workbook wording** (#84). The Ensemble Brackets note no longer lists
  wildfire as a hazard without an ensemble, and the Portfolio Summary shows
  "assessed — no facility has a result" for a hazard that ran but came back
  NA everywhere. Scores are unchanged.

### Methodology (these change results)

- **Extreme heat: cooling degree days on the daily mean.** `cdd_65f` was
  counted on the daily maximum from the first implementation through
  statewide-run-018, although `docs/methods/degree_days.md` defines it on the
  daily mean `(tasmin + tasmax) / 2`, as `hdd_65f` and the Tier 2 command
  already were. The daily-maximum values run about three times the convention
  (building medians 3,862 against 839 at baseline on a 5,166-building sample).
  The indicator is scored: in run 018, 6,978 of 26,285 buildings (26.5%) carry
  a current-horizon heat category that only `cdd_65f` holds up, and 818 (3.1%)
  at service life. The heat hazard now reads `tasmin` as well (facility path,
  the per-cell engine and the prefetch map), the kernel refuses a daily
  minimum and maximum that are not on the same days and runs, and each result
  records the variable it was computed from. The bands return to
  **1500 / 3000** from 2500 / 4500, which had been raised in May to answer a
  symptom of the defect. Every statewide run through statewide-run-018 carries
  the old values; the correction and the measured band candidates are in the
  memo.

- **Wildfire: a working fuel-dryness test, on a 180-day window, with bands
  22 / 45.** The compound indicator's fourth test, antecedent precipitation
  below its baseline 15th percentile, was decided by rounding through
  statewide-run-018. The 30-day moving sum left a residue of about 1e-10 in
  rain-free windows, and on 30 days the true 15th percentile is 0 in 89% of
  cells, so the threshold was a residue and its sign decided the test. The sum
  is now exact and the window 180 days, the shortest with a working test in
  every cell (measured on 1,781 cells). The bands move from 15 / 30 to
  22 / 45 days, 2x and 4x the corrected statewide baseline median of 11.2. At
  end-century (p50) the wildfire category reads 8.2 / 62.8 / 29.0% low /
  medium / high against run 018's 4.8 / 22.4 / 72.8%; most of run 018's
  climate-driven `high` was the residue. Correction section in
  `docs/methods/wildfire_methodology.md`; the measurement script is
  `scripts/measure_fuel_dryness.py`.

- **Drought: Hargreaves PET on each day's own day of year.** The PET call
  took no dates and read a 1961-to-horizon daily record in 366-day rows, so
  the radiation season drifted about 0.75 day a year (peak PET in early
  October by 2099). On 45 cached cells, 2 change median category at
  mid-century and 5 at end-century; the sign varies by place. Statewide the
  effect is larger: in statewide-run-019, 20.5% of buildings change service-life
  category, mostly up in the interior valleys (run 023 memo). The
  Penman-Monteith companion was correct. Correction section in
  `docs/methods/drought_spei.md`; run memos 016 and 019 point to it.

- **Wildfire: fire hazard zones read at the building when the climate cell
  moves.** For an off-grid building the substitute LOCA2 cell moved wildfire's
  fire hazard zone and 0–500 m measure too, 2.6–4.5 km away (1,121 buildings
  in statewide-run-018). Only compound fire weather now moves
  (`docs/methods/off_grid_facilities.md`).

- **Sea level rise: OPC 2024 scenario table.** The table was a draft that did
  not match OPC 2024 (High 1.8 / 7.4 ft at 2050 / 2100 against 1.2 / 6.6 ft).
  It now holds OPC 2024's five statewide scenarios; High stays scored, and
  labels that said Intermediate-High are corrected. In statewide-run-018, 157
  of the 555 buildings exposed at 2100 lie above the corrected threshold.

- **Water supply: groundwater corroboration off, and said to be.** The step
  that raises the SGMA band on observed decline or InSAR subsidence never ran
  in a statewide run (its caches were not provisioned), while every record
  called the band corroborated. It is now behind
  `water_supply_drought.groundwater_corroboration` (off), and each record
  carries `gw_corroboration` (`off` / `ran` / `caches_absent`).

- **Ensemble agreement follows the methods memo.** The flag is the span of
  the p17 / p50 / p83 categories (`robust` one category, `likely` two
  adjacent, `contested` low to high), so it always agrees with the Ensemble
  Range. The code had used the share of GCMs in the median's category (0.80 /
  0.50), under which `[low, medium, high]` could read `likely`. Wildfire's flag
  is taken from its combined category. `agreement_thresholds` in
  `config/ensemble.yaml` is retired and refused if present.

- **Weather library: EPW files EnergyPlus can read (v0.1.2 erratum).** Every
  `weather-library-v0.1.0`/`v0.1.1` file left the `DATA PERIODS` start day
  blank, which EnergyPlus refuses. The time axis also carried daylight saving
  (climakitae converts to `America/Los_Angeles`): 72 files miss an hour and
  stop EnergyPlus even with the header repaired, and 133 have month blocks an
  hour late. 71 files carried 29 February. The four-model median matched rows
  by position, so an extra or missing hour in one model shifted it against the
  others. The generator now works in local standard time, drops 29 February,
  matches members by month, day and hour, and refuses to write anything but
  the 8760-hour calendar; `validate_epw_structure` checks the calendar and the
  start day, and `scripts/check_epw_energyplus.py` runs every file through an
  EnergyPlus annual simulation. v0.1.2 is generated with climakitae 1.6
  (now the minimum version), which converts to standard time itself; a leap
  day climakitae removes in UTC leaves 28 February 16:00-23:00 local empty,
  and the generator moves the surviving 29 February hours back a day rather
  than interpolating. Wind direction was a median of angles, which fails
  across north (166 of 207 files have under 2% of hours from the north); it
  now comes from the combined wind vector. The Cal-Adapt catalog now serves
  the WRF winds already rotated to earth-relative, so climakitae 1.5.x, which
  rotates them itself, would rotate them twice; the generator refuses it and
  checks the catalog before each build. See the erratum in
  `docs/methods/tmy_methodology.md`.

- **Weather library: dew point and diffuse radiation consistent with
  temperature and global radiation.** The four-model median is taken per
  variable, so in v0.1.2 as generated 43 files had hours with dew point above
  dry bulb and 91 had diffuse above global horizontal radiation. The EPW
  writer now caps both (`clamp_dew_point_and_diffuse`), and
  `scripts/clamp_epw_consistency.py` applies the same rule to files already
  written. The methods memo also records climakitae's Pinatubo exclusion
  (1991-1994 are not candidate years).
- **Weather library: the EC-Earth3 member is EC-Earth3.** climakitae 1.6's TMY
  matches its four models by substring, so `ec-earth3-veg` could stand in for
  EC-Earth3, variable by variable, depending on the order the models loaded
  (it changes between runs). The generator now drops look-alike models before
  the match (`drop_lookalike_simulations`) on both the period and the
  warming-level paths.
- **`scripts/check_epw_energyplus.py` runs each simulation in its own working
  directory.** EnergyPlus's ReadVarsESO writes `readvars.audit` into the
  current directory, so parallel runs collided and reported false failures.

- **Drought: cutoff −1.5 (McKee "severe") with bands 0.13 / 0.27, re-swept on
  corrected precipitation (dev#383; run 019).** On corrected values no cutoff
  saturates and the baseline sits where a standardised index should (15.5% of
  months below −1.0, against 15.9% expected). The bands are twice and four times
  the 6.7% baseline share, the rule the extreme-heat bands use. Statewide:
  baseline 100% `low`; mid-century 29.6 / 50.5 / 19.9%; end-century 23.6 / 46.3 /
  30.1% low / medium / high. Drying is now greatest in Imperial, Inyo, Modoc,
  Mono and Riverside, not the western Sierra foothills. Hargreaves stays the
  scored PET on ensemble grounds (15 GCMs against 8–9); Penman-Monteith shows
  more late-century drought, so Hargreaves is the conservative choice.
  Supersedes −2.0 / 0.50 / 0.85.
- **Drought: precipitation is converted to mm before SPEI, and PET uses the
  cell-centre latitude (dev#383).** LOCA2-Hybrid publishes `pr` in kg m⁻² s⁻¹; the
  drought hazard treated it as mm/day, so precipitation entered the water
  balance 86,400× too small and the scored index was effectively a
  standardised −PET index. The drought columns of statewide runs 012–016,
  including the internal `statewide-run-015` and `statewide-run-016` releases
  (never public), and the
  evidence behind the −2.0 cutoff, the 0.50 / 0.85 bands and the M1 PET
  decision, describe that index. Precipitation with missing, unknown or
  implausible units is now refused. Hargreaves (and the Penman-Monteith
  companion) take the LOCA2 cell-centre latitude, so a cell has one drought
  value. On a first 25-cell sample the corrected end-century median drought
  fraction at −2.0 is 0.061, against 0.885 as published, so the cutoff and
  bands are re-swept before any new statewide run is published. See the errata
  in `docs/methods/drought_spei.md`.
- **Extreme heat: `days_above_threshold` bands recalibrated from 10 / 20 to
  15 / 30 days (dev#362, dev#365).** The indicator counts days above each site's own
  1961–1990 98th percentile, so its baseline is about 7.3 days everywhere and
  its projected change is multiplicative (median 7.3 → 23.5 → 44.5 days). The
  additive bands put 88.9% of facilities `high` and 100% `medium` or worse at
  end-century, and through worst-of set the heat score almost everywhere. The
  new bands, twice and four times the baseline, keep the baseline 100% `low`
  and spread both future horizons (drought's criterion, dev#275). The heat hazard
  goes from 88.9% to 73.3% `high` at end-century on statewide-run-015's values;
  the remainder is the absolute indicators, which stay anchored to fixed
  thresholds. Takes effect from the next statewide run. See
  `docs/methods/extreme_heat_thresholds.md`. The site-screening tally's
  measured resolution (about 4.4 effective values) is now documented in
  `site_screening.md` (dev#253, dev#364).
- **One vote per climate model in every ensemble statistic (dev#355, dev#357).**
  Percentiles, agreement flags and pooled baseline thresholds were taken over
  every LOCA2 run (62–70), so a GCM with ten runs cast ten votes, although
  `ensemble_handling.md` decision 2 always said one per model. Each GCM now
  contributes its `r1i1p1f1` value, else the median of its runs; pooled
  thresholds (the EHT p98, the wildfire p85/p15) use one representative run per
  GCM. The rule lives in one place (`hazards/_ensemble.py`). Every
  climate-projected hazard moves: drought at end-century goes from
  2,865 / 10,680 / 12,661 (run 014) to 1,580 / 10,355 / 14,350 (statewide-run-015).
  **Runs 008–014 are pre-correction** for every climate-projected column.
- **Reduced ensembles are scored only when disclosed (dev#357, dev#359).**
  `ensemble_handling.md` decision 3 is amended: an indicator may rest on fewer
  models only if the physics needs a variable not every model publishes, there
  is no all-model alternative, and the reduction is disclosed. `high_wind`
  (`wspeed`: 11 GCMs historical, 10 under SSP3-7.0) and the wildfire compound
  indicator (9 / 8) qualify; the Penman-Monteith drought companion does not, and
  stays unscored. Projections rest on 14 GCMs and the baseline on 15:
  HadGEM3-GC31-LL publishes no SSP3-7.0 run.
- **Drought: SPEI cutoff −2.0 with bands 0.50 / 0.85 (dev#268, dev#274, dev#275), kept
  after the M1 decision (dev#346, dev#356).** At −1.0, 37.2% of facilities sat at
  exactly 1.000 at end-century, and every scored facility banded `high` (run
  012). The cutoff is now configurable and travels in provenance. Run 013
  showed the cutoff fixes the ceiling and the bands fix the spread. Run 014
  banded 2,865 / 10,680 / 12,661 with the 1961–1990 baseline still 100% `low`.
  The M1 test (run 016) found Penman-Monteith at the standard −1.0 saturates too
  (79–98% `high`), so Hargreaves at −2.0 stays primary.
- **Two drought companions, reported and never scored (dev#256, dev#258, dev#264).**
  `spi_drought_fraction_12mo` (precipitation only; removing the PET term moves
  the drift from +0.779 to +0.001) and `spei_pm_drought_fraction_12mo` (SPEI
  over an ASCE Penman-Monteith reference ETo, on the 9 GCMs that publish all
  seven inputs, 8 for the projections).
- **Wildfire compound triggering runs for the first time (dev#227, dev#229).** It had
  requested `hurs`, which LOCA2 does not publish, so every earlier wildfire score
  came from the FHSZ polygon fallback. It now uses `hursmin`, the right variable
  for afternoon vapour-pressure deficit, and records its scoring path.
- **Off-grid LOCA2 cells are detected, then sampled from a capped nearest land
  cell (dev#199; dev#200, dev#201, dev#202, dev#207, dev#211).** A coordinate over water snaps to
  an all-NaN cell, which hazards had scored anyway (drought `high`, frost days
  0). The substitute moves the climate sampling point only, never the static
  overlays, and a per-(facility, hazard) `climate_sampling` crosswalk reports it.
  In statewide-run-015, 1,121 facilities used a substitute 1.53–5.05 km away.
- **Missing data no longer turns into a number (dev#196; dev#197, dev#205, dev#206, dev#208,
  dev#219).** A NaN indicator classified as `high`; an all-NaN month summed to 0,
  which made Pearson III fail (840 of 31,920 fits in one portfolio). Provenance
  now reports `spei_fit_ok` and the failed fits, and an audit script flags
  reductions that turn an absence of data into a value.
- **Sea-level rise uses the NOAA ocean-connected extent instead of a county
  allowlist (dev#230, dev#231),** with a per-facility elevation reason and a USGS EPQS
  elevation prefetch before the assessment.

### Added

- **Mid-century (2031–2060) is scored.** Every hazard already computed its
  indicators at mid-century; only 1961–1990 and 2070–2099 became categories.
  `HazardResult.horizon_scores` now holds every horizon's category, likely
  range, overlay and agreement, scored with the same bands. Deterministic
  overlays carry their category to every horizon; sea-level rise reads the OPC
  2024 High value for 2050. The summary CSV gains six `mid_century*` columns,
  appended after the existing ones, and the GeoJSON a flat
  `mid_century_<hazard>`. The LEED workbook is unchanged
  (`docs/methods/ensemble_handling.md`, "Horizons"). First statewide run with
  it: statewide-run-020.
- **Publication suppression list (proposal 0011, gate step 2).**
  `config/publication_suppressions.yaml` names agencies, agency groups,
  structure types or buildings to withhold from per-building outputs, and
  `scripts/apply_publication_suppressions.py ASSETS OUT` applies it to a
  release's files: the CSVs, GeoJSON, workbook and run log. A withheld building
  leaves every per-building file and is still counted in county and statewide
  totals; the workbook's Portfolio Summary says how many buildings it omits.
  Kept records are copied byte for byte, so with an empty list every output's
  content equals its input (checked on run 018). A rule that matches no
  structure is an error, and the script fails if any output still names a
  withheld building. The list ships empty.

- **Every category now carries the number behind it and the bands that set
  it (dev#370, dev#371).** The **governing** indicator, the one that set the hazard's
  service-life category (the worst one for a worst-of hazard), is reported
  beside every category. Every indicator carries a `role`: `governing`,
  `co-governing` (also reaches the category: a tie, named rather than hidden),
  `contributing`, or `reported (not scored)`; `governing_also` lists the
  co-governing indicators.
  - **Summary CSV, workbook and GeoJSON:** `governing_metric`,
    `governing_also`, `governing_value` (ensemble median), `governing_likely_range` (p17 to p83),
    `governing_units`, `governing_bands` (e.g. `low < 15 <= medium < 30 <=
    high`) and `governing_current_value`. GeoJSON keys are flat:
    `governing_<field>_<hazard>`.
  - **New `--hazard-metrics-csv`** (statewide: `statewide_hazard_metrics.csv`,
    about 594k rows): every indicator behind every hazard, with role, the
    category it alone gives, value, likely range, units, bands and current
    value.
  - **Workbook:** a new **Indicator Bands** legend sheet, and the
    per-indicator table on each facility sheet.
  - **GeoJSON is now written compact** (no indentation); it parses the same
    everywhere. With the governing keys it is about 150 MB statewide.
  - **Unscored indicators:** the water-supply diagnostics now carry
    `scored: False`, like the drought companions. Where no single indicator
    reproduces a category, the governing fields read `—`.
  - **Validation:** on statewide-run-015 the governing indicator reproduces all
    274,161 published scored categories (`scoring/metric.py`,
    `ensemble_handling.md` decision 4).
- **Every water-supply `NA` carries a reason (dev#349).** A stable `na_reason`
  code, a plain-language label and a three-way `na_group` for map legends
  (mapping in progress / not covered by the model / no reliable utility match).
  **Output contract:**
  - summary CSV: new `not_assessed_code` column;
  - water-supply CSV: `na_reason`, `na_reason_label`, `na_group`;
  - GeoJSON: flat `water_supply_na_reason`, `_label`, `_group`, `_group_label`.
- **Drought at the facility vs at its water source, as separate map fields
  (dev#349).** GeoJSON keys `drought_at_facility` (+ `_basis`),
  `drought_at_water_source` (+ `_basis`, `_horizon`), `water_utility`,
  `water_utility_pwsid`, `water_sources`. They answer different questions and
  are never combined.
- **The model count behind every score (dev#357, dev#359).** A new `ensemble_gcms`
  column in the summary CSV, the workbook and the Ensemble Brackets sheet
  (e.g. `14`, `8 (reduced: wspeed, hursmin)`). GeoJSON keys
  `ensemble_gcms_<hazard>` and `reduced_ensemble_<hazard>`. Indicator
  provenance gains `ensemble_runs` and `ensemble_weighting`.
- **Flat per-hazard GeoJSON keys `risk_<hazard>` (dev#241).** The nested `risk`
  object is kept, but no map library can style on it.
- **Raw indicator export, `--indicators-csv` (dev#229, dev#249).** One row per
  (facility, hazard, indicator, horizon) with the brackets, ensemble statistics
  and provenance.
- **Water-supply coverage work (dev#279):** UC Davis curated from its published
  water quality report (dev#289, 982 facilities); Wave A (dev#348): multi-gage
  surface split, explicit tier precedence, curation-integrity CI; a reviewed
  nearest-B118 fallback, off by default (dev#290); SABL match quality on the
  degraded path (dev#291).
- **Soil-moisture deficit diagnostic (dev#162, dev#186),** shipped unbanded because no
  reviewed thresholds exist. The SOIL_M recharge overlay is recorded as blocked
  (dev#163, dev#194).
- **A self-contained RUN SUMMARY in the assessment log (dev#222),** and a Portfolio
  Summary that says why a hazard's row looks the way it does (dev#255).
- **Projected reference-ETo library v0.1.0 (dev#257; dev#288, dev#294, dev#296, dev#300,
  dev#305, dev#306, dev#308–dev#313).** Daily ASCE-EWRI ETo from LOCA2-Hybrid at 261 CIMIS
  station locations, published per station and scenario, with a Zenodo concept
  DOI (10.5281/zenodo.22906386) and a library release runbook.
- **ETo validation against CIMIS (dev#260, dev#263, dev#269, dev#273, dev#281, dev#287).** The
  implementation reproduces CIMIS ASCE ETo at −0.038 mm/day, r = 0.9909, over
  the full archive. The LOCA2-driven chain runs +5.5% high at the annual scale
  across 95 stations.
- **ETo driver-validation program (dev#314, dev#320–dev#326, dev#329–dev#337, dev#340).** A NASA
  POWER cross-check adapter (never a scoring input), regional input
  cross-checks, a first projected-rsds cross-check against NEX-GDDP-CMIP6, a
  CIMIS ground-truth attribution, and a per-hazard LOCA2 bias-exposure memo
  (dev#331).
- **Statewide runs and releases.** Run 008, the first full-state assessment
  (dev#239: 26,206 facilities, 11 hazards, 13h48m); runs 012 (dev#267), 013 (dev#274)
  and 014 (dev#280); statewide-run-015 (dev#358, dev#361); statewide-run-016, the first
  with the heat recalibration and the governing metric (run 018 memo);
  statewide-run-017, the first with a correct drought column (run 020 memo);
  statewide-run-018, the first with building-scale wildfire exposure and pinned
  input layers (run 022 memo); statewide-run-019, the first with the six
  corrections of 2026-12-03 above (run 023 memo); statewide-run-020, the first
  with the mid-century horizon (run 024 memo). Private
  GitHub releases `statewide-run-011`, `statewide-run-014` and
  `statewide-run-015`.
- **Tract-surface geography (dev#377; proposal 0012).** 2020 census tracts and
  blocks, LOCA2 cell polygons, and block × cell and tract × cell population and
  land weights (`cal_resilience/areas/`, `scripts/build_tract_weights.py`). The
  statewide build reconciles to California's 2020 population (39,538,223) and
  to tract land area exactly.
- **Per-cell engine for every Pattern A hazard (proposal 0012 PR 4b).**
  `cal_resilience/gridded/engine.py` now computes extreme cold, high wind,
  drought (SPEI-12 scored, SPI-12 reported) and compound fire weather per LOCA2
  cell, alongside extreme heat. Each cell equals a facility at its centre,
  exactly, on synthetic data with real LOCA2's run-set mismatches and on real
  cached cells. Drought is fitted once per run on 1961-2099 (the 1961-1990
  calibration makes every horizon's values identical to separate fits). A cell
  missing any variable a hazard reads is not assessed for that hazard (D11).
  Per-block seconds and peak memory are recorded; `compute_cell_indicators.py
  --timing` extrapolates to the statewide grid. Measured on EC2 (Sacramento,
  333 cells): 1.38 s per cell, about 1 h statewide at 16 workers; the statewide
  gather extrapolates to about 25 min.
- **Tract aggregation for every Pattern A hazard (proposal 0012 PR 5b, part 1).**
  `areas/aggregate.py` aggregates extreme cold, high wind, drought and compound
  fire weather to tracts as well as extreme heat, by population and by area.
  Coverage is tested per indicator and per weighting (D11), and a hazard is
  scored from the indicators that clear the 0.5 floor. Below the floor, each
  masked cell takes the nearest land cell within one ring, the building rule
  (D3); the tract is flagged `climate_sampling = substituted` with the cells and
  distances. Each tract also reports, per indicator and horizon, the minimum,
  maximum and weighted 90th percentile of its per-cell ensemble medians (D4),
  every horizon's categories under the tract horizon ids (D10), and its
  `scoring_path` (`compound_only` for wildfire). The tract output files follow
  in part 2.
- **The tract surface files (proposal 0012 PR 5b, part 2).** `areas/writers.py`
  and `scripts/aggregate_tracts.py` write `tract_summary.csv` (one row per tract
  and hazard: categories at every percentile for the three horizons, both
  weightings, `weighting_divergence`, the governing metric, coverage, scoring
  path and climate sampling), `tract_indicators.parquet` (the long table, with
  the within-tract spread), `tracts.parquet` (geometry and tract attributes,
  no hazard), one `tracts_<hazard>.geojson` per hazard, the per-cell layer and
  weights copied through, and a `README_tract_surface.md` sidecar. Every file
  carries the run id, framework commit and resolution caveat. Hazards are
  carried in rows, never in columns, and a column-set test holds every file to
  that (R13).
- **Tract-slice validation (proposal 0012 PR 6, tooling).** `areas/validate.py`
  and `scripts/validate_tract_slice.py` check a slice of the tract surface and
  write a Markdown and JSON report: a one-cell tract equals its cell (V6),
  the weights and population reconcile (V7), every scored tract and cell names
  its governing metric (V8), the spread is ordered (V10), and, given a facility
  run, a facility on its own cell has its cell's category (V4; drought
  reported with its deltas, wildfire excluded since its facility category
  carries the fire-zone terms). Category shares for cells, tracts and
  facilities, coverage and weighting divergences are reported (V9). Whether
  the tract median lies inside its cells' range is reported, not gated: the
  median of a weighted mean need not lie between the cells' medians. The
  Sacramento report follows from an EC2 run.
- **Hazard-zone shares per tract (proposal 0012 PR 7a).** `areas/overlay.py` and
  `scripts/tract_overlays.py` write `tract_shares.csv`: for CAL FIRE FHSZ and
  the CGS tsunami layer, the share of each tract's residents and land in each
  class. Zones are dissolved with precedence (very high over high over
  moderate; hazard area over outside), so overlaps count once; land in no zone
  is `non_classified` (FHSZ) or `unmapped` (tsunami, counties CGS did not
  map). Blocks are intersected in EPSG:3310 and weighted by `POP20` and
  `ALAND20`, as the Pattern A weights are. Shares are reported, never scored.
  Statewide: 3.02 M residents in very high FHSZ, 0.50 M in high, 0.32 M in
  moderate; 0.40 M in a tsunami hazard area; class totals equal the 2020
  population. Blocks wholly in one class agree with the facility point lookup.
- **Flood shares per tract (proposal 0012 PR 7b).** Two new NFHL sources,
  `fema_nfhl_zone_d` (zone D) and `fema_firm_panels` (S_FIRM_PAN), let the
  tract surface tell studied land from unmapped land. Flood classes, in
  precedence: `sfha_coastal_v`, `sfha_riverine_a` (the building indicators'
  split), `undetermined_d`, `mapped_outside_sfha`, and `unmapped` outside every
  panel. Statewide: 1.39 M residents in an A zone, 14 k in a V zone, 1.58 M in
  zone D (885 k of them in Santa Clara County), 0.33 M unmapped. Zone D land
  reads as outside the SFHA for a building; the tract surface reports it.
- **Sea-level-rise shares per tract (proposal 0012 PR 7c).** A new source,
  `noaa_slr_levels`, adds NOAA's ocean-connected extents at 0-9 ft above MHHW
  to the 10 ft rasters the building gate reads. `areas/slr.py` counts the
  ~3 m pixels per block: classes `first_connected_1ft` ... `first_connected_10ft`
  (the share reached at k ft or lower is their sum) and `not_connected_10ft`.
  Today's MHHW extent (open water, tidal flats) is taken out of each block
  first; a block almost wholly inside it is `below_mhhw_today`. No projection
  is attached, and buildings use a different method. Statewide: 87 k
  residents reached at 3 ft or lower, 0.53 M at 6 ft, 1.03 M at 10 ft; at 6 ft
  San Mateo (122 k), Orange (82 k), San Joaquin (78 k) and Alameda (73 k) lead.
- **Earthquake ground shaking per tract (proposal 0012 PR 7d).** A new source,
  `usgs_nshm_2018_curves`, holds the USGS 2018 NSHM PGA hazard curves for
  site class BC (0.05°). `areas/earthquake.py` interpolates each curve log-log
  to 2% in 50 years and the nodes log-bilinearly, which matches the building
  service's `pgauh` at all 2,148 cached sites to within its 0.01 g rounding.
  `tract_earthquake.csv` carries the population- and area-weighted `pgauh` and
  its spread per tract; `tract_shares.csv` adds the share in each building
  band. Reported, never scored. Statewide: tract `pgauh` 0.10-1.50 g (median
  0.74 g); 32.1 M residents at 0.40 g or more, 7.5 M at 0.10-0.40 g.
- **Water supply per tract (proposal 0012 PR 8).** `areas/water.py` assigns
  each 2020 census block to a water system: the SABL area containing its
  representative point (potable first, then the smallest area), else the
  nearest potable SABL area within 500 m, else a DWR i07 small-system area,
  else `no_service_area`. Each utility is assessed once by the building method
  (`WaterSupplyDroughtHazard.assess_utility`); `tract_water_supply.csv` holds
  each tract's resident share in every class, and
  `tract_water_supply_values.csv` the B2 deficit (17/50/83) where at least half
  the tract is on surface-scored supply. `water_utilities.csv` lists every
  utility with its residents. Sacramento County: all 1,585,055 residents
  placed; 750,561 `high` and 29,255 `medium` (groundwater band), 595,314 `low`
  (surface B2), 191,154 not assessed and 18,771 in no service area. The 13
  utilities also in run 017 take the same class there. Where SABL areas
  overlap, a building's lookup can take a different system than the block
  rule (2.0% of Sacramento residents, mostly a large jurisdictional polygon);
  building results are unchanged.
- **Tract validation V11: the store against Cal-Adapt's county files.**
  `areas/county_xcheck.py` compares the gathered store's monthly means, cell by
  cell, with Cal-Adapt's published `loca2-county` files (the same LOCA2 grid cut
  to each county, monthly) for a fixed sample of counties, variables, runs and
  years. Gate: relative difference at most 1e-5 (provisional), equal units, no
  store cell blank where the file has a value. `scripts/validate_tract_slice.py
  --county-xcheck` adds it to the report.
- **Vulnerability context per tract (proposal 0012 PR 9).** Four new sources
  are pinned by sha256: CalEnviroScreen 5.0 (OEHHA, final, 2026-07-01), the 2026
  SB 535 designation (CalEPA), CDC/ATSDR SVI 2022 and ACS 2020-2024 5-year table
  B03002 (Census Summary File). `areas/context.py` joins
  them unchanged on the 2020 tract GEOID, using the columns named in
  `config/area_context.yaml`, and refuses any ID that is not a 2020 tract (all
  four match fully). ACS counts and MOEs travel unchanged, with each group's
  share and its MOE, and every estimate's coefficient of variation with a
  reliability class (high up to 0.12, medium up to 0.40, low above; a zero
  estimate is `zero_estimate`, not blank). `tract_context.csv` holds the lenses, blank where a
  publisher lists no row; `tract_context_sources.csv` records each lens's
  release, licence and sha256. CCHVI is not yet joined; HPI 3.0 followed in
  December 2026.
- **Fixed: a first sha256 record could land in another source.** For a source
  with no `sha256:` key, `_patch_sha256` searched past its own record and
  rewrote the next record's hash. The search now stops at the record's end
  and asks for a `sha256: null` line instead.
- **Planning and release hygiene.** Proposals 0010 (drought defensibility, dev#346)
  and 0011 (public atlas, published after a three-week notice period to DGS, dev#360); a ROADMAP refresh (dev#345);
  SECURITY.md and CITATION.cff, and private-reference scrubbing ahead of the
  public flip (dev#344).

### Changed

- **Neutral labels for the sample sites.** The eight prototype sites and the
  other sample buildings in docs, notebooks, scripts and tests are now `SITE-01`
  to `SITE-19` with place names, and the Tier 2 demo records are `DEMO-A1` to
  `DEMO-D1` (`tests/fixtures/tier_2/`). Stored notebook outputs were relabelled
  in place, not re-run; no number changed. `scripts/select_prototype_facilities.py`
  takes the workbook path, `--property-type` and `--prefer PROFILE=BLDG_ID`
  instead of a fixed list of building ids.
- **The portfolio loader no longer maps the `Exclusive Court SF (ECSF)` column.**
  The `exclusive_court_sf` field is removed from `Facility`; nothing read it. A
  workbook or a cached portfolio that still has the column loads as before, and
  the column is ignored.
- **Coordinates outside California are rejected (dev#353, dev#354).** A facility
  outside a padded California box is skipped as `coordinate outside California`,
  for every portfolio source. A dropped SPI longitude sign is corrected and
  marked `geocoding_source = dgs_spi_lon_sign_corrected`. SPI facilities also
  honour `manual_coordinates.yaml` (dev#245).
- **SABL water-utility matching (dev#277).** The nearest-polygon fallback is capped
  at 500 m (dev#292); previously the median nearest match sat 1.74 km away and 45%
  were beyond 2 km. A potable service area is preferred over an overlapping
  recycled-water or zero-population boundary (dev#352). A facility's own match
  label is re-resolved on a utility memo hit (dev#295).
- **Ensemble config refuses what the code does not implement (dev#357).**
  `ensemble_weighting: equal_per_run` and GCM exclusion
  (`ensemble_selection` other than `all_available`) now fail at config load
  instead of being silently ignored.
- **Geocoding reports a comparable precision (dev#188, dev#191).** New
  `geocoding_precision` and `geocoding_confidence_basis`; the raw provider score
  is kept but is not comparable across providers.
- **Workbook per-facility sheets are capped (dev#243).** Above
  `--max-facility-sheets` (default 500) only the summary sheets are written, and
  the omission is stated.
- **A degraded hazard's reason reaches the summary CSV (dev#278),** and every failed
  hazard emits an `NA` row with its reason (dev#216, dev#217).
- **Statewide runner defaults (dev#358, dev#266).** Prefetch `PARALLELISM` defaults to
  4, not 10, which OOM-killed a 64 GB instance on the long SPEI specs. The
  statewide portfolio build pulls SPI live rather than trusting the 7-day cache.
- **ETo bias attribution corrected, preserve-and-mark (dev#342).** CIMIS ground
  truth reversed the POWER-based reading: the FAO-56 wind adjustment is nearly
  right (+3.6%), and the bias comes from warm, high-solar and dry LOCA2 inputs.

### Fixed

- **Quickstart: what a first run costs, from a fresh-clone test.** The README
  Quickstart went straight to a whole-agency run, which on an empty cache is
  days of climate fetches. It now starts with a clone step and a one-campus,
  one-hazard run (33 minutes cold on a home connection, 4 seconds warm), and
  says what the whole-agency run needs first and which hazards a fresh clone
  scores. The missing-layer error for the tsunami hazard now names the command
  that downloads the layer, as the wildfire one does, and the "HAZARDS NOT
  RUN" reason names `scripts/acquire_data.py` beside the prefetch scripts. The two EC2 runner scripts no longer describe the
  repository as private: a clone needs no credentials, and `gh` needs a login
  only for the pinned input-layer snapshots. Two citation fixes: the wildfire
  memo's anchor list drops its "DOIs to be filled in" note and gives DOIs for
  the two entries traced to their publications, and Caldwell et al. is 2009,
  not 2008, in the water-supply research notes.

- **Weather library: the released files checked against stations and the
  NSRDB typical year (#4).** `scripts/compare_epw.py --batch` gains
  `--fields-csv` and `--groups-csv` (per-station and per-group differences in
  wind, dew point, relative humidity, daily temperature range and winter dry
  bulb, each also against the station year after the library's four-model
  median step), and the new `scripts/compare_epw_nsrdb.py` compares GHI, DNI
  and DHI with the satellite-derived NSRDB typical year read from NREL's
  public bucket. The v0.1.2 files are unchanged; the documents now say what
  the check found in them. The hour-by-hour median of four simulations
  flattens day-to-day weather: no calm hours, a 99th percentile wind speed of
  5.2 m/s against 8.2 m/s at 57 stations, and a day-to-day temperature spread
  61 % of the stations'. Annual GHI is 11 % above NSRDB (4 to 25 %), direct
  normal 23 % above and diffuse 37 % below at every sampling point, close to a
  cloudless year. Summer afternoon dew point is 3.0 °C below observed
  statewide and 5.3 °C below in the Central Valley. The daily temperature
  range is too small in winter and too large in summer, not too small
  throughout. Mean wind is lower than observed at 18 of 21 coastal airports,
  so the literature's "light winds too high at the coast" is not shown by
  these files. `docs/methods/weather_library_methodology.md` and
  `docs/methods/tmy_methodology.md` no longer say the files carry individual
  weather events (Diablo and Santa Ana winds, heat domes) or suit
  extreme-event-aware analysis, and they advise against using the files for
  peak-load sizing or uncorrected solar work. Results and limits:
  `docs/weather_library_validation.md`, "Field check of the v0.1.2 files".

- **Weather library memo: WRF bias statements checked against the literature
  (#4).** `docs/methods/weather_library_methodology.md` said WRF under-predicts
  10 m wind at coastal stations, over-predicts it at passes and ridges, and
  over-predicts marine-layer humidity through its cloud microphysics, with no
  source. Published evaluations of WRF over California give the opposite sign
  for both wind statements (light winds too high at coastal and valley
  stations, strong terrain-driven winds too low) and no established direction
  for marine-layer humidity or low cloud, where the documented mechanism is
  boundary-layer entrainment. The section is rewritten with references, adds
  the mountain cold bias and damped daily temperature range documented for
  the dataset itself and the absence of irrigation in the land-surface model,
  and says plainly that no published evaluation covers humidity, wind or
  solar radiation for this dataset. The a priori correction of the driving
  GCMs covers temperature, moisture, wind, surface pressure and sea-surface
  temperature, not only temperature and wind. `tmy_methodology.md` and one
  row of `loca2_bias_exposure.md` follow. No EPW file and no hazard result
  changes; the released library README did not repeat the old statements.

- **Weather library: a resumed step 8 run keeps the CSV rows of earlier
  files.** `run(resume=True)` rewrote `comparison_metadata.csv` and
  `summary_statistics.csv` from the resumed requests only, so a retry of one
  failed EPW left one row in each. A resume now keeps the existing rows for
  files it does not write and replaces the CSVs atomically.

- **Weather-library memos: how the WRF data is bias-adjusted (#49).**
  `tmy_methodology.md` and `weather_library_methodology.md` described the WRF
  bias adjustment as post-processing of the output against PRISM and Livneh.
  The CEC data-justification memos (Pierce et al. 2023; Rahimi 2024) describe
  an *a priori* correction: the driving GCMs' monthly-mean temperature and
  wind are forced to match ERA5 before downscaling, and WRF's output is not
  adjusted afterwards. The per-variable table, the morphing rationale and the
  reviewer summary now say so; no EPW column is corrected after downscaling.
  The memos also gave the WRF grid as 9 km; climakitae's TMY reads the 3 km
  `d03` grid. A `BiasCorrection` header token the memo described was never
  written and is no longer claimed. Documentation only; no file changes.

- **The two live Cal-Adapt tests pass again (#26).** Both failures were test
  bugs, not upstream changes. `sources=["ACCESS-CM2"]` filters on `source_id`,
  so it returns all three ACCESS-CM2 members; the test assumed one. The backend
  parity test flattened climakitae's 2 x 2 bounding box together with the
  simulations, comparing 3 x 70 values with 70. It now checks that both
  backends return the same 70 simulations and that each direct value matches a
  bounding-box cell of the same simulation to within 0.001 K.
- **Earthquake values are from the 2018 NSHM, not 2023.** The ASCE 7-22
  design-parameter service the framework calls is built on the 2018 model
  (it reports model version v5.0.x, and its values reproduce the 2018 grid at
  USGS test sites). The docs, adapter, config and output notes said 2023. Only
  the label changes; no score does. Runs through run 018 carry the old label.
  2018 stays the source while ASCE 7-22 is the code in force
  (`earthquake_indicator_choice.md`, *Model vintage*).
- **The SABL prefetch could silently cache an older copy of the layer (dev#378).**
  When the State Water Board server failed, each page fell back to the Sonoma
  County mirror, an older copy (4,781 service areas against 4,982). The whole
  layer now comes from one endpoint and must match its feature count; the mirror
  needs `--allow-mirror`; on failure nothing is written and the existing cache
  stands. Caught before release on a statewide-run-016 re-export.
- **Earthquake text: 2% in 50 years is a ~2,475-year return period, not 475
  (dev#374).** Wording only; no values change.
- **Water-supply B2 provenance was read from the wrong indicator (dev#249).** It
  became empty statewide once later diagnostics were appended; it is now
  selected by indicator name.
- **Cache robustness:** atomic cache writes, so an interrupted write no longer
  poisons a cell permanently (dev#185, dev#186); a malformed or out-of-coverage NSHM
  cache entry is a miss, not data (dev#242, dev#244).
- **Hazards that silently never ran.** Flooding reported itself offline-ready
  without its NFHL layer (dev#218), and the runners never built the CalFIRE FHSZ or
  CGS tsunami layers (dev#223). A stub hazard is reported once, not per facility
  (dev#221).
- **Prefetch coverage:** it declares every variable a hazard reads (dev#224, dev#228),
  the extended SPEI ranges cover every drought variable (dev#259), and an object
  the CEC never published is not a download failure (dev#237).

### Performance and operations

- **The prefetch sizes its batches from memory (#17).** Under spec-major
  dispatch each spec's cell batch is now derived from its record length
  (years x 365.25 x 51 simulations x 8 bytes per cell, x4 for xarray overhead),
  so that all workers fit `--memory-budget-gb` (default 75% of physical RAM).
  An 85-year SPEI spec at parallelism 10 on a 64 GB box gets a smaller batch
  instead of being OOM-killed hours in, and a plan where one cell per worker
  cannot fit refuses to start. The old `cell_batch x 1.3 MB` figure, about 10x
  optimistic on the long specs, is gone from the docstring and `--help`.
- **Commits are scanned for secrets.** A gitleaks pre-commit hook (v8.30.1)
  checks staged changes for API keys, tokens and passwords. The existing
  `detect-private-key` hook catches only PEM keys. `.gitleaks.toml` keeps the
  default rules and allowlists one pattern, the LOCA2/CMIP6 run labels (such as
  `LOCA2_ACCESS-CM2_r3i1p1f1`) in the golden fixtures, which the generic-key
  rule otherwise flags. A full-history scan with this configuration finds
  nothing.

- **Published statewide runs use one labelled wrapper,
  `scripts/run_statewide_release_ec2.sh NNN`** (previously
  `run_statewide_015_ec2.sh`). It refuses a checkout missing the published
  methodology or carrying uncommitted code/config, keeps a dated copy of the SPI
  portfolio it would overwrite, and logs with a provenance header.
  `REUSE_PORTFOLIO=1` (in `run_statewide_ec2.sh`) keeps the existing portfolio
  instead of re-pulling SPI, so a methodology-only re-run differs from its
  predecessor in that change alone.
- **Statewide prefetch:** dispatch per LOCA2 cell rather than per facility
  (dev#178); a vectorised multi-point Zarr read (dev#189, dev#190); stall detection by
  cache growth, honest failure reporting and memory-based worker caps (dev#179,
  dev#181, dev#183, dev#195); a cache verifier (dev#234–dev#236); `--scenario` (dev#297) and
  `--resolve-substitutes-only` (dev#215).
- **EC2 runners:** a private-repo bootstrap (dev#176); re-runnable, host-aware
  runners (dev#177); agency-ladder profiles and instance-aware worker capping
  (dev#180); `PORTFOLIO_FILE` (dev#187, dev#198) and `COLD=1` (dev#193, dev#203) validation
  modes; a disk guard that counts cached data (dev#233, dev#265); unbuffered `conda run`
  output (dev#238); artefact archiving before teardown (dev#246); the cutoff-sweep and
  ETo-library runners (dev#271, dev#272, dev#299).
- **CI** cancels superseded runs (dev#270).

### Added
- **April-1 SWE percentile — the first v0.4 diagnostic secondary (dev#161).**
  April-1 snowpack is the conventional California water-supply measure (DWR snow
  surveys, USGS Cooperative Snow Surveys, the CDCR/DSH roadmaps), and it answers
  what the runoff deficit cannot: whether the *timing* store that carries the
  state through the dry season is still there. Per snow-fed modelled basin and
  per GCM, the horizon-median April-1 `SNEQV` is ranked against **that same
  member's** 1953-2014 history, then combined share-weighted across basins.
  - **Combination differs from B2 deliberately.** B2 share-weights a *sum*
    because deficit x share is an additive expected shortfall; a percentile is
    not additive, so this is a share-weighted **mean renormalized over the
    snow-fed basins only**. Without renormalizing, a large snow-free share drags
    the number toward zero and reads as "severely dry" when it means "not
    snowpack-dependent". Read it as the percentile a utility's snow-fed supply
    typically sits at — never a combined probability. The averaging is the
    indicator's weak point and is labelled as such in provenance.
  - **Snow-fed gate at 25 mm.** 70 of the 142 Noah-MP basins have a median
    April-1 SWE of ~0 mm, where a percentile is degenerate — the distribution is
    almost all zeros, ranks collapse onto ties, and the value moves on rounding
    noise. Below the gate a basin is excluded and named in
    `excluded_not_snow_fed`; a utility with no snow-fed basin emits no indicator
    at all, which is more honest than an NA scored against a threshold table.
  - **It does not set the hazard score.** The B2 runoff deficit remains the
    headline; promoting a second indicator to scoring would change what the
    hazard's bands mean and is a decision in its own right.
  - Canonical case (City of Sacramento, 1.0 American River at Folsom, SSP3-7.0):
    ensemble-median percentile **54.1 -> 16.4 -> 6.6** across baseline,
    mid-century and end-century, with 12 of 13 members below the 30th percentile
    at end-century. The runoff deficit stays `low` throughout — the snowpack
    signal is visible exactly where the annual-volume signal is not.
  - Thresholds (>=70th low / 30-70th medium / <30th high) are **screening
    conventions** from proposal 0007, not agency-derived: Block 9 Q9.5 found no
    codified California agency April-1 SWE threshold exists, and the CDCR/DSH
    roadmap crosswalk that would ground them (Q9.7) is a deferred
    document-review task.

### Fixed
- **Cold-cell prefetch no longer livelocks, and the watchdog no longer fails
  every cold fetch it guards (dev#158).** A prefetch over 6 cold cells at
  `--parallelism 3` was observed holding three cores at 100% for **5 h 44 m
  while writing zero cache files**; the same run now finishes normally. Four
  distinct faults, each verified separately:
  - **The fetch watchdog was shorter than the fetch.**
    `CAL_ADAPT_FETCH_TIMEOUT` defaulted to **120 s**, but one ensemble fetch
    opens ~62 per-GCM Zarr stores and measures **365 s** from a home network —
    so every cold cell was guaranteed to raise `TimeoutError`, and a run could
    spend hours recording nothing but timeouts while the cache stayed empty.
    Raised to **900 s** (~2.5x headroom; in-region reads never approach it).
  - **A timeout became a permanent hang.** `fetch_point_via_zarr` fanned out
    under `with ThreadPoolExecutor(...)`, whose `__exit__` calls
    `shutdown(wait=True)` — so when the SIGALRM watchdog fired mid-fetch, the
    `TimeoutError` unwound straight into a join on threads still blocked in S3
    reads. Now shuts down with `wait=False, cancel_futures=True` so the
    exception propagates.
  - **Thread concurrency was set past the point of return.** zarr routes every
    read through one global asyncio loop per process, so extra caller threads
    queue rather than parallelise. Measured on one 62-store fetch: 1 thread
    613.8 s / 14 threads, 4 threads 373.9 s / 39 threads, 12 threads 354.0 s /
    **103 threads** — 12 buys 5% over 4 for 2.6x the threads, and the threads
    carry memory (17.4 GB across three workers). `CAL_ADAPT_ZARR_CONCURRENCY`
    now defaults to **4**, the measured knee.
  - **zarr's own pool was unbounded.** Left unset it builds
    `min(32, cpu_count + 4)` threads per process *on top of* the caller
    threads — the ~45 idle `zarr_pool` threads seen in a wedged worker. Now
    bounded to the caller concurrency (`CAL_ADAPT_ZARR_POOL_WORKERS`).

  `scripts/prefetch_cal_adapt.py` also gains `--stall-timeout` (default 1800 s):
  a wedged worker cannot be cancelled, so on no-progress the pool is killed and
  the run exits non-zero for a supervisor to restart with `--resume`, instead of
  hanging silently. `--diagnose-wedge N` arms workers with `faulthandler` for
  all-thread stack dumps, which is how the above was diagnosed.

### Performance
- **Cal-Adapt Zarr stores open with their consolidated metadata.** Every cadcat
  LOCA2 store publishes `.zmetadata`, but `_load_one` passed
  `consolidated=False`, paying per-array metadata GETs on each of ~62 stores.
  Opening consolidated is ~1.3x faster warm and ~3x cold (2.21 s → 0.73 s per
  store), with an unconsolidated fallback so a future store without it degrades
  in speed rather than failing. Values are unchanged.
- **The static overlay hazards are assessed once per distinct coordinate.**
  `earthquake`, `flooding`, `landslides` and `tsunami` sample a fixed raster or
  polygon at the facility point, but none overrode `memo_key`, so they inherited
  the base default (`None`, memoization disabled) and repeated their lookup for
  every facility — including facilities at byte-identical coordinates. Those are
  the expensive per-point paths: USGS NSHM `designmaps` calls, CGS landslide
  ArcGIS `identify` calls, and point-in-polygon probes against the 401 MB FEMA
  NFHL and 133 MB CGS tsunami geoparquets. They now key on the rounded point
  (**not** the LOCA2 cell — overlay boundaries cut through cells, so a cell key
  would hand one building another's answer). `earthquake` additionally keys on
  the Tier 2 `site_class_asce_7` it site-amplifies from, so two buildings at one
  address with different site classes never share a result. Measured on LA County
  (2,177 facilities, 464 distinct coordinates): 464 `assess()` calls per hazard
  instead of 2,177, every facility still scored, 0 failures. Statewide SPI
  collapses 26,207 facilities to 5,770 distinct points (4.5x).
- **The facility loop can run across processes (`--workers N`, default 1).**
  `assess_portfolio` was serial — `pipeline.py` had no executor, pool or thread,
  and the `PARALLELISM` knob in `run_statewide_ec2.sh` applies to the *prefetch*
  only. A warm 5,506-facility run measured 4.39 s/facility, so the full
  26,207-structure SPI portfolio projects to ~32 h. Workers cannot share the
  per-run memo, so rather than lose it the driver sorts facilities by coordinate
  and dispatches contiguous chunks: same-key facilities stay adjacent and land on
  the same worker, and only key-groups straddling a chunk boundary are scored
  twice. Every outcome carries its original portfolio index, so rows, skips and
  failures return in portfolio order regardless of completion order — serial and
  8-worker runs over LA County produce **byte-identical** summary CSV and GeoJSON.
  A 306-facility warm Cal-Adapt slice goes 17.5 s -> 11.2 s at 6 workers. Note
  the gain is concentrated in full-hazard runs: warm overlay-only work is ~6 ms
  per facility against ~3 s of fixed startup that every worker re-pays, so the
  full LA slice is 16.7 s serial vs 16.5 s at 8 workers. Peak RSS scales with
  worker count.
- **Ensemble Zarr fetches read the per-GCM stores concurrently.** A cold-cell
  `direct_s3` fetch opens one Zarr store per GCM member (~62-70) and previously
  read them **sequentially**, so a single cold fetch took ~14 min (70 x ~12 s) —
  the dominant cost of a cold-cache run (the network itself is fast: a direct
  request to the Cal-Adapt bucket returns in ~150 ms; the cost is the *volume* of
  70 stores x multi-decade daily data, not bandwidth). The per-GCM reads now run
  on a bounded `ThreadPoolExecutor` (`CAL_ADAPT_ZARR_CONCURRENCY`, default 12),
  overlapping the S3 latency and cutting a cold fetch ~2x (842 s -> ~400 s).
  `ThreadPoolExecutor.map` preserves store order, so the concatenated result is
  byte-identical to the sequential path (40 zarr tests green). A warm cache hit
  never reaches this path.

### Fixed
- **Cal-Adapt fetches no longer hang a run indefinitely.** A cold-cell live S3
  read can wedge at 0% CPU forever (the read never completes — the same failure
  the weather-library Step-8 guard addresses), which stalled full-portfolio
  assessments and prefetch runs. `CalAdaptSource.fetch_point` now wraps the live
  read in a wall-clock SIGALRM watchdog (default 120 s, `fetch_timeout_s=` /
  `CAL_ADAPT_FETCH_TIMEOUT` env; 0 disables): on expiry it raises `TimeoutError`
  so the pipeline's per-hazard try/except records a failure and moves on, and the
  prefetch worker skips to the next cell, instead of hanging the whole job. A
  cache HIT never fetches, so warm cells are unaffected. `scripts/prewarm_watchdog.sh`
  adds a process-level backstop (stall-detect → resume) for the same failure.

### Performance
- **Hazard assessors are instantiated once per run, not once per facility.** The
  pipeline built a fresh assessor inside the per-facility loop, so at portfolio
  scale it constructed each hazard ~26k times — and `WaterSupplyDroughtHazard.__init__`
  loads and glob-merges the `config/water_supply_sources*.yaml` tiers (a
  ~22k-line parse of the eAR small-system file) on every construction. A
  full-state default run therefore spent the overwhelming majority of its time
  **re-parsing that YAML tens of thousands of times** (a cProfile showed
  `yaml.compose_node` at 566 s cumulative for 250 facilities; 2.3 **billion**
  function calls). Assessors are facility-agnostic (the facility is an `assess()`
  argument) and share their source caches, so the pipeline now builds each once
  before the facility loop. Measured on a 250-facility profile: **691 s → 80 s
  (~9×, 2.3B → 73M calls)**; extrapolated to the 26,207-structure statewide run,
  **~20 h → ~2 h**. No behavior change (identical results; full suite green).
- **Offline facility→polygon resolution is spatial-index accelerated.** The SABL,
  DWR i07, and SGMA offline adapters resolved a facility with a **linear
  `gdf[gdf.contains(point)]` scan** and — worse — a nearest-fallback that
  **reprojected every polygon to EPSG:3310 on each call** (`gdf.to_crs(3310)` over
  ~4,985 SABL polygons per miss). New `data_sources/_spatial.py` helpers prune
  with the GeoDataFrame's R-tree (`sindex`) first: point-in-polygon is ~4× faster,
  and the nearest fallback goes from **65 ms → 0.02 ms per lookup (~3,300×)** — at
  a 26k-facility statewide run that is ~29 min → ~1 s for the SABL misses alone
  (the `to_crs` reprojection was also numpy-heavy, a real slice of a full-state
  run's cost). Results are identical to the linear scan; the nearest fallback now
  uses the frame's CRS (immaterial for a reduced-confidence "closest polygon"
  flag).

### Added
- **Water-supply drought is now a default LEED workbook row (v0.3 release,
  dev#98).** `water_supply_drought` flips to `ca_material: true` in
  `config/hazards.yaml` — both preconditions (offline caches + Block-9
  thresholds) have landed, closing the v0.3 tracking umbrella. To keep the flip
  safe, the pipeline gains an **offline-readiness skip-guard**: a new
  `DataSource.is_offline_ready()` (overridden by the SABL and Noah-MP adapters to
  report whether their cache is built) lets a **default** run drop a hazard whose
  required caches are absent — recorded in `PortfolioAssessment.skipped_hazards`
  with a "run the prefetch script" reason — instead of attempting slow live calls
  per facility. An explicit `--hazard water_supply_drought` run is never gated
  this way. Only water-supply is affected (it is the only hazard whose required
  sources are cache-gated).
- **Water-supply drought — groundwater corroboration wired into the hazard
  (R8 dev#105).** The `_groundwater_block` now applies `dwr_sgma.corroborated_band`,
  so the observed-decline + InSAR-subsidence signals actually escalate the
  groundwater band in the output (either signal raises it one step, `high`
  ceiling, never lowers). The per-source provenance carries the pre-corroboration
  band, the escalation flag, and the raw decline/subsidence values, and the block
  surfaces `gw_corroboration_escalated`. Degrades cleanly to the raw SGMA band
  when the corroboration caches are absent. Completes R8 dev#105.
- **Water-supply drought — groundwater corroboration layer (observed decline +
  InSAR subsidence), data layer (R8 dev#105).** The SGMA priority band is a
  management designation; the `dwr_sgma` adapter now carries two independent
  Pattern-C observed-evidence signals that corroborate it — `gw_level_trend`
  (multi-year slope of measured groundwater elevation, CNRA CKAN, wells
  spatially assigned to their B118 basin) and `subsidence_for_basin` (DWR InSAR
  vertical-displacement rate). `corroborated_band` escalates the band by one step
  when **either** crosses a screening threshold (`high` ceiling) and **never
  lowers** it; both signals are surfaced in provenance and degrade to `None`
  offline (the SGMA band still scores). Built by `scripts/prefetch_dwr_gw_levels.py`
  and `scripts/prefetch_dwr_insar.py` (offline caches under `data/interim/`,
  gitignored). Escalation thresholds (decline ≥ 2 ft/yr; subsidence ≥ ~0.1 ft/yr)
  are provisional screening conventions. The hazard wiring that applies the
  escalation to the groundwater block lands in a follow-up.
- **Water-supply drought — imported-water context pointers (R9 dev#106).** The B2
  rule surfaces imported/unmodellable supply (Colorado / SWP / CVP) as an
  `unassessed_fraction`; import-heavy Southern-California utilities therefore read
  *lower* than their true risk. Each **named** import now carries an `import_context`
  pointer in provenance so a reviewer sees the delivering system's state behind the
  caveat — current reservoir storage + percent-of-capacity via CDEC for the SWP
  (Lake Oroville) and CVP (Shasta Lake) keystone reservoirs, and a labelled pointer
  for the Colorado River (federal Lower-Colorado operations; no reliable automated
  feed, so no fabricated number). It is **context metadata, never folded into the
  B2 sum**, mapped in `config/import_context.yaml`, and degrades to a labelled
  pointer when CDEC is unreachable. Completes R9's context half (the CalSim delivery
  projection stays out of scope).
- **Water-supply drought — KGE model-skill bands moved to config, four-way
  (R10 dev#125).** The KGE band ladder was the last scoring convention still
  hardcoded in the hazard. Its edges now live in `config/thresholds.yaml`
  (`water_supply_drought.kge_bands`), each annotated with its citation, and the
  old three-way split (`good`/`marginal`/`poor`) becomes the four-way
  `good` (≥0.5) / `marginal` (0.3–0.5) / `weak` (−0.41–0.3) / `poor` (<−0.41),
  the only published western-US Noah-MP/VIC edges (Su et al. 2024; Block 9 found
  no CA agency cutoff exists, Q9.2). The band remains a **display annotation,
  never a scoring gate** — no KGE value excludes a basin — and `non_calibrated`
  basins are retained with a flag, never suppressed (`non_calibrated_policy:
  retain_with_flag`, Q9.3). Output gains `kge_band_basis` + `attribution_caveats`
  (the Molin et al. 2023 ~17–38% degradation figure) so a result is
  self-describing after the edges are next revised.
- **Water-supply drought — DWR i07 sub-SABL fallback wired into the hazard.**
  When SABL cannot place a facility (small mutual, mobile-home park,
  unincorporated system below SABL coverage), `_resolve_with_reason` now falls
  through to the DWR i07 small-water-systems layer before degrading to "no match"
  (precedence **SABL verified > i07 > nearest**). An i07 match is surfaced with
  `sabl_matched_by="i07"` and `sabl_verified=False` so the reduced-confidence
  fallback tier is visible in provenance. The fallback is optional — the hazard
  degrades cleanly when the i07 source is unavailable. Completes A4 (dev#111);
  unblocks the small-system half of R7 (dev#97).
- **Water-supply drought — DWR i07 small-water-systems adapter (sub-SABL
  fallback).** New `DwrSmallSystemsSource` (`@register("dwr_small_systems")`), a
  structural clone of the SABL adapter for the small public water systems (≤3,000
  connections) that sit below SABL's verified-boundary coverage. `find_small_system(lat, lon)`
  point-in-polygon against the DWR i07 layer (4,993 systems, each carrying `PWSID`
  directly), offline-first GeoParquet + live ArcGIS REST, built by
  `scripts/prefetch_dwr_small_systems.py`. Unlike SABL, i07 polygons overlap, so
  an overlap is disambiguated deterministically — the smallest-area (most specific)
  system wins, tie-broken by PWSID. This is the adapter half of the SABL-miss
  fallback (precedence SABL verified > i07 > nearest); the hazard wiring lands
  separately.
- **Water-supply drought — future-recharge proxy for groundwater.** Groundwater
  utilities previously carried only the *current* SGMA sustainability band (no
  future groundwater-level projection exists). The hazard now also surfaces a
  `future_recharge_band` — the ensemble-median change in **LOCA2 precipitation** at
  the utility's SABL service-area centroid (service-life horizon vs 1961-1990
  baseline; drier future → higher band) — the future analog of the surface runoff
  deficit, reported **alongside, never blended with**, the SGMA band. Uses the
  existing `cal_adapt` source and degrades to `NA` when LOCA2 is unreachable (so
  groundwater-primary still scores on the SGMA band offline). It is a
  precipitation-based **screening** proxy; a warming-driven P−PET (aridity)
  refinement is the documented next increment. Surfaced in the GeoJSON /
  extraction; provisional band cutoffs are screening conventions.
- **Water-supply drought — eAR small-system batch promoted (2,358 systems, a
  separate tier).** Sweeping the 4,467 non-UWMP small systems (SABL − UWMP) through
  the eAR found them **80% groundwater-dominant**; B118 enrichment resolved 2,451 to
  a real basin, and 2,358 groundwater-plurality systems are promoted via
  `scripts/sweep_small_systems.py` + the existing enrich/promote scripts. They land
  in a **separate, lower-confidence file** `config/water_supply_sources_small_systems.yaml`
  (eAR-derived, not UWMP), which `WaterSupplySources` merges into the primary config
  (hand-curated / UWMP entries win on any conflict). Config grows 283 → **2,641**
  scoreable systems — the sub-UWMP tail (mobile-home parks, schools, small domestic
  systems) now scores on its groundwater SGMA band. Surface small systems (no gage),
  purchased (no eAR seller detail), and unresolved-B118 systems stay honest
  `unassessed` gaps.
- **Water-supply drought — SWRCB eAR bulk offline cache (small-system expansion,
  Part A).** `SwrcbEarSource.source_mix` now reads a bulk per-year parquet cache
  (offline-first) instead of a per-PWSID CKAN call — the only viable path over the
  ~4,467 non-UWMP small systems the eAR expansion targets (a per-PWSID query would
  be ~22k live calls). `scripts/prefetch_swrcb_ear.py` pulls each year's
  produced-water resource wholesale (paginated, retry) to
  `data/interim/swrcb_ear/{year}.parquet` (gitignored). No change to the derivation
  logic — `derive_shares` / `resolve_shares` already fall back to the eAR.
- **Water-supply drought — surface batch promoted into the operative config (49
  utilities).** The surface crosswalk (proposal 0009 Phases 0–3) had updated
  `water_supply_curated_basins.yaml` but the surface-plurality utilities were never
  promoted into `config/water_supply_sources.yaml` — so they resolved a PWSID but
  reported "unmapped" and never scored (surfaced by a portfolio stress test:
  buildings served by Tuolumne UD / SLO / Yuba City were mapped but not scoring). Adds a
  `--select surface_primary` mode to `scripts/promote_water_supply_batch.py`
  (surface-B2 plurality guard, the analog of `groundwater_primary`) and promotes
  the **49 surface-plurality utilities** (SFPUC Peninsula→TLG, Tuolumne UD→NML,
  Amador→MKM, Yuba City→ORO, SLO→Salinas, …). Config grows to 283 PWSIDs and now
  scores both the groundwater and surface axes.
- **Water-supply drought — SWRCB SABL offline cache.** `scripts/prefetch_swrcb_sabl.py`
  downloads all ~4,985 SABL service-area polygons to the adapter's offline
  GeoParquet path, so facility→PWSID resolution is deterministic and never touches
  the live SABL endpoint — which is slow and intermittently *hangs* (a UC stress
  re-run stalled 30 min at 0 CPU on a live SABL socket). The SABL analog of the
  DWR SGMA cache; paginated `f=json` with esri-rings→shapely conversion (holes
  honoured), geometry simplified to ~11 m, retry/failover for the flaky service.
  With the Noah-MP, SGMA, and SABL caches built, a water-supply run touches no
  live endpoint.
- **Water-supply drought — surface crosswalk Phase 3 (coverage accounting).**
  Closes proposal 0009 with an honest statewide accounting: after Phases 0–2, 51
  UWMP utilities score on surface B2 (from 3), plus the 231-utility
  groundwater-primary batch. The remaining unmapped supply is documented as
  **structural gaps, not a backlog**: unnamed "wholesale" (~69 utilities — the UWMP
  named no seller), PG&E multi-watershed hydro (~14 — a retailer, not a basin),
  coverage-gap rivers with no Noah-MP gage (Russian, Putah/Berryessa, coastal,
  upper Klamath, Bear River), and the small-system long tail. Every unmapped source
  stays a visible `unassessed` fraction with a stated reason — never a fabricated
  gage match.
- **Water-supply drought — surface crosswalk Phase 2 (surface-direct utilities → GageID).**
  Maps 34 surface-plurality utilities (across ~13 districts) to their Noah-MP
  reservoir in `water_supply_curated_basins.yaml`: Georgetown Divide / Folsom →
  FOL, West Sacramento → SHA, Yuba City → ORO, Nevada ID → YRS (Yuba), Amador →
  MKM (upper Mokelumne, above Pardee), Tuolumne Utilities District → NML
  (S. Fork *Stanislaus*, not Tuolumne despite the canal name), Calaveras County WD
  → NML, SLO → the Salinas gage. Coverage gaps (Russian River — Cloverdale /
  Healdsburg; Putah/Berryessa — Fairfield; coastal San Lorenzo — Santa Cruz; upper
  Klamath — Yreka) stay unassessed, never forced. Statewide sweep: utilities with
  `modelled_fraction ≥ 0.50` rise **17 → 51**.
- **Water-supply drought — surface crosswalk Phase 1 (named wholesalers → GageID).**
  Adds the high-confidence surface wholesalers to `water_supply_curated_basins.yaml`:
  SFPUC / SFPUC RWS → TLG (the bare "SFPUC" detail was previously unmatched — 8
  retail customers), Modesto/Turlock ID ("Purchases from MID") → TLG (Tuolumne),
  Placer CWA / PCWA → FOL (American). Two more MWD members (Central Basin MWD,
  Calleguas) reclassify to `import`. Coverage gaps documented (Sonoma CWA / Russian
  River, Solano Project / Putah Creek — no Noah-MP gage → stay unassessed, never
  forced). Statewide sweep: utilities with `modelled_fraction ≥ 0.50` rise from
  **3 → 17** (plus 13 more partial) — the surface cascade the crosswalk unlocks.
- **Water-supply drought — surface-crosswalk proposal 0009 + Phase 0.** Publishes
  `docs/proposals/0009-surface-source-crosswalk.md` (the plan to make
  surface-plurality utilities score via B2 by mapping surface-source / wholesale
  names → Noah-MP GageIDs) and lands its fast Phase 0: (a) a **GageID → river /
  reservoir reference** for all 142 basins (`config/noah_mp_gage_reference.yaml`;
  39 named reservoirs decoded + 103 USGS station names fetched via
  `scripts/build_noah_mp_gage_reference.py`), and (b) **import reclassification** —
  MWD member agencies / SWP contractors that resell imported water (San Diego CWA,
  AVEK, MWD of Orange County, Three Valleys) now classify as `import` rather than
  unresolved wholesale (more correct; removes them from the surface backlog).
- **Water-supply drought — DWR SGMA offline cache (deterministic groundwater
  scoring).** `scripts/prefetch_dwr_sgma.py` downloads the full joined i08 B118 +
  SGMA-2019 prioritization layer (515 basins with geometry + priority) to the
  adapter's offline GeoParquet path. Groundwater-primary scoring previously
  queried the live DWR endpoint per basin at runtime; because that endpoint is
  slow and intermittently times out, facilities silently degraded to "gw basin
  unresolved" whenever DWR was down (a UC stress run lost ~470 facilities this
  way). With the cache, `DwrSgmaSource` resolves basins offline — reproducible and
  endpoint-independent (paginated download with retry/backoff for the flaky
  service).
- **Water-supply drought — statewide groundwater-primary batch promoted (231
  utilities).** `config/water_supply_sources.yaml` grows from the 3 hand-curated
  pilots to 234 entries: the 231 UWMP utilities that are groundwater-plurality
  with a resolved DWR B118 basin now score via the groundwater-primary path
  (91 high / 117 medium / 23 low after adjudicated escalation). Entries are
  auto-derived (UWMP 2020 supply composition + SGMA B118), flagged provisional
  (R3 dev#93) via a per-entry caveat, and appended by
  `scripts/promote_water_supply_batch.py` (which normalizes derivation kinds to
  the loader's {surface, groundwater, import} and pins share sums to 1.0). The
  hand-curated pilots are never overwritten.
- **Water-supply drought — adjudicated-basin band escalation.** DWR's SGMA 2019
  prioritization assigns adjudicated groundwater basins (Water Code 10720.8) a
  "Very Low" priority *because they are SGMA-exempt*, not because overdraft risk
  is low — adjudication follows historical overdraft. The SGMA adapter now floors
  an adjudicated basin's band at `medium` (never `high` — active court management
  caps it), from a curated `config/adjudicated_basins.yaml` (25 confidently-numbered
  B118 subbasins from Water Code 10720.8 + DWR Bulletin 118; 4 un-numbered areas
  documented but not escalated). Across the 231-utility groundwater-primary batch,
  72 basins are adjudicated, correcting 70 utilities from an understated `low` to
  `medium`.
- **Water-supply drought — groundwater-primary plurality guard.** The
  groundwater-primary headline now applies only when groundwater is the *largest*
  single supply component. A utility with no modelled surface but dominated by
  unmodelled surface / wholesale / imports (e.g. 27% groundwater, 61% unclassified)
  degrades with an under-assessment reason instead of showing a confident
  groundwater band that would overstate coverage in the LEED grid. This aligns
  groundwater-primary with the groundwater-dominant utility class (a statewide
  enrichment found 231 such utilities with a resolved B118 basin).
- **Water-supply drought — groundwater-primary output row (R8 follow-up).** A
  utility with no modelled surface basin but a groundwater source is now scored on
  its DWR SGMA sustainability band as the **headline** (a Pattern-B categorical
  signal) instead of being reported "not assessed". The hazard's Current /
  Service-Life score is the band, the B2 surface columns read `NA`, and the
  extraction carries `primary_signal: groundwater`; the two indicators are
  mutually exclusive as the headline and never blended (Q9.6). This is the
  source-appropriate signal for the ~half of California's 519 UWMP utilities that
  a statewide resolver sweep found to be groundwater-dominant. `memo_key` now
  covers groundwater-primary utilities so they memoize per-PWSID too. (Requires
  the mapping's groundwater source to carry a real B118 basin number; a generic
  label degrades cleanly.)
- **Water-supply drought — SABL centroid + statewide B118 enrichment.**
  `SwrcbSablSource.centroid_for(pwsid)` returns an interior point of a utility's
  service area (by PWSID identity, `representative_point` so it stays inside a
  concave/multipart polygon) — the memo-safe way to resolve a groundwater-
  dependent utility's DWR B118 basin. `scripts/enrich_groundwater_basins.py` uses
  it to fill real B118 basin numbers into a draft's generic `groundwater` sources
  (centroid → SGMA `basin_at`), so groundwater-primary scoring activates; a source
  whose centroid falls outside all B118 basins is left generic and reported rather
  than invented. This is the enrichment step that precedes promoting groundwater
  utilities from the statewide draft into the config in reviewed batches.
- **Water-supply drought — usage runbook + groundwater surfaced in outputs.** A
  new [`docs/runbook/water_supply_drought.md`](docs/runbook/water_supply_drought.md)
  how-to covers prerequisites (the ~59 GB Noah-MP basin prefetch; live SABL/SGMA),
  the opt-in `--hazard water_supply_drought` command, reading the Water Supply
  sheet / CSV / GeoJSON, and the one-agency coverage-map pilot loop that drives
  the R3 utility-mapping backlog. The README hazards table and the methods memo
  now point to it. The parallel groundwater band (from R8, previously only in the
  raw provenance / GeoJSON metadata) is now surfaced as first-class
  `groundwater_fraction` / `groundwater_band` / `groundwater_basins` columns in
  the Water Supply workbook sheet and CSV, reported alongside — never folded into
  — the B2 headline (Q9.6). Two gaps a full-CDCR coverage pilot (3,739 facilities)
  surfaced are also fixed: a new `--water-supply-csv` CLI flag (the
  source-attribution table was previously unreachable from the CLI —
  `--summary-csv` is the generic per-hazard summary), and the resolved `PWSID` is
  now surfaced as a structured field on not-assessed rows (it drives the R3
  coverage-map worklist, so it must be machine-readable, not only in prose).
- **Water-supply drought — groundwater as a parallel SGMA signal (R8 dev#105).**
  The DWR SGMA basin-prioritization adapter (already built) is now wired into the
  `water_supply_drought` hazard. A supply source flagged `kind: groundwater` in
  `water_supply_sources.yaml` is resolved to its DWR Bulletin 118 sustainability
  band by **B118 basin number** — a utility-scoped, memoization-safe lookup
  (`DwrSgmaSource.priority_for_basin`), not a facility-coordinate lookup that
  would leak one facility's location across a shared PWSID. The band is surfaced
  as a separate `groundwater_fraction` / `groundwater_band` (worst-of across the
  utility's groundwater sources) / `groundwater_sources` provenance block and is
  **deliberately never folded into the B2 runoff-deficit headline** — aquifer
  storage is structurally distinct from surface runoff (calibration memo Q9.6).
  The mapping loader gains a three-way `kind` (`surface` / `groundwater` /
  `import`), so groundwater is excluded from *both* the modelled B2 sum and the
  `unassessed_fraction`; the three fractions partition total supply. Backward
  compatible: sources without a `kind` default to `surface` (modelled) or
  `import`. A groundwater-primary output row for utilities with no modelled
  surface basin remains the next R8 increment.
- **Water-supply drought — Block 9 calibration verdicts + surgical amendments
  (`water_supply_drought_calibration.md`; R3-R6/R8).** The Block 9 Elicit
  literature review returned a striking result: no California agency has
  codified SWE/runoff drought thresholds, no published KGE cutoff defines
  'acceptable' skill, and no methodology validates the B2 multi-source rule — so
  the provisional choices are **confirmed as defensible screening conventions**
  with a re-stated basis rather than replaced. Amendments landed: the KGE band is
  now documented as descriptive skill context (not an accept/reject gate;
  `marginal` basins carry signal — Q9.2); the B2 caveat records its
  basin-independence simplification (Q9.1); a `sierra_high_bias_gauges`
  provenance flag marks the documented SHA/ORO ~40%-high-bias reservoir gauges as
  an annotation, not a numeric correction (Q9.4); and `thresholds.yaml` re-states
  the runoff cutoffs (values unchanged) as screening conventions. The groundwater
  (R8) and imported-water deferrals are re-characterised as structural coverage
  gaps (Q9.6). No threshold values move; the design memo cross-links the new
  calibration companion.
- **Water-supply drought — output surfacing (proposal 0008 sub-sprint B2).** The
  `water_supply_drought` result now renders as a distinct signal alongside the
  local SPEI-12 `drought` hazard (they are separate rows keyed by `hazard_id` and
  never blended): a new **Water Supply** workbook sheet + a `to_water_supply_csv`
  export + a `water_supply` GeoJSON property block, each tying the facility to its
  source — PWSID / utility / modelled basins + shares, the B2 total-supply score +
  bracket, the **B1 conditional companion**, the `unassessed_fraction` with named
  imports (Colorado/SWP), KGE band, and caveat. Facilities whose supply can't be
  assessed appear with the reason so coverage gaps stay visible. Shared extractor
  `scoring/leed_v5.py::extract_water_supply`; nothing here feeds LEED columns 5-7.

- **Water-supply drought — source-attributed drought hazard (v0.3 skeleton;
  `water_supply_drought.md`, proposal 0007, tracking dev#98).** SPEI-12 scores
  drought at the facility coordinate, which for most California facilities is not
  where their water comes from (SF → Hetch Hetchy; LA → Owens Valley + imports;
  Sacramento → American River) — the coastal SPEI-12 blind spot the prototype-8
  Sacramento case exposed. A new parallel `water_supply_drought` hazard scores
  drought at the facility's **water source**, alongside the unchanged SPEI-12.
  Chain: facility → PWSID (new `SwrcbSablSource`, SWRCB SABL service-area
  point-in-polygon) → source basins + allocation shares (curated,
  UWMP-calibrated `config/water_supply_sources.yaml`) → basin runoff (new
  `NoahMpBasinsSource`, Cal-Adapt CEC 3 km Noah-MP/VIC basin hydrology, 142
  gauges, per-basin KGE). The indicator is the annual runoff deficit vs the
  1961-1990 baseline, combined across a utility's modelled basins by the
  **expected-impact "B2"** rule — `Σ(share × deficit)` over modelled basins with
  **raw** shares (not renormalized), so the score is a fraction of *total* supply
  and a lower bound on true risk; imported/unmodellable supply (Colorado, SWP) is
  surfaced as an explicit `unassessed_fraction`, not folded in as zero.
  Per-basin sub-scores, share-weighted KGE band, SABL verification, and the
  source-mix caveat ride in provenance. 17/50/83 (+ 5/95) per
  `ensemble_handling.md`; `memo_key` collapses same-utility facilities to one
  assess; degrades gracefully (NA + reason) on no-SABL-match / unmapped PWSID /
  all-imported supply. Thresholds provisional pending Block 9 (dev#94) and live in
  `config/thresholds.yaml`. `ca_material: false` during the skeleton — reachable
  by explicit request, kept out of default runs until the offline caches
  (`scripts/prefetch_noah_mp_basins.py`) and Block-9 thresholds land at the v0.3
  release. SWE-percentile + soil-moisture indicators, full PWS coverage (dev#93),
  and the B2/threshold validation (dev#94/dev#95) are the thicken phase.
- **Wildfire — compound fire-weather-day indicator (Pattern-A climate;
  `wildfire_methodology.md` Commitment 1).** Wildfire was FHSZ + multi-ring only
  — deterministic and horizon-invariant, with no forward-looking climate signal.
  It now also computes `compound_fire_weather_days`: the mean annual count of
  days on which **≥3 of 4** fire-weather variables concurrently exceed their
  **location-specific baseline percentile** — `tasmax` > p85, vapour-pressure
  deficit (from `tasmax` + relative humidity) > p85, 10 m wind > p85, and a
  fuel-dryness flag (30-day antecedent precipitation < baseline p15). This is the
  committed *concurrent-exceedance* design (single-variable thresholds are
  deliberately not used); thresholds self-calibrate per cell from the 1961–1990
  baseline, each GCM member's count is computed independently, and the 17/50/83
  (+ 5/95 overlay) bracket is reported per `ensemble_handling.md`. The
  per-percentile compound category is combined **worst-of** with the
  deterministic FHSZ + multi-ring layers, making wildfire a **hybrid** whose
  climate signal *projects* over horizons while its at-point layers stay static
  (so `current→service_life` now moves for wildfire). All parameters live in the
  calibratable `config/thresholds.yaml::wildfire.compound_fire_weather_days`;
  new primitives `vapor_pressure_deficit` + `annual_concurrent_exceedance_days`
  in `hazards/_climate_utils.py`. When Cal-Adapt data is unavailable the hazard
  falls back to the deterministic FHSZ-only result (never hard-fails). Site
  screening's static-vs-projecting detection (`analytics/site_screening.py`) now
  treats a hazard as projecting when **any** indicator projects, so the hybrid
  displays correctly. `hectares_burned` remains deferred (no Cal-Adapt fire-area
  variable yet).

- **Earthquake — NEHRP site-class amplification of PGA (v0.2 Tier 2
  hazard-integration track).** The USGS NSHM design PGA (`pgam`) is reported at
  the reference site class Vs30 = 760 m/s (NEHRP B/C boundary), so it
  *under-screens* a facility on softer soil — the known deep-basin LA / Bay /
  San Fernando gap. When a Tier 2 record supplies `building.site_class_asce_7`,
  `EarthquakeHazard.assess` now multiplies the BC-reference PGA by the ASCE 7
  site coefficient **F_PGA** before classifying (softer soil D/E raises the PGA
  and can raise the category; harder rock A/B de-amplifies). Site class **F**
  (special soils) requires a site-specific study and is flagged for Class 2, not
  amplified. Factors live in the calibratable
  `config/nehrp_site_amplification.yaml` (ASCE 7-16 Table 11.8-1, cited).
  Detail-driven only: with no Tier 2 record the BC-reference value passes through
  unchanged (v0.1 behaviour); each per-horizon `source_metadata` records a
  `site_class_amplification` block (`site_class`, `F_PGA`, `pga_bc_g`,
  `pga_site_g`, datum, source). Refines the **Class-1 shaking score only** —
  never LEED columns 5-7 (detail-driven per `docs/methods/tier2_leed_columns.md`),
  locked by a guardrail test. Methodology in
  `docs/methods/earthquake_indicator_choice.md`.

- **Tier 2 Section 11 — HAZUS flood-inventory schema + enrichment (issue dev#86).**
  An optional, additive `HazusFloodInventory` block (attr `hazus_flood`) on
  `FacilityDetail` carrying the six FEMA HAZUS Flood structural fields a
  depth-based flood-loss stage needs — HAZUS occupancy class, stories,
  foundation type, first-floor height above grade, and structure/content
  replacement values — each `FieldMetadata`-wrapped and nullable, exactly like
  sections 1-10 (a record with no Section-11 fields behaves identically to
  today). Two new enums cite the HAZUS Flood Technical Manual vocabularies
  (`HazusOccupancyClass`, `HazusFoundationType`), kept distinct from the seismic
  `FoundationType` and the NAVD88 `finish_floor_elevation` because HAZUS flood
  semantics differ. `cal_resilience.portfolio.hazus_enrichment.derive_hazus_inventory`
  fills each field from Tier 1 + documented defaults (mirroring
  `enrich_from_spi` / `Tier2Inferencer`): occupancy from `property_type`, stories
  from `building.stories_above_grade` else `2`, foundation `slab`, first-floor
  height `1.0` ft, structure value from `building_gross_sf × $/sf by occupancy`,
  contents from a HAZUS ratio — every defaulted field stamped `confidence=low`
  with a `"Default: …"` source so it renders distinct from a sourced value, and
  real Tier 2 values passed through with their own provenance. All mappings /
  unit costs / ratios live in `config/hazus_flood_defaults.yaml`
  (`calibratable: true`). **Section 11 is never read by any hazard and never
  drives LEED columns 5-7** (detail-driven per `docs/methods/tier2_leed_columns.md`)
  — locked by a guardrail test. This is Tier 2 *input* schema only; the HAZUS
  flood-loss consequence engine itself is a separate prototype outside the
  framework. Docs: `docs/data_sources.md`, `docs/architecture/tier_2_schema.md`.

- **Tier 2 finished-floor elevation refines the sea-level-rise exposure score
  (v0.2 Tier 2 hazard-integration track).** When a `FacilityDetail` supplies
  `flood.finish_floor_elevation_navd88_feet`, `SeaLevelRiseHazard` uses that
  finished-floor elevation as the exposure datum in place of bare ground
  elevation — building flood/SLR exposure depends on the finished-floor height,
  not the ground. Detail-driven only (per `docs/methods/tier2_leed_columns.md`):
  it applies only when the number is present, can only refine (a raised finished
  floor makes a building *less* exposed; a low one keeps/creates exposure), does
  not touch the coastal-connectivity gate, and never guesses a value from
  property type. Each per-horizon `source_metadata` records an `elevation_datum`
  provenance key (`finish_floor_navd88_ft (Tier 2)` vs `ground_dem_or_epqs_ft`)
  plus the finish-floor value and its `FieldMetadata` source. This refines the
  Class-1 SLR hazard score itself and is distinct from the generic LEED
  columns 5-7 derivation. Logic in
  `cal_resilience/hazards/sea_level_rise.py` (`_exposure_datum`); background in
  `docs/hazards/sea_level_rise.md`.
- **`scripts/build_portfolio_dem.py` — portfolio DEM builder for the
  `CAL_RESILIENCE_DEM_PATH` workflow.** Completes the local-DEM path: acquires a
  USGS 3DEP elevation GeoTIFF mosaic covering a portfolio's coastal facilities
  so sea-level-rise assessment runs from local elevation with no per-point EPQS
  web calls. Resolves the portfolio through the shared resolver (same
  `--portfolio spi --agency NAME` / `--portfolio <file>` values as `assess`),
  keeps only facilities in the `CA_TIDAL_COUNTIES` coastal-connectivity set,
  fetches **one GeoTIFF tile per county** (each county's facility bbox plus a
  ~0.02° buffer) from the 3DEP ImageServer `exportImage` endpoint at ~1
  arc-second (30 m, `--resolution-arcsec`) capped at `--max-px` pixels per side,
  and mosaics the tiles into a sparse `.vrt` via `gdalbuildvrt` (default
  `data/interim/dem/portfolio_dem.vrt`). Elevation stays in metres (3DEP
  default); `OpcSlrSource` converts to feet. Prints the exact
  `CAL_RESILIENCE_DEM_PATH=<vrt>` line to export. See
  `docs/data_sources.md` § "Building a local portfolio DEM".
- **California county choropleth — `analyze county-map` (proposal 0006
  capability 4).** A new `analyze` subcommand maps one hazard's exposure across
  California counties: it assesses the scoped portfolio (same
  `resolve_default_scope` → `resolve_portfolio` → `Pipeline.assess_portfolio`
  path as `agency-dashboard`), reuses `spi_summary.distribution(by="county")`,
  joins the counties to US Census Cartographic Boundary polygons (fetched once
  and cached under `data/interim/`, gitignored), and shades each county by the
  **percent of its facilities scoring `high`** on the chosen `--hazard`. One
  hazard per map, never a composite — `--hazard` is required and no county is
  ever assigned a blended cross-hazard score ("Cross-hazard
  consistency"). Output format follows the suffix: `.png` renders a matplotlib
  choropleth, `.geojson` writes a `FeatureCollection` (one feature per matched
  county, tagged with `pct_high` / `n_high` / `n_facilities`) consumable by any
  GIS/web map. County names are normalized (case/`" County"` suffix/whitespace)
  before joining; unmatched counties are logged and reported, not dropped. The
  geopandas/matplotlib dependency and the boundary fetch stay lazy — off the
  core analytics import path. Logic in
  `cal_resilience/analytics/county_map.py`; methodology in
  `docs/methods/portfolio_analytics.md` ("County choropleth").
- **`CAL_RESILIENCE_DEM_PATH` — configurable local DEM for sea-level-rise
  elevation.** `OpcSlrSource` samples ground elevation from a local GeoTIFF at
  `dem_path`, falling back to the USGS EPQS web API (one HTTPS GET per building)
  only when no DEM is present. That per-point fetch is unreliable at
  portfolio/whole-campus scale (SSL handshake timeouts on hundreds of buildings),
  so the DEM path is now **env-configurable**: `OpcSlrSource` honors the
  `CAL_RESILIENCE_DEM_PATH` environment variable (precedence: explicit
  `dem_path=` argument > env var > the `data/interim/dem/portfolio_dem.tif`
  default), mirroring `CAL_RESILIENCE_DETAILS_DIR`. An explicit `dem_path=None`
  still forces the EPQS fallback. Point it at a 3DEP GeoTIFF (or a `gdalbuildvrt`
  mosaic of per-area tiles) to run SLR from local elevation with no network
  calls. Resolution logic in `cal_resilience/data_sources/opc_slr.py`
  (`_resolve_dem_path`).

- **SPI → Tier 2 record enrichment (proposal 0006 capability 3, bounded slice;
  issue dev#77).** `assess --enrich-from-spi` fills the two Section-1 Tier 2 record
  fields — `year_built` and `gross_floor_area_sf` (both newly added to
  `BuildingCharacterization`) — from each facility's Tier 1 record (SPI
  `Yr_Built` / `Qty_of_Unit`), each with a `FieldMetadata` provenance badge
  (`source` naming SPI, `confidence = medium`). Per the 2026-07 methodology
  decision (issue dev#77): **agency-record values are acceptable to write, but
  property type is never used to infer values that drive LEED columns 5-7**,
  which stay detail-driven from Tier 2 sections 2-10. The enrichment writes
  **only Section 1**, so a facility enriched from SPI alone still emits the
  `requires_site_assessment` placeholder for columns 5-7 — locked by a
  regression guardrail test. Explicit Tier 2 records (via `--template` /
  `details_dir`) always win; the flag defaults off, so the ordinary output is
  unchanged. Enrichment logic in `cal_resilience/portfolio/tier2_enrichment.py`.
- **Portfolio analytics — per-hazard exposure roll-ups (proposal 0006
  capability 4).** Two new `analyze` subcommands turn an assessed portfolio into
  a legible summary: `analyze agency-dashboard` and `analyze portfolio-summary`
  run the scoped portfolio through the existing hazard pipeline (as `assess`
  does) and report, for each group and hazard, the count and percent of
  facilities at `low`/`medium`/`high` (plus `NA` where a hazard was absent).
  Group by `--by agency` (owning `organization`), `county`, `property-type`, or
  `all`, at the `service_life` (default) or `current` horizon. Every row is a
  **single hazard** — cal-resilience does not assert a composite multi-hazard
  score ("Cross-hazard consistency"), so nothing is summed across
  hazards. This makes the 26K-facility SPI repositioning reviewable without
  going facility-by-facility. Aggregation logic lives in
  `cal_resilience/analytics/spi_summary.py`; the first landing is single-agency
  scope (a full statewide roll-up and a county choropleth wait on the v0.2 cloud
  path). Methodology in `docs/methods/portfolio_analytics.md`.

- **`screen-sites` — point-based site-selection prototype (v0.1.5).** A new CLI
  command ranks candidate building sites by climate risk: give it a single
  `--lat/--lon` (with `--name`) or a `--candidates` file (CSV / GeoJSON Points /
  Excel), and it runs each candidate through the existing hazard pipeline and
  prints a ranked comparison, lowest-risk first. The default ranking is a
  **transparent tally** — the count of hazards a candidate scores `high` on
  (`medium` count as tiebreak) — explicitly **not** a composite multi-hazard
  score (the framework does not assert one at v0.1). `--rank-by <hazard>` orders
  by a single hazard instead, and the full per-hazard matrix is always shown
  (console + `--output` CSV). **Both the `current` and `service_life` scores are
  shown for every hazard** (console cells read `current→service_life`; the CSV
  has a `<hazard>_current` + `<hazard>_service_life` column pair) so the analyst
  can see how each risk changes over the design life. The ranking basis defaults
  to `service_life` (end-of-design-life); `--score current` ranks on the
  present-day baseline instead. Reuses
  `resolve_portfolio` + `Pipeline.assess_portfolio` unchanged; ranking logic
  lives in `cal_resilience/analytics/site_screening.py`. This is the point-based
  precursor to the v0.4 polygon-aware Capability A; methodology in
  `docs/methods/site_screening.md`.
- **LEED workbook columns 5-7 (Sensitivity, Adaptive Capacity, Potential
  Impact) are now derived from Tier 2 `FacilityDetail` records** (PRs dev#59-dev#69).
  Previously every facility received the `requires_site_assessment` placeholder
  for these three Class 2 columns; they are now computed — **detail-driven
  only** (property type is never used to infer them; no detail → placeholder)
  and conservatively (worst-of / weakest-link families, so the framework never
  overstates resilience). Every Tier 2 input the schema maps to these columns is
  consumed:
  - **Sensitivity** — worst-of over §2 operational drivers plus §3/§4/§5 siting
    (liquefaction / Alquist-Priolo fault zone → earthquake, `basement_present`
    → flood/SLR, WUI class → wildfire).
  - **Adaptive Capacity** — two-tier `MAX(weakest_link(generic §6/7/8),
    best_of(§3/§4/§5 hardening))`, so a completed seismic retrofit or Class-A
    roof lifts the score above the generic weakest-link floor; a completed §10
    intervention joins the hardening tier.
  - **Potential Impact** — hybrid: `worst_of(service_life, sensitivity)` reduced
    by adaptive capacity (subtract-by-rank), escalated (worst-of) by §9
    incidents / insurance, §2 essential services, and §3/§4 structural signals
    (ASCE 41 collapse-prevention, critical equipment at/below the finish floor).
    A completed §10 intervention lowers it, but never below a §9 prior-incident
    level (demonstrated harm is not erased by a mitigation record).
  - **Provenance + confidence badges** — each derived cell carries an openpyxl
    comment (contributing field → source [confidence]) and an italic tint at the
    conservative **minimum** confidence across contributors. Rendered in both
    the minimal sheet and the strict LEED template (Potential Impact in
    column I).

  Tier 2 records load from a `details_dir` argument or the
  `CAL_RESILIENCE_DETAILS_DIR` environment variable; with neither configured the
  output is unchanged (all three columns stay the placeholder). All driver →
  level mappings live in `calibratable: true` YAMLs under `config/`
  (`sensitivity_drivers.yaml`, `adaptive_capacity_drivers.yaml`,
  `potential_impact_drivers.yaml`). Methodology:
  [`docs/methods/tier2_leed_columns.md`](docs/methods/tier2_leed_columns.md).
  Blast radius today is test fixtures only — no production Tier 2 data exists
  yet, so every mapping stays recalibratable.

- **`compare_epw.py --batch` emits the elevation-delta covariate (metric
  dev#8).** The full-set sanity table/CSV now includes `wrf_elev_m`,
  `tmyx_elev_m`, and `d_elev_m` (from EPW header altitudes) so a temperature
  offset can be read next to the elevation gap that drives it; sites without
  a co-located TMYx reference are skipped gracefully.

### Changed

- **Pattern-A hazards are assessed once per LOCA2 cell, not once per facility
  (issue dev#83).** Assessing a clustered portfolio (a campus, a prison complex)
  on the ensemble climate hazards was compute-bound even with a fully warm
  Cal-Adapt cache, because the pipeline recomputed the identical per-cell
  percentile reduction (and, for drought, the Pearson-III fit) for every
  building in a cell. The `HazardAssessor` base now exposes a
  **resolution-aware** `memo_key(facility, detail)`: the four Pattern-A hazards
  (extreme_heat, extreme_cold, drought, high_wind) return their LOCA2
  single-nearest-cell key, and the pipeline computes `assess()` once per distinct
  key, reusing the result (re-labelled per facility via `dataclasses.replace`).
  Per-point hazards (FHSZ, flood, DEM-elevation) return `None` — the safe
  default — so they are never memoized more coarsely than they sample; a hazard
  that later consumes `detail` to refine its score must deepen its key. Only the
  hazard *score* is memoized; the per-facility Tier 2 LEED columns 5-7 are still
  derived for every facility. Exact (not an approximation) — same scores, far
  fewer redundant computations on clustered portfolios.
- **`screen-sites` no longer implies a projection where none exists.** The
  prototype showed every hazard as `current→service_life`, but 5 of the 11
  hazards are **static current-day agency layers** (wildfire FHSZ, FEMA flood
  zones, CGS landslides, USGS seismic, tsunami) whose two horizons are
  structurally identical — so `earthquake: high→high` read as "projected and
  unchanging" when the framework never projects them. The ranking layer now
  reads each hazard result's `horizon_invariant` metadata and renders static
  hazards as a **single value** (with a legend), keeping `current→service_life`
  only for the hazards that actually project (the Pattern-A ensemble hazards and
  coastal sea-level rise). The `--output` CSV gains a `<hazard>_projects` flag
  beside each horizon pair. flooding and wildfire are called out as *not*
  climate-adjusted in `docs/methods/site_screening.md`. Ranking logic in
  `cal_resilience/analytics/site_screening.py`.
- **`screen-sites` names unassessed hazards instead of dropping them.** Two
  silent omissions are now surfaced as `n/a` (with a reason, echoed by the CLI
  and written to the CSV), and both are excluded from the high/medium tally:
  (1) `wildfire_smoke`, a not-yet-implemented stub, was skipped by the pipeline
  and never appeared as a column; (2) **sea-level rise on a bare `--lat/--lon`
  candidate** returned a falsely reassuring `not_exposed` because the
  coastal-connectivity gate needs a county the coordinate candidate does not
  carry — it now reports `not assessed (county unknown)` rather than claiming a
  coastal site is safe from SLR. A candidate that supplies a real county (or a
  genuinely inland county such as Fresno) is unaffected. Detected via the
  existing `coastal_connectivity` result metadata; reverse-geocoding the county
  is deferred.

- **Weather library: WRF sampled at the true town, not the TMY3 station
  (issue dev#48).** The pipeline sampled the WRF grid at each catalog entry's
  `latitude/longitude`, which for complex-terrain secondary sites is the
  *snapped TMY3 station* — often tens of km away and at a very different
  elevation than the named town — pulling a mis-placed grid cell (Grass
  Valley and Sierra City sampled the identical Blue Canyon point →
  byte-identical baselines; Hetch Hetchy sampled the Merced valley floor,
  ~+7 °C warm). `T24ClimateZone` gains `sample_latitude/longitude/`
  `sample_elevation_m` (+ `sample_coord_source` provenance) and the pipeline
  now samples WRF at that town coordinate, with the TMY3 station keeping its
  HDD/CDD and EPW-header role. Populated for the 8 CZ11/CZ16 sites (town
  coords Mapbox rel 1.0 / USGS GNIS; elevations USGS EPQS 3DEP). Adds an
  optional, inert-until-wired lapse-rate correction (`tmy.lapse_rate_adjust`)
  and best-effort WRF-cell capture fields on `TMYResult`.

- **Weather library: per-EPW location documentation + metadata-writer
  true-site fix (issue dev#48).** Each generated EPW now records its true WRF
  sampling location (slug, town, lat/lon, elevation, and the "sampled at the
  town; TMY3 station is the bias reference" note) in its `COMMENTS 1` header,
  while the `LOCATION` line stays the TMY3 station. The
  `comparison_metadata.csv` writer, which stamped every row with the zone
  *reference* city (all CZ11 rows read "Red Bluff", etc.), now resolves the
  actual site per request and records `city_slug` / `city_name`, the WRF
  `sample_*` sampling coordinate, the separate TMY3 `station_*` columns, and
  `wrf_cell_*`; `summary_statistics.csv` got the same true-site fix.

- **Terrain-sampled weather library regenerated and published (issue dev#48).**
  The 8 CZ11/CZ16 EPWs (all scenarios/horizons) were regenerated at the true
  town coordinates and written into the on-disk library
  (`data/processed/weather_files/v0_1_x/`, a gitignored build artifact — not
  committed). Confirmed before/after for the flagship pair: `cz11_grass_valley`
  10.96 → 14.67 °C (the −3.55 offset resolved) and `cz16_sierra_city`
  10.96 → 8.47 °C (no longer byte-identical to Grass Valley). `cz16_sierra_city`
  is documented as a Bishop-style complex-terrain **known limitation**
  (cold-signed): the town sits in a deep North-Yuba canyon under the Sierra
  Buttes, so WRF's coarse nearest-cell still lands on higher terrain; the
  absolute baseline (~8.47 °C vs ~12–13 °C expected) is a residual
  complex-terrain artefact, horizon deltas unaffected, no co-located
  observation to validate. `comparison_metadata.csv` / `summary_statistics.csv`
  were refreshed by the fixed writers on the full library run.

### Fixed

- **`load_builtin_hazards()` is now re-entrant after a registry clear.** Hazard
  registration is a `@register` class-definition side-effect, which Python runs
  only on a module's *first* import — `sys.modules` caches the module
  thereafter. Once any caller cleared the registry (tests do this via
  `registry.clear()`), a later `load_builtin_hazards()` re-imported the cached
  modules as no-ops and left the registry empty, so a fresh `Pipeline()` would
  `KeyError` on every hazard (`get("extreme_heat")` → "not registered"),
  silently yielding a portfolio assessment with empty LEED rows. This was
  latent under the full-suite ordering but surfaced as a flaky failure whenever
  a `-k`-filtered subset ran a registry-clearing hazard test before
  `test_pipeline`. Fix: `load_builtin_hazards()` passes each imported module
  through the new idempotent `registry.ensure_module_registered()`, which
  re-adds the module's own assessor when its id is missing (`setdefault`, so an
  existing binding is never displaced). Regression coverage in
  `tests/test_hazard_registry.py`.

- **Bridge TMY no longer yields an 8759-row (rejected) EPW (issue dev#50).** Two
  SSP2-4.5 mid-century bridge slots (`cz01_eureka`, `cz15_brawley`)
  deterministically failed EPW generation with `EPW writer expects an
  8760-row TMY DataFrame, got 8759`. Root cause: `TMYGenerator._aggregate`
  targeted `min(8760, max(per-sim length))`. climakitae's month-transition
  smoothing plus the dev#22 keep-first dedup can leave a member a boundary hour
  short; the mixed case (some member ≥ 8760) already padded short members up,
  but on the bridge/warming-level path a broader (CESM2-including) ensemble
  can drop the extra hour on *every* member, so all members came out 8759 and
  the target collapsed to 8759. Fix: any full-year-scale input (longest member
  within a day of 8760) is normalised UP to the canonical 8760 via the
  existing forward-fill padding; only genuinely small inputs (24-row test
  fixtures) still fall back to the longest-member count. No blank/zero rows —
  the padded boundary hour carries the adjacent hour's values, matching the
  pre-existing short-member behaviour.

- **`acquire_data.py --force` now actually re-acquires.** The flag
  advertised that it would "overwrite any recorded sha256," but the code
  passed the old hash straight into verification and raised
  `RuntimeError: sha256 mismatch` whenever the freshly computed bytes
  differed — so `--force` could not adopt a new vintage, and it also never
  cleared the ArcGIS per-batch resume cache, meaning a re-page could stitch
  a new vintage together from another vintage's cached batches. Fix:
  `_verify_or_record_sha256(..., force=...)` re-stamps the recorded hash
  in place (and logs it) when `force` is set and the bytes changed, while
  the no-`force` path still raises on a mismatch to guard against silent
  drift; and a forced re-acquire now purges the source's stale processor
  cache (`data/interim/<source_id>/batches/`, `skipped_objectids.json`,
  and intermediate GeoJSON) before re-running so the re-page is clean. Flag
  help text and `download_dataset` docstring corrected to match.

- **FEMA NFHL acquisition no longer hangs on an oversized-polygon batch.**
  `python scripts/acquire_data.py fema_nfhl` could hang indefinitely: one
  250-OBJECTID batch returned a *deterministic* ArcGIS HTTP 500, and the
  old multi-pass loop re-deferred that same batch on every pass with
  escalating backoff, so the run never completed. Root cause is a
  server-side response-size limit that trips when several oversized
  polygons (e.g. ~591k-vertex SFHA features such as OBJECTID 902813) land
  in the same batch — not a corrupt feature (every ID serializes fine on
  its own). Fix: `_fetch_batch_bisected()` recursively halves a
  persistently-failing batch down to single features, retries a lone
  feature at reduced geometry precision (`geometryPrecision`), and
  skips + logs any ID that is still unserializable (recorded to
  `data/interim/fema_nfhl/skipped_objectids.json`). The multi-pass defer
  loop is replaced by a single self-healing pass, so the acquisition
  always completes. The default `page_size` for `fema_nfhl` is lowered
  250 → 100 as belt-and-suspenders to make oversized-polygon clusters less
  likely to co-occur in one batch. Reported by Gabriel Baruzzi.
