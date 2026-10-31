# Projected reference ETo at CIMIS station locations — what the dataset can and cannot claim

Companion to dev#257. This
is the source for the documentation that **ships with** the dataset. The
artefact goes out as a GitHub Release plus a Zenodo DOI, so nobody downloading
it can follow a link into this repository — every caveat below has to travel
with the data, not be findable from it.

## What the dataset is

Daily **ASCE-EWRI (2005) reference evapotranspiration** for a standard grass
surface, computed from LOCA2-Hybrid downscaled climate projections at the
coordinates of DWR CIMIS weather stations, under SSP scenarios.

## What it is not

**ETo is not ETa.** This is *reference* ET for a hypothetical, well-watered
grass surface — the input a water balance or a drought index needs. It is not
actual evapotranspiration from real land cover, which depends on crop type,
canopy state and water availability. Satellite products such as OpenET measure
ETa. The two are routinely confused, and a user substituting this for ETa will
be wrong by a large and variable margin.

## The three things a user must know before comparing to CIMIS

The natural first check anyone will run is to compare these values against the
CIMIS observation at the same station. Three separate effects sit between the
two numbers, and none of them is an error.

### 1. LOCA2-driven ETo runs about 5.5% high

Measured over 95 stations and 434,611 station-days, 1995–2014
([run 015](../prototype_runs/015_loca2_eto_vs_cimis.md)):

| | |
|---|---|
| monthly mean bias | +0.199 mm/day, r = 0.976 |
| annual total | **+5.5%**, r = 0.943 |
| interannual variability | ratio 0.93 — LOCA2 under-disperses by ~7% |

The seasonal cycle is reproduced almost exactly. The magnitude runs high, and
the year-to-year spread is slightly narrow.

> **Correction (2026-09, dev#332 / dev#340 — supersedes the paragraph below).** The CIMIS
> *ground-truth* attribution reverses the POWER-based reading. Against measured
> station data the FAO-56 10 m→2 m wind adjustment is ~correct (**+3.6%** vs
> CIMIS-measured 2 m wind) and contributes **≈0% to the mean ETo bias** — though it
> carries large per-station scatter (±25%) over complex terrain, confirming the
> documented "least reliable over complex terrain" caveat as a *site* error, not a
> portfolio bias. The high bias is instead a **composite** of a warm-temperature
> (−2.2%), high-solar (−2.0%) and dry-humidity (−1.7…−2.4%) bias, each ~equal. The
> solar term is **robust to a legacy-station filter** (−2.0→−2.1% on 2005–2014
> validated stations), so it is a real LOCA2 bias, not CIMIS sensor drift; the
> humidity term is partly **CIMIS oasis siting** (irrigated grass is locally moist),
> so its contribution is a ceiling. Critically, LOCA2 solar and e_a run *high* and
> *dry* against point truth — the **opposite sign** to the POWER/CERES comparison,
> whose offsets were themselves the point-vs-areal artifact. The attribution's
> daily-mean magnitude (**+11.8%**, +0.425 mm/day) exceeds the matched +5.5% below by
> **aggregation, not model**; reconciliation is tracked in dev#341.

An independent NASA POWER cross-check of the LOCA2 *inputs* (see
[`nasa_power_assessment.md`](nasa_power_assessment.md) use 1, and dev#328) attributed
this +5.5% high mainly to the framework's **FAO-56 10 m→2 m wind adjustment**,
which over-predicts 2 m wind over complex/coastal terrain (dev#317). The apparent
low biases in LOCA2 solar and humidity were read as point-vs-areal scale
artifacts of the coarse POWER/CERES comparison, not real input errors — so the
+5.5% was taken to be a property of the ETo *convention*, not the LOCA2 inputs.
**That attribution is now superseded by the CIMIS ground-truth correction above
(dev#332/dev#340); POWER, a reanalysis, had the wrong sign on both solar and humidity.**

There is a mild tendency toward larger *relative* bias at wetter stations
(+7.3% in the wettest quartile against +2.1% in the driest, correlation −0.12).
That correlation is weak and should not be used to correct anything.

### 2. We compute daily; CIMIS publishes an hourly sum

CIMIS's published daily ETo is the **sum of its hourly ETo**, verified over
47,018 station-days at 120 stations: the hourly sum and the published daily
agree to −0.000 mm/day, with 91% of days within 0.02.

This dataset computes ETo **once per day** with the daily-step ASCE
coefficients (`Cn = 900`, `Cd = 0.34`), because LOCA2 publishes daily data and
the hourly route is not available to it. ASCE-EWRI is explicit that the two
routes disagree: hourly application resolves diurnal covariance between
vapour-pressure deficit and wind that daily averaging flattens.

Driving our implementation with CIMIS's own station inputs and comparing to
CIMIS's published value isolates that difference at **−0.046 mm/day** — largest
at coastal stations (−0.088) and smallest in the desert (−0.013).

**This runs opposite to effect 1.** A user comparing a projected value to a
CIMIS observation sees the two combined, not either alone.

### 3. Validation covers 95 stations, not the network

DWR hosts two ETo products. The legacy tree publishes the retired **CIMIS
Penman** equation; `CimisPhase3/` publishes **ASCE Penman-Monteith**. Only the
latter is a valid comparator for an ASCE implementation, and it covers far
fewer stations:

| year | Phase3 (ASCE) | legacy (Penman) |
|---|---|---|
| 2000 | 60 | 115 |
| 2010 | 93 | 134 |
| 2014 | 110 | 144 |

DWR appears to have recomputed ASCE ETo only for currently-active stations.
Every station in the validation is `Active`; all 106 `Inactive` stations with
usable model data produced no comparison. So the validation covers what DWR
publishes in ASCE form for 1995–2014 — not a shortfall in this work, but a real
bound on what has been checked.

## Scenarios: all three, and not as bridges

The dataset covers **SSP2-4.5, SSP3-7.0 and SSP5-8.5** as real scenario runs.

This is worth stating because the sibling artefact does not. The California
Future Weather Library ships ssp2-4.5 and ssp5-8.5 as six-file **warming-level
bridges** — a 1.7 °C and 2.1 °C proxy — rather than SSP runs, because
Cal-Adapt's WRF *dynamical* downscaling only publishes ssp370 (proposal 0003
Q5). This dataset is built on LOCA2 *statistical* downscaling, which publishes
all three, so the bridge framing does not apply and should not be carried over
by analogy.

The historical baseline is scenario-independent and computed once.

## Ensemble: 8 or 9 of 15 GCMs, depending on the scenario

Penman-Monteith needs six LOCA2 variables — `tasmin`, `tasmax`, `rsds`,
`hursmin`, `hursmax`, `wspeed` — and their intersection is smaller than the
framework's usual ensemble. **It is also not the same across scenarios:**

| horizon set | models | simulations |
|---|---|---|
| baseline (historical) | 9 | 31 |
| ssp2-4.5 projections | 9 | **16** |
| ssp3-7.0 projections | **8** | 25 |
| ssp5-8.5 projections | 9 | **17** |
| *(temperature-only, for contrast)* | *15* | *70* |

CESM2-LENS, FGOALS-g3, IPSL-CM6A-LR, KACE-1-0-G, MIROC6 and TaiESM1 do not
publish the full PM set at all. HadGEM3-GC31-LL publishes it for ssp245 and
ssp585 but **not** ssp370, which is why ssp3-7.0 has one model fewer.

**One vote per model** ([`ensemble_handling.md`](ensemble_handling.md)
decision 2). Each model's value is its `r1i1p1f1` run's, else the median of its
runs, at every resolution (annual total, monthly mean, daily value), and the
percentiles are taken across models. The simulation counts above therefore do
not weigh in: ssp3-7.0 has the most runs but one model fewer, and it is the
smaller ensemble.

> **Changed in v0.2.0.** v0.1.0 (September 2026) took its percentiles across
> simulations, so a model with several realisations voted once per run. From
> v0.2.0 every percentile is over models.

Every row carries `n_members` (the models its percentiles were taken over) and
`n_runs` (the simulations that went in).
**Percentiles are not comparable member-for-member across scenarios within this
dataset**, nor with the framework's other projections. See
[`ensemble_handling.md`](ensemble_handling.md) and
[`drought_spei.md`](drought_spei.md).

## Coverage: 261 stations, four of them sampled from a neighbouring cell

The dataset covers every CIMIS station that publishes coordinates — **261**.
Four of them are not sampled at their own location, and the distinction is
recorded in the data rather than only here.

CIMIS stations sit where irrigation matters, and on the coast that means piers,
bluffs and spits. Four snap to a LOCA2 cell that is entirely ocean:

| station | county | coordinate | displacement |
|---|---|---|---|
| Point San Pedro | Marin | 37.9955, −122.4677 | 2.74 km |
| Santa Barbara II | Santa Barbara | 34.4056, −119.7150 | 2.87 km |
| Torrey Pines | San Diego | 32.9019, −117.2505 | 2.92 km |
| Pacific Grove | Monterey | 36.6332, −121.9348 | 3.48 km |

Coordinates are given because they are the reliable key; the names are the
`bldg_name` field of the census the prefetch writes.

An ocean cell in LOCA2 carries no data whatsoever — not zeros, not a mask to
test against, simply nothing to read. The framework's answer is the capped
nearest-land-cell substitution documented in
[`off_grid_facilities.md`](off_grid_facilities.md): take the nearest land cell
within **one ring**, and refuse beyond it. All four above are one ring away —
1/32° is ~3.1 km, and 3.48 km is one ring in latitude, so the largest of them
is at the cap rather than past it.

**That is the whole justification: a displacement of one grid cell is inside the
method's own resolution.** It is not an argument that the substitute is
equivalent, only that LOCA2 cannot distinguish them. Nothing here relaxes the
cap; a station needing two rings would have been dropped, as Catalina-like
cases are elsewhere in the framework.

### How to read the four substituted stations

**Treat them as reduced fidelity, not as equals** — but not as inflated, which
is the reading the words "sampled from a cell further inland" invite.

The *a priori* argument is that a cell one ring inland sits on the warm side of
the marine-layer boundary, the steepest ETo gradient in the state, so these four
should read high. **Measured against the built dataset, they do not.** All four
are at the bottom of their neighbourhoods: across their twenty nearest on-grid
stations they are higher than one, and their baseline values fall at the 1st,
7th, 7th and 11th percentile of the 257 on-grid stations.

The two claims are not in conflict; they answer different questions.

* *Relative to the station's true position*, the substitution plausibly biases
  warm. This is **unverifiable by construction** — there is no on-grid value at
  the true position to compare against, which is the entire reason a substitute
  was needed.
* *Relative to other stations*, these four are the most maritime sites in the
  network, and one ring inland on this coast is still a shoreline cell. They
  read low because they are cold, foggy places.

A user must therefore not treat `off_grid_substituted == True` as a warm bias to
be subtracted. The honest statement is that the value carries an unquantified
uncertainty whose sign is argued rather than observed. Anything coastal-specific
should filter them out; anything statewide can keep them.

Note also that the natural controlled comparison is not available. Santa Barbara
(on-grid, 1,172 mm/yr) and Santa Barbara II (substituted, 1,069) are 4.1 km
apart, but differ by 190 m in elevation, which enters Penman-Monteith through
pressure. No pair of stations in this dataset shares a sampling cell.

### The `coastal_damping` column

The muting described below is not confined to the substituted four, so it is
marked in the data rather than left to this memo. Every row carries:

| column | meaning |
|---|---|
| `warming_pct` | baseline → end-century change under the reference scenario |
| `warming_residual_pp` | that, minus the cross-station median |
| `coastal_damping` | `True` when the residual is ≥ 2 sd below the median |
| `damping_reference_scenario` | which scenario the above was computed on |

**The flag is descriptive, not a correction.** No ETo value is adjusted. It
marks rows whose warming sits far below the statewide distribution so a user can
see the cohort rather than discover it while sorting.

**2 sd is empirical, not conventional.** It is the tightest bar at which the
flag is 100% specific to coastal counties:

| threshold | stations flagged | in coastal counties |
|---|---|---|
| 1.5 sd | 19 | 16 / 19 |
| **2.0 sd** | **11** | **11 / 11** |
| 2.5 sd | 7 | 7 / 7 |

At 1.5 sd three inland stations leak in and the column name stops being true.
At 2.5 sd nothing is gained. Base rate for coastal counties in the network is
35%.

The eleven, under ssp5-8.5: Port Hueneme (−1.79%), Santa Barbara II (−0.75%),
Oxnard (+3.14%), Torrey Pines (+3.33%), Goleta (+4.75%), Watsonville West
(+5.01%), Watsonville West II (+5.07%), Santa Barbara (+6.00%), Watsonville
(+6.04%), Beach/Santa Cruz (+6.06%), De Laveaga (+6.52%).

**Nine of the eleven were never substituted**, and the most damped station in
the dataset — Port Hueneme — is one of them. Reading `coastal_damping` as a
consequence of the off-grid substitution gets the causality backwards; see
below.

The residual is taken against the cross-station **median**, not a regression on
baseline ETo. A regression was tried and baseline ETo explains almost none of
the variance (r = 0.14), so the fitted line is nearly constant and the median is
the same answer a reader can check by hand.

### Their warming signal is muted, and that is a coastal pattern

Baseline → end-century ssp5-8.5 for the four:

| station | warming |
|---|---|
| Point San Pedro | +11.6% |
| Pacific Grove | +6.8% |
| Torrey Pines | +3.3% |
| Santa Barbara II | −0.7% |

against a **+13.0% median** across the 257 on-grid stations. Two of the four are
statistical outliers against the on-grid trend (Torrey Pines −3.1 sd, Santa
Barbara II −4.5 sd).

That clustering is the kind of thing that looks like a sampling artefact, so it
was checked rather than assumed, and **it is not one**:

* **The most muted station in the entire dataset was never substituted.** Port
  Hueneme (Ventura), on-grid, warms **−1.79%** — a larger anomaly than Santa
  Barbara II's.
* Of the twenty most-muted on-grid stations, **thirteen are in coastal
  counties**, against a 34% base rate. The list is a roll-call of the
  shoreline: Port Hueneme, Oxnard, Goleta, Watsonville West, Santa Barbara,
  Santa Monica, Beach/Santa Cruz.
* It is not a county-wide effect that coastal stations inherit by geography.
  Coastal-county and inland medians are nearly identical (+12.66% vs +13.29%);
  the muting belongs specifically to sites **at the shoreline**.
* Low baseline ETo does not predict muted warming in general — across on-grid
  stations the correlation is only r = 0.14 — so this is not an artefact of the
  four being low-ETo sites.

The reading: LOCA2 damps the warming signal at the immediate coast, where sea
surface temperature dominates the boundary condition. The four substituted
stations are shoreline sites and behave like shoreline sites. Substitution is
not implicated.

This is an association, not a proof that substitution contributed nothing. What
it does refute is the strong form — that these four are anomalous *because* they
were substituted — since the most anomalous station in the dataset never was.

### The columns that let you do that

Every row in both CSVs carries:

| column | meaning |
|---|---|
| `lat`, `lon` | the station's true position — its identity, never moved |
| `sample_lat`, `sample_lon` | where the climate was actually read |
| `off_grid_substituted` | `True` for the four above, `False` otherwise |
| `substitute_displacement_km` | distance between the two, empty when not substituted |
| `substitute_source` | `nearest_land_cell`, or `declared` for a hand-set override |

Filtering `off_grid_substituted == False` gives a strict 257-station dataset.

**Elevation is not moved.** `elev_m` stays the station's own, because elevation
enters Penman-Monteith through atmospheric pressure and belongs to the
instrument this dataset is anchored to, not to whichever cell supplied the
weather. This is the same convention as the "Elevation" bullet below, applied
deliberately rather than by accident: the substitution moves the climate
sampling point and nothing else.

### Why this is called out at all

The first full build of this dataset shipped **257** stations, not 261. The
build script did not read the off-grid census: it snapped each station's own
coordinate, looked for cached data at a cell nobody had warmed, found none, and
dropped the station — while the data sat on disk at the substitute cell the
prefetch had already fetched. The loss was silent and it was not random. Every
station lost was coastal, and coastal is precisely where the daily-vs-hourly
convention shows its largest gap (−0.088 mm/day, against −0.013 in the desert),
so the four that fell out were the four most informative about the dataset's
own limits.

Recorded here because a reader comparing an early copy of this artefact against
a later one will find the station count changed, and that difference is a fixed
bug rather than a methodology change.

## How the bundle is laid out

    README.md                        the caveats, front-loaded
    methodology.md                   a copy of this memo, links absolutised
    LICENSE-DATA.txt                 CC BY 4.0 (data); code stays BSD-3-Clause
    manifest.csv                     one row per data file, with sha256
    SHA256SUMS.txt                   per file — `sha256sum -c SHA256SUMS.txt`
    eto_annual.csv                   all stations, all scenarios
    eto_monthly_climatology.csv      all stations, all scenarios
    <station>/station.json           station-level provenance
    <station>/baseline/              1961–1990, scenario-independent
    <station>/ssp245|ssp370|ssp585/  mid_century + end_century

**The tree is a partition of the two root CSVs, never a recomputation.** Every
per-station file is a slice of the same frame the root file is written from, so
they cannot disagree about a value. The build asserts it and a test enforces it,
because the failure mode is two numbers and no error.

**Station-first, where the weather library is scenario-first.** Deliberate, not
an inconsistency. There a file is a complete simulation input and the user swaps
whole scenario directories; here a file is a point time series and the station is
the unit — it is the join key back to CIMIS and what `off_grid_substituted`,
`coastal_damping`, `elev_m` and `sample_lat`/`sample_lon` are properties *of*.
The cost, stated in the bundle README: you cannot take "just ssp585" as a
subtree. Use the root CSVs and filter.

**`baseline/` is a peer of the SSP directories, not copied into them.** Three
byte-identical copies would invite a reader to diff them and wonder which is
authoritative, and would turn 1,827 rows into 2,610 on concatenation. A user who
extracts one scenario directory still has `warming_pct` on every row and
`baseline_annual_mm` in `station.json`.

**Station directories are `cimis{NNN}_{name}`.** The number carries uniqueness;
the name is decoration. Slugging the name alone collides on the real station
list — Lamont, Orland, Thermal, San Diego and Santa Paula are each two different
places sharing a name — and nine names contain a forward slash, which in a path
is worse than a crash.

### The daily file's percentiles are not summable

The daily series carries the same five percentiles as the annual and monthly
files, and that invites an arithmetic error the single median did not. The
percentile is taken across members independently **at each timestep**, so a p83
series is a rotating envelope no model produced.

Summing daily `eto_mm_p83` over a year does not give `annual_mm_p83`. Measured on
a synthetic 25-member ensemble, the daily sum overshoots the annual p83 by
**+50.6%** and undershoots the annual p5 by **−75.3%**. The monthly-vs-annual
reconstruction check that holds for this dataset must not be extended to daily.

## Implementation limits that bound accuracy

* **Wind height.** ASCE wants wind at 2 m; LOCA2 `wspeed` is a 10 m field
  adjusted by FAO-56 eq. 47. That correction assumes a short uniform surface
  and is least reliable over complex terrain — much of California.
* **Elevation.** Station elevation enters pressure and clear-sky radiation. The
  LOCA2 cell's elevation is not the station's, and a ~3 km cell in terrain can
  differ substantially.
* **Soil heat flux G is taken as zero**, standard at a daily timestep.
* **The implementation itself is sound.** Driven with station inputs it
  reproduces CIMIS's published ASCE ETo at −0.038 mm/day, RMSE 0.286,
  r = 0.9909 over 701,579 station-days. The caveats above are about the
  *inputs* and the *conventions*, not the arithmetic.

## What has NOT been validated

**The projections themselves.** LOCA2 historical ends in 2014, so run 015 tests
the machinery that produces projected ETo over a historical period where
observations exist. Nothing here tests a projected value, and nothing can —
that is the nature of a projection.

A user should read the +5.5% bias and the 0.93 variability ratio as properties
of the *chain* — LOCA2 inputs plus this implementation — and assume they carry
into the projected period, without evidence that they do. The CIMIS ground-truth
attribution (§1 correction, dev#332/dev#340) now locates the high bias in the LOCA2
*inputs* — warm, high-solar and dry, not the wind convention — consistent with the
implementation being sound when driven with station data (−0.038 mm/day above).

## Citation

DWR were asked for a preferred form and replied on 2026-09-14 that they have
none standardised, suggesting:

> California Irrigation Management Information System. California Department of
> Water Resources. https://cimis.water.ca.gov. Accessed [Month Day, Year].

Use that verbatim, with the access date of the archive pull the validation
rests on. The dataset must also cite Cal-Adapt / LOCA2-Hybrid as the input
source and ASCE-EWRI (2005) for the equation.

**This was the last external blocker on publication.** It is now clear.

### One thing DWR could not commit to

They will try to notify us when a date is set for ending the legacy ETo uploads,
but said plainly that it may slip their mind if the date is far out. We are on
`CimisPhase3/` so the retirement is not a risk to this dataset — but it means
the legacy tree's availability is something to re-check periodically rather than
something we will be told about.
