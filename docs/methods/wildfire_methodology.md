# Wildfire methodology

This memo documents the wildfire hazard methodology in two
deliberately separated parts:

* **§"What v0.1 ships"** describes the indicators actually computed
  by `cal_resilience/hazards/wildfire.py`: a CAL FIRE Fire Hazard
  Severity Zone (FHSZ) at-point classification and a near-field
  exposure score combining FHSZ polygons at 0–500 m (it replaced a
  0–20 km multi-ring score in October 2026; dev#375), both
  deterministic and horizon-invariant; and **compound fire-weather
  days**, projected on a disclosed 8-model ensemble (Commitment 1,
  delivered). The rating is the worst of the three, so only the
  third changes between horizons (see Limitations, item 1).
* **§"What v0.2 targets"** records the methodological commitments.
  Commitment 1 (compound triggering) is delivered and scored. Still
  to come: a fuller building-scale (0–500 m) exposure measure than
  the FHSZ-based near-field score (fuel loads, defensible space,
  building hardening), and a Pattern A continuous-ensemble
  `hectares_burned` indicator built on a Cal-Adapt fire-area
  projection. They are scoped here so that the shipped method can be
  reviewed honestly as screening level rather than as
  cal-resilience's final position.

The split is by design. The v0.1 indicators are reviewer-defensible
for *portfolio screening* (Arup Class 1: which buildings warrant
deeper assessment?). They are not reviewer-defensible for *building-
specific Class 2 risk quantification*; the v0.2 commitments are what
get cal-resilience to that level.

## What v0.1 ships

Compound triggering, as a picture. A single variable crossing its threshold is
**not** a fire-weather day; the literature (Khorshidi, Zhao, Hanley) requires
concurrent exceedance, and that is what the indicator counts.

```mermaid
flowchart LR
    subgraph B["Baseline 1961-1990, per cell"]
        BT["tasmax"] --> TT["t_thr = p85"]
        BV["VPD from tasmax + hursmin"] --> VT["vpd_thr = p85"]
        BW["wspeed"] --> WT["w_thr = p85"]
        BP["antecedent pr<br/>rolling sum"] --> PT["pr_thr = p15"]
    end

    subgraph D["Each day of the horizon, per GCM"]
        M1["tasmax > t_thr"]
        M2["VPD > vpd_thr"]
        M3["wspeed > w_thr"]
        M4["pr_ante < pr_thr"]
    end

    TT --> M1
    VT --> M2
    WT --> M3
    PT --> M4

    M1 & M2 & M3 & M4 --> N["count of masks met"]
    N --> C{"at least<br/>n_required?"}
    C -->|yes| Y["compound fire-weather day"]
    C -->|no| X["ordinary day"]
    Y --> A["annual count, then mean over years"]

    V["tasmax present?"] -.->|"no data -> NaN,<br/>not zero days"| A

    style Y fill:#5f2f1f,color:#fff
    style V fill:#333,color:#fff
```

The dashed path is not decoration. A boolean comparison makes NaN `False`, so an
empty cell would otherwise count **zero** compound days — indistinguishable from
a genuinely benign site. Validity is carried separately for exactly that reason.

### Indicator 1: FHSZ at-point classification

#### Source

The **Fire Hazard Severity Zone** layer is published by the CAL FIRE
Office of the State Fire Marshal (OSFM) under California Public
Resources Code §4201–4204 (State Responsibility Area) and §51175
(Local Responsibility Area). Most recent adoptions:

* **SRA**: April 1, 2024 statewide update
* **LRA**: March 24, 2025 recommended map (per-city council adoption)

The framework loads both SRA and LRA as a single combined GeoParquet
via `CalFireFhszSource`. Where SRA and LRA polygons overlap a
facility coordinate, the worst class wins.

#### What the FHSZ class means

CAL FIRE derives each polygon's class from a multi-factor scoring
model (`docs/hazards/wildfire.md` §"What the four classes mean"):

* vegetation type and density (fuel beds)
* topographic slope (>30% materially raises the score)
* climate / fire weather (Diablo, Santa Ana frequency)
* historical fire frequency (prior several decades)
* burning conditions and ember exposure (proximity to other
  high-severity polygons)

The output is one of four classes, mapped to LEED low/medium/high
through `config/thresholds.yaml::wildfire.fhsz_class`:

| FHSZ class       | LEED category | Mechanism                                                            |
|------------------|---------------|----------------------------------------------------------------------|
| `non_classified` | low           | Outside SRA + LRA jurisdiction (federal lands; urban LRA without VHFHSZ recommendation) |
| `moderate`       | medium        | Significant exposure; mitigation expected                            |
| `high`           | high          | Major exposure; California Building Code §7A (WUI) applies           |
| `very_high`      | high          | Extreme exposure                                                     |

#### Why FHSZ is the at-point indicator (not something climate-driven)

FHSZ is a **hazard surface**, not a climate projection. CAL FIRE
republishes it on a multi-year cadence (2007 → 2024 SRA; 2011 → 2025
LRA) but does not publish horizon-specific projections. The
framework therefore returns the same FHSZ class for baseline,
mid-century, and end-century — this is the deliberate cost of using
the State Fire Marshal's authoritative map rather than a less
authoritative but horizon-resolving alternative. Service-life
ratings from this indicator reflect today's FHSZ, which understates
climate-driven changes in fire regime. Compound fire-weather days
(Commitment 1) bring horizon variation into the rating, and set
`high` where they reach 45 days a year; the planned `hectares_burned`
indicator (Commitment 3) would add a fire-area projection beside
them.

#### Honest limitations

* **FHSZ is a hazard map, not a risk map.** A facility in
  `very_high` FHSZ with 100 ft of cleared defensible space, a Class A
  roof, and ember-resistant vents may have a lower expected loss
  than a facility in `moderate` FHSZ with cedar shake roofing
  abutting unmanaged vegetation. CAL FIRE addresses building
  vulnerability separately through CBC Chapter 7A, and the
  empirical effect is large: a quasi-experimental analysis of
  55,408 homes across 112 California wildfires found that post-2008
  Chapter 7A-compliant homes were ~40% less likely to be destroyed
  than older homes (Knapp et al., per the 2026 Elicit synthesis on
  Chapter 7A). The framework does not yet ingest 7A compliance
  data; this is a documented v0.2 gap.
* **FHSZ does not capture wildfire smoke exposure.** PM2.5 health
  risk frequently dominates building-occupant wildfire exposure in
  California — a Sacramento facility classified `non_classified`
  routinely sees hundreds of hours of unhealthy AQI from upwind
  fires hundreds of kilometres away. Smoke is handled separately
  in `wildfire_smoke_data.md`.
* **Federal lands return `non_classified` even in obvious fire
  country.** A facility inside a national forest (e.g. Big Bear Lake
  in San Bernardino NF) is not mapped by CAL FIRE because
  suppression responsibility belongs to federal agencies. The
  at-point lookup returns `non_classified`. The near-field indicator
  below compensates only where SRA/LRA polygons lie within 500 m.

### Indicator 2: near-field exposure score (0–500 m)

Decided 2026-10-16 (dev#375). It replaces the 0–20 km multi-ring score
(history below).

#### What it measures

The at-point FHSZ lookup captures only the parcel the building sits
on. A building on the edge of a zone is exposed to the fire-prone
land next to it, through radiant heat and embers. The near-field
score is the weighted FHSZ class of the land within **500 m** of the
building, the outer bound of building-scale exposure in the
literature (Commitment 2 below).

#### The three tiers (config/thresholds.yaml::wildfire.near_field_exposure_500m)

The tiers follow the physical transmission mechanisms of Beverly et
al. (2010):

| Tier                 | Inner | Outer | Weight | Mechanism                     |
|----------------------|------:|------:|-------:|-------------------------------|
| `radiant_0_30m`      |   0 m |  30 m |   0.50 | Direct flame radiation        |
| `short_spot_30_100m` |  30 m | 100 m |   0.30 | Short-range ember spotting    |
| `long_spot_100_500m` | 100 m | 500 m |   0.20 | Long-range ember spotting     |

The tiers are disjoint annuli, so no land is counted twice. Beverly
et al. state short-range spotting as 0–100 m; the radiant tier
already holds the first 30 m. The weights sum to 1 and fall with
distance, as each mechanism's ignition probability does. They are a
judgement, not a fitted value; the measured effect below shows the
categories are insensitive to them.

#### Per-class weights

Within each tier, FHSZ-class polygons contribute with the weights
the 0–20 km score used, which mirror the at-point mapping:

| FHSZ class       | Weight |
|------------------|-------:|
| `very_high`      |   1.00 |
| `high`           |   0.50 |
| `moderate`       |   0.20 |
| `non_classified` |   0.00 |

#### Score computation

For each tier `t` and FHSZ class `c`, compute the share of the tier's
**land** area in class `c`. The land comes from the California land
mask, so coastal buildings are not diluted by ocean. Where FHSZ
polygons overlap (the SRA and LRA releases cover the same land in
places), that land counts once, under its worst class, as it does
for the at-point class. The shares in a tier therefore sum to 1.

```
tier_contribution[t] = tier_weight[t] · Σ_class(class_weight[c] · area_fraction[t, c])
score = Σ_tiers tier_contribution[t]          # in [0, 1]
```

Because both sets of weights are normalised to the FHSZ class
weights, the score reads as **the average FHSZ class weight of the
land around the building**, nearest land weighted most.

Implementation: `CalFireFhszSource.multi_ring_exposure` (a generic
concentric-ring routine) in EPSG:3310, called by
`wildfire.py` with the tiers above.

#### Score-to-category mapping: anchored to the FHSZ classes

Two cutoffs in `config/thresholds.yaml::wildfire.near_field_exposure_500m`:

* `medium_lower_bound: 0.20`: score in [0.20, 0.50) → medium. The
  surroundings are, on average, at least as hazardous as land that
  is entirely Moderate.
* `high_lower_bound: 0.50`: score ≥ 0.50 → high. The surroundings
  are, on average, at least as hazardous as land that is entirely
  High.

The bands are not fitted to a distribution. They restate the at-point
mapping (moderate → medium, high → high) for an area, so a building
whose whole near field is one class gets the same category from both
indicators.

#### Measured effect (statewide-run-018, 26,285 facilities)

Run-018 and the run it is compared with read the same pinned input
layers (`input-layers-2026-10-16`) and the same facilities, so the
difference is the indicator change alone.

| | low | medium | high |
|---|---:|---:|---:|
| near-field score alone | 18,655 | 1,960 | 5,670 |
| wildfire service life with the 0–20 km rings | 441 | 4,136 | 21,708 |
| wildfire service life with the near-field score (run-018) | 1,388 | 5,918 | 18,979 |

- **2,953 facilities (11.2%) change category:** 2,006 high → medium,
  723 high → low, and 224 medium → low. No other hazard changes.
- **No facility moves up.** For this portfolio the near-field score
  never sets a service-life category on its own: where it is the
  highest of the three indicators, the compound fire-weather term
  ties it. It sets the current-period category alone for 33
  facilities, buildings at a zone edge whose at-point class is lower
  than the land next to them.
- **Inside 500 m, FHSZ mostly agrees with the at-point class.** The
  change is therefore the removal of the km rings (dev#375).
- **Robustness:** in the design measurement, equal tier weights or
  the old 0.10 / 0.30 bands moved the count by under 2%. The choice
  among them is not what moves the result.
- **These are run-018's counts,** with the fuel-dryness test as coded
  then. With the corrected test (Commitment 1, correction 2026-12-03),
  statewide-run-019 reads 2,129 / 16,574 / 7,582 at service life, and
  the near-field score is the governing metric for 78 (run 023 memo).

The design measurement made before the indicator was adopted used
an older copy of the FHSZ layer than the pinned snapshot. It
reported 2,937 changes, with 16 facilities held up by the
near-field score alone; on the pinned snapshot those 16 do not
occur.

#### Honest limitations of the near-field score

* **FHSZ is the hazard surface.** The score inherits FHSZ's
  resolution and its federal-land gap. It measures fire-prone land
  near the building, not fuel load, defensible space or building
  hardening; those are the remaining parts of Commitment 2.
* **No terrain or wind.** Land upslope or upwind contributes the
  same as land downslope or downwind.
* **No urban-fabric discounting.** Paved or irrigated land inside an
  FHSZ polygon counts at the polygon's class.
* **Coordinate precision matters.** At 30 m, a geocode on the wrong
  side of a street changes the radiant tier. SPI coordinates are
  building points; geocoded portfolio rows are less certain.

#### History: the 0–20 km multi-ring score (retired)

From prototype run 002 to statewide-run-017, the second indicator
was a weighted FHSZ share in four rings at 0–2, 2–5, 5–10 and 10–20
km (weights 1.0 / 0.5 / 0.2 / 0.05, bands 0.10 / 0.30). It was added
because at-point FHSZ missed fire-prone land around buildings such
as the downtown Santa Rosa prototype site (2017 Tubbs fire). The literature
synthesis behind Commitment 2 found **no published research
characterising building-scale exposure at 2–20 km**: those distances
describe the likelihood of fire reaching a community, not the
exposure of a building. The score governed or co-governed 15,201
wildfire categories in run-016 while measuring something the memo
does not claim. It was retired on 2026-10-16 (dev#375). No reported
regional-context version was kept.

### Combined wildfire rating

Deterministic wildfire rating = **worst of (at-point category,
near-field category)**. A facility with at-point=`non_classified`
(low) but a near-field score of 0.25 (medium) gets a `medium`
rating; a facility already at-point=`very_high` (high) keeps its
high regardless of the near-field score. The compound fire-weather
indicator (Commitment 1) is then combined worst-of at every
percentile.

The at-point and near-field indicators are deterministic and
horizon-invariant: at every percentile they give the same category,
and on their own they carry `deterministic_categorical=True`, which
the LEED writer renders as `robust (deterministic)`. Compound
fire-weather days carry the 8-model ensemble, so the combined rating
has a real p17 / p50 / p83 range and an agreement flag
(`ensemble_handling.md` decision 1) wherever fire weather sets or
ties the category, e.g. `[low, medium, high]`. A facility whose
category is set by FHSZ alone keeps a flat range such as
`[high, high, high]`.

## What v0.2 targets

The v0.1 indicators above are screening-level (Arup Class 1). They
do not meet cal-resilience's stated methodological position for
building-specific wildfire risk assessment, which has three
commitments, reproduced here as
v0.2 work.

### Commitment 1: compound triggering, not single-variable thresholds

Wildfire ignition and propagation in California are governed by
the **concurrent exceedance** of several climate variables:
* high temperature
* low atmospheric humidity (high vapour-pressure deficit; low
  dewpoint depression)
* high sustained wind, plus elevated gust intensity
* low fuel-moisture content (cumulative precipitation deficit)
* low ignition-suppression capacity (drought-indexed)

A single-variable threshold (e.g. "Tmax > 35 °C" or "RH < 15%")
will identify any single hot day, dry day, or windy day, including
many that pose no meaningful fire-weather risk. The 2026 Elicit
synthesis on climate-risk threshold calibration across 500 screened
papers concluded that for wildfire specifically:

> "Empirical evidence consistently shows that single-variable
> thresholds are insufficient: concurrent exceedance of moderate
> thresholds on temperature, fuel moisture, and wind speed predicts
> severe events far better than any individual variable at extreme
> values."

The cal-resilience v0.2 commitment is therefore to **construct the
wildfire-weather indicator as a count (or frequency) of days where
multiple fire-weather variables concurrently exceed their
respective thresholds**. Three published California-relevant
frameworks anchor the design space, each with operational threshold
values:

#### Khorshidi et al. (2020) — Concurrence Framework

Khorshidi MS, Dennison P, Nikoo M, et al. (2020). *Increasing
concurrence of wildfire drivers tripled megafire critical danger
days in Southern California between 1982 and 2018.* Environmental
Research Letters. <https://doi.org/10.1088/1748-9326/abae9e>

Demonstrates empirically that very large fires in Southern
California are more strongly associated with multiple drivers
exceeding **moderate** thresholds concurrently than with any single
driver at an extreme level. Headline finding: the number of
concurrent-threshold-exceedance days has **tripled** between 1982
and 2018, a quantitative anchor for the climate-change-driven
fire-weather signal cal-resilience needs to capture.

Operational thresholds: wind speed > 2.3 m s⁻¹ jointly with
temperature and moisture thresholds. Method: piecewise linear
regression on fire records 1992–2015 to identify changepoints
where cumulative fire size accelerates.

#### Hanley (2023) — random-forest + SHAP threshold identification

Hanley H (2023). *Environmental Influences on Large Daily Wildfire
Growth in California.* SJSU dissertation.
<https://doi.org/10.31979/etd.5znn-tm8p>

Random-forest model fit on 16,013 California wildfire days
(2003–2020) with SHAP-value attribution and LOWESS smoothing to
identify threshold inflection points. Validation: ROC AUC = 0.831
for large-daily-growth prediction.

Operational thresholds (concurrent regime):
* 100-hour dead fuel moisture < 10%
* maximum air temperature > 75 °F (~24 °C)
* 0–10 cm soil moisture < 12%

#### Zhao et al. (2025) — Optimal Path Threshold (OPT) method

Zhao B, Horvat C, Gao H (2025). *An optimal path threshold method
for rigorously identifying extreme climate events.* Environmental
Research Letters. <https://doi.org/10.1088/1748-9326/adae24>

Dynamic-programming threshold selection that adaptively identifies
a comparable number of events at each severity level, making
threshold identification responsive to the severity being studied
rather than fixed *a priori*. Applied to California compound
hot–dry–windy events.

Operational thresholds for "extremely severe" events (all three
concurrent):
* 96th-percentile air temperature (30.3 °C)
* 96th-percentile vapour-pressure deficit (3.5 kPa)
* 88th-percentile wind speed (3.3 m s⁻¹)

#### Implementation — delivered

Compound triggering is implemented as the mean annual count of days on
which **at least 3 of 4** fire-weather variables concurrently exceed their
**location-specific baseline percentile** (the Khorshidi "concurrent
moderate thresholds" design, using the LOCA2-Hybrid variables available):

* `tasmax` > baseline p85
* vapour-pressure deficit (from `tasmax` + relative humidity) > baseline p85
* 10 m wind speed > baseline p85
* fuel-dryness: 180-day antecedent precipitation below its baseline p15
  (30 days through statewide-run-018; see the correction below)

Thresholds are pooled per cell from the 1961–1990 historical baseline (the
same construction as the extreme-heat EHT), so the indicator self-calibrates
to local climate and the count rises as more days cross the fixed baseline
over the horizons. Each GCM member's count is computed independently, then the
17/50/83 primary + 5/95 overlay bracket is reported per `ensemble_handling.md`,
and the per-percentile category is combined **worst-of** with the deterministic
FHSZ + near-field layers — making wildfire a hybrid whose climate signal
*projects* while its at-point layers stay horizon-invariant. Fuel-moisture is
not directly available in LOCA2-Hybrid; the antecedent-precipitation deficit is
its proxy. All thresholds, `n_required`, the percentile, and category cutoffs
live in `config/thresholds.yaml::wildfire.compound_fire_weather_days`. Computation in `wildfire.py::_compound_triggering`, with
the primitives `vapor_pressure_deficit` and `annual_concurrent_exceedance_days`
in `hazards/_climate_utils.py`. When Cal-Adapt data is unavailable the hazard
falls back to the deterministic FHSZ + near-field result (never hard-fails on climate).

A single-variable threshold would be methodologically indefensible,
which is why the framework shipped no climate-driven wildfire
indicator until this compound one was delivered.

#### The compound indicator rests on a reduced ensemble — added 2026-10-05

Compound triggering needs `tasmax`, `hursmin`, `wspeed` and `pr` together.
LOCA2 publishes all four for **9 GCMs historical and 8 under SSP3-7.0**.
CESM2-LENS, FGOALS-g3, IPSL-CM6A-LR, KACE-1-0-G, MIROC6 and TaiESM1 lack the set,
and HadGEM3-GC31-LL has no SSP3-7.0. Compound triggering has no all-model
form, so the indicator is scored under the disclosed reduced-ensemble exception
in [`ensemble_handling.md`](ensemble_handling.md) decision 3. Provenance
carries `reduced_ensemble: true`, and the workbook's `ensemble_gcms` column
reads "8 (reduced: wspeed, hursmin)".

Four of the six missing models are high climate-sensitivity. The projection
therefore likely *understates* future fire weather, and that matters here:
compound days are the only part of the rating that changes with the horizon.
In statewide-run-020 they set the category of 9,754 of the 11,304 `medium`
facilities at mid-century and add 920 `high` facilities by 2070–2099
(Limitations, item 1). (Earlier runs reported a larger step, e.g. run 014:
13,382 → 20,543 `high`; the fuel-dryness test was decided by rounding through
statewide-run-018, see the correction below.)

A second, independent reason points the same way. The Fifth Assessment
Pyregence report (CEC-500-2026-028, Appendix C) finds that the downscaled
projections are too moist and miss the observed long-term decline in relative
humidity, a trend error that bias correction cannot remove. The VPD term reads
`hursmin` against a per-cell baseline percentile, which removes an offset but
not a missing trend. See [`loca2_bias_exposure.md`](loca2_bias_exposure.md),
"Minimum humidity misses the observed drying trend". Neither effect is
corrected or sized here.

#### Correction (2026-12-03): the fuel-dryness test through statewide-run-018

Through **statewide-run-018** the fuel-dryness test was decided by rounding.
The 30-day antecedent sum came from a moving sum that adds each new day and
subtracts the one leaving, so a rain-free window kept a residue of about
±1e-10 from earlier rain instead of 0. Most of California has rain-free 30-day
windows on far more than 15% of baseline days, so the true baseline p15 is
exactly 0 and "below the p15" can never hold. The coded threshold was one of
the residues instead, and whether a dry day counted depended on its sign.

Measured on 1,781 cached cells (all with the four variables), the true p15 is
above zero in 11% of cells on a 30-day window, 36% on 60 days, 72% on 90,
95% on 120 and 100% on 180. On any window shorter than 180 days the fourth
variable works in some regions and silently not in others. Counting a
rain-free window as dry (≤ instead of <) does not rescue 30 days: the test
then holds through most of every summer and the count measures the dry season.

Since 2026-12-03 the sum is exact (a rain-free window is 0) and the window is
**180 days**, the shortest with a working test in every cell. The partial sums
at the start of each horizon (it is rolled on each horizon's slice) change the
statewide median by under 0.1 day a year against a sum rolled across horizon
edges.

The bands follow. Building-weighted p50 compound days a year, statewide
(25,075 buildings scored in their own cell):

| Test | 1961–1990 | 2031–2060 | 2070–2099 |
|---|---|---|---|
| As coded through run 018 | 16.4 | 30.4 | 36.0 |
| Exact, 180 days | 11.2 | 21.8 | 29.2 |

The old bands, 15 and 30 days, sat 1.3× above the corrected baseline: no
building would read low at end-century. The bands are now **22 and 45 days**,
2× and 4× the 11.2-day baseline median, the convention of the extreme-heat
and SPEI-12 bands. End-century p50 wildfire category, worst-of with the fire
hazard zone and the 0–500 m measure (% low / medium / high):

| | Compound alone | Combined |
|---|---|---|
| Run 018 (30 days as coded, 15/30) | 7.6 / 25.4 / 67.0 | 4.8 / 22.4 / 72.8 |
| 180 days, 22/45 | 12.4 / 83.9 / 3.8 | 8.2 / 62.8 / 29.0 |
| Static layers alone | | 69.3 / 5.3 / 25.4 |

Run 018's compound indicator alone set the service-life wildfire category for
17,650 of 26,285 buildings (12,186 high, 5,464 medium). Most of that `high` was
the residue. With the corrected test the climate signal moves buildings from
low to medium, and `high` comes mainly from the hazard zone and the
near-field measure. Measured with `scripts/measure_fuel_dryness.py`; the
first statewide run with the corrected test is statewide-run-019.

#### Baseline for the bands: building locations, not all land

**Decision (December 2026):** the bands stay at 22 and 45 days, from the 11.2-day
median at building locations, for buildings and census tracts alike.

**Why it came up:** the tract surface's band check (tract-run-001, all 43,002
LOCA2 land cells, 8 GCMs) puts the 1961–1990 median at **9.4 days**, 0.84 of
the stated 11.2. Bands derived the same way from all land would be 19 and 38
days. The heat and drought bands passed the same check (7.2 days against 7.3;
0.060 against 0.067).

**Why the bands stay:** one set of bands keeps building and tract categories
comparable, which is the rule for every Pattern A hazard
([`tract_surface.md`](tract_surface.md) §5: bands are not refit for tracts).
State buildings sit where people are, and the gap is less than a category's
width. Refitting only this hazard, only on land, would make it the one hazard
with a different baseline.

**Alternatives considered:** move to 9.4 everywhere (cleaner basis; some
buildings move up a category, so it needs a re-run and a new run memo); 9.4 for
tracts and 11.2 for buildings (rejected: the same place could get two
categories).

**Revisit when:**
- the bands of all Pattern A hazards are recalibrated together. Use one basis
  for all of them, and consider all land then;
- the building portfolio changes enough that its median moves more than about
  2 days from the land-wide median (the gap is 1.8 days now);
- the compound test, its window or its inputs change (for example a corrected
  humidity input, #106), since the baseline must be measured again anyway;
- tracts become the primary published surface.

### Commitment 2: building-scale exposure (0–500 m)

The cal-resilience commitment is to **a building-scale exposure
framing operating at 0–500 m**, the empirically defensible
distance scale for building-vulnerability indicators in the WUI.
Its first part is implemented as Indicator 2 (the near-field score,
2026-10-16), with FHSZ as the hazard surface. Fuel loads, defensible
space and building hardening remain v0.2 work.

#### Physical-mechanism basis (sub-kilometre scales)

A 2026 Elicit literature synthesis across 500 screened papers
established that building-scale wildfire exposure operates almost
exclusively within sub-kilometre distances, anchored to three
distinct physical transmission mechanisms:

* **Direct flame radiation** — sufficient to ignite typical
  exterior wood surfaces only out to **~40 m**. The SIAM modelling
  result that radiant heat is insufficient beyond 40 m is the
  upper-bound finding cited across multiple WUI structure-loss
  analyses.
* **Short-range ember spotting** — largely exhausted within
  **~100 m**, dominating ignition for nearby structures.
* **Long-range ember spotting** — extends to roughly **~500 m**;
  beyond this distance, firebrands can still travel kilometres
  but the per-firebrand ignition probability drops sharply enough
  that the literature treats 500 m as the practical building-
  exposure outer bound.

Studies operating at distances beyond ~500 m (e.g. probabilistic
burn-probability models, WUI landscape classification using radii
up to 2.5 km) describe **the likelihood of fire arriving at a
community**, not the **physical intensity of exposure experienced
at a building**. This is the central distinction between
fire-propagation modelling (regional scale) and building-exposure
modelling (sub-kilometre scale).

#### Multi-ring frameworks already in the literature

The near-field ring framework is not a novel
construction; it follows several published precedents, all at
sub-kilometre scales:

* **Beverly et al. (2010)** — three-tier physical transmission
  framework: radiant heat at 0–30 m; short-range spotting at
  0–100 m; longer-range spotting at 100–500 m. This is the
  closest analog to the v0.2 framing.
* **Suárez-Seoane et al. (2025)** — six-ring exposure system
  extending to 1,000 m.
* **Menemenlis et al. (2023)** — four near-field defensible-space
  rings at 2 m, 5 m, 10 m, and 30 m.

Indicator 2 follows Beverly et al.'s three-tier partitioning as
disjoint annuli (0–30 m, 30–100 m, 100–500 m), each weighted to its
dominant ignition mechanism (radiant heat, short-range spotting,
long-range spotting).

#### Why the 0–500 m framing matters: ember-attack dominance

Multiple post-fire studies converge on **ember attack as the
dominant structure-ignition mechanism**:

* The 2017 Tubbs Fire fragility analysis found a stronger
  relationship between **ember exposure** and structure destruction
  than between flame length and destruction.
* The Angora Fire structure-loss reconstruction documented that
  **61% of houses directly exposed to embers were destroyed**.
* Ember-zone modelling at building-specific resolution captures
  effects of roof geometry, wind angle, inter-building spacing,
  and architectural features (dormers, eave construction) that
  landscape-scale FHSZ classification cannot resolve.

A 0–500 m framing is the scale at which these mechanisms operate;
2–20 km is not.

#### Inputs and integration

Implementation will likely combine high-resolution fuel-load
surfaces (LANDFIRE FCCS or equivalent), defensible-space buffer
analysis, and Class 2 site-specific structural surveys (CBC §7A
compliance, roof material, vent screening, eave construction).
Pairing structural hardening with defensible space has been
estimated to reduce losses by up to ~52% in modelling studies,
informing the v0.2 indicator's expected dynamic range.

The 0–20 km multi-ring indicator was **retired** when the near-field
score replaced it (dev#375). Its distances describe fire reaching a
community, not exposure at a building, and a screening category
should not rest on a measure the methodology does not claim.

### Commitment 3: Pattern A hectares_burned

LEED v5's wildfire indicator list includes `hectares_burned`: mean
annual modelled hectares burned within a (currently configured)
~10 km buffer. This is a Pattern A continuous-ensemble indicator
that pairs naturally with a Cal-Adapt fire-area projection product
(Williams or Westerling fire-area projections, or equivalent) and
produces horizon-specific values (baseline, mid-century, end-
century).

Pattern A wiring will follow the convention in
`ensemble_handling.md`: 17/50/83 primary bracket + 5/95 overlay,
equal-per-GCM weighting, all-15-GCM selection. The v0.2 commitment
is to wire `hectares_burned` as a third wildfire indicator
alongside `fhsz_class`, `near_field_exposure_500m` and
`compound_fire_weather_days`, with the combined wildfire rating
becoming the worst of all four at each percentile.

It would be a second projecting indicator beside compound fire-weather
days, and the first built on modelled fire area rather than fire
weather.

## How this maps to LEED v5

LEED v5 lists wildfire as one of 16 climate-resilience hazards. The
Climate Resilience Assessment template asks each project to score
wildfire on the standard low/medium/high scale across seven
dimensions (current, service-life, exposure, sensitivity, adaptive
capacity, risk, potential impact). The v0.1 framework populates
those columns for every facility in the portfolio, anchoring the
exposure-side severity to the combined `worst of (fhsz_class,
near_field_exposure_500m, compound_fire_weather_days)` rating.

The LEED columns most directly tied to this methodology:

* **current** and **exposure** — the combined rating at 1961–1990
* **service life** and **risk** — the combined rating at 2070–2099

Climate change reaches these columns only through compound
fire-weather days; the FHSZ and near-field parts are today's map at
every horizon (Limitations, item 1).

LEED v5 does **not** require compound-triggering or 0–500 m
exposure at any tier; both are cal-resilience methodological
commitments beyond the LEED minimum. Reviewers should read v0.2
work as cal-resilience raising the methodology bar, not as
catching up to a published requirement.

## Limitations (lead with these for external review)

> **Correction (2026-12-14).** Until this date the overview and item 1
> below described compound fire weather as future work and wildfire
> scores as climate-invariant. Compound fire-weather days have been
> scored since they were delivered (Commitment 1); the text now
> describes the shipped method. No result changes.

1. **Through mid-century, the `high` group comes only from today's
   FHSZ map.** CAL FIRE
   does not project FHSZ, and the near-field score is built on it,
   so both are the same at every horizon. Climate change enters the
   rating only through compound fire-weather days. In
   statewide-run-020 (26,285 facilities):

   | | low | medium | high |
   |---|---|---|---|
   | 1961–1990 | 18,073 | 1,550 | 6,662 |
   | 2031–2060 | 8,319 | 11,304 | 6,662 |
   | 2070–2099 | 2,129 | 16,574 | 7,582 |

   The 6,662 `high` facilities are the same at mid-century, every
   one set by `fhsz_class`. Fire weather sets the category of 9,754
   of the mid-century `medium` facilities, and reaches its `high`
   band (45 days a year) at 920 facilities, only by 2070–2099. So
   the column shows climate change mainly as movement from `low` to
   `medium`, and it likely understates it: the compound ensemble
   lacks four of the high-sensitivity models, and the 22 / 45-day
   bands are screening conventions. A facility with no FHSZ land at
   the point or within 500 m cannot reach `high` until fire weather
   does. The planned
   `hectares_burned` indicator (Commitment 3) would add a fire-area
   projection beside compound days.
2. **The near-field score measures fire-prone land, not fuel or
   building vulnerability.** It uses FHSZ as its hazard surface (see
   Indicator 2 and Commitment 2). It is useful for "which facilities
   warrant Class 2 review?", less useful for "what is this
   building's expected wildfire loss?".
3. **FHSZ is a hazard map, not a risk map.** Building-side
   vulnerability (CBC §7A compliance, defensible space, ember-
   resistant vents) is not ingested in v0.1.
4. **No terrain, wind, or urban-fabric awareness in the near-field
   computation.** Same straight-line distance contributes the same
   regardless of slope, wind direction, or intervening
   non-combustible surfaces (paved areas, freeways, large
   irrigated parks).
5. **Coastal land is clipped with a statewide mask.** Near-field
   tiers are measured on land only (California land mask). An
   island facility's tiers do not reach the mainland at 500 m, so
   the v1 single-polygon mask is sufficient.
6. **Federal lands return `non_classified` even when in obvious
   fire country** (FHSZ is not published by CAL FIRE on FRA
   lands). The near-field indicator compensates only where SRA/LRA
   polygons lie within 500 m.

## References

### v0.1 implementation

* CAL FIRE Office of the State Fire Marshal, *Fire Hazard Severity
  Zones*:
  <https://osfm.fire.ca.gov/what-we-do/community-wildfire-preparedness-and-mitigation/fire-hazard-severity-zones>
* California Public Resources Code §4201–4204, §51175.
* California Building Code Chapter 7A (WUI construction).
* Koo et al. (2010), *Firebrands and spotting ignition in
  large-scale fires* — empirical basis for multi-km ember-cast
  distances (fire-propagation context, *not* building-scale
  exposure; see v0.2 anchor citations below for the latter).
* Caton et al. (2017), *Review of pathways for building fire
  spread in the wildland urban interface* — typology of WUI
  ignition modes.

### v0.2 building-scale exposure: anchor citations

Derived from the 2026-06-12 Elicit syntheses on (a) multi-scale
wildfire exposure analysis and (b) ember-zone vs. FHSZ assessment,
both held internally (out-of-tree). The listing pins the empirical
anchors for the 0–500 m framing. A DOI is given where the entry has
been traced to its publication; the other entries are cited as the
syntheses reported them and have not been traced.

* **Beverly JL, Bothwell P, Conner JCR, Herd EPK (2010).** *Assessing
  the exposure of the built environment to potential ignition sources
  generated from vegetative fuel.* International Journal of Wildland
  Fire 19(3), 299–313. <https://doi.org/10.1071/WF09071>. Three-tier
  physical transmission framework (radiant heat 0–30 m; short-range
  spotting 0–100 m; long-range spotting 100–500 m). The basis of the
  near-field tiers (Indicator 2).
* **Suárez-Seoane et al. (2025)** — six-ring building-scale
  exposure system to 1,000 m.
* **Menemenlis et al. (2023)** — four near-field defensible-space
  rings (2, 5, 10, 30 m).
* **Tubbs Fire (2017) fragility analysis** — empirical evidence
  that ember exposure has a stronger correlation with structure
  destruction than flame length.
* **Angora Fire (2007) structure-loss reconstruction** — 61% of
  ember-exposed houses destroyed.
* **SIAM modelling** (the Structure Ignition Assessment Model; Cohen
  JD (2004), *Relating flame radiation to home ignition using
  modeling and experimental crown fires*, Canadian Journal of Forest
  Research 34(8), 1616–1626, <https://doi.org/10.1139/x04-049>) —
  radiant heat insufficient to ignite typical wood exteriors beyond
  ~40 m.

### v0.2 building vulnerability (Chapter 7A) anchor

* **Knapp et al. (per 2026 Elicit Chapter 7A synthesis)** —
  quasi-experimental analysis of 55,408 homes across 112 California
  wildfires: post-2008 Chapter 7A-compliant homes are
  ~16 percentage points (40%) less likely to be destroyed than
  pre-2008 homes. Anchors the magnitude of the building-vulnerability
  signal that FHSZ-based exposure (at-point and near-field) cannot
  capture.

### v0.2 compound-triggering anchor citations

Derived from the 2026-06-12 Elicit synthesis on climate-risk
threshold calibration across 500 screened papers
(internal Elicit synthesis, out-of-tree). The synthesis directly anchors
each of the three design north-stars with full DOIs and
operational threshold values; the delivered indicator (Commitment 1)
follows them within LOCA2-Hybrid variable coverage.

* **Khorshidi MS, Dennison P, Nikoo M, et al. (2020).** *Increasing
  concurrence of wildfire drivers tripled megafire critical danger
  days in Southern California between 1982 and 2018.* Environmental
  Research Letters. <https://doi.org/10.1088/1748-9326/abae9e>
* **Hanley H (2023).** *Environmental Influences on Large Daily
  Wildfire Growth in California.* SJSU dissertation.
  <https://doi.org/10.31979/etd.5znn-tm8p>
* **Zhao B, Horvat C, Gao H (2025).** *An optimal path threshold
  method for rigorously identifying extreme climate events.*
  Environmental Research Letters.
  <https://doi.org/10.1088/1748-9326/adae24>

### Cross-hazard severity consistency (supplementary finding)

The same Elicit synthesis also confirmed the
cross-hazard consistency stance ("'High' does not mean the same
thing across hazards"):

> "No universal mechanism exists for ensuring that a 'high'
> severity classification carries equivalent meaning across
> heterogeneous hazard types."

This is not unique to wildfire and is relevant across the
cal-resilience hazard suite; it is noted here as a finding worth
folding into a future `cross_hazard_consistency.md` memo rather
than scattered through each hazard memo.

### Cross-references within cal-resilience

* `docs/methods/ensemble_handling.md` — 17/83 + 5/95 ensemble
  convention that v0.2 `hectares_burned` will follow.
* `docs/methods/wildfire_smoke_data.md` — separate hazard for
  PM2.5 smoke exposure.
* `docs/hazards/wildfire.md` — domain background on FHSZ and the
  near-field exposure indicator.
* `cal_resilience/hazards/wildfire.py` — current v0.1
  implementation.
* `cal_resilience/data_sources/calfire_fhsz.py` — CAL FIRE
  source adapter.
