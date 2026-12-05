# Run 020 — statewide-run-017: drought on corrected precipitation

> **Wildfire superseded (2026-10-21).** This run scored the 0–20 km rings, now retired (dev#375).
> See [run 022](022_statewide_run_018.md) (statewide-run-018) for building-scale wildfire
> exposure on pinned input layers. Every other hazard stands, except for 15 buildings DGS
> relocated after this run. **Superseded throughout (2026-12-04)** by
> [run 023](023_statewide_run_019.md) (statewide-run-019), which corrects six method defects
> across heat, drought, wildfire and sea-level rise.

**Date:** 2026-10-13. EC2 us-west-2, warm cache
**Tag:** `statewide-run-017`
**Portfolio:** the run-015 SPI portfolio, reused unchanged (`REUSE_PORTFOLIO=1`): **26,285 facilities**
**Scenario:** SSP3-7.0
**Code:** `7df4f65` (main), via `scripts/run_statewide_release_ec2.sh 017`; `PARALLELISM=4`, `WORKERS=10`; logged `spei_cutoff: -1.5`
**Wall clock:** 62 min (18:22 → 19:24 UTC)
**Outputs:** `statewide_results_20261013_192411.tar.gz`, 289,135 summary rows and 594,085 hazard-metric rows; log `statewide_run017_20261013T182237Z_7df4f65.log`

This run **supersedes statewide-run-016** as the statewide artifact. It is the first statewide run with
a correct drought column:

| Change | PR |
|---|---|
| Precipitation converted from kg m⁻² s⁻¹ to mm before SPEI; Hargreaves PET at the LOCA2 cell centre | dev#384 |
| SPEI cutoff −2.0 → −1.5 (McKee "severe"); bands 0.50 / 0.85 → 0.13 / 0.27, twice and four times the baseline share | dev#386 ([run 019](019_drought_resweep.md)) |

Until dev#384, precipitation entered SPEI 86,400× too small, and the drought columns of runs 012–016
measured a standardised −PET index. See the errata in `docs/methods/drought_spei.md` and dev#383.

## The run was clean

- 26,285 facilities; **0 skipped, 0 failures**; no SABL server errors.
- Model counts unchanged: 14 GCMs for drought, heat and cold; `10 (reduced: wspeed)` for high wind;
  `8 (reduced: wspeed, hursmin)` for wildfire; 13 for water-supply B2 where scored by runoff.
- SABL: **4,984** service areas from `gispublic.waterboards.ca.gov` (4,982 in run-016).

## What moved from run-016

| hazard | change |
|---|---|
| **drought** | 12,227 facilities change service-life category (below) |
| water supply | 63 facilities newly scored, after a SABL update (below) |
| the other nine | **row-identical** |

### Drought

| horizon | low | medium | high |
|---|---|---|---|
| current (1961–1990) | 26,285 (100%) | 0 | 0 |
| service life, run-016 (unconverted) | 1,580 | 10,355 | 14,350 |
| **service life, run-017** | **6,205 (23.6%)** | **12,162 (46.3%)** | **7,918 (30.1%)** |

These match run 019's −1.5 rung exactly, as they should: same code path, cutoff, bands and portfolio.

- **Governing metric:** `spei_drought_fraction_12mo` on every facility, bands
  `low < 0.13 <= medium < 0.27 <= high`. The SPI and Penman-Monteith companions are
  `reported (not scored)`; no drought category has a tie.
- **Agreement across models:** likely 18,003, contested 6,492, robust 1,790.
- **Geography:** the share of facilities `high` at end-century is largest in Imperial, Inyo and Modoc
  (100%), Kern (99%), Riverside (98%), San Bernardino (92%), Lassen (86%), Tulare (83%), Siskiyou and
  Mono (74%). 35 of 58 counties have no `high` facility, among them the north coast, the Bay Area and the
  western Sierra foothills, which the unconverted index had put highest.

Against run-016, end-century:

| run-016 → run-017 | low | medium | high |
|---|---|---|---|
| low (1,580) | 1,093 | 456 | 31 |
| medium (10,355) | 2,775 | 6,329 | 1,251 |
| high (14,350) | 2,337 | 5,377 | 6,636 |

### Water supply: the SABL layer changed again

No matching code changed. Between run-016 (2026-10-11) and this run, the State's service-area layer
gained two areas and reassigned two groups of facilities:

| facilities | run-016 | run-017 | effect |
|---|---|---|---|
| 63 (Riverside) | CA3610851, wholesale seller not traced (`NA`) | **CA3610850, California Institution for Men** | `NA` → `medium` |
| 136 (Tehachapi, Kern) | CA1510800, CCI – Tehachapi | CA1510020, City of Tehachapi | none: same basin, `medium` both times |

The Tehachapi facilities moved the other way between run-015 and run-016
([run 018](018_statewide_run_016.md)). A live layer that reassigns the same buildings back and forth
between runs is the case for dev#277: pin the layer versions a published run reads.

Scored water supply rises from 11,327 to 11,390; not assessed falls from 14,958 to 14,895, each with a
reason.

## The governing metric

All **274,240** scored categories are reproduced by their governing indicator: run-016's 274,177 plus
the 63 newly scored water-supply facilities. Roles across the 594,085 indicator rows: governing 274,240,
co-governing 162,180, contributing 74,385, reported (not scored) 83,280.

## Limitations carried forward

- **Hargreaves is the conservative PET.** Penman-Monteith, on 8–9 GCMs, shows more late-century drought
  (48.7% `high` at end-century under the same bands, against 30.1%). Hargreaves is scored because it has
  all 15 GCMs ([run 019](019_drought_resweep.md)).
- **Drought bands** are screening conventions (twice and four times the baseline share), as the heat
  bands are.
- **Reduced ensembles:** high wind 10 models, wildfire compound 8.
- **Wildfire** still scores the 0–20 km rings (dev#375).
- **Water supply** is scored for 43% of facilities and depends on the live SABL layer until dev#277.

## Status

statewide-run-017 is the current statewide artifact. **Runs 015 and 016 are superseded for drought**;
their other columns match this run except for the water-supply reassignments above. Publication follows
the gates in proposal 0011: a private GitHub Release now; the Zenodo DOI after the DGS notice period and
the M2 flip.
