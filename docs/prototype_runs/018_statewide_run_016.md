# Run 018 — statewide-run-016: heat bands recalibrated, the governing metric on every category

> **Drought superseded (2026-10-13, dev#383).** This run's drought column was computed with
> precipitation never converted to mm. See [run 019](019_drought_resweep.md) for the corrected
> index, cutoff and bands, and [run 020](020_statewide_run_017.md) (statewide-run-017) for the
> corrected statewide run. **Wildfire superseded (2026-10-21, dev#375)** by building-scale exposure in
> [run 022](022_statewide_run_018.md) (statewide-run-018). Every other hazard stands.
> **Superseded throughout (2026-12-04)** by [run 023](023_statewide_run_019.md)
> (statewide-run-019), which corrects six method defects across heat, drought, wildfire and
> sea-level rise.

**Date:** 2026-10-11 (final export; first pass 2026-10-09). EC2 us-west-2
**Tag:** `statewide-run-016`
**Portfolio:** the run-015 SPI portfolio, reused unchanged (`REUSE_PORTFOLIO=1`): **26,285 facilities**
**Scenario:** SSP3-7.0
**Code:** `f70a9c7` (main), via `scripts/run_statewide_release_ec2.sh 016`; `PARALLELISM=4`, `WORKERS=10`
**Wall clock:** 58 min (05:54 → 06:52 UTC), caches warm
**Outputs:** `statewide_results_20261011_065226.tar.gz`, 289,135 summary rows and 594,022 hazard-metric rows; log `statewide_run016_20261011T055408Z_f70a9c7.log`

This run **supersedes statewide-run-015** as the statewide artifact. The
portfolio is the same, so every difference from run-015 is a methodology or
output change, or a change in a live input layer. It is the first statewide run
with:

| Change | PR |
|---|---|
| Extreme heat `days_above_threshold` bands 10 / 20 → **15 / 30 days** (`extreme_heat_thresholds.md`) | dev#362, dev#365 |
| The **governing** indicator, its value, likely range, units and bands beside every category; a per-indicator table (`statewide_hazard_metrics.csv`) with a role for every indicator | dev#370 |
| Ties named: the `co-governing` role and the `governing_also` column | dev#371 |
| Earthquake wording: 2% in 50 years is a ~2,475-year return period, not 475 (text only) | dev#374 |
| SABL prefetch takes the whole layer from one endpoint, checks the full count, and never falls back to the county mirror silently | dev#378 |

## The run was clean

- 26,285 facilities assessed; **0 skipped, 0 failures**. Eleven hazards scored;
  `wildfire_smoke` is the stated stub.
- **Model counts** unchanged from run-015: 14 GCMs for drought, heat and cold;
  `10 (reduced: wspeed)` for high wind; `8 (reduced: wspeed, hursmin)` for
  wildfire; 13 for water-supply B2 where scored by runoff.
- **SABL:** 4,982 service areas from `gispublic.waterboards.ca.gov`, the full
  count the State server reports.

## What moved from run-015

Only two hazards changed category. Low / medium / high (and `NA`):

| hazard | horizon | run-015 | run-016 | facilities changed |
|---|---|---|---|---|
| **extreme heat** | service life | 0 / 2,916 / 23,369 | **284 / 6,722 / 19,279** | 4,374 |
| extreme heat | current | 9,060 / 9,260 / 7,965 | unchanged | 0 |
| **water supply** | both | 4,807 / 3,932 / 2,572 / NA 14,974 | 4,807 / 3,932 / **2,588** / NA **14,958** | 16 |
| the other nine | both | | **unchanged** | 0 |

### Extreme heat

- **73.3% `high` at end-century, as `extreme_heat_thresholds.md` predicted**
  from run-015's values (73.3%). 4,090 facilities moved high → medium and 2,632
  medium → low. Every move is downward; no facility moved up.
- **Current is unchanged.** The current value is the 1961–1990 baseline, 7.3
  days a year at the median (6.7–7.8 statewide), below both band sets.
- **What now sets the category:** `days_above_threshold` governs 25,459
  facilities and `cdd_65f` 826. The 19,279 `high` are mostly shared with the
  absolute indicators: 13,494 facilities have `heatwave_count`, `cdd_65f`,
  `days_above_95f` and `days_above_100f` all co-governing. The remaining `high`
  is the absolute heat signal, as the memo intended.
- This answers the observation in [run 017](017_statewide_run_015.md): the heat
  column no longer flags 89% of facilities, and it has `low` facilities again.

### Water supply: a SABL layer update, not a code change

No matching code changed between run-015 and run-016. The State Water Board's
service-area layer did (SABL vintage, dev#277):

| facilities | run-015 utility | run-016 utility | effect |
|---|---|---|---|
| 16 (Ojai, Ventura) | CA5610024, local surface source with no gage (`NA`) | **CA5610014 Ojai Water System** | `NA` → **high**: the SGMA band for Ojai Valley [4-002], High priority |
| 136 (Tehachapi, Kern) | CA1510020 City of Tehachapi | CA1510800 CCI – Tehachapi | none: the same basin (Cummings Valley [5-027], Very Low priority), `medium` both times |

Scored water supply rises from 11,311 to 11,327; the not-assessed count falls
from 14,974 to 14,958. Every `NA` still carries a reason.

## The governing metric, statewide

Every one of the **274,177** scored categories is reproduced by its governing
indicator. The roles across the 594,022 indicator rows:

| role | rows |
|---|---|
| governing | 274,177 |
| co-governing | 162,180 |
| contributing | 74,385 |
| reported (not scored) | 83,280 |

**111,083** facility-hazard pairs have a tie and name it in `governing_also`.
The other 178,052 read `—`. Ties are common where indicators agree: a facility
`low` on every flood, sea-level-rise or cold indicator ties on all of them, and
a hot facility is often `high` on several heat indicators at once.

What governs each worst-of hazard at service life:

| hazard | governing indicator (facilities) |
|---|---|
| extreme heat | `days_above_threshold` 25,459; `cdd_65f` 826 |
| extreme cold | `days_below_32f` 26,155; `hdd_65f` 130 |
| wildfire | `compound_fire_weather_days` 10,695; `multi_ring_exposure` 8,321; `fhsz_class` 7,269 |
| flooding | `fema_sfha_coastal_vve` 24,457; `fema_sfha_riverine_ae` 1,828 |
| sea-level rise | `exposure_at_2050` 25,831; `exposure_at_2100` 454 |
| water supply | groundwater band 8,074; `annual_runoff_deficit` 3,253; `—` (not assessed) 14,958 |

Single-indicator hazards (drought, earthquake, high wind, landslides, tsunami)
are governed by their one scored indicator.

### Measured for dev#375: wildfire without the 0–20 km rings

The methods memo commits to building-scale (0–500 m) wildfire exposure, but the
scored code still uses the 0–20 km rings. With `multi_ring_exposure` removed
from the worst-of, and nothing added in its place:

| | low | medium | high |
|---|---|---|---|
| as published | 441 | 4,136 | 21,708 |
| without the rings | 1,388 | 5,918 | 18,979 |

**2,953 facilities (11.2%) would change category:** 2,006 high → medium, 723
high → low, 224 medium → low. This is the size of the dev#375 decision. A 0–500 m
term would raise some of these back.

## The re-export, and the SABL mirror

run-016 was exported twice to add the tie roles (dev#371). The first re-export
(2026-10-10, `80dadc4`) came out with 864 facilities matched to different
utilities and 152 water-supply categories changed. The cause was the SABL
prefetch:

- `gispublic.waterboards.ca.gov` returned HTTP 400 / 500 on every page, 10 tries
  each;
- the prefetch then took every page from its failover, the Sonoma County mirror,
  without saying so;
- the mirror is an older copy (4,781 service areas against the State's 4,982),
  and 9 utilities it matched no longer exist in the State layer.

The verification against the first pass caught it, and the result was not
released. dev#378 fixed the prefetch: the whole layer comes from one endpoint and
must match that endpoint's count, and the mirror needs `--allow-mirror`. On
failure, nothing is written and the existing cache stands. The final export
(this run) was made after a clean refetch. Its water-supply and indicator CSVs
are **byte-identical to the first pass**, and its hazard metrics differ only in
the 162,180 contributing → co-governing roles.

Two lessons stand. Server errors from a layer prefetch are not harmless by
default. And a live layer that changes between runs (the Ojai rows above) is
still the open issue dev#277: pin the layer versions a published run uses.

## Limitations carried forward

- **Reduced ensembles:** high wind 10 models, wildfire compound 8. Four of the
  six models the compound indicator loses are high climate-sensitivity, so it
  likely understates future fire weather.
- **14 GCMs for projections, 15 for the baseline** (no SSP3-7.0 for
  HadGEM3-GC31-LL).
- **Fitted bands:** drought −2.0 / 0.50 / 0.85 and heat 15 / 30 are screening
  conventions chosen by the same fitting criterion; no California guidance
  defines either.
- **Wildfire's 0–20 km rings** are scored although the memo commits to 0–500 m
  (dev#375, measured above).
- **Water supply** is scored for 43% of facilities; the groundwater band is
  current conditions. Matching depends on the live SABL layer until dev#277 pins it.

## Status

statewide-run-016 is the current statewide artifact. **Run-015 stays valid
except for the heat column** and lacks the governing fields. Publication follows
the same gates as run-015: a private GitHub Release now; the Zenodo DOI after
the DGS notice period (proposal 0011) and the M2 flip.
