# Run 014 — statewide with the recalibrated drought column

> **Superseded by [statewide-run-015](017_statewide_run_015.md) (2026-10-05).** This run took
> ensemble percentiles over all LOCA2 runs rather than one vote per GCM (dev#355), so its
> climate-projected columns (drought, heat, cold, wind, wildfire compound) are pre-correction.
> The deterministic layers and the findings below remain accurate as a record of run 014.

**Date:** 2026-09-11
**Portfolio:** SPI statewide, 26,206 facilities
**Scenario:** SSP3-7.0
**Wall clock:** 1h39m total (16:05 → 17:44); assessment 1h22m
**Outputs:** `statewide_results_20260911_174402.tar.gz` (194 MB), 288,266 rows

The first statewide run under the adopted drought methodology: `spei_cutoff`
**−2.0** (McKee "extreme") with thresholds **0.50 / 0.85**, both adopted in dev#275
on the evidence in [run 013](013_cutoff_sweep.md).

## The recalibration landed exactly as predicted

| horizon | predicted from run 013 | run 014 |
|---|---|---|
| baseline (1961–1990) | 100 / 0 / 0 | **100 / 0 / 0** |
| end-century | 10.9 / 40.8 / 48.3 | **10.9 / 40.8 / 48.3** |

Provenance reports `spei_cutoff = -2.0`, read out of the delivered indicators
CSV rather than from the runner's log.

The drought column, before and after:

| | low | medium | high |
|---|---|---|---|
| run 012 (−1.0, 0.20/0.30) | 0 | 0 | **26,205** |
| run 014 (−2.0, 0.50/0.85) | **2,865** | **10,680** | **12,661** |

A column that previously said the same thing about every facility in California
now separates them, and the 1961–1990 baseline still bands 100% `low` — the
check that this discriminates rather than having merely been shifted.

## Everything else held

Nine of the eleven hazards are byte-identical to run 012. The tenth is
`water_supply_drought`, below.

## The water-supply delta: 63 facilities, and what it exposed

`water_supply_drought` moved 63 facilities from `medium` to `NA`
(medium 4,233 → 4,170; NA 14,671 → 14,734) against the run-013 rung at the same
cutoff — so it is not the drought change.

Traced end to end:

1. Step 5a refreshed SABL: 4,982 service-area polygons re-fetched from SWRCB.
2. Those facilities — all in Riverside County — previously matched
   **`CA3610850`** (CALIFORNIA INSTITUTION FOR MEN) via `sabl_matched_by =
   contains`, `sabl_verified = False`.
3. Against the refreshed polygons they now resolve to **`CA3610851`**.
4. `CA3610850` has a curated source mix (basin 8-002.01, groundwater, share
   1.0). **`CA3610851` has none.**
5. No source mix → no groundwater band → `NA`.

Nothing failed. SGMA is intact (515 basins; 8-002.01 present, priority Very
Low), the source config is unchanged since dev#145, and every prefetch succeeded.
The upstream boundary data moved.

**Diagnosing it took a two-run forensic comparison across four CSVs to recover
a fact the framework already knew.** The water-supply detail CSV named the
unmapped PWSID for every one of the 63; the summary CSV, which is what a reader
opens first, carried an empty `not_assessed_reason`. Fixed in dev#278: a degraded
hazard's reason now reaches the summary. The vintage-dependence itself is dev#277.

## What the investigation measured, which is the more useful output

| | facilities | PWSIDs |
|---|---|---|
| water supply curated | 11,472 | 366 |
| **no curated source mix** | **14,734** | **503** |

Every facility resolves to some PWSID; the entire `NA` population is PWSIDs
absent from `water_supply_sources*.yaml`. The tail is short — the top 100 cover
75.3% of the gap — and it decomposes into three jobs needing different
treatment: state-institution self-supply (48 PWSIDs, 3,718 facilities), large
municipal (66, 4,642), and 17 **suspect matches** that should not be curated at
all, including a recycled-water boundary with population 0 carrying 171
facilities. Tracked with a full worklist in dev#279.

Match quality statewide, worth stating because coverage rests on it:

| `sabl_verified` | facilities |
|---|---|
| True | 6,796 |
| **False** | **4,676 (17.8%)** |
| no curated mix | 14,734 |

## Status

Run 014 is the current statewide artifact. The drought recalibration is
verified; the water-supply column carries 14,734 `NA`s, each now with a stated
reason.
