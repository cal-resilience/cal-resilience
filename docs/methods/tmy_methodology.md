# TMY methodology and Capability B specification

This memo specifies cal-resilience's California EPW (EnergyPlus
Weather) file generation capability, the methodology behind it,
and the scope of the v0.1 deliverable. The intended reviewer is
methodologically literate building energy professionals — TMY3,
morphing, dynamical downscaling, and the WeatherShift ecosystem
should all be familiar territory. Honest comparisons against
WeatherShift ([proposal 0003 v2](../proposals/0003-future-weather-library-and-site-screening.md))
are the point of this document.

## TMY methodology

The Sandia weighted-month selection, which is what "typical" means here — a TMY
is not an average year, it is twelve real months spliced together.

```mermaid
flowchart TD
    W["Cal-Adapt WRF hourly<br/>11 variables, multi-year record"] --> LT["long-term CDF<br/>per variable"]
    W --> CY["per (year, month) CDF<br/>per variable"]

    LT --> FS["weighted Finkelstein-Schafer statistic<br/>distance between the two CDFs"]
    CY --> FS

    FS --> PICK{"for each of the<br/>12 calendar months"}
    PICK --> BEST["pick the candidate YEAR<br/>with the lowest FS"]
    BEST --> SPLICE["splice 12 real months<br/>into one 8760-hour year"]
    SPLICE --> EPW["EPW file"]

    style BEST fill:#1f4e5f,color:#fff
    style EPW fill:#1f4e5f,color:#fff
```

Each selected month comes from a *different* year, so the file preserves real
hourly sequences — diurnal cycles, storm passages, multi-day heat events — that
an averaged year would smooth away. That is precisely what a building energy
simulator needs and why averaging is not an acceptable substitute.

The splice points at month boundaries are the known artefact of the method,
inherited from TMY3 rather than introduced here.

A Typical Meteorological Year (TMY) is a single 8760-hour weather
file constructed by selecting twelve calendar months from a
multi-year historical record, one month per calendar position,
chosen to be statistically representative of long-term conditions.
The original methodology is Hall et al. 1978 [SOLMET TMY], refined
into TMY3 by NREL (Wilcox & Marion 2008) which is the current
industry reference. Building energy simulators (EnergyPlus,
OpenStudio, IES VE, eQuest) consume TMY-formatted files (typically
EPW) as standard practice for any annual energy analysis.

TMY3's "Sandia method" weighted-month selection works as follows:
for each calendar month and each candidate year in the multi-year
record, compute a weighted Finkelstein-Schafer (FS) statistic that
measures how close the month's empirical CDF for several climate
variables matches the long-term CDF. Pick the candidate year whose
month best fits the climatology (lowest FS statistic). Splice the
twelve selected months into a single 8760-hour year.

### climakitae's TMY implementation

cal-resilience's TMY capability uses
`climakitae.explore.typical_meteorological_year.TMY` directly. The
implementation:

* Pulls 11 hourly variables from the Cal-Adapt WRF dynamical-
  downscaling catalog for the requested location and time period.
* Computes the long-term CDF climatology and per-(year, month)
  CDF for each variable.
* Computes a weighted FS statistic per (simulation, month, year)
  combination — the same underlying methodology as TMY3.
* Selects the top candidate month per simulation × calendar month
  position.
* Assembles a single 8760-hour DataFrame per simulation.

The result: one TMY DataFrame per WRF simulation. cal-resilience
takes the median across simulations for each (hour, variable) cell
to produce a single ensemble-median TMY that is then written to an
EPW file via `climakitae.core.data_export.write_tmy_file`.

### Why TMY rather than morphing

WeatherShift's Weather File Module morphs an existing TMY3 baseline
file using monthly-mean climate offsets from a chosen GCM and
emissions scenario. This is the right approach when the only
available climate input is a global CMIP/CMIP6 GCM at coarse
resolution: morphing transforms a high-quality observational
baseline (TMY3) using physically meaningful offsets, preserving
the diurnal and synoptic structure of the underlying observations.

cal-resilience's input data is fundamentally different. Cal-Adapt's
5th-Assessment WRF dynamical downscaling delivers California-
specific hourly weather already produced by a regional climate
model, driven by GCMs whose monthly-mean climatology was corrected
toward ERA5 before downscaling (the a priori bias correction; see
[Underlying climate data](#underlying-climate-data)). The future
signal is already resolved at the regional scale, so morphing a
station baseline with offsets taken from this output would discard
the hourly weather the downscaling produced and keep only its
monthly means. Applying TMY methodology directly to the WRF hourly
time series produces an EPW that reflects the WRF physics directly,
including its remaining biases, without an intermediate morphing
step.

The trade-off is empirical: TMY-on-WRF preserves the physical
consistency of dynamical downscaling at the cost of ensemble breadth
(WeatherShift covers 14-21 GCMs across CMIP5 RCPs; Cal-Adapt's WRF
catalog is 4 bias-adjusted models on a single CMIP6 SSP). For
California-specific work the cal-resilience approach takes each
location's climate from the 3 km simulation itself. For global
coverage, WeatherShift is the appropriate tool. Neither product's
typical-year file is suited to extreme-event analysis; for the
cal-resilience files see "What the median does to variability"
under Ensemble handling.

## Underlying climate data

### Cal-Adapt 5th Assessment WRF catalog

* **Models**: 4 bias-adjusted WRF dynamical-downscaling
  realisations:
  * `WRF_EC-Earth3_r1i1p1f1` (ECS ~4.3 K)
  * `WRF_MPI-ESM1-2-HR_r3i1p1f1` (ECS ~2.9 K)
  * `WRF_TaiESM1_r1i1p1f1` (ECS ~4.4 K)
  * `WRF_MIROC6_r1i1p1f1` (ECS ~2.7 K)
* **Native resolution**: 3 km (the WRF `d03` California grid, which
  climakitae's TMY reads), hourly cadence.
* **Domain**: California, embedded in a wider WECC outer domain.
  Outside California, cal-resilience's EPW capability hard-fails
  with a message pointing users at WeatherShift for global coverage.
* **Bias-adjustment**: *a priori* only. Before WRF ingests a GCM,
  the GCM's climatological monthly-mean temperature, moisture,
  wind, surface pressure and sea-surface temperature fields are
  shifted to match ERA5, and the same corrections are kept for
  the future period (Pierce et al. 2023; Rahimi 2024; Rahimi et al.
  2024, GRL). The WRF output is not adjusted afterwards: the hourly
  fields climakitae's TMY reads carry WRF's own biases, including
  in variability and extremes. Cal-Adapt also publishes WRF runs
  with an *a posteriori* (post-downscaling) correction; the TMY
  does not use them. In the CEC's evaluation the a priori runs have
  much smaller historical biases than the uncorrected ones, mostly
  within observational uncertainty (Rahimi 2024).
* **Emissions scenario coverage**: `Historical Climate` and `SSP 3-7.0`
  only. Cal-Adapt does not publish WRF dynamical-downscaling for
  SSP 2-4.5 or SSP 5-8.5; the v0.1 deliverable is therefore
  SSP 3-7.0-only. SSP 3-7.0 is the cal-resilience framework's
  default planning scenario and the California state-agency
  planning convention (CDCR 2023, DSH 2024-25 Sustainability
  Roadmaps).
* **Temporal coverage**: WRF Historical Climate runs **1980-2015**;
  SSP 3-7.0 runs **2015-2100**. The hazard library's LOCA2-Hybrid
  baseline of **1961-1990** does not work here — Cal-Adapt's WRF
  catalog does not extend that far back. See "Why the EPW baseline
  differs from the hazard baseline" below.

### Why these 4 GCMs (out of CMIP6's ~50)

Cal-Adapt's dynamical-downscaling subset is much smaller than the
LOCA2-Hybrid 15-GCM statistical-downscaling ensemble the
cal-resilience hazard library uses
([`docs/methods/ensemble_handling.md`](ensemble_handling.md)).
This is because dynamical downscaling is computationally expensive
(roughly 10⁴ × the cost of statistical downscaling per model-year)
so the WRF catalog can only afford to span a small representative
subset of the CMIP6 ensemble.

The selection criteria are documented in Cal-Adapt's
About-the-Data and align with **Mahony et al. (2022)**'s North
American 13/8-model representative subset, which screens CMIP6
models on three grounds:

1. **Genealogical independence**: avoid sibling models that share
   too much code/tuning lineage. The 4 WRF models all come from
   different modeling centers (EC-Earth Consortium, Max Planck
   Hamburg, Taiwan's Academia Sinica + Central Weather Bureau,
   Japan's JAMSTEC/AORI).
2. **Historical performance over North America**: skill against
   observations for temperature seasonal cycle, precipitation
   climatology, and Pacific teleconnection patterns relevant to
   California (ENSO, atmospheric river landfall, marine layer).
3. **ECS plausibility**: equilibrium climate sensitivity inside
   IPCC AR6 WG1's *likely* 2.5–4.0 K range or the *very likely*
   2.0–5.0 K range, avoiding the "hot model" tail (Hausfather et
   al. 2022 *Nature*; Zelinka et al. 2020 *GRL*).

Three of the four WRF models — **EC-Earth3**, **MIROC6**, and
**MPI-ESM1-2-HR** — are directly in Mahony et al.'s 8-model
general-purpose North American subset
(`docs/CLIMATE_SCIENCE_DEEP.md` §5 references the full list:
ACCESS-ESM1-5, CNRM-ESM2-1, EC-Earth3, GFDL-ESM4, GISS-E2-1-G,
MIROC6, MPI-ESM1-2-HR, MRI-ESM2-0). The fourth, **TaiESM1**, is
specific to Cal-Adapt's regional focus; it is a Taiwan-developed
CESM2-family model with strong Pacific representation that
brackets the high-medium end of the ECS distribution (~4.4 K)
while staying below the AR6 "very likely" upper bound. None of
the four cross into the genuine hot-model tail (CanESM5 ~5.6 K,
UKESM1-0-LL ~5.4 K, HadGEM3-GC31-LL).

The 4 models span ECS ~2.7–4.4 K, bracketing IPCC AR6's *likely*
range (2.5–4.0 K). They are not chosen to *cover* the ensemble
spread — 4 models is far too few for a tail-statistic claim. They
are chosen to be representative samples *inside* the
observationally constrained range, where each model contributes
a physically plausible projection and the WRF dynamical
downscaling provides California-specific representation that
statistical downscaling cannot.

What this means for cal-resilience EPW consumers:

- Inter-model spread across the 4 WRF realisations is *not* a
  full uncertainty quantification. It is a constrained
  representative sample. The hazard library's 15-GCM
  LOCA2-Hybrid ensemble is the right tool for ensemble bracket
  reporting.
- The WRF subset is appropriate for the *typical-year* TMY
  product because TMY3 methodology selects representative
  months, not tail months. A 4-model ensemble averages the
  representative-month selection cleanly.
- Per-model EPW publication (a v0.2 candidate per the
  "Ensemble handling" section below) is the right next step
  for reviewers who want to inspect inter-model differences in
  the TMY output rather than the v0.1 median.

### Why the EPW baseline differs from the hazard baseline

The cal-resilience hazard library uses **1961-1990** as the
historical baseline, matching the CDCR 2023 / DSH 2024-25
Sustainability Roadmap convention and the LOCA2-Hybrid Statistical
Downscaling catalog's full historical coverage. The Capability B
EPW pipeline draws from a different Cal-Adapt catalog — the **WRF
Dynamical Downscaling** stores — whose Historical Climate window
starts in **1980**, not 1950.

The v0.1 EPW baseline is therefore **1985-2014** (30-year window
fully inside the 1980-2015 WRF historical coverage, ending the year
before the SSP runs begin so historical and projection data don't
overlap on a single year). The mid-century (2031-2060) and
end-century (2070-2099) windows under SSP 3-7.0 are unchanged —
both fit cleanly within WRF's 2015-2100 SSP coverage.

This means a "is this site at high heat risk in 2031-2060?"
hazard-screening question is answered against a 1961-1990 reference
period, while a "what does a typical year at this site look like
in 2031-2060?" weather-file question is answered against a
1985-2014 reference period. The two are intentionally different
because they're consuming different downscaling products. The
30-year window length is preserved across both for TMY3
methodological compatibility.

The pipeline includes a pre-flight period validator
(`cal_resilience.weather_library.pipeline._validate_request_period`)
that fails fast with a clear error message if a future PR
inadvertently asks for a period outside WRF's coverage. The check
exists because, prior to its introduction (2026-05-02 smoke test),
an out-of-coverage request silently truncated the climakitae fetch
and then crashed deep inside climakitae's TMY weighted-month
algorithm 30+ minutes later with an opaque `KeyError: '1-1980'`.

### Variables used

The eleven WRF hourly variables that climakitae's TMY method
loads for our v0.1 EPWs:

| WRF variable | Units | EPW column |
|---|---|---|
| Air Temperature at 2m | °C | Dry-bulb temperature |
| Dew point temperature | °C | Dew-point temperature |
| Relative humidity | 0-100 | Relative humidity |
| Instantaneous downwelling shortwave at bottom | W/m² | Global horizontal radiation (GHI) |
| Shortwave surface downward direct normal irradiance | W/m² | Direct normal radiation (DNI) |
| Shortwave surface downward diffuse irradiance | W/m² | Diffuse horizontal radiation (DHI) |
| Instantaneous downwelling longwave at bottom | W/m² | Horizontal infrared radiation |
| Wind speed at 10m | m/s | Wind speed |
| Wind direction at 10m | degrees | Wind direction |
| Surface Pressure | Pa | Atmospheric pressure |
| Water Vapor Mixing Ratio at 2m | g/kg | (used in derivations) |

Direct normal and diffuse horizontal irradiances come pre-computed
from WRF rather than being derived from GHI via Erbs decomposition
or similar. This is a methodological strength: WRF's solar
components reflect the regional model's actual radiative-transfer
calculations rather than an empirical decomposition formula.

## Climate zone framing

### Why California Title 24 climate zones

The library is framed in Title 24 climate zones because that is the
California climate framework energy modellers, HVAC engineers and state
agencies already use, so a file can be placed without translation. It is not
an internal artifact for any single portfolio. Its purpose is **risk screening
and comparing a baseline with a future period** for the same building model.
It is **not** a Title 24 compliance weather file (compliance uses the CEC's
own weather data) and not a design weather file: the ensemble median flattens
the extremes, so peak-load, sizing and design-day work need a single
simulation's weather or design conditions (see "Limitations" below and
`weather_library_methodology.md`).

**Coverage (v0.1.2):** 65 locations across all 16 Title 24 zones: the CEC's
64 reference and secondary cities plus Sacramento in CZ 12. See the
[`cal_resilience.weather_library.climate_zones`](../../cal_resilience/weather_library/climate_zones.py)
registry. The original v0.1 prototype used five of these stations, which are
still in the set:

| Zone | City | Station (IATA) | Coordinates | Elevation | Climate type |
|---|---|---|---|---|---|
| CZ 3 | Oakland | OAK | (37.7214, -122.2208) | 2 m | Marine |
| CZ 9 | Burbank-Glendale | BUR | (34.2007, -118.3585) | 237 m | Urban Mediterranean |
| CZ 12 | Sacramento | SAC | (38.5125, -121.4925) | 8 m | Northern Central Valley |
| CZ 13 | Fresno | FAT | (36.7762, -119.7181) | 101 m | Southern Central Valley |
| CZ 16 | Blue Canyon | BLU | (39.2769, -120.7100) | 1609 m | Mountain |

### Why these specific weather station coordinates

Title 24's representative cities reference specific airport
weather stations. The historical TMY3 files at these airports form
the basis for Title 24 compliance simulations across the state.
Using the same canonical airport coordinates makes
cal-resilience's WRF-based EPWs directly comparable to the
reference TMY3 files energy modelers already use (as a cross-check,
not as a replacement for them). A modeler can
compare a T24 reference TMY3 file for Oakland (OAK) against
cal-resilience's `cz03_oakland_baseline.epw` and see exactly how
the WRF downscaling differs from the pre-1990 observational
record — a clean methodological cross-check.

## Ensemble handling

The four WRF models in Cal-Adapt's 5th Assessment represent the
modeled-ensemble dimension. TMY is generated **per model**;
cal-resilience publishes the **median** (50th percentile) TMY
across the four models for each (zone, scenario, horizon) tuple.

### Median rather than mean

The TMY methodology selects representative months from
observational years; mean would mix months across models in ways
that lose physical consistency entirely (one model's January 1995
+ another model's January 2003 averaged at each hour produces a
synthetic month that doesn't physically correspond to any real
WRF realisation). Median produces an analogous compromise: the
median value at each hour-variable is not from any specific
model's TMY year. We accept this in v0.1 because:

* The deliverable is positioned for ensemble-central
  representation (matches the WeatherShift Weather File Module's
  default 50th-percentile output convention).
* Reviewers wanting per-model coherence can request individual
  model EPWs as a v0.2 enhancement — climakitae already produces
  them; the v0.1 pipeline just selects the median for the
  reviewer-facing file.
* The 17/50/83 percentile bracket used elsewhere in cal-resilience
  (for hazard indicators, per
  [`docs/methods/ensemble_handling.md`](ensemble_handling.md)) is
  the natural v0.2 enhancement: also publish 17th and 83rd
  percentile EPWs alongside the median for users who want the
  ensemble bracket.

#### What the median does to variability

Measured on the v0.1.2 baseline files on 2026-11-30 (#4;
[`weather_library_validation.md`](../weather_library_validation.md),
"Field check of the v0.1.2 files"). The four simulations choose
their typical months from different years, so at a given calendar
hour they carry different weather. The hour-by-hour median keeps
an event only where most of the four have it at the same hour.
Against 57 station-based typical years:

* no file has a calm hour, and the 99th percentile wind speed is
  5.2 m/s against 8.2 m/s at the stations;
* the day-to-day spread of dry bulb about its mean for the month
  and hour is 61 % of the stations', the 1st percentile is 1.7 °C
  milder and the 99th percentile 1.1 °C cooler;
* cloudy hours in one simulation are replaced by the clearer value
  of the others: the same median applied to a satellite-derived
  solar year raises its GHI by 4 % and its direct normal by 7 %;
* annual and monthly means are not affected.

Applying the same median to four shifted copies of a station year
reproduces most of the wind difference and all of the temperature
difference, which is how the effect is attributed to the median
and not to WRF. The bullets above ("we accept this in v0.1
because") were written before this was measured. They hold for
means and for the seasonal and daily cycles. They do not hold for
peaks: the median file is not suited to peak-load or equipment
sizing, to counting calm or windy hours, or to solar-driven loads
without correction. The 17/83 and 5/95 percentile files are built
hour by hour from the same four simulations and flatten weather in
the same way. A per-model file (`publish_per_model`, below) is one
simulation's own typical year and keeps its weather; publishing
per-model files, or selecting one representative model per
location, is the option to weigh for the next release.

### What v0.2 may revisit

* **Per-model EPWs alongside the median**. **Wired up 2026-06-10.**
  Set ``publish_per_model=True`` on the ``EPWGenerationRequest`` and
  the pipeline writes one EPW per WRF model under
  ``<output_path.parent>/per_model/`` alongside the headline
  ensemble-aggregated EPW. Per-model file names append a compact
  simulation slug (``ec_earth3``, ``mpi_esm1_2_hr``, ``taiesm1``,
  ``miroc6``) and the per-model EPW's COMMENTS 2 header records
  the single contributing simulation plus the literal
  ``per_model`` aggregation tag. ``comparison_metadata.csv`` adds
  one row per per-model EPW so the artifact remains the source of
  truth. Default ``publish_per_model=False`` preserves the v0.1
  median-only deliverable. Useful for reviewers doing ensemble-
  bracket comparison work and for energy modelers who want
  single-model coherence.
* **17/50/83 percentile EPWs**. **Wired up 2026-06-10.** Set
  ``publish_percentile_bracket=True`` on the
  ``EPWGenerationRequest`` and the pipeline writes p17 and p83
  percentile-aggregated EPWs under
  ``<output_path.parent>/percentiles/`` alongside the median
  headline (which is already p50). The p17 and p83 sidecars use
  the same per-simulation TMYs the median uses, reduced via
  ``pandas.DataFrame.quantile`` at the requested percentile;
  each sidecar's COMMENTS 2 header records its
  ``ensemble_aggregation`` token (``p17`` or ``p83``) and the
  full contributing ensemble. ``comparison_metadata.csv`` adds
  one row per sidecar with the percentile-tagged aggregation.
  Default ``publish_percentile_bracket=False`` preserves the v0.1
  median-only deliverable. Aligns with the framework's primary
  17/50/83 ensemble convention per
  [`ensemble_handling.md`](ensemble_handling.md) decision 1.
* **5/50/95 overlay EPWs**. **Wired up 2026-06-11.** Set
  ``publish_overlay_bracket=True`` on the
  ``EPWGenerationRequest`` and the pipeline writes p5 and p95
  percentile-aggregated EPWs in the same
  ``<output_path.parent>/percentiles/`` directory as the primary
  17/83 bracket. Matches the framework's overlay convention
  (IPCC AR6 "very likely range") per
  [`ensemble_handling.md`](ensemble_handling.md) decision 1.
  Independent of ``publish_percentile_bracket``; setting both
  publishes the full 5/17/50/83/95 ladder (4 sidecars + the
  median headline). The overlay sidecars use the same
  ``pandas.DataFrame.quantile`` aggregation as the primary
  bracket; each carries ``ensemble_aggregation='p5'`` or ``'p95'``
  in COMMENTS 2.
* **Warming-level-anchored EPWs**. climakitae's `TMY` class
  supports a warming-level approach (`TMY(warming_level=2.0,
  ...)`) returning a 30-year window centred on a chosen warming
  level rather than a fixed calendar period. v0.1 uses calendar
  periods (matching CDCR/DSH convention); v0.2 may add
  warming-level-anchored EPWs as a complementary product.

## Comparison with WeatherShift

This section is the most important one for external review. The
goal is to map every methodological choice to its WeatherShift
counterpart, factually and respectfully.

| Aspect | cal-resilience (v0.1) | WeatherShift Weather File Module |
|---|---|---|
| **Data generation** | Cal-Adapt 5th Assessment, WRF dynamical downscaling at 3 km, hourly | Morphing applied to TMY3 baseline using GCM monthly offsets |
| **Model generation** | CMIP6 / SSP | CMIP5 / RCP |
| **Resolution** | 3 km California-specific | TMY3-station-based, location-dependent |
| **Ensemble** | 4 bias-adjusted WRF models | 14-21 GCMs depending on product |
| **Percentile reporting** | Median (v0.1); 17/50/83 (v0.2 plan) | 10/50/90 (Weather File Module); 5/50/95 (Water Tools) |
| **Time horizons** | 1985-2014 baseline, 2031-2060 mid-century, 2070-2099 end-century | Configurable; defaults around 2050 and 2080 |
| **Domain** | California-only | Global (255 cities at last release) |
| **Best-suited for** | California-specific typical-year analysis at 3 km, Title 24 cross-checks | Typical-condition simulation, global coverage |
| **Compatible with** | Direct comparison against T24 reference TMY3 files | Direct comparison against TMY3 files (the morphing input) |

WeatherShift's own published methodology papers acknowledge
morphing's limitations regarding extremes:

> "Morphing assumes the diurnal and synoptic structure of the
> baseline TMY persists into the future, with only monthly means
> shifting. This approximation is well-suited for typical-
> condition energy simulation but does not capture changes in
> extreme-event frequency or duration." (paraphrased from Belcher
> 2005 and Dickinson & Brannon 2016 — see references)

cal-resilience's TMY-on-WRF approach takes each location's
climate from the dynamical downscaling, at the cost of ensemble
breadth. Each simulation's own typical year carries its regional
weather (Diablo and Santa Ana wind events, atmospheric river
patterns, Central Valley fog and heat domes), but the published
file is the hour-by-hour median of four such years and does not:
an event in one simulation is replaced by the ordinary conditions
of the other three (see "What the median does to variability"
above). An earlier version of this paragraph said the two
products would diverge mainly on California-specific
extreme-pattern days. With the median files they should instead
differ in the means and cycles the 3 km simulation gives each
location, and neither file represents extreme days. The two
approaches are complementary.

The cal-resilience EPWs are NOT a replacement for WeatherShift
EPWs in any context where global coverage or typical-condition
simulation is the goal. They complement WeatherShift's methodology
by providing a California-specific dynamical-downscaling-based
counterpart for users whose work is California-centric.

## Output specification

### File naming

* Baselines: `cz{NN}_{station}_baseline.epw` (e.g.
  `cz03_oakland_baseline.epw`).
* Futures: `cz{NN}_{station}_{horizon}.epw` (e.g.
  `cz12_sacramento_mid_century.epw`,
  `cz16_blue_canyon_end_century.epw`).

The single-scenario reality (SSP 3-7.0 only) means the scenario
suffix is omitted from filenames — there is no SSP ambiguity to
disambiguate. v0.2's multi-percentile or per-model expansion will
introduce additional naming dimensions.

### Directory structure

```
data/processed/weather_library/
├── README.md                        # User-facing entry point
├── methodology.md                   # Pointer to docs/methods/tmy_methodology.md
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
├── comparison_metadata.csv          # 15 rows × per-EPW provenance
└── summary_statistics.csv           # 15 rows × annual summary stats
```

### Publication channel: GitHub releases, not git-tracked

The cal-resilience EPW library is published as **a downloadable
release artifact on GitHub**, not as files committed to the git
repository. The repo tracks the *generator*
(`scripts/run_step8_epw_generation.py`), the *registry*
(`cal_resilience.weather_library.climate_zones`), and the
*methodology* (this document); the EPW binaries themselves live
on each release page.

Rationale (per proposal 0003 v2 Q4, closed 2026-06-12):

- The v0.1.x library is 207 EPWs at ~1.7 MB each = ~350 MB. That's
  borderline for git and would balloon as v0.1.x patches re-generate
  the library, as v0.2 adds optional per-model + percentile-bracket
  + 5/95 overlay sidecars (up to 9× the file count when every
  publication flag fires), and as v0.2+ widens scenario coverage.
- WeatherShift, TMYx, and Cal-Adapt's own TMY products all publish
  through release-style download pages, not through repo-tracked
  binaries. Following the convention means users can grab just the
  zones they need.
- Reviewers get a stable URL per release tag (the GitHub release
  page), with the methodology document linked alongside. The
  "downloadable EPW set keyed to a methodology snapshot" pattern
  matches the methodology-review convention proposal 0004 Track 1
  builds on.

Release artifact shape:

- Tag: `weather-library-v0.1.0-YYYY-MM-DD` (independent of the
  framework's `v0.1.0` code tag; the EPW library can be re-cut
  without re-tagging the code).
- Artifact: `cal_resilience_weather_library_v0_1.zip` containing
  the directory tree below + the two provenance CSVs.
- Release notes: the cal-resilience version + climakitae version
  used to generate (these also live in each EPW's COMMENTS 2
  header), plus a pointer to this methodology document at the
  commit-SHA the release used.

### EPW header records

cal-resilience uses climakitae's `write_tmy_file(file_ext='epw')`
to produce a syntactically valid EnergyPlus EPW. The header
records:

* `LOCATION` — `{city} (T24 {zone label}),CA,USA,cal-resilience,{IATA},{lat},{lon},{tz},{elev}`. The "T24 CZ NN" framing in the location string is the methodology hook a reviewer reads first.
* `DESIGN CONDITIONS` — `0` (none). Earlier text here said they were
  derived from the TMY data; they never were. A typical year cannot give
  design values (the 99.6% and 0.4% conditions need the full multi-year
  hourly record), so the library ships no design conditions and no `.ddy`.
  Future design days are separate work.
* `TYPICAL/EXTREME PERIODS` — `0` (none).
* `GROUND TEMPERATURES` — `0` (none).
* `HOLIDAYS/DAYLIGHT SAVINGS` — `No,0,0,0`: no leap day, no daylight
  saving. Every hour is local **standard** time (UTC−8 in California) all
  year.
* `DATA PERIODS` — `1,1,Data,Sunday,1/ 1,12/31`: the 8760 hours of a
  non-leap year, in order.
* `COMMENTS 1` — brief data source description.
* `COMMENTS 2` — detailed methodology citation: cal-resilience version, Cal-Adapt vintage, WRF model identifiers, ensemble-aggregation method, generation timestamp, methods-doc URL.

`COMMENTS 2` is the deepest provenance record. A reviewer reading
the EPW with any text editor sees exactly what produced it.

### HDD/CDD validation tolerance

Each cal-resilience EPW is validated against the published CEC
Building Climate Zones HDD/CDD reference for its (zone, city) via
[`validate_hdd_cdd_for_city`](../../cal_resilience/weather_library/validators.py).
The tolerance gate is per-horizon, not uniform:

**Baseline horizon (1985-2014 WRF Historical Climate)**: ±15%
between the EPW-derived HDD/CDD and the CEC published value. The
CEC values are 30-year historical observations centred on a similar
calendar window, so a baseline cal-resilience EPW should be close
enough that a ±15% gate is methodologically meaningful — it
distinguishes an EPW that captures the city's climate from one
that does not (e.g. a coordinate-snap bug, a wrong-zone routing,
or a corrupt chunk that escaped the Step 8 retry loop).

**Future horizons (mid_century, end_century)**: no CEC-comparison
gate. The cal-resilience EPW is a climate-projected TMY under SSP
3-7.0; the CEC value is a historical observation. Divergence is
the *desired output* of the methodology — heating-demand drops and
cooling-demand rises as the climate warms; a gate would fail
methodologically correct projections. The validator skips the
comparison and reports the per-horizon HDD/CDD as context only.

**Why ±15% and not ±10%**: the v0.1 deliverable cannot empirically
support a tighter bound. Three independent error sources contribute
to the baseline-vs-CEC delta and none are negligible:

1. **WRF dynamical-downscaling skill at the 3-km grid**. The CEC
   values are anchored to specific TMY3 station observations; the
   cal-resilience EPW samples the WRF cell containing or nearest
   to the station. Coastal stations (CZ 1, 3, 4, 5, 6, 7) sit in
   the marine layer, where WRF's low-cloud and boundary-layer
   errors are documented but have no established direction for
   this dataset (see
   [`weather_library_methodology.md`](weather_library_methodology.md));
   they can move summer dry-bulb, and with it HDD and CDD, by
   several percent either way.
2. **TMY3-style weighted-month selection variance**. The Sandia
   Finkelstein-Schafer weighted statistic picks "typical" months
   independently per simulation; the cross-model median TMY is not
   the median of HDD/CDD of the per-model TMYs (medians do not
   commute with sums). The single-EPW HDD/CDD is therefore
   sensitive to which specific months were selected; cal-resilience
   v0.1 reports the median EPW's HDD/CDD without a smoothed
   ensemble bracket.
3. **CEC observational period vs WRF historical window**. CEC
   values are typically averaged over 30 years centred on a window
   the methodology document does not always pin precisely; the
   cal-resilience EPW samples WRF 1985-2014 specifically. Even at
   zero methodology-side error, the calendar mismatch produces a
   few-percent delta from interannual variability.

Sum these three error sources in quadrature and ±15% is the right
order of magnitude for the methodology-noise floor. Tightening to
±10% would require either (a) a Class 2 site-specific Title 24
cross-check at one CEC reference station to separate
methodology-noise from methodology-error, or (b) the full 65-city
baseline EPW set to land so the noise floor can be characterised
empirically. Both are v0.2 candidates; v0.1.x stays at ±15%.

**Loosening to ±20% or wider is not on the table**: a delta
exceeding ±15% on a baseline EPW indicates one of the three error
sources is contributing more than expected, and the right response
is to investigate the specific (zone, city, horizon) tuple, not
to widen the gate. The validator's tolerance argument is
configurable per-call for that diagnostic case; the default is
permanent at ±15%.

### Variables included vs missing

Included (from WRF + climakitae): dry-bulb T, dew-point T, RH,
atmospheric pressure, wind speed, wind direction, GHI, DNI, DHI,
horizontal infrared (longwave).

Set to EPW spec defaults or marked missing: liquid precipitation
(climakitae provides daily totals not hourly; v0.1 leaves this
column at the EPW spec default), snow depth, atmospheric optical
depth, sky temperature (derived from longwave only when needed).

The EPW spec allows missing-data sentinels (`9999.` for most
columns, defaults documented in the EnergyPlus Auxiliary Programs
manual); cal-resilience uses the standard sentinels for any
column it cannot populate from the WRF data.

## Erratum: v0.1.0 and v0.1.1 (fixed in v0.1.2)

Every file in `weather-library-v0.1.0` and `v0.1.1` is affected; EnergyPlus
26.2 runs none of them unmodified.

* **Blank start day of week** in `DATA PERIODS` (all 207 files). EnergyPlus
  stops with "Invalid Start Day of Week".
* **Daylight saving in the time axis.** climakitae converts UTC to the named
  zone (`America/Los_Angeles`), so the spring-forward hour is missing and the
  months between are an hour late. With the header repaired, 72 files still
  stop at the missing hour, and 133 carry month blocks shifted by 0.5–2 h
  (solar noon moves by about 40 minutes in April–October).
* **29 February** in 71 files marked non-leap; each year then ended 23 hours
  short of 31 December hour 24.
* **Members matched by row, not by date.** The ensemble median paired hour
  *n* of each model, so one model's extra or missing hour shifted it against
  the others for the rest of the year.
* **Wind direction combined as a number.** The median of the four models'
  angles fails across north (350° and 10° give 180°), so in 166 of the 207
  files fewer than 2% of hours blow from the north sector.

v0.1.2 is generated with climakitae 1.6 (v0.1.0 and v0.1.1 used 1.5.2),
which converts to fixed standard time itself. It drops 29 February, matches the
four members on (month, day, hour) — filling at most 12 absent hours by
interpolation and recording each fill — and refuses to write rows that are not
the 8760-hour calendar. climakitae removes leap days in UTC, before the shift
to local time, so a leap source year loses 28 February 16:00–23:00 local and
keeps 29 February 16:00–23:00 (1 March 00:00–07:00 UTC); those hours move back
a day, as climakitae's own export does for TaiESM1. Wind direction comes from
the combined wind vector of the four models. WRF writes 10 m winds relative to
its Lambert conformal grid, turned about 35° from true north across
California. Since 16 October 2026 the Cal-Adapt catalog serves the four
models' winds already rotated to earth-relative, and climakitae 1.6 uses them
as they come; climakitae 1.5.2 rotated the winds itself, which was right for
v0.1.0 and v0.1.1 but would now rotate them twice. The generator stops unless
the catalog serves earth-relative winds for all four models and climakitae
does not rotate them again. Every file is checked
structurally and by an EnergyPlus annual run
(`scripts/check_epw_energyplus.py`) before release. Cal-Adapt's own TMY files,
made with the same tool, do not have the first three defects; 41 of 204
checked lack 28 February 17:00–24:00, the hours the leap-day order removes,
and their wind directions match unrotated grid winds (at Fresno 45% of hours
from the north, where the airport record and the rotated winds give the
north-west).

### Consistency between variables (v0.1.2)

The ensemble median is taken for each variable separately, so in an hour
where the four models disagree the median dew point can exceed the median
dry bulb, and the median diffuse radiation can exceed the median global
horizontal. Neither is physical. The writer caps dew point at dry bulb and
diffuse at global horizontal
(`weather_library.epw.clamp_dew_point_and_diffuse`). In the first v0.1.2
build the cap would have changed 203 hours of dew point in 43 files (by at
most 0.9 °C) and 3,068 hours of diffuse in 91 files, mostly at foggy coastal
sites. In the v0.1.2 files, built with EC-Earth3 matched exactly, it capped
313 hours of dew point in 49 files and no hour of diffuse. `scripts/clamp_epw_consistency.py` applies the same rule to files
written before the cap; rounding preserves order, so the result is the field
the writer would have written.

Direct normal radiation is not adjusted. Across the first build, direct normal
times the cosine of the solar zenith plus diffuse sums to 94–99% of global
horizontal over the year (median 97%; airport TMYx files: 98–99%).
EnergyPlus uses direct normal and diffuse, so a model sees slightly less sun
than the global horizontal column shows.

### Month selection

climakitae's TMY drops 1991–1994 as candidate years, as standard TMY practice
does after the Pinatubo eruption (`remove_pinatubo_years`): the volcanic
aerosol lowered surface radiation and cooling degree days. A 1985–2014
baseline therefore draws its months from 26 years.

### EC-Earth3 and EC-Earth3-Veg

climakitae 1.6 loads every UCLA WRF model for each TMY variable, then maps its
four simulations onto them by substring: the first loaded model whose name
contains `ec-earth3` becomes "EC-Earth3". `ec-earth3-veg`, also bias-adjusted
and loaded, contains it too, and the models arrive in a different order from
run to run. So, variable by variable, the "EC-Earth3" member was sometimes
EC-Earth3-Veg. Two runs of Sacramento's baseline chose different years for
EC-Earth3 in 6 of 12 months; the other three models were identical. The first
v0.1.2 build shows it in locations that share a sampling point: identical in
v0.1.1, different in most months in that build.

The generator now drops the look-alike before climakitae matches
(`drop_lookalike_simulations`, applied to every TMY fetch), so each TMY model
has exactly one candidate. v0.1.2 is generated with it.

## Limitations (lead with these for external review)

* **TMY methodology smooths multi-day extreme events.** The
  weighted-month algorithm selects months that match the *long-
  term climatology*; a once-in-50-years 7-day heat dome that
  happened to occur in 1985 in WRF historical data is unlikely to
  be selected because the candidate-month FS statistic averages
  it down toward the climatology. For extreme-event analysis
  (heat waves, atmospheric rivers, cold snaps, multi-day
  smoke events), use cal-resilience's hazard library
  ([`docs/hazards/`](../hazards/)), not these EPW files.
* **The ensemble median flattens day-to-day weather.** The
  files have no calm hours, no strong winds, and milder hottest
  and coldest hours than a station year. Do not use them for
  peak-load or equipment sizing or for counting calm or windy
  hours. See "What the median does to variability" above.
* **Solar radiation is too high.** Against the satellite-derived
  NSRDB typical year the v0.1.2 baseline files have 11 % more
  annual GHI (4 to 25 % by location), 23 % more direct normal and
  37 % less diffuse, at every sampling point; annual GHI is 99 %
  of NSRDB's clear-sky total. The ensemble median accounts for
  about 4 points of the GHI difference. The rest is in the
  simulations' cloud or aerosol or between the two periods, and is
  not attributed (see
  [`weather_library_methodology.md`](weather_library_methodology.md)).
  The a priori bias adjustment corrects only the driving GCM's
  mean state, not WRF's clouds or radiation.
* **Smaller ensemble than WeatherShift.** 4 bias-adjusted WRF
  models versus 14-21 GCMs. The trade-off is depth-of-physics vs
  breadth-of-models. For California users where dynamical
  downscaling matters, the trade favours cal-resilience; for
  users wanting ensemble breadth, WeatherShift is the
  appropriate choice.
* **Median ensemble representation in v0.1.** Single-percentile
  output (vs the 10/50/90 or 5/50/95 brackets WeatherShift
  publishes). The 17/50/83 bracket is a v0.2 enhancement; built
  hour by hour, it would flatten weather as the median does.
* **Single SSP coverage in v0.1.** SSP 3-7.0 only — Cal-Adapt's
  WRF catalog does not currently publish 2-4.5 or 5-8.5 dynamical
  downscaling. v0.2 may add either with the same methodology
  if/when the WRF catalog expands.
* **California-only domain.** The cal-resilience EPW capability
  hard-fails outside California. WeatherShift's global coverage
  is uncontested in this respect.

## References

WeatherShift comparison anchors:

* Belcher, S.E., Hacker, J.N., Powell, D.S. (2005). *Constructing
  design weather data for future climates*. Building Services
  Engineering Research and Technology, 26(1), 49-61.
* Dickinson, R., Brannon, B. (2016). *Generating future weather
  files for resilience*. Proceedings of PLEA 2016 — Cities,
  Buildings, People: Towards Regenerative Environments.
* Bamm, A.M., Brannon, B., Lipnik, V., Rissetto, R. (2017).
  *Refining a method to assess weather file resilience using
  building performance simulation*. Building Simulation 2017.
* Troup, L., Fannon, D., Brannon, B. (2016). *Adapting future
  weather files for energy modelling: A morphing methodology
  refinement*. ASHRAE Journal.

TMY methodology:

* Hall, I.J., et al. (1978). *Generation of Typical Meteorological
  Years for 26 SOLMET Stations*. Sandia National Laboratories
  SAND78-1601. The original TMY methodology paper.
* Wilcox, S., Marion, W. (2008). *Users Manual for TMY3 Data
  Sets*. NREL Technical Report TP-581-43156. The TMY3 reference
  manual.

California Title 24 framework:

* California Energy Commission. *California Climate Zone
  Descriptions for New Buildings*. CEC-400-2008-001. The
  authoritative T24 climate zone reference document.

EnergyPlus / EPW format:

* Crawley, D.B., et al. (1999). *EnergyPlus: A new-generation
  building energy simulation program*. The original EnergyPlus
  paper, defines the EPW input format.
* EnergyPlus Auxiliary Programs documentation
  (https://energyplus.net/documentation), Chapter on EPW format.

Cal-Adapt and climakitae:

* Cal-Adapt Analytics Engine variable catalog —
  https://analytics.cal-adapt.org/data/.
* climakitae 1.6.0 (v0.1.2; 1.5.2 for v0.1.0 and v0.1.1),
  https://github.com/cal-adapt/climakitae.
* `climakitae.explore.typical_meteorological_year.TMY` source
  (the `generate_tmy()` workflow this capability wraps).

Internal cross-references:

* [`docs/methods/weather_library_methodology.md`](weather_library_methodology.md) —
  supplementary methodology covering the warming-level bridge
  defensibility (SSP 2-4.5 / 5-8.5 mid-century EPWs) and the
  per-variable bias-correction status at the EPW output. Read
  this when external reviewers ask "what is bias-corrected here?"
  or "how is a bridge EPW different from a primary EPW?".
* [`docs/proposals/0003-future-weather-library-and-site-screening.md`](../proposals/0003-future-weather-library-and-site-screening.md) —
  proposal 0003 v2: Future Weather Library framing, Capability A/B
  reorganization, hybrid WeatherShift framing, and external-review
  engagement strategy.
* [`docs/methods/ensemble_handling.md`](ensemble_handling.md) —
  the v0.1 hazard-indicator ensemble convention; the 17/50/83
  percentile bracket EPWs would adopt in v0.2.
* `cal_resilience/weather_library/` — the package implementing this
  specification.
