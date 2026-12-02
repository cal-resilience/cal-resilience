# Cal Resilience

Open-source climate and natural-hazard resilience screening for California building
portfolios, built on Cal-Adapt and California's 5th Climate Change Assessment.

Cal Resilience works on any California building portfolio — public, private,
institutional, or commercial. It assesses both climate-driven hazards (extreme heat,
drought, wildfire, flooding, sea-level rise, high wind, extreme cold)
and non-climate natural hazards (earthquake, tsunami, landslides) from the LEED v5
Climate Resilience Assessment template. The primary v0.1 portfolio source is the DGS
State Property Inventory (SPI) — California's ~26,000-structure state inventory across
~107 agencies, DGS-curated coordinates, public ArcGIS REST endpoint — large enough
to exercise every code path and varied enough to surface methodology gaps. The
architecture is portfolio-agnostic: any schema-matching input works.

Built for pro-bono research collaboration between the University of San Francisco
Geospatial Lab (undergraduate) and Yale (postgraduate) teams.

## Why this exists

California's CDCR (2023) and DSH (2024–25) Sustainability Roadmaps established the
reporting pattern executive-branch audiences now recognise: 1961–1990 baselines
compared against 2031–2060 and 2070–2099 projections for temperature, precipitation,
heat-days, sea-level rise, wildfire hazard severity, and hectares burned. Most
California building portfolios — judicial, educational, healthcare, university
housing, commercial office — have no equivalent public assessment. This framework
fills that gap while staying modular enough to feed a LEED v5 Climate Resilience
Assessment for any individual facility.

The DGS State Property Inventory is the v0.1 development anchor. SPI's scale (~26,000
structures across ~107 agencies and 58 counties), varied building stock (~30 property
types from purpose-built office to specialised institutional facilities), and natural
benchmarking against CDCR's 2023 and DSH's 2024–25 Sustainability Roadmap cells make
it a discipline on the methodology without constraining product scope. Users outside
the state inventory can bring their own portfolio as a locations file (CSV / GeoJSON /
Excel / Parquet) through `--portfolio`, with no code changes.

## Key design choices

- **Modular hazard plugins.** Each LEED v5 hazard is a self-contained module
  conforming to a common `HazardAssessor` interface. Adding a new hazard means writing
  one class and registering it — nothing else in the pipeline changes.
- **Pluggable data sources.** Climate data, wildfire data, flood data, and sea-level
  data each come through a `DataSource` interface so the underlying provider can be
  swapped without touching the hazard logic. When Cal-Adapt publishes the 6th
  Assessment, the upgrade is a single class.
- **Configuration-driven thresholds.** The low/medium/high scoring breakpoints for
  each hazard live in `config/thresholds.yaml`, not in code. Calibration decisions are
  reviewable and version-controlled separately from the analytics.
- **Risk classes per Arup.** Every hazard reports which Arup Risk Class it satisfies
  (0–3) so consumers can see the assessment depth at a glance. Most outputs here are
  Class 1 ("Basic Risk Screening") — appropriate for portfolio-wide triage. Class 2/3
  require site-specific engineering studies.
- **Reproducibility first.** Every cell in the output workbook traces back to a
  specific data source, model, scenario, and time window. Results can be regenerated
  byte-for-byte from the same inputs.

## Hazards covered

The LEED v5 Climate Resilience Assessment Template lists 16 hazards and treats
climate-driven and non-climate natural hazards together — the template's name
emphasises "Climate" but the scope includes earthquake, tsunami, and landslides
because a LEED-compliant resilience plan must address all of them. For California
buildings, the materially relevant set is narrower than 16:

| Hazard                        | Type           | California relevance | Primary data source                    |
|-------------------------------|----------------|----------------------|----------------------------------------|
| Extreme Heat                  | Climate        | High                 | Cal-Adapt (LOCA2-Hybrid, WRF)          |
| Extreme Cold                  | Climate        | Low (alpine sites)   | Cal-Adapt                              |
| Drought (local, SPEI-12)      | Climate        | High                 | Cal-Adapt (LOCA2-Hybrid)               |
| [Water Supply Drought](docs/runbook/water_supply_drought.md) (source-attributed) | Climate | High (needs the offline caches) | Cal-Adapt Noah-MP basins + SWRCB SABL + DWR SGMA |
| Flooding                      | Climate        | Medium-High          | FEMA NFHL flood zones                  |
| Sea Level Rise and Storm Surge| Climate        | High (coastal)       | OPC SLR Guidance (2024) + NOAA ocean-connected extent |
| [Wildfire](docs/hazards/wildfire.md) | Climate | High           | CAL FIRE FHSZ + Cal-Adapt fire weather |
| Wildfire Smoke                | Climate        | High                 | Not yet assessed (planned)             |
| High-Wind Areas               | Climate        | Medium               | Cal-Adapt (`wspeed`)                   |
| Earthquake                    | Non-climate    | High                 | USGS NSHM 2018 (ASCE 7-22)            |
| Tsunami                       | Non-climate    | Low (coastal only)   | CGS Tsunami Hazard Area maps           |
| Landslides and Unstable Soils | Non-climate    | Medium               | CGS Map Sheet 58 (deep-seated)         |
| Hurricanes / Tornadoes / Hail / Winter Storms | — | N/A for California   | Not assessed                           |

**Water Supply Drought** scores drought at a facility's *water source* — the
Sierra watershed its utility draws from — rather than at the facility coordinate,
capturing the supply signal the local SPEI-12 Drought row structurally misses
(SF → Hetch Hetchy; LA → Owens Valley; Sacramento → American River). It is part of a
default assessment once its offline caches are built; without them a default run
skips it and says so. See the
[water-supply drought runbook](docs/runbook/water_supply_drought.md) for how to
run it and read its output.

## Portfolio sources

Two portfolio input paths ship built-in:

- **DGS State Property Inventory (SPI)** is the v0.1.1+ default source: ~26,000
  California state structures across 107 agencies, DGS-curated coordinates,
  public ArcGIS REST endpoint. The framework operates at agency scale by default
  via `--agency CDCR` (or DSH, CSU, UC, Caltrans, or any other SPI Agency string),
  with the parent-banner inventory in `config/agency_groups.yaml` resolving each
  banner to the per-institution SPI rows.
- **User-supplied locations file** — point cal-resilience at your own list of
  sites via `--portfolio /path/to/sites.csv` (also `.geojson` / `.xlsx` /
  `.parquet`), matched to the internal schema with tolerant column aliases.

See [`docs/methods/portfolio_sources.md`](docs/methods/portfolio_sources.md) for
the full methodology, the three structural patterns (campus-clustered,
spread, mixed) and the Studio Lab tractability projection per agency. The
framework remains portfolio-agnostic — any schema-matching input via
`--portfolio /path/to/portfolio.parquet` works without code changes.

## Climate science background

**cal-resilience runs on LOCA2-Hybrid**, a 3 km, daily, CMIP6-based statistically-and-dynamically-downscaled climate projection dataset produced by the Scripps Institution of Oceanography (UC San Diego) LOCA team and the UCLA Center for Climate Science, distributed by Cal-Adapt on AWS as cloud-native Zarr stores. It is the official climate data backbone of California's **Fifth Climate Change Assessment** (2024–2026) and represents roughly **thirty years of statistical-downscaling methodology layered on seventy years of global climate modeling**. This section explains what that means and why it matters for portfolio-scale resilience screening.

### How the underlying climate models are built

A Global Climate Model (GCM) — or Earth System Model (ESM) — is, at its core, a discretized numerical solution of the **Navier-Stokes equations on a rotating sphere**, coupled with thermodynamics, water-phase changes, and radiative transfer. Earth is divided into grid cells of ~25–100 km horizontally and 30–100 vertical levels; time advances in steps of minutes. Processes too small to resolve directly — individual clouds, turbulence, convective plumes, raindrops — are represented by **parameterizations** that approximate sub-grid physics from bulk grid-scale variables. ESMs additionally couple atmosphere, ocean, land surface (vegetation, soil moisture, runoff), sea ice, and biogeochemistry (carbon, nitrogen, aerosols). Producing one model run involves a **multi-century spin-up** (piControl) to reach quasi-equilibrium, then a **historical simulation** (1850–2014) forced by observed greenhouse gases, aerosols, volcanic eruptions, solar variability, and land-use change, then **future projections** (2015–2100+) forced by scenarios.

### How forcing scenarios evolved

Early climate-change experiments simply doubled CO₂. The first formal scenario set, **IS92** (1992), fed the IPCC Second Assessment. **SRES** (2000) introduced four socioeconomic storylines (A1, A2, B1, B2) used in CMIP3/AR4. **RCPs** (Representative Concentration Pathways, 2011) pivoted to defining scenarios by their **radiative forcing target at 2100**: RCP2.6 (strong mitigation), **RCP4.5 (stabilization)**, RCP6.0 (slow stabilization), and **RCP8.5 (high baseline)** — used in CMIP5/AR5. **SSPs** (Shared Socioeconomic Pathways, 2017) restored the storylines and crossed them with forcing levels: SSP1-2.6, **SSP2-4.5**, **SSP3-7.0**, **SSP5-8.5**, plus SSP1-1.9 for 1.5 °C targets — the CMIP6/AR6 framework. RCP8.5 was originally framed as a no-policy reference but is now widely regarded as implausibly high given declining coal trends (Hausfather & Peters 2020, *Nature*); **SSP3-7.0** has become the operational "high-end, no-policy" baseline. The CMIP7 successor (Van Vuuren et al. 2026, *GMD* 19:2627–2656) departs from this naming further still, defining **seven scenarios by emission character rather than forcing level** (H, HL, M, ML, L, VL, LN), with the high end deliberately set *below* SSP5-8.5 to reflect post-2020 plausibility critiques. cal-resilience uses **SSP2-4.5, SSP3-7.0, and SSP5-8.5** — the central, high-end-plausible, and stress-test combination — and will remain on CMIP6 SSPs until CMIP7-based downscaled California products become available (likely 2028 or later).

### A thirty-second history of the modeling enterprise

Modern climate modeling began with **Norman Phillips' 1956 quasi-geostrophic experiment** at the Institute for Advanced Study and **Manabe & Wetherald's 1967 radiative-convective equilibrium** paper at GFDL — the first credible quantification of CO₂-doubling warming. The **Coupled Model Intercomparison Project (CMIP)**, coordinated by **PCMDI** at Lawrence Livermore National Laboratory under WCRP's Working Group on Coupled Modelling, has organized this enterprise since **1995**. Each CMIP phase feeds an IPCC Assessment Report: CMIP3→AR4 (SRES, ~250 km), CMIP5→AR5 (RCPs, ~100–200 km), **CMIP6→AR6 (SSPs, ~25–100 km)** — the generation underlying LOCA2-Hybrid.

### From global models to building-scale projections

Raw GCMs at ~100 km cannot resolve California's coastal range, Sierra crest, or Central Valley as anything other than a smear of pixels. Bridging that scale gap is the **downscaling problem**, and roughly twenty years of methodological work — Wood et al.'s **BCSD** (2002, 2004), Maurer's **BCCA** (2008–2010), Cannon's **QDM** and **MBCn** (2015, 2018), and Pierce, Cayan & Thrasher's **LOCA** (2014) — produced the toolkit that LOCA2-Hybrid uses. LOCA's innovation was selecting analog days from a **localized neighborhood** rather than constructing analogs globally, preserving extremes and orographic gradients. **PresRat** (Pierce et al. 2015) added a precipitation bias-correction that preserves the GCM-projected mean and per-quantile change ratios — critical for California's atmospheric-river-driven extreme rainfall.

### Why California is uniquely well-served

LOCA2-Hybrid is, candidly, the best regional climate projection dataset in the United States and arguably in the world. It exists because California has institutionalized climate science: **EO S-3-05 (2005)**, **AB 32 (2006)**, **AB 2800 (2016)**, and **SB 1320 (2020)** built a recurring State Climate Change Assessment funded by CEC EPIC and CNRA. Three University of California groups produce the underlying science: **Scripps (Pierce, Cayan, Kalansky)** for LOCA2 statistical downscaling, **UCLA (Alex Hall group)** for the **WUS-D3** WRF dynamical runs at 3 km that supply LOCA2-Hybrid's analog library, and **UCSD CW3E (Ralph)** for atmospheric-river science. Cal-Adapt's **Analytics Engine** (Eagle Rock Analytics, with UC Berkeley GIF) hosts the data in **Pangeo-style Zarr stores on AWS**, accessed via the `climakitae` Python library and `xarray.open_zarr` from S3 — which is exactly the access pattern cal-resilience uses.

### Why you can trust the data

Trust scales with the institutional stack behind it. Each CMIP6 GCM realization costs **1–10 million CPU-hours** on national supercomputers (NCAR Derecho, DOE Perlmutter, ECMWF Atos, JAMSTEC Earth Simulator). The CMIP6 archive (~20–40 PB) is federated across ~25 ESGF data nodes. WUS-D3 consumed on the order of **10⁷ core-hours**. The statistical bias-correction methods have been peer-reviewed across two decades in *J. Climate*, *J. Hydrometeorology*, *Climate Dynamics*, *Geosci. Model Dev.*, and *Scientific Data*. LOCA was the workhorse of the **U.S. Fourth National Climate Assessment (2018)**; LOCA2 is the workhorse of **NCA5 (2023)**. LOCA2-Hybrid is the workhorse of California's 5th Assessment.

**This data is what high-quality climate intelligence looks like in 2026.** It is not perfect — known limitations include snowpack physics in transition-elevation zones, marine-layer fog representation, and the irreducible "hot model" uncertainty in CMIP6's high-ECS members (CanESM5, UKESM1, CESM2). See [`docs/CLIMATE_SCIENCE.md`](docs/CLIMATE_SCIENCE.md) for a methodological overview and [`docs/CLIMATE_SCIENCE_DEEP.md`](docs/CLIMATE_SCIENCE_DEEP.md) for a peer-review-quality treatment.

## Current state and trajectory

cal-resilience is at v0.1.0 release state with active development toward v0.1.x
patches and v0.2 cloud-native foundation. Current methodology and forward-looking
work are documented in:

- **[ROADMAP.md](docs/ROADMAP.md)** — release sequencing v0.1.0 → v0.4+ with
  concrete deliverables per release.
- **[Cloud architecture](docs/cloud_architecture.md)** — v0.2 dual-path trajectory.
  SageMaker Studio Lab (free, no AWS account, 4-hour CPU sessions, 16 GB RAM,
  15 GB persistent storage) is the primary path for ~99 % of California state
  agencies. EC2 us-west-2 (~\$5-15 per rebuild on m6i.4xlarge) is reserved for
  full-state rebuilds and Caltrans (the one agency at 482 cells / ~12 h that
  exceeds Studio Lab's 8-hour daily limit).
- **[Methodology proposals](docs/proposals/)**:
  - **0003 v2** — California Future Weather Library (v0.1.x Capability B, ~200-220
    EPWs covering 64 California cities × 3 horizons × SSP3-7.0 + methodology bridges)
    + Capability A polygon-aware site screening (v0.4)
  - **0004** — Phase C publication plan (external accountability framework)
  - **0005 v2** — SPI portfolio repositioning (DGS State Property Inventory becomes
    primary; agency is the natural analytical unit per the 107-agency / 26 152-facility
    investigation)
  - **0006** — SPI portfolio extensions (v0.2+ capabilities)
  - **0007** — Water supply attribution (v0.3 parallel hazard built on Cal-Adapt
    Noah-MP/VIC hybrid + SWRCB SABL service-area boundaries)

Active v0.1.x development sequence:

- **v0.1.1** — SPI repositioning per proposal 0005 v2 with `--agency` as primary
  scoping mechanism
- **v0.1.2** — California Future Weather Library generation per proposal 0003 v2
  (module rename `weather_files` → `weather_library` landed 2026-05-22)
- **v0.1.5** — Site selection prototype (point-based site screening for candidate
  ranking; precursor to v0.4 Capability A)

Contributors interested in cal-resilience methodology should start with
[`docs/ROADMAP.md`](docs/ROADMAP.md). Contributors planning cloud setup should
read [`docs/cloud_architecture.md`](docs/cloud_architecture.md) to choose between
Studio Lab (zero-friction, fits 105/107 SPI agencies) and EC2 (occasional
infrastructure work).

## Project layout

```
cal_resilience/
├── config/                     YAML config — hazards, thresholds, scenarios, sources
├── docs/                       Methodology, data lineage, framework mapping
├── data/
│   ├── raw/                    Read-only inputs (property list, baseline datasets)
│   ├── interim/                Cached derived data (geocoded points, downloaded arrays)
│   └── processed/              Final per-facility and portfolio outputs
├── cal_resilience/           Python package
│   ├── portfolio/              Load, validate, and geocode California building portfolios (SPI default + user files)
│   ├── hazards/                One module per LEED hazard (pluggable registry)
│   ├── data_sources/           Cal-Adapt, CAL FIRE, FEMA, USGS, OPC adapters
│   ├── scoring/                LEED v5 scoring, Arup Risk Class, governing metric
│   ├── analytics/              Portfolio rollups, maps, charts
│   ├── utils/                  Caching, logging, geo helpers
│   ├── config.py               Loads YAML configs into Pydantic models
│   ├── pipeline.py             End-to-end orchestrator
│   └── cli.py                  Command-line entry points
├── notebooks/                  Jupyter walkthroughs for collaborators
├── scripts/                    Batch jobs (geocoding, full-portfolio assessment)
└── tests/                      pytest with fixtures
```

## Quickstart

```bash
# 1. Get the code
git clone https://github.com/cal-resilience/cal-resilience.git
cd cal-resilience

# 2. Create the conda environment (climakitae requires Python 3.12 or 3.13).
#    This also installs the package itself in editable mode.
conda env create -f environment.yml
conda activate cal-resilience

# 3. A first run small enough to wait for: one campus, one hazard.
#    129 structures that share one climate grid cell.
#    SPI is pre-geocoded with DGS-curated coordinates — no geocoding step.
cal-resilience assess \
    --agency "CDCR - FOLSOM STATE PRISON" \
    --hazard extreme_heat \
    --output data/processed/folsom_heat.xlsx

# 4. A whole agency (CDCR shown; any of DSH, CSU, UC, Caltrans, Parks,
#    Forestry also work). Read the note below first.
cal-resilience assess \
    --agency CDCR \
    --output data/processed/cdcr_assessment_v0_1.xlsx

# Browse the available agency names:
cal-resilience list-agencies
```

**What the first run costs.** The climate series come from Cal-Adapt's public
S3 bucket, one fetch per grid cell, variable, scenario and period, and are
cached under `data/interim/`. Nothing is shipped with the repository. In a
fresh-clone test on a home connection (December 2026) each fetch took 2 to 11
minutes, with nothing printed in between:

- Step 3 took 33 minutes the first time and 4 seconds the second.
- Step 4 is not a first command. The climate hazards together need about
  twenty fetches per grid cell, and the 3,739 CDCR structures sit in about 38 cells. The test
  was stopped after an hour, still inside the first cell. Warm the cache
  first, following
  [`docs/runbook/full_portfolio_prefetch.md`](docs/runbook/full_portfolio_prefetch.md).

**What a fresh clone scores.** A run that leaves out `--hazard` scores seven
hazards (drought, earthquake, extreme cold, extreme heat, high wind,
landslides, sea-level rise). Flooding, wildfire, tsunami and water-supply
drought each read a layer that must be downloaded once, and until it is they
are listed under "HAZARDS NOT RUN" in the run summary, never scored "low".
[`docs/runbook/data_acquisition.md`](docs/runbook/data_acquisition.md) has the
commands for the map layers (for example
`python scripts/acquire_data.py calfire_fhsz`), and
[`docs/runbook/water_supply_drought.md`](docs/runbook/water_supply_drought.md)
covers water supply. Naming one of them with `--hazard` runs it anyway:
flooding then queries FEMA live for each site, and wildfire and tsunami report
a failure for the hazard until their layer is there.

To assess your own list of sites instead of a state agency, pass a locations
file to `--portfolio` (`.csv` / `.geojson` / `.xlsx` / `.parquet`); see
[`docs/methods/portfolio_sources.md`](docs/methods/portfolio_sources.md)
for both portfolio input paths and when each is appropriate.

Or follow `notebooks/00_quickstart.ipynb` for a guided walkthrough.

## For student collaborators

If you're new to the project, start here:

1. Read `docs/methodology.md` for the scientific framework (Arup Risk Class
   Taxonomy + LEED v5 + California Climate Assessment data).
2. Work through `notebooks/00_quickstart.ipynb` to see the full pipeline for a
   handful of facilities.
3. Pick a hazard from `cal_resilience/hazards/` and read its module. The extreme
   heat module (`extreme_heat.py`) is the most complete reference.
4. Open a GitHub issue describing the hazard or improvement you want to work on
   before starting, so we can coordinate.

All contributions go through a pull request. CI (GitHub Actions) runs pytest and the
Black formatter automatically — please run them locally first:

```bash
pytest -m "not slow"        # fast suite (skips the slow live Cal-Adapt integration tests)
black cal_resilience tests
```

Run the full suite — including the slow, network-dependent Cal-Adapt tests — with a
plain `pytest` when you have connectivity and want end-to-end coverage.

### For contributors running against the full portfolio

The first time the pipeline is exercised against a full portfolio,
Cal-Adapt fetches take time because each LOCA2-Hybrid grid cell × variable
× horizon × scenario combination is a separate `xr.open_zarr` call against
`s3://cadcat/`. Once the disk cache is populated, subsequent runs are
instant. Before kicking off a full-portfolio assessment, read
[`docs/runbook/full_portfolio_prefetch.md`](docs/runbook/full_portfolio_prefetch.md)
— it covers the exact command, realistic wall-clock expectations
(~9-13 days for the full 1611-cell phase 1 prefetch under Architecture D
direct-S3 with the constant-8-worker supervisor; faster for smaller
portfolios), how to run overnight, how to monitor progress, how to resume
after an interruption, and what to do with facilities that fail
repeatedly.

## Data sources, models, and caveats

- **Cal-Adapt Analytics Engine** — California's 5th Climate Change Assessment.
  LOCA2-Hybrid daily at 3 km resolution (15 GCMs historical, 14 under SSP3-7.0; one vote per GCM); WRF hourly at
  3 km (9 sources: 8 GCMs + ERA5 reanalysis). Accessed via direct S3
  (`xr.open_zarr` against `s3://cadcat/`) under Architecture D (default since
  2026-04-30); `climakitae` retained as a fallback for hourly / monthly / WRF
  cases not yet covered by the direct path. See `docs/data_sources.md` for
  per-variable availability.
- **CAL FIRE Fire Hazard Severity Zones** — 2024 update. State Responsibility Area
  and Local Responsibility Area maps.
- **FEMA National Flood Hazard Layer** — current effective flood maps.
- **USGS National Seismic Hazard Model** — the 2018 model, through the ASCE 7-22
  design-value service.
- **OPC State of California Sea-Level Rise Guidance** — 2024 update.

Emissions scenarios supported: SSP2-4.5, SSP3-7.0, SSP5-8.5. SSP3-7.0 is the default
for portfolio screening, matching the guidance most California state agencies use
under EO B-30-15. All scenario selections are reported in the output so reviewers can
see what was assumed.

A portfolio-scale screening like this is an **Arup Class 1** risk assessment — a
basic risk screening at moderate spatial resolution. It is useful for triage,
prioritization, and communicating relative risk. It is **not** a substitute for a
site-specific Class 2 or Class 3 assessment (finish-floor elevation surveys, dynamic
hydrology, component fragilities) before a capital decision.

## Project history

This public repository starts from a single snapshot of the project's
development repository. References written as `dev#NNN` point to issues and pull requests in the
development tracker, which is not public. This repository's own issue and
pull request numbers start again from `#1`.

## License

- **Code:** BSD 3-Clause. See `LICENSE`.
- **California Future Weather Library (the 207-EPW dataset):** CC-BY-4.0
  (attribution) — see the
  [weather-library release notes](docs/weather_library_release.md#license).

## Citation

If you use this framework in academic work, please cite:

> Cal Resilience Framework. California building portfolio climate
> resilience assessment (open-source). 2026. https://github.com/cal-resilience/cal-resilience

If you use the **California Future Weather Library** (the 207-EPW dataset),
please also cite the data release — the versioned artifact is on the
[GitHub Releases page](https://github.com/cal-resilience/cal-resilience/releases/tag/weather-library-v0.1.2)
and archived on Zenodo: **<https://doi.org/10.5281/zenodo.24637942>** (v0.1.2; all
versions: <https://doi.org/10.5281/zenodo.21361853>). Note the
underlying Cal-Adapt / California 5th Climate Change Assessment source and
the climakitae TMY tooling.

## Contacts

- Project email: calresilience@gmail.com
- Bug reports: GitHub Issues
