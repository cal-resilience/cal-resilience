# Runbook — full-portfolio Cal-Adapt prefetch

Cal Resilience caches every Cal-Adapt fetch on disk, so once a portfolio
has been prefetched, assessments run in seconds. The *first* prefetch of
a full portfolio takes time: under Architecture D (default since 2026-04-30),
each LOCA2-Hybrid grid cell × variable × scenario × horizon combination is a
separate `xr.open_zarr` call against `s3://cadcat/`, with `aiobotocore`
under the hood handling per-chunk reads in parallel. The bandwidth-aware
supervisor (`scripts/prefetch_supervisor.py`) coordinates 8 concurrent
worker processes (`--parallelism 8`); each 30-year point fetch takes
30-90 seconds depending on S3 contention. The pre-D `climakitae.get_data`
path (intake-esm catalog resolution + per-simulation serialized reads)
remains available for hourly / monthly / WRF cases not yet covered by
the direct path.

This runbook is for analysts and contributors kicking off a
full-portfolio prefetch for the first time. Once done, everyone else on
the project reads from the same disk cache.

## What gets prefetched

Every climate-driven hazard has its own Cal-Adapt variable dependencies,
listed in `HAZARD_VARIABLES` in `scripts/prefetch_cal_adapt.py` (a test
checks that map against what the hazard modules read). The
`--hazards all` shortcut prefetches every variable in the union:

| Hazard | Cal-Adapt variables | Year ranges |
|---|---|---|
| `extreme_heat` | `tasmax`, `tasmin` | 1961-1990 historical · 2031-2060 / 2070-2099 ssp3-7.0 |
| `extreme_cold` | `tasmin`, `tasmax` | same as `extreme_heat` |
| `high_wind` | `wspeed` | same as `extreme_heat` |
| `wildfire` (compound fire weather) | `tasmax`, `hursmin`, `wspeed`, `pr` | same as `extreme_heat` |
| `water_supply_drought` | `pr` | same as `extreme_heat` |
| `drought` | `pr`, `tasmin`, `tasmax`, plus `rsds`, `hursmin`, `hursmax`, `wspeed` for the Penman-Monteith companion | the three horizons plus extended 1961-2014 historical and 2015-2060 / 2015-2099 ssp3-7.0 (continuous SPEI calibration window) |

`wildfire_smoke` is not assessed — Cal-Adapt does not publish a PM2.5
product. See
[`docs/methods/wildfire_smoke_data.md`](../methods/wildfire_smoke_data.md).

With `--hazards all` the prefetch fetches **42 distinct (variable,
scenario, year-range) specs per LOCA2 grid cell**: 7 variables × the
three standard horizons, plus the same 7 variables × the three
drought-extended ranges. The extended ranges cover 50+ continuous years
of daily data per fetch (vs 30 for a standard horizon), so drought
dominates the prefetch wall-clock.

## Expected wall-clock

> **Dated estimates.** The figures in this section were measured in April 2026
> on the then four-hazard, 21-spec set; the current `--hazards all` set is
> 42 specs per cell, so treat them as lower bounds. Later measurements: a
> statewide cold prefetch on EC2 (8 workers) took 11 h 51 m, and Caltrans
> alone 4.9 h ([`docs/ROADMAP.md`](../ROADMAP.md), M4). On a home connection
> a single fetch took 2 to 11 minutes (README, "What the first run costs").

For an early prototype portfolio of 423 facilities (full geocoding via cascade —
Round 4 closed the geocoding gap completely),
collapsing to ~250-300 unique LOCA2 cells.

**As of 2026-04-30 the default Cal-Adapt fetch backend is `direct_s3`**
([recon notebook 18](../../notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb)),
which compresses the prefetch wall-clock by ~3-8x vs the legacy
climakitae path:

| Hazard scope | Specs/cell | `direct_s3` wall-clock | Legacy `climakitae` wall-clock |
|---|---:|---|---|
| `extreme_heat` only | 3 | ~2-4 hours | ~12-18 hours |
| 4 Pattern A hazards (`--hazards all`) | 21 | **~6-10 hours** | ~30-50 hours, dominated by drought |
| `--hazards drought` alone | 9 | ~4-6 hours | ~20-30 hours |
| `--hazards extreme_heat,extreme_cold,high_wind` | 4 | ~1-2 hours | ~6-10 hours |

These estimates assume 8-way parallelism (the `direct_s3` backend is
not bottlenecked by the climakitae catalog endpoint, so higher
concurrency works). Drought's per-spec wall-clock is still 3-5× a
standard horizon because the time series is 2-3× longer.

For a one-time full-portfolio cold prefetch, the **all-Pattern-A run
fits in one workday** under `direct_s3` (was two overnight sessions
under climakitae). The `direct_s3` path also removes the
`cae-collection.json` catalog-endpoint outage failure mode that
caused 633 cascading errors during the 2026-04-26 prefetch session.

To force the legacy backend (e.g. for a regression run), set
`fetch_backend="climakitae"` on the `CalAdaptSource` constructor in
`scripts/prefetch_cal_adapt.py` — this stays available for hourly /
monthly / WRF cases the `direct_s3` path doesn't yet cover.

### Cell-level cache (v2 layout, 2026-04-25)

The Cal-Adapt cache is keyed on the LOCA2-Hybrid 3 km grid cell, not
on the facility's raw lat/lon. Many facilities share a single
cell — downtown LA has half a dozen buildings inside one 3 km box,
and downtown SF, downtown Sacramento, and central San Diego each
collapse to a handful of cells. A 423-facility portfolio occupies
an estimated **250-300 unique LOCA2 cells**, a 30-40% reduction
versus naive per-facility fetching.

The prefetch script reports the collapse on every run:

```
scope=all candidates=423 resuming=423 skipped_complete=0 \
unique_loca2_cells=287 collapsed=136 (32%) parallelism=8
```

Migration of the legacy hash-keyed cache from runs 001/002 to the new
layout is a one-shot:

```
python scripts/migrate_cache_v2.py
```

## The command

For a state agency, prefetch straight from the DGS State Property
Inventory (pre-geocoded; banner names such as CDCR, DSH, CSU, UC,
Caltrans, Parks and Forestry resolve via `config/agency_groups.yaml`):

```bash
python scripts/prefetch_cal_adapt.py --portfolio spi --agency CDCR \
    --hazards all --parallelism 8 --resume
```

For your own list of sites, geocode it first, then prefetch the
geocoded file:

```bash
cal-resilience geocode \
    --input ./my_sites.xlsx \
    --output data/interim/portfolio_geocoded.parquet \
    --provider cascade

python scripts/prefetch_cal_adapt.py --scope all --hazards all \
    --parallelism 8 --resume
```

To narrow scope, use `--scope region --region "Region 4"` (regions
match `Facility.region` verbatim) or hand-pick a single facility
with the legacy positional `prefetch_cal_adapt.py BLDG-ID` form.

To narrow the hazard set, use `--hazards <list>` with a comma-
separated list of hazard ids (`extreme_heat`, `extreme_cold`,
`high_wind`, `wildfire`, `water_supply_drought`, `drought`). For example, to prefetch everything except
drought (which dominates wall-clock):

```bash
python scripts/prefetch_cal_adapt.py --scope all \
    --hazards extreme_heat,extreme_cold,high_wind \
    --parallelism 8 --resume
```

## Pre-flight checklist

Before starting an unattended overnight prefetch:

* **Disk space.** A full-Pattern-A prefetch of the 423-facility
  portfolio occupies **30-50 GB** of NetCDF cache on disk (the legacy
  tasmax-only prefetch was ~5-8 GB; the drought variables and
  extended ranges add the bulk). Confirm at least 50 GB free in
  the cache directory.

  ```bash
  df -h "$(python -c 'from cal_resilience.config import load_config; print(load_config().cache_dir)')"
  ```

* **climakitae version.** Confirmed working with climakitae 1.5.2.

  ```bash
  python -c "import climakitae; print(climakitae.__version__)"
  ```

* **Cal-Adapt endpoint health.** The Analytics Engine occasionally
  has S3 outages or schema drift. Spot-check with the
  reconnaissance notebook:

  ```bash
  jupyter nbconvert --execute --to notebook \
      notebooks/01_cal_adapt_recon.ipynb \
      --output /tmp/recon_check.ipynb
  ```

  If this fails, the prefetch will fail too. Wait it out or open a
  Cal-Adapt support ticket.

* **Portfolio is geocoded.** The prefetch reads
  `data/interim/portfolio_geocoded.parquet`. Round 4 ships with
  100% geocoding coverage via the Nominatim+Mapbox cascade.

  ```bash
  python -c "
  from cal_resilience.portfolio.schema import Portfolio
  p = Portfolio.from_parquet('data/interim/portfolio_geocoded.parquet')
  have = sum(1 for f in p if f.has_coordinates)
  print(f'{have}/{len(p)} facilities have coordinates')
  "
  ```

## Running it overnight

`nohup` + a log file is usually enough on a laptop; use `screen` or
`tmux` on a shared workstation:

```bash
nohup python scripts/prefetch_cal_adapt.py \
    --scope all --hazards all --parallelism 8 --resume \
    > "data/interim/prefetch_$(date +%Y%m%d_%H%M%S).log" 2>&1 &
echo "Prefetch PID: $!"
```

Check back after 24-48 hours — the status file shows progress even if
the shell log is lost.

## Monitoring progress

The script emits one line per facility completion. A useful tail:

```bash
tail -f data/interim/prefetch_*.log | grep --line-buffered "facility\|error\|prefetch run done"
```

The cumulative count and live ETA appear on every "facility N/M
complete:" line. Rough throughput check:

```bash
python -c "
import json, pathlib
d = json.loads(pathlib.Path('data/interim/prefetch_status.json').read_text())
done = sum(1 for f in d['facilities'].values() if 'fetched' in f and f['fetched'])
print(f'{done} / {len(d[\"facilities\"])} facilities have fetched specs')
"
```

## Resuming after an interruption

Just rerun the same command. The script reads
`data/interim/prefetch_status.json` on startup and skips any facility
whose entire spec set is already marked complete. Specs that were
partially fetched do not regress — climakitae's NetCDF cache files on
disk survive the kill and a rerun reads them locally.

To force a complete rebuild (e.g. after a major climakitae version
bump), add `--force` — but this does not delete the on-disk NetCDF
cache; combine with `rm -rf data/interim/cal_adapt_cache` to actually
re-download.

## Handling problem facilities

Some facilities fail repeatedly because of edge-of-domain coordinates,
malformed addresses, or climakitae catalog gaps for a specific region.
The Round 4 prefetch script catches per-spec failures and records them
in the facility's status entry without aborting the rest of the
facility's fetches. When you see the same `bldg_id` erroring across
two or three runs:

```bash
# Inspect a specific facility's prefetch errors
python -c "
import json, pathlib
d = json.loads(pathlib.Path('data/interim/prefetch_status.json').read_text())
fac = d['facilities'].get('BAD-1')
if fac:
    print('errors:', fac.get('errors', []))
    print('fetched:', fac.get('fetched', []))
"
```

If the facility consistently fails on a known-bad spec, capture the
finding in a GitHub issue and either skip the spec via `--variables`
or fall back to a different downscaling method.

## What lives on disk afterwards

* `data/interim/cal_adapt_cache/<variable>/<downscaling>_<timescale>/<scenario>/cell_<i>_<j>/<start>_<end>.nc` —
  one NetCDF file per (variable, scenario, horizon, cell) cache entry.
  ~5-50 MB each depending on the time-range length.
* `data/interim/prefetch_status.json` — per-facility status,
  fetched-spec list, errors, timing.
* `data/interim/portfolio_geocoded.parquet` — upstream, updated by
  the geocoder (cascade-geocoded as of Round 4).

All three are gitignored. The NetCDF cache is what makes subsequent
pipeline runs fast and makes the prefetch resumable.

## Output budget summary (per cell, per Pattern A scope)

* `tasmax` baseline: ~25 MB (30 years × ~70 GCMs daily)
* `tasmax` mid_century: ~25 MB
* `tasmax` end_century: ~25 MB
* `tasmin` × 3 horizons: ~75 MB
* `pr` × 3 horizons: ~75 MB
* `wspeed` × 3 horizons: ~75 MB
* drought-extended (3 vars × 3 ranges): ~250-400 MB
  (the 1961-2014 + 2015-2099 ranges are 50-85 years each)

Per-cell budget ≈ **0.5-0.7 GB** for full Pattern A.
At 280 unique cells: **140-200 GB raw fetched**, but climakitae's
S3 reads decompress on the fly, so the actual on-disk NetCDF
cache is closer to **30-50 GB** after compression. Plan disk
accordingly.
