# Run 016 — Penman-Monteith vs Hargreaves: the M1 drought decision

**Date:** 2026-10-04/05 (EC2, us-west-2)
**Portfolio:** SPI statewide (`full_spi_statewide.parquet`, the 2026-08-02 snapshot used by run 014); 200 distinct LOCA2 cells drawn from it
**Scenario:** SSP3-7.0
**Ensemble:** 25 runs from **8 GCMs**, the models publishing all seven PM inputs for both historical and ssp370 (MPI-ESM1-2-HR ×6, INM-CM5-0 ×5, MRI-ESM2-0 ×5, EC-Earth3-Veg ×4, EC-Earth3 ×2, ACCESS-CM2, CNRM-ESM2-1, GFDL-ESM4 ×1 each)
**Script:** `scripts/run_pm_decision_ec2.sh -2.0 -1.5 -1.0` → `scripts/diagnose_pm_vs_hargreaves.py --cells 200 --cutoff <c>`
**Code:** `fde0185` plus the `--cutoff` option this PR commits
**Outputs:** `reports/pm_vs_hargreaves_{diagnostic,c-1.5,c-1.0}.csv`, 15,000 rows each (200 cells × 25 runs × 3 horizons)

> **Correction (2026-12-03): Hargreaves day of year.** The Hargreaves PET measured here had a
> radiation season that drifted about 0.75 day a year; the Penman-Monteith side was correct. See
> `docs/methods/drought_spei.md`, "Correction (2026-12-03)".

This is the measurement for [proposal 0010](../proposals/0010-drought-ranking-and-pet-defensibility.md)
Phase 1. It holds everything fixed except the PET method: the same cells, runs,
1961–1990 calibration, 12-month scale and Pearson Type III. It asks the
proposal's decisive question: **does Penman-Monteith PET give a usable
low / medium / high spread at the standard −1.0 cutoff?**

**It does not.** The primary indicator stays Hargreaves at −2.0 / 0.50 / 0.85
(proposal 0010 Option A). The verdict is recorded in
[`drought_spei.md`](../methods/drought_spei.md#the-m1-decision-hargreaves-at-20-stays-primary--added-2026-10-05).

## Medians: PM trims the drift, it does not remove it

Median drought fraction over all (cell, run) rows, baseline → end-century:

| cutoff | Hargreaves | Penman-Monteith |
|---|---|---|
| −2.0 | 0.017 → 0.769 (drift +0.752) | 0.020 → 0.661 (drift +0.641) |
| −1.5 | 0.063 → 0.914 (drift +0.851) | 0.063 → 0.828 (drift +0.765) |
| −1.0 | 0.158 → 0.981 (drift +0.823) | 0.155 → 0.933 (drift +0.779) |

The −1.0 drifts reproduce the 40-cell measurement in `drought_spei.md`
(+0.824 / +0.790) on five times the cells.

## Bands: the decisive readout

Share of cells low / medium / high (%), each cell banded on its ensemble
median. "Per run" is how the scored column aggregates today; "per GCM" averages
each model's members first, one vote per model (`ensemble_handling.md`
decision 2; see dev#355).

**Standard cutoff −1.0**

| thresholds | aggregation | horizon | Hargreaves | Penman-Monteith |
|---|---|---|---|---|
| 0.20 / 0.30 (memo original) | per run | mid-century | 0.0 / 0.5 / 99.5 | 2.5 / 1.0 / **96.5** |
| | per run | end-century | 0.0 / 0.0 / 100.0 | 2.5 / 0.0 / **97.5** |
| | per GCM | end-century | 0.0 / 0.0 / 100.0 | 1.5 / 0.5 / **98.0** |
| 0.50 / 0.85 (adopted, fitted) | per run | mid-century | 2.0 / 30.0 / 68.0 | 9.0 / 83.5 / 7.5 |
| | per run | end-century | 0.0 / 12.5 / 87.5 | 4.0 / 17.0 / **79.0** |
| | per GCM | end-century | 0.0 / 1.0 / 99.0 | 3.0 / 12.0 / **85.0** |

**Adopted cutoff −2.0, thresholds 0.50 / 0.85**

| aggregation | horizon | Hargreaves | Penman-Monteith |
|---|---|---|---|
| per run | mid-century | 44.0 / 52.0 / 4.0 | **91.0** / 9.0 / 0.0 |
| per run | end-century | 30.0 / 36.0 / 34.0 | 21.5 / 63.0 / 15.5 |
| per GCM | mid-century | 30.5 / 63.0 / 6.5 | **88.5** / 11.5 / 0.0 |
| per GCM | end-century | 2.5 / 44.0 / 53.5 | 12.0 / 70.5 / 17.5 |

The 1961–1990 baseline bands 100% `low` in every configuration. The highest
baseline cell is 0.166 (Hargreaves) and 0.169 (PM) at −1.0.

−1.5 sits between the two, as expected. With 0.20 / 0.30 PM is 95.5% `high` at
end-century. The full tables are printed by the script.

## Findings

1. **PM at the standard −1.0 cutoff saturates.** With the thresholds the
   memo originally paired with −1.0, 96–98% of cells are `high` at both future
   horizons. Even the fitted 0.50 / 0.85 pair leaves 79–85% `high` at
   end-century. Option B is "defensible *if* it ranks at −1.0", and it does not
   rank.

2. **The saturation is not a Hargreaves artefact on this data.** The literature
   case (Sheffield et al. 2012; Milly & Dunne 2016) is that temperature-only
   PET overstates the drying *trend*. In LOCA2 California the PM trend is the
   larger one. Mean PET, baseline → end-century, averaged over (cell, run):

   | | baseline | end-century | change (mean of per-run ratios) |
   |---|---|---|---|
   | Hargreaves PET | 3.54 mm/day | 3.82 mm/day | **+7.8%** |
   | PM ETo | 3.50 mm/day | 3.87 mm/day | **+10.4%** |

   PM still yields lower drought fractions, so the difference must come from
   how its PET series sits against its own 1961–1990 fit (timing and
   variability), not from a smaller trend. This run does not diagnose which.
   Removing PET altogether (SPI) collapses the drift, so evaporative demand
   drives the saturation. The choice between these two models of it does not.

3. **The two methods rank cells alike.** The Spearman correlation of cell
   medians, Hargreaves vs PM, is 0.82–0.84 at mid-century and 0.72 at
   end-century, at every cutoff. Neither method reorders the state.

4. **At −2.0, PM loses mid-century discrimination.** PM bands 89–91% of cells
   `low` by 2031–2060, where Hargreaves gives a three-way split. PM
   discriminates better at end-century. Neither PET dominates across
   horizons.

5. **Run weighting moves a third of cells.** At −2.0 end-century, Hargreaves
   bands 30 / 36 / 34 per run and 2.5 / 44 / 53.5 per GCM. That is a separate
   defect (dev#355), not part of this decision. The verdict holds under either
   weighting: per GCM, PM at −1.0 is *more* saturated (85% `high`).

## The decision

**Option A: Hargreaves + −2.0 / 0.50 / 0.85 stays the scored primary**, on all
15 GCMs (`ensemble_handling.md` decision 3). Penman-Monteith remains a reported,
unscored companion with its reduced ensemble in provenance.

The justification changes. The thresholds are still a fitting criterion, and
the memo still says so. But they are not compensating for a temperature-only
PET. The conventional −1.0 cutoff saturates under **both** PET methods, so moving
to −2.0 is what makes the column rank at all. Changing the PET would not.

## What this does not settle

- **Weighting (dev#355).** Run 014 and this run both take percentiles over runs.
  statewide-run-015 must use one vote per GCM, and its band counts will differ
  from run 014's.
- **Why PM's drought fractions are lower despite a larger trend** (finding 2).
  A diagnosis needs the PET anomaly variance per method against the baseline
  fit. It is not needed for the decision.
- **8 GCMs, not 15.** These are like-for-like comparisons on the PM-complete
  subset. The Hargreaves numbers here are not run 014's 15-GCM numbers.
