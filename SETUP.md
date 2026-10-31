# Setup Instructions

How to stand up `cal-resilience` for development on a fresh machine.
Active work is ~20 minutes; the bulk of the wall-clock is downloading
the geospatial dependency stack via conda.

---

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| git | any recent | `brew install git` on macOS |
| Python | 3.12 or 3.13 | `climakitae` requires this |
| Miniconda or Miniforge | latest | Recommended for the geospatial stack |
| GitHub CLI (optional) | latest | `brew install gh` — useful for working with PRs / Actions / issues |

Verify:

```bash
python --version          # 3.12.x or 3.13.x
conda --version
gh --version              # optional
```

---

## Step 1 — Clone the repository

```bash
cd ~/code                                       # or wherever you keep repos
git clone https://github.com/cal-resilience/cal-resilience.git
cd cal-resilience
ls -la
```

You should see `README.md`, `LICENSE`, `pyproject.toml`,
`config/`, `cal_resilience/`, `tests/`, `docs/`, `notebooks/`,
`scripts/`, plus the empty `data/` directory tree.

---

## Step 2 — Place the source data outside the repo

A portfolio property list, the LEED v5 template
workbook, and the four reference PDFs (CDCR, DSH, Arup, JPM) should
**not** live inside the repo. Put them adjacent to the repo:

```bash
cd ~/code
mkdir -p cal-resilience-data
# Drop the property-list workbook and any reference PDFs in here.
```

In the repo, create a one-line pointer so the framework knows
where to look:

```bash
cd ~/code/cal-resilience
echo "CAL_RESILIENCE_DATA_DIR=~/code/cal-resilience-data" > .env.local
# .env.local is already in .gitignore and will never be committed
```

---

## Step 3 — Create the conda environment

```bash
cd ~/code/cal-resilience
conda env create -f environment.yml
conda activate cal-resilience
pip install -e ".[dev]"
```

Test that the config loader works end-to-end:

```bash
python -c "from cal_resilience import load_config; cfg = load_config(); print(f'{len(cfg.hazards.hazards)} hazards, {len(cfg.scenarios.scenarios)} scenarios')"
```

Expected output: `15 hazards, 4 scenarios`.

If that works, the package is correctly installed.

### Always run inside the environment (`conda run` / activated shell)

Every command that touches geospatial or climate code — `assess`,
`geocode`, the Cal-Adapt prefetch, and even `pytest` — must run with
the `cal-resilience` environment's interpreter, **not** the base
interpreter. If the **base** conda env's `PROJ_DATA` leaks into your
shell, pyproj resolves the wrong PROJ database and every CRS
operation fails with a phantom error like:

```
CRSError: Invalid projection: EPSG:4326 ... no database context specified
```

The coordinates are fine — the environment is wrong. Use an activated
shell (`conda activate cal-resilience`) or prefix commands with
`conda run -n cal-resilience`:

```bash
conda run -n cal-resilience cal-resilience assess --agency "DSH"
```

One-line sanity check — this **must** print `WGS 84`:

```bash
conda run -n cal-resilience python -c "from pyproj import CRS; print(CRS.from_epsg(4326).name)"
```

If it errors instead of printing `WGS 84`, your shell is picking up the
base env's PROJ data; run everything through `conda run -n cal-resilience`
(or re-activate the environment) from here on.

---

## Step 4 — Pre-commit hooks

The repository ships pre-commit hooks that run the same checks CI
runs (ruff, black, basic file hygiene) plus a commit-msg hook that
keeps commit messages clean. Install them once after the conda
environment is up:

```bash
pip install pre-commit
pre-commit install
pre-commit install --hook-type commit-msg
```

After installation every `git commit` runs the pre-commit hooks
(linting, formatting) and the commit-msg hooks (commit message
validation) automatically. Commits that fail the checks are
rejected; fix the issues and try again.

To run the hooks manually on all files (useful after pulling
changes that introduced new files):

```bash
pre-commit run --all-files
```

To skip hooks for a specific commit (rarely needed; only for true
emergencies):

```bash
git commit --no-verify
```

The hooks are configured in `.pre-commit-config.yaml`. Tool
versions are pinned in both that file and `pyproject.toml`'s
`[project.optional-dependencies] dev` block. When bumping a
version, bump it in both places in the same commit and re-run
`pre-commit run --all-files`.

---

## Step 5 — External data acquisitions

Several data sources need to be downloaded once into
`data/interim/` (gitignored). The framework's acquisition CLI
handles each source:

```bash
# What's the current state of every external source?
python scripts/acquire_data.py --status

# Acquire one source by id
python scripts/acquire_data.py calfire_fhsz

# Acquire every source missing or stale
python scripts/acquire_data.py --all
```

Recognised sources: `calfire_fhsz`, `fema_nfhl`, `cgs_tsunami`,
`cgs_landslide`, `opc_slr`, `usgs_nshm`, `ca_land_mask`. See
[`docs/runbook/data_acquisition.md`](docs/runbook/data_acquisition.md)
for the per-source story; the FEMA NFHL acquisition has a
non-trivial OBJECTID-batched pagination strategy documented at
[`docs/methods/fema_nfhl_acquisition.md`](docs/methods/fema_nfhl_acquisition.md).

Total acquisitions: ~250 MB on disk after everything is fetched.

---

## Step 6 — Geocode the portfolio

If you have a portfolio property list, geocode it to lat/lon
coordinates. The framework supports Nominatim (free) and Mapbox
(paid fallback) via a cascade:

```bash
# Nominatim only (free, slower, ~1 req/sec)
cal-resilience geocode \
    --input ./my_sites.xlsx \
    --output data/interim/portfolio_geocoded.parquet

# Cascade — Nominatim primary, Mapbox fallback
# (requires MAPBOX_TOKEN or MAPBOX_ACCESS_TOKEN env var)
cal-resilience geocode \
    --input ./my_sites.xlsx \
    --output data/interim/portfolio_geocoded.parquet \
    --provider cascade
```

Cached results in `data/interim/geocode_cache.parquet` (gitignored)
make subsequent runs fast.

---

## Step 7 — Cal-Adapt prefetch (optional, for the hazard library)

For Pattern A hazards (extreme_heat, extreme_cold, drought,
high_wind), the framework reads from Cal-Adapt's LOCA2-Hybrid
catalog via climakitae. Cold-cache fetches are slow; the prefetch
script fills the cache for a chosen scope:

```bash
# Prototype 8-facility set, all 4 Pattern A hazards
python scripts/prefetch_cal_adapt.py \
    --scope prototype \
    --hazards extreme_heat,extreme_cold,high_wind,drought \
    --parallelism 8 --resume
```

Expected wall-clock for the prototype 8 cells: ~6-8 hours for
standard horizons + ~22 hours for drought-extended ranges. The
script is resume-safe; rerun the same command if interrupted.

See [`docs/runbook/full_portfolio_prefetch.md`](docs/runbook/full_portfolio_prefetch.md)
for the full-portfolio 423-facility wall-clock estimates.

---

## Step 8 — Run the assessment pipeline

Once the cache is warm:

```bash
cal-resilience assess \
    --portfolio data/interim/portfolio_geocoded.parquet \
    --output data/processed/assessment.xlsx \
    --summary-csv data/processed/assessment_summary.csv
```

Or for the prototype-8-facility v0.1 demonstration:

```bash
python scripts/run_prototype_pipeline_007a.py
```

The output is a LEED v5 Climate Resilience Assessment workbook
under `data/processed/` (gitignored).

---

## If something goes wrong

* **Tests fail repeatedly**: run `pytest -m "not slow" --tb=long`
  for verbose tracebacks; check `BUILD_LOG.md` for past
  blockers and resolutions.
* **`climakitae` errors** in a JupyterHub or cloud environment:
  the climakitae team hosts a JupyterHub at
  analytics.cal-adapt.org where the data is co-located with
  compute. For heavy use, request access there. For local work,
  the S3 access should work without credentials.
* **Rate-limited by Nominatim during geocoding**: the geocoder
  already throttles to 1 req/sec. If you need to geocode a large
  portfolio repeatedly, either (a) run it once and commit the
  Parquet cache, or (b) use the cascade with Mapbox fallback (see
  Step 6).
* **Cal-Adapt S3 outages**: the prefetch script catches per-spec
  errors and continues. Rerun with `--resume` once the endpoint
  is back.
