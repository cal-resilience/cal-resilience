# Projected reference-ETo library — v0.2.0 release

Daily **ASCE-EWRI (2005) reference evapotranspiration** for a standard grass
surface, computed from LOCA2-Hybrid downscaled climate projections at the
coordinates of **261 DWR CIMIS weather stations**, across three SSP scenarios
plus a 1961–1990 baseline.

Companion to dev#257. The
methodology memo is [`methods/projected_eto_dataset.md`](methods/projected_eto_dataset.md);
this page is the release record.

**v0.2.0 replaces v0.1.0.** Percentiles are now taken over models, one vote
per GCM (`ensemble_handling.md` decision 2); v0.1.0 took them over
simulations, so a model with several realisations voted once per run. The
annual median moves little (95 % of rows within ±2.0 %), but the projected
change under SSP3-7.0 at end of century rises from 8.9 % to 10.8 % at the
median station. The input data, the Penman-Monteith implementation and the
validation are unchanged. See the memo's "Changed in v0.2.0" note.

---

## What's in the set

| | |
|---|---|
| stations | 261 (every CIMIS station publishing coordinates) |
| scenarios | baseline (historical) + ssp2-4.5 + ssp3-7.0 + ssp5-8.5 |
| horizons | 1961–1990, 2031–2060, 2070–2099 |
| resolutions | annual, monthly climatology, daily |
| percentiles | 17/50/83 primary + 5/95 overlay, per `ensemble_handling.md` decision 1 |
| data files | 3,132 (261 × 4 scenario dirs × 3 resolutions) |
| rows | 20,042,973 |
| tarball | 317 MB, expands to ~1.5 GB |

### Ensemble size differs by scenario

Penman-Monteith needs six LOCA2 variables and their intersection is smaller
than the 15 models / 70 simulations available for temperature alone:

| scenario | models (`n_members`) | simulations available | simulations used (`n_runs`) |
|---|---|---|---|
| historical | 9 | 31 | 11 |
| ssp2-4.5 | 9 | 16 | 9 |
| ssp3-7.0 | 8 | 25 | 8 |
| ssp5-8.5 | 9 | 17 | 11 |

`HadGEM3-GC31-LL` publishes the full PM set for ssp245 and ssp585 but not
ssp370 — which is why ssp370 has one model *fewer*. Percentiles are taken
over models: each model's value is its `r1i1p1f1` run's, else the median of
its runs. Every annual and monthly row carries `n_members` and `n_runs`.

**Percentiles are not comparable member-for-member across scenarios.**

## File organization and naming

```
eto_library/
├── README.md                       the caveats, front-loaded
├── methodology.md                  a copy of the methods memo
├── LICENSE-DATA.txt                CC-BY-4.0
├── manifest.csv                    one row per data file, with sha256
├── SHA256SUMS.txt                  per file
├── eto_annual.csv                  all stations, all scenarios (1,827 rows)
├── eto_monthly_climatology.csv     all stations, all scenarios (21,924 rows)
└── cimis006_davis/
    ├── station.json
    ├── baseline/cimis006_davis_{annual,monthly,daily}.csv
    ├── ssp245/…
    ├── ssp370/…
    └── ssp585/…
```

**Station directories are `cimis{NNN}_{name}`.** The number carries uniqueness;
the name is decoration. Slugging the name alone collides on the real station
list — Lamont, Orland, Thermal, San Diego and Santa Paula are each two
different places sharing a name — and nine names contain a forward slash.

**Station-first, where the weather library is scenario-first.** Deliberate.
There a file is a complete simulation input and the user swaps whole scenario
directories; here a file is a point time series and the station is the unit.
The cost: you cannot take "just ssp585" as a subtree — use the root CSVs and
filter on `scenario`.

**`baseline/` is scenario-independent and shared.** It is not copied into each
SSP. If you extract a single scenario directory, keep `baseline/` too, or use
`warming_pct` (on every row) or `baseline_annual_mm` in `station.json`.

**The tree is a partition of the root CSVs, never a recomputation.**
Concatenating every per-station annual file reproduces `eto_annual.csv`
row-for-row with identical column order. Verified on this build.

## Column units

| column | meaning |
|---|---|
| `annual_mm_p*` | mm per year |
| `eto_mm_day_p*` | mean mm/day within a calendar month |
| `eto_mm_p*` | **daily total** in mm |

The last two are different quantities and deliberately do not share a stem.

## Calendar

**Complete Gregorian, leap days included** — not the noleap calendar some
downscaled products use. Verified on this build: 7 Feb-29 rows in 1961–1990, 8
in 2031–2060, 7 in 2070–2099; 10,957 / 10,958 / 10,957 days per horizon. No
gaps, no duplicated dates, dates sorted within every horizon.

## Validation status

Driven with station inputs, the implementation reproduces CIMIS's published
ASCE ETo at **−0.038 mm/day, RMSE 0.286, r = 0.9909 over 701,579 station-days**.
The caveats below are about the *inputs* and the *conventions*, not the
arithmetic.

Two biases run in **opposite directions**, and a user comparing to a CIMIS
observation sees both at once:

* **+5.5% high** at the annual scale (r = 0.943, 95 stations); monthly mean
  bias +0.199 mm/day, r = 0.976; interannual variability ratio 0.93.
* **−0.046 mm/day** from the daily-vs-hourly ASCE convention (−0.088 coastal,
  −0.013 desert).

Validation covers **95 stations, not the network**, and **nothing here
validates a projected value** — LOCA2 historical ends in 2014.

## Known limitations

* **A percentile series is not a member.** The percentile is taken across
  members independently at each timestep, so a p83 series is a rotating
  envelope no model produced. Day-to-day variability is damped relative to
  every member. Driving a water balance with one will understate extremes.
* **Percentiles do not commute with summation.** Summing daily `eto_mm_p83`
  over a year does not give `annual_mm_p83` — measured on a synthetic
  25-member ensemble, the daily sum overshoots by +50.6% and the p5 sum
  undershoots by −75.3%.
* **4 stations are sampled from a neighbouring cell** — Point San Pedro,
  Torrey Pines, Pacific Grove, Santa Barbara II, all on ocean cells, all
  resolved within one grid ring. `off_grid_substituted == False` recovers the
  strict 257-station subset. `elev_m` is the station's, never the cell's.
* **11 stations carry `coastal_damping`** — descriptive, not corrective. LOCA2
  damps warming at the immediate shoreline. Nine of the eleven were never
  substituted, and the most damped station in the dataset is one that was not.
* **ETo is not ETa.** Reference ET for a hypothetical grass surface, not actual
  evapotranspiration from real land cover.
* Wind is a 10 m field adjusted by FAO-56 eq. 47; the cell's elevation is not
  the station's; soil heat flux G is taken as zero at a daily timestep.

## Verification

Every file in this release was opened and checked before publication:

* 3,132 files, 20,042,973 rows — **0 issues**: no NaN, no non-positive ETo, no
  percentile-order violations, no missing months, no duplicated or
  out-of-order dates.
* Row counts, station, scenario, horizon and `n_members` all match what each
  file's path claims.
* All 3,132 manifest digests re-verified from scratch; `SHA256SUMS.txt`
  verifies with `sha256sum -c`.
* The tree reconciles against the root CSVs exactly (1,827 / 21,924 rows).

To verify a download:

```bash
tar -xzf eto_library.tar.gz && cd eto_library
sha256sum -c SHA256SUMS.txt
```

## Distribution

Distributed **as a versioned release artifact, not committed to the
repository** — the same convention as the weather library (proposal 0003 v2
Q4). `dist/` stays gitignored.

- **GitHub Release** — `eto-library-v0.2.0`, carrying `eto_library.tar.gz`
  (317 MB, expands to ~1.5 GB), `SHA256SUMS.txt` and the bundle `README.md`.
- **Zenodo** — the same tarball, archived with a citable DOI:
  <https://doi.org/10.5281/zenodo.22906386> always resolves to the latest
  version; v0.2.0 itself is <https://doi.org/10.5281/zenodo.23465320>.

The repo tracks the *generator* (`scripts/build_eto_library.py`,
`scripts/run_eto_library_ec2.sh`), never the data.

## Citation

> cal-resilience. (2026). *Projected reference evapotranspiration at CIMIS
> station locations v0.2.0* [Data set]. Zenodo. https://doi.org/10.5281/zenodo.22906386

Also cite the observational and climate sources, per DWR's supplied form:

> California Irrigation Management Information System. California Department of
> Water Resources. https://cimis.water.ca.gov. Accessed [Month Day, Year].

plus **Cal-Adapt / LOCA2-Hybrid** as the climate input and **ASCE-EWRI (2005)**
for the reference-evapotranspiration equation.

DWR were asked for a preferred citation form and replied on 2026-09-14 that
they have none standardised, suggesting the above.

## License

- **Framework code and documentation:** BSD 3-Clause (see `LICENSE`).
- **The ETo data:** **CC-BY-4.0**. Reuse freely *with attribution* — cite this
  data release and credit the underlying **Cal-Adapt / LOCA2-Hybrid** source
  and **DWR CIMIS** for the station network and the observations the
  implementation was validated against.
