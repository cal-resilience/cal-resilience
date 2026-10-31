# Capability B — 15-EPW v0.1 generation runbook

How to launch, monitor, and verify the full v0.1 EPW deliverable
once the writer / pipeline / CLI are wired (which they are, as of
commit `c045a80`). This is a long-running compute job; treat it
the same way as the global Cal-Adapt prefetch — kick it off in a
detached process, ignore your shell, come back later.

## What you're producing

15 EPW files plus two provenance / QA CSVs at the output root:

```
data/processed/weather_library/
├── baseline/
│   ├── cz03_oakland_baseline.epw
│   ├── cz09_burbank_baseline.epw
│   ├── cz12_sacramento_baseline.epw
│   ├── cz13_fresno_baseline.epw
│   └── cz16_blue_canyon_baseline.epw
├── ssp370/
│   ├── cz03_oakland_mid_century.epw
│   ├── cz03_oakland_end_century.epw
│   ├── cz09_burbank_mid_century.epw
│   ├── cz09_burbank_end_century.epw
│   ├── cz12_sacramento_mid_century.epw
│   ├── cz12_sacramento_end_century.epw
│   ├── cz13_fresno_mid_century.epw
│   ├── cz13_fresno_end_century.epw
│   ├── cz16_blue_canyon_mid_century.epw
│   └── cz16_blue_canyon_end_century.epw
├── comparison_metadata.csv     # per-EPW provenance (15 rows)
└── summary_statistics.csv      # per-EPW annual stats (15 rows)
```

## Wall-clock expectations

climakitae's `TMY.generate_tmy()` per location is ~30-45 minutes
on a cold cache because it pulls four WRF-bias-adjusted hourly
simulations across the requested period (1961-1990, 2031-2060, or
2070-2099) from Cal-Adapt's S3 store. With 15 requests:

* **Cold cache, sequential**: ~10 h (15 x 40 min).
* **Cold cache, partial WRF cache reuse across horizons**: ~6 h.
  The same WRF simulation files are re-read across the three
  horizons of a given zone, so climakitae's per-process LRU helps
  somewhat after the first horizon.
* **Warm cache, full re-run**: ~30 min total. xarray reopens the
  cached NetCDF tiles directly.

S3 throughput dominates the cold path. Run during off-peak hours
for Cal-Adapt's S3 bucket if you have a choice.

## Prerequisites

1. Activate the conda env: `conda activate cal-resilience`.
2. climakitae's AWS S3 access works:
   ```bash
   python -c "import climakitae; print(climakitae.__version__)"
   ```
   should print `1.5.2` (or whatever ships in `environment.yml`).
3. Disk space: per-WRF-cell NetCDF cache files run ~200 MB each,
   8 cells (one per zone, plus margin) x 4 simulations x 3
   horizons = 24 files = ~5 GB at peak. Plan for 10 GB free under
   `data/interim/cal_adapt_cache/` (already gitignored).

## Launch

The pipeline is the `weather generate` subcommand:

```bash
nohup cal-resilience weather generate \
    --output-dir data/processed/weather_library \
    --log-level INFO \
    > "data/interim/weather_library_$(date +%Y%m%d_%H%M%S).log" 2>&1 &
disown
```

Single-process; no `--parallelism` flag at this layer because
climakitae's TMY class is itself heavy and serialises S3 reads
internally. Don't try to parallelise across processes — the
Cal-Adapt S3 bucket throttles per-IP and the per-cell NetCDF
caches collide.

## Monitor

```bash
# Tail the log for progress (one line per zone-horizon)
tail -f data/interim/weather_library_*.log

# Check disk consumption mid-run
du -sh data/processed/weather_library/

# How many EPWs have landed so far?
find data/processed/weather_library -name "*.epw" | wc -l

# What's the current request the pipeline is on?
grep "EPW pipeline" data/interim/weather_library_*.log | tail -3
```

Per-request log lines look like:

```
INFO  cal_resilience.weather_library.pipeline: [4/15] cz09_burbank baseline 1961-1990
INFO  cal_resilience.weather_library.tmy: TMY generation: lat=34.2007 lon=-118.3585 period=1961-1990
INFO  cal_resilience.weather_library.epw: wrote EPW: data/processed/weather_library/baseline/cz09_burbank_baseline.epw (zone=CZ9, horizon=baseline, period=1961-1990, sims=4)
```

## Verification

After the run completes:

```bash
# 1. Expected file count
test "$(find data/processed/weather_library -name '*.epw' | wc -l)" -eq 15

# 2. Each EPW is non-empty and has the expected line count
for f in data/processed/weather_library/{baseline,ssp370}/*.epw; do
    lines=$(wc -l < "$f")
    test "$lines" -eq 8768 || echo "WRONG LINE COUNT: $f ($lines)"
done

# 3. comparison_metadata.csv has 15 rows
python -c "
import pandas as pd
df = pd.read_csv('data/processed/weather_library/comparison_metadata.csv')
assert len(df) == 15, f'wrong row count {len(df)}'
print(df.groupby(['zone_label', 'horizon_label']).size().unstack(fill_value=0))
"

# 4. summary_statistics.csv looks plausible
python -c "
import pandas as pd
df = pd.read_csv('data/processed/weather_library/summary_statistics.csv')
print(df[['zone_label','horizon_label','annual_mean_temp_C']].pivot(
    index='zone_label', columns='horizon_label', values='annual_mean_temp_C'
).round(1))
"
```

A correct run shows zone-rising and horizon-rising mean temperatures —
e.g. CZ 16 (Blue Canyon, alpine) cooler than CZ 13 (Fresno);
end_century warmer than mid_century warmer than baseline.

## Failure handling

The pipeline records per-request failures in
`PipelineRunReport.failures` and continues to the next request,
so a transient Cal-Adapt outage on one horizon-zone doesn't lose
the other 14. The CLI exits 1 if any request failed.

Re-running the command after partial success: Note that
`weather generate` does **not** currently support `--resume` —
the pipeline rebuilds all 15 default requests every time. Either
delete the partial output dir before re-running, or feed a custom
request list through the Python API:

```python
from cal_resilience.weather_library import (
    WeatherLibraryPipeline, default_v0_1_requests
)

pipeline = WeatherLibraryPipeline(...)
all_requests = default_v0_1_requests("data/processed/weather_library")
todo = [r for r in all_requests if not r.output_path.exists()]
report = pipeline.run(requests=todo)
```

A `--resume` flag is a candidate v0.2 enhancement.

## What lands when this finishes

Per `docs/proposals/0003-future-weather-library-and-site-screening.md`
(proposal 0003 v2), the 15 EPWs plus two CSVs are the v0.1.x
Capability B (Future Weather Library) deliverable. Once published
they are the substrate for external
methodology review (the cal-resilience-versus-WeatherShift
comparison in `docs/methods/tmy_methodology.md`) and for any
California energy modeler who wants WRF-derived TMYs framed in
the Title 24 climate-zone vocabulary.
