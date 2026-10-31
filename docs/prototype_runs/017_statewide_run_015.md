# Run 017 — statewide-run-015: the corrected statewide assessment

> **Superseded by [statewide-run-016](018_statewide_run_016.md) (2026-10-11)** as the
> statewide artifact. Run-015 stays valid except for the extreme-heat column
> (bands recalibrated, dev#365), and it lacks the governing-metric fields.

**Date:** 2026-10-05 (EC2 us-west-2, m6i.4xlarge)
**Tag:** `statewide-run-015`
**Portfolio:** SPI statewide, **26,285 facilities**, pulled live from DGS on the run date
**Scenario:** SSP3-7.0
**Code:** `62b8295` (main), via `scripts/run_statewide_015_ec2.sh` (since renamed `run_statewide_release_ec2.sh`, which takes the run label); `PARALLELISM=4`, `WORKERS=10`
**Wall clock:** 1h23m (15:13 → 16:36 UTC), caches warm
**Outputs:** `statewide_results_20261005_163544.tar.gz` (217 MB), 289,135 rows; log `statewide_run015_20261005T151324Z_62b8295.log`

This is the run proposal 0010 (M1) builds toward. It **supersedes run 014** as the
statewide artifact. It is the first statewide run with:

| Change | PR |
|---|---|
| One vote per GCM in every ensemble percentile, agreement flag and pooled threshold (`ensemble_handling.md` decision 2) | dev#357 |
| Reduced ensembles (high wind, wildfire compound) scored under the disclosed exception, with `ensemble_gcms` in the CSV, workbook and GeoJSON | dev#357, dev#359 |
| The M1 PET decision recorded: Hargreaves at −2.0 / 0.50 / 0.85 stays primary | dev#356 ([run 016](016_pm_vs_hargreaves_decision.md)) |
| Out-of-California coordinates rejected; SPI longitude sign flips corrected | dev#354 |
| SABL matcher prefers a potable service area over overlapping non-potable boundaries | dev#352 |
| Every water-supply `NA` carries a reason code and legend group; drought at the facility vs at the water source as separate map fields | dev#349 |
| Water-supply Wave A: multi-gage split, tier precedence, curation CI | dev#348 |

The drought **method** is unchanged from run 014. Its numbers change because of
the weighting fix.

## The run was clean

- 26,285 facilities assessed; **0 skipped, 0 failures**. Eleven hazards scored;
  `wildfire_smoke` is the stated stub.
- **Portfolio:** 90 facilities added and 11 removed relative to run 014.
  The loader corrected a dropped longitude sign on exactly the three records the
  pre-run SPI check found (`SPI-398-33780`, `SPI-406-34624`, `SPI-439-34133`;
  dev#353). Each now lies in its SPI county. **No** facility fell outside California.
- **Off-grid:** 1,121 facilities sampled a substitute land cell (1.53–5.05 km),
  as in run 014.
- **Model counts** (`ensemble_gcms`, service life), uniform across the state as
  designed:

  | hazard | GCMs |
  |---|---|
  | drought, extreme heat, extreme cold | 14 |
  | high wind | `10 (reduced: wspeed)` |
  | wildfire | `8 (reduced: wspeed, hursmin)` |
  | water-supply B2 (Noah-MP) | 13 where scored by runoff; `—` where scored by the groundwater band |

## What moved, and why

Service-life (end-of-century) bands, low / medium / high:

| hazard | run 014 | run-015 | cause |
|---|---|---|---|
| **drought** | 2,865 / 10,680 / 12,661 | **1,580 / 10,355 / 14,350** | weighting |
| extreme heat | 0 / 4,338 / 21,868 | 0 / 2,916 / 23,369 | weighting |
| wildfire | 700 / 4,963 / 20,543 | 441 / 4,136 / 21,708 | weighting (compound, 8 GCMs) |
| extreme cold | 22,504 / 2,090 / 1,612 | 22,629 / 2,101 / 1,555 | weighting (small) |
| high wind | 24,472 / 1,733 / 1 | 24,551 / 1,733 / 1 | portfolio only |
| flooding, earthquake, landslides, tsunami, sea-level rise | — | unchanged except new facilities | deterministic layers |
| water supply (scored) | 11,472 | 11,311 | matching, see below |

### Drought

| run 014 → run-015 | facilities |
|---|---|
| unchanged | 22,973 |
| low → medium | 1,290 |
| medium → high | 1,780 |
| high → medium | 152 |

- **Baseline unchanged.** 1961–1990 is still **100% `low`**, so the
  discrimination check that adopted −2.0 / 0.50 / 0.85 still holds.
- **Agreement rose.** `robust` went from 4,888 to 5,959 facilities, and
  `contested` fell from 9,232 to 7,335. One vote per model removes a
  multi-run model's ability to pull the median toward its own run spread.
- **The direction matches run 016's measurement.** On the 8 PM-complete models,
  Hargreaves at −2.0 banded 30 / 36 / 34 per run and 2.5 / 44 / 53.5 per GCM
  (end-century). The full 14-model shift is smaller but in the same direction.
- **The county ordering is stable, but the contrast narrowed.** The Spearman
  correlation of county high-share between run 014 and run-015 is **0.967**.
  The north and central coast moved further than the inland south:

  | region | run 014 high | run-015 high |
  |---|---|---|
  | north / central coast (10 counties, ~5,750 facilities) | 41.0% | 57.7% |
  | inland south + San Joaquin Valley (8 counties, ~5,150) | 61.1% | 63.5% |

  The highest counties are now the Sierra and foothill counties (Mono,
  Mariposa, Tuolumne, Nevada, Lake: 100% `high`). The lowest are Bay Area and
  valley-floor counties (Alameda, San Francisco, Sacramento, San Joaquin,
  Kings: 0% `high`).

### Water supply

Facilities scored in **both** runs kept exactly the same category (an
all-diagonal crosstab). The weighting fix does not touch water supply: Noah-MP
is already one realization per GCM, and the groundwater band is current
conditions. The churn is matching:

| run 014 → run-015 | facilities | cause |
|---|---|---|
| scored → `no_service_area_match` | 1,448 | 1,373 were **nearest** matches in run 014 that sit beyond the 500 m cap added after it (dev#292, 2026-09-15). A utility 0.5–9 km away was a guess, so the honest answer is no match. |
| (of the 1,448, run 014 said "contains") | 75 | All 75 lie 507 m to 8.9 km **outside** their run-014 polygon in the current SABL boundaries. That "contains" came from an older SABL snapshot on the run-014 box, the vintage dependence already noted in run 014 (dev#277). |
| scored → `surface_no_gage` / `wholesale_unresolved` | 24 | a different utility whose source is not modelled: 16 Ojai facilities now resolve to CA5610024 under the potable preference (dev#352); 8 former nearest matches |
| `NA` → scored, same PWSID | 982 | CA5710009 (UC Davis) became scorable in Wave A (dev#348) |
| `NA` → scored, new PWSID | 307 | potable boundary preferred over a recycled-water or zero-population boundary (dev#352) |

**Not assessed: 14,974 (57.0%)**, each with a reason (`water_supply_na_group`):

| group | facilities | reasons |
|---|---|---|
| water-source mapping in progress | 6,074 | wholesale seller not traced 3,028; B118 basin unresolved 2,387; non-potable / unclassified mix 488; pending review 152; not yet curated 19 |
| water source not covered by the model | 4,998 | local surface source with no Noah-MP gage 3,705; imports only 1,293 |
| no reliable water-utility match | 3,902 | no service area within 500 m 3,734; non-state transient system 100; no source data 68 |

The first group is the dev#279 backlog and shrinks as curation lands. The second
is a boundary of the method. The third is a statement about the facility, not
the model.

## External validation (student team, dev#347)

A student team mapped run 014 independently in QGIS and reported:

- **Drought:** the recalibrated column showed real spatial structure, not a flat
  layer.
- **Spatial QA passed:** no points outside California or in the ocean;
  neighbouring buildings agree; no county-line artefacts; no faulty building IDs.

Both findings were made on run 014. The spatial QA carries over: the
coordinate check (dev#353) and the clean run make it stronger. The drought pattern
needs re-checking on run-015, because the coast–inland contrast narrowed (above).
The team is being asked to repeat the check on the new files.

## An observation for M1 Phase 0.2, not a regression

**Extreme heat has no `low` facility at end-century**, in run 014 as here, and
89% are `high`. Under SSP3-7.0 that may be physically right. But a column that
flags nearly everything is the pattern that collapsed the site-screening tally
when drought did it (dev#253). Phase 0.2 of proposal 0010 asks exactly which
columns still saturate the tally. Heat is now the first candidate.

## Limitations carried forward

- **Reduced ensembles.** High wind rests on 10 models and wildfire compound fire
  weather on 8. Four of the six models the compound indicator loses are high
  climate-sensitivity, so it likely **understates** future fire weather
  (`ensemble_handling.md` decision 3).
- **Projections rest on 14 GCMs**, because HadGEM3-GC31-LL publishes no
  SSP3-7.0; the baseline rests on 15.
- **Fitted drought thresholds.** −2.0 / 0.50 / 0.85 remains a fitting criterion,
  now justified by run 016: the conventional cutoff saturates under both PET
  methods.
- **Water supply** is scored for 43% of facilities. The groundwater band is
  current conditions, not a projection.

## Status

statewide-run-015 is the current statewide artifact and the basis for the M1
publication (proposal 0010 Phase 3): GitHub Release plus a Zenodo dataset DOI.
**Runs 011 and 014 are pre-correction.** They took ensemble percentiles over
runs, not one vote per GCM, and are superseded for every climate-projected
hazard.
