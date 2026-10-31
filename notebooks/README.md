# cal-resilience notebooks

This directory contains Jupyter notebooks supporting cal-resilience
methodology, validation, and external-reviewer reproducibility.

## Walkthrough notebooks

- `00_quickstart.ipynb` — getting started with the framework
- `01_cal_adapt_recon.ipynb` — Cal-Adapt data source reconnaissance
- `02_wildfire_hazard_walkthrough.ipynb` — wildfire FHSZ scoring
- `03_sea_level_rise_walkthrough.ipynb` — OPC SLR + bathtub flooding
- `04_tsunami_hazard_walkthrough.ipynb` — California Tsunami Hazard Zones
- `05_landslides_hazard_walkthrough.ipynb` — landslide susceptibility
- `06_wind_variable_reconnaissance.ipynb` — high-wind variable selection
- `07_drought_walkthrough.ipynb` — SPEI-12 climatic drought

## Studio Lab notebooks

The two cloud-native notebooks that prove cal-resilience runs end-to-end
in a fresh SageMaker Studio Lab session (per proposal 0004 Track 1).

### `studio_lab_benchmark.ipynb`

Empirical validation notebook for cal-resilience's v0.2 Studio Lab
path. Run this when first opening a Studio Lab session for
cal-resilience to:

1. Validate environment specs and S3 connectivity to `cadcat`
2. Detect Studio Lab's region (cross-region penalty depends on this)
3. Measure per-cell fetch time empirically
4. Project per-agency runtimes from the empirical numbers
5. Capture results for committing to `data/notes/`

Expected runtime: 10-15 minutes once Studio Lab access is granted.

### `studio_lab_agency_walkthrough.ipynb`

End-to-end demonstration notebook intended for external methodology
reviewers (per proposal 0004 Track 1) and first-time framework
users. Run this after the benchmark notebook confirms the
environment is good. Walks through:

1. The 107-agency landscape and the `config/agency_groups.yaml`
   banner inventory
2. Why DSH (Department of State Hospitals) is the natural smallest
   demonstration agency
3. Loading the DSH portfolio (5 hospitals, ~700 facilities, ~7
   unique LOCA2 cells)
4. Running the full 10-hazard LEED v5 assessment end-to-end
5. The three output forms (xlsx workbook, summary CSV, GeoJSON)
6. The new Ensemble Brackets sheet carrying the 17/50/83 primary +
   5/50/95 overlay brackets

Expected runtime: 10-20 minutes (cold cache), near-instant on
re-run thanks to the persistent cache in Studio Lab's 15 GB user
storage.

See `docs/cloud_architecture.md` for the v0.2 dual-path architecture
and `docs/methods/portfolio_sources.md` for the SPI + agency
framing the walkthrough demonstrates.
