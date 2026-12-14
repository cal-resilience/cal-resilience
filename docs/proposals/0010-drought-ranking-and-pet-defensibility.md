# Proposal 0010 — Drought ranking and PET-method defensibility (M1)

| | |
|---|---|
| Status | Phase 1 decided 2026-10-05 (Option A), **re-decided 2026-10-13 after a units defect (dev#383): cutoff −1.5, bands 0.13 / 0.27, Hargreaves primary ([run 019](../prototype_runs/019_drought_resweep.md))**; Phase 3 re-run as statewide-run-020 (aggregates published 2026-12-13; per-building release and Zenodo DOI after the proposal 0011 notice window); Phases 0, 2 open |
| Date | 2026-10-03 |
| Target release | v0.1.0 — M1, the gate for the public source release (M2) |
| Target effort | 2-4 contributor-weeks |
| Prerequisites | Run 014 recalibrated-drought artifact (dev#275) — **done**; dev#266 (statewide prefetch OOM) for the Phase 3 rebuild |
| Author | cal-resilience contributors |
| Cross-references | dev#248 (drought cannot rank), dev#253 (site-screening tally has ~3 effective values), dev#1 (SPEI goodness-of-fit), dev#3 (SSP3-7.0 cross-validation), dev#6 (SPI alongside SPEI), dev#275 (cutoff recalibration); runs [012](../prototype_runs/012_statewide_penman_monteith.md) / [013](../prototype_runs/013_cutoff_sweep.md) / [014](../prototype_runs/014_recalibrated_drought.md); `docs/methods/drought_spei.md`, `docs/methods/loca2_bias_exposure.md`, `docs/methods/projected_eto_dataset.md`, `docs/methods/nasa_power_assessment.md`; `ROADMAP.md` M1 |

## Summary

The drought column once returned `high` for every California facility (dev#248),
collapsing the site-screening tally to ~3 effective values across 26,206
facilities (dev#253) — a screening column that ranks nothing. That operational
defect is **already resolved on `main`**: the dev#275 recalibration (SPEI cutoff
`−2.0`, horizon-fraction thresholds `0.50 / 0.85`) de-saturates it. Run 014
reports **2,865 `low` / 10,680 `medium` / 12,661 `high`**, with the 1961–1990
baseline still 100% `low` — discrimination, not a mere shift.

This proposal is therefore **not** a repair. It is the work that converts a
provisional fix into a *defensible* one before the framework goes public and
before the Phase C publication: decide whether the primary drought indicator is
**Hargreaves-Samani PET at the unconventional `−2.0` cutoff** (status quo) or
**Penman-Monteith PET at the standard `−1.0` (McKee "moderate") cutoff**
(literature-preferred, and validated against CIMIS this cycle); confirm the
downstream tally (dev#253) recovered; add the honest presentation layer dev#248 asks
for; and publish the corrected statewide assessment.

## Motivation

Two things make the current fix provisional rather than final:

1. **The thresholds are a fitting criterion, not an external standard.**
   `config/thresholds.yaml` states it plainly: `−2.0 / 0.50 / 0.85` were "chosen
   as the only pair giving a usable spread at both horizons while keeping the
   1961–1990 baseline at 100% `low` — a fitting criterion, not an external
   standard." Moving the drought bar to McKee "extreme" (`−2.0`) to obtain a
   spread is defensible only if the alternative — a correct evaporative-demand
   model at the conventional `−1.0` bar — does not already give one.

2. **The saturation might be a PET-model artefact, and the literature names it.**
   *(Tested and not borne out — see the Phase 1 outcome below. Kept as written
   because it is the hypothesis Phase 1 was built to test.)* The
   SPI diagnostic (`diagnose_spi_vs_spei.py`) isolated the driver: removing the
   PET term moves the projected drift from **+0.779 to +0.001**. The framework's
   PET is **Hargreaves-Samani**, which sees only temperature; Sheffield, Wood &
   Roderick (2012) and Milly & Dunne (2016) show temperature-only PET
   systematically overstates drying relative to Penman-Monteith, which accounts
   for humidity rising with temperature (so vapour-pressure deficit grows by less
   than temperature alone implies) and for radiation bounding available energy.
   A Penman-Monteith SPEI variant already exists in `drought.py`
   (`spei_pm_drought_fraction_12mo`, 9/15 PM-input-complete ensemble), and the
   ETo driver-validation program validated the PM implementation against CIMIS
   (−0.038 mm/day driven with station inputs; see `projected_eto_dataset.md`).

The open question is whether "Hargreaves at `−2.0`" or "Penman-Monteith at
`−1.0`" is the instrument the public release and the Phase C paper should stand
on. The measurements to answer it are mostly in place; this proposal converges
them into a decision, verifies the downstream effect, and ships.

## Phase 0 — Confirm current state (hours; data on disk)

1. **Close dev#248 against run 014.** Record the de-saturated distribution and the
   baseline-100%-`low` check; update or close dev#248 with the run-014 / dev#275
   verdict.
2. **Verify dev#253 — the open downstream question.** Recompute the `screen-sites`
   high-flag tally on run 014 and check whether ranked drought restored tally
   discrimination. Identify any *other* hazard that still saturates the tally
   (drought may not have been the only flat driver).

**Acceptance:** a short written statement of which hazard columns rank, and
which — if any — still collapse the site-screening tally.

## Phase 1 — The decision: PET method and cutoff

Run the already-built comparison statewide and choose the primary indicator.

- **Measurement:** `scripts/diagnose_pm_vs_hargreaves.py` over the statewide
  portfolio (cache-first; EC2 if needed). It holds everything fixed — same
  cells, GCMs, 1961–1990 calibration, 12-month scale, Pearson Type III — and
  changes only the PET method. The decisive readout: **does Penman-Monteith PET
  give a usable low/medium/high spread at the standard `−1.0` cutoff?**

- **Decision — pick one primary indicator for the public release:**
  - **A. Hargreaves + `−2.0` / `0.50` / `0.85`** (status quo, run 014). Full
    15-GCM ensemble; but fitted thresholds and a literature-known overstatement.
  - **B. Penman-Monteith + standard `−1.0`.** Literature-preferred; PM validated
    against CIMIS; but 9/15 ensemble for the baseline. Defensible *if* it ranks
    at `−1.0`.
  - **C. Penman-Monteith primary + Hargreaves companion**, with the continuous
    SPEI layer (Phase 2). Most transparent; carries both caveats explicitly.

- **Standardisation caveat to document.** PM PET inherits the LOCA2 input biases
  characterised in `loca2_bias_exposure.md` (solar-high, dry). SPEI standardises
  against the 1961–1990 baseline, so a *stationary* input bias largely cancels;
  only the PET **trend** drives saturation, which is exactly the term
  Penman-Monteith moderates relative to Hargreaves. State this in the memo so a
  reviewer does not read the input bias as invalidating the index.

**Outcome (2026-10-05): Option A.** [Run 016](../prototype_runs/016_pm_vs_hargreaves_decision.md)
measured 200 statewide cells at −2.0, −1.5 and −1.0. Penman-Monteith does **not**
rank at the standard −1.0 cutoff: 96–98% of cells are `high` at both future
horizons with the original 0.20 / 0.30 thresholds, and 79% at end-century even
with 0.50 / 0.85. The Motivation-2 premise does not hold on LOCA2 California:
PM ETo rises *more* than Hargreaves PET (+10.4% vs +7.8% by end-century), and
the two methods rank cells alike (Spearman 0.72–0.84). Hargreaves + −2.0 /
0.50 / 0.85 stays the scored primary on all 15 GCMs, and PM stays a reported
companion. The verdict is in
[`drought_spei.md`](../methods/drought_spei.md#the-m1-decision-hargreaves-at-20-stays-primary--added-2026-10-05).
The measurement also exposed an ensemble-weighting defect: percentiles are
taken over runs, not one vote per GCM (dev#355). It must be fixed before Phase 3.

**Acceptance:** a one-page methods-memo verdict (this also satisfies the Phase C
/ M5 methods-review item on the GCM-ensemble + threshold question);
`config/thresholds.yaml` and `docs/methods/drought_spei.md` updated to the chosen
primary; the non-primary indicator retained as a documented companion.

## Phase 2 — Downstream and presentation (dev#248's own plan)

- Address any additional saturated tally driver found in Phase 0.2 (may be its
  own scope).
- Implement dev#248's presentation plan: keep the categorical column, captioned as a
  **statewide condition rather than a site ranking** where that remains true at
  the chosen cutoff; add a **continuous SPEI-intensity layer on a distinct
  palette** so it cannot be read as an alternative risk score; surface
  **`ensemble_agreement`**, which already varies and is in the summary CSV today.
  Explicitly rejected (per dev#248): percentile-rescaling the categorical layer to
  make the map colourful — that puts two meanings behind one visual grammar.

**Acceptance:** the LEED workbook and the `analyze` outputs render a ranked
drought column, a continuous SPEI layer, and `ensemble_agreement`.

## Phase 3 — Validate and publish

- **Prerequisite:** resolve the statewide prefetch OOM (dev#266), or run the rebuild
  at reduced parallelism — required for a clean full-state run.
- Re-run the statewide assessment with the finalised drought → **`statewide-run-015`**.
- Publish per the statewide-assessment release plan: GitHub Release + a Zenodo
  dataset DOI (concept DOI so future re-runs are new versions), superseding runs
  011/014, with a run memo documenting the before/after and the standing
  limitations. Annotate runs 011/014 as pre-drought-correction.

**Acceptance:** `statewide-run-015` tagged and DOI'd with a ranked, defensible
drought column; dev#248 and dev#253 closed; the public source release (M2) unblocked.

## Risks and dependencies

- **dev#266 (statewide OOM)** gates the Phase 3 rebuild.
- **dev#355 (ensemble weighting)** gates the Phase 3 rebuild: statewide-run-015
  must take one vote per GCM, per `ensemble_handling.md` decision 2.
- **PM 9/15 ensemble** is smaller than the 15-GCM standard; weigh it in the
  Phase 1 decision (a defensible index on fewer models vs an overstated one on
  all 15).
- **Fitted thresholds** are the defensibility crux; Phase 1 either blesses them
  or replaces them with PM-at-standard-cutoff. This overlaps the Phase C
  methods-review item, so the Phase 1 verdict is a direct Phase C input.
- The decision is reversible in configuration: both indicators remain computed,
  so the primary can be revisited if Phase C review prefers the other.

## Out of scope

- A new PET method beyond the two already implemented (Hargreaves, ASCE
  Penman-Monteith).
- A California-specific SPEI distribution-fit study (dev#1) beyond what the Pearson
  Type III choice already provides; raised only if Phases 0–1 do not explain the
  behaviour, which run 013/014 indicate they do.
- Composite multi-hazard scoring (explicitly rejected at v0.1 per the
  cross-hazard-consistency principle).
