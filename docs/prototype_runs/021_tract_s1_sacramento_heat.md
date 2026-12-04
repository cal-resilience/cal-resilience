# Run 021 — Tract surface checkpoint S1: Sacramento County extreme heat

**Date:** 2026-10-16. **Proposal:** 0012 (statewide tract surface), checkpoint S1.
**Code:** PRs 2a, 3, 4a and 5a (heat kernels, gather, per-cell engine, cells
to tracts). **Scenario:** SSP3-7.0.

The first real tract result: every 2020 census tract in Sacramento County
(363), extreme heat, end to end from the public LOCA2-Hybrid stores.

> **Correction (2026-12-03): cooling degree days.** This checkpoint counted
> `cdd_65f` on the daily maximum, not the daily mean the methods memo defines
> (`docs/methods/degree_days.md`, "Correction"), so its cooling degree days
> are about three times the convention, and the `high` it reports for that
> indicator is not established on the corrected basis. The service-life
> result stands on days above the local threshold, which governs every tract.
> The baseline categories below have not been recomputed and may rest on
> `cdd_65f`.

## What ran

| Step | Detail | Measured |
|---|---|---|
| Gather | `tasmax`, 333 cells (every cell a Sacramento tract touches), 17 historical + 14 SSP3-7.0 selected runs | 31 of 31 runs, 0 failures, ~15 min from outside AWS; store 540 MB |
| Engine | heat per cell and run, 3 workers | 333 cells in 7 s wall, 13 CPU-s (0.04 s per cell); peak RSS 1.5 GB |
| Tracts | population weights (primary) and area weights | 363 tracts in 5 s |

**Store size, extrapolated:** 540 MB for 333 cells is about 70 GB per
variable statewide, so roughly 300–350 GB for the five variables. That is
within the proposal's revised estimate (250–370 GB).

## Gates

| Gate | Result |
|---|---|
| **Gather parity.** The store against the facility cell cache, every cached Sacramento cell, window and run | 360 / 360 series identical |
| **Engine parity.** Every cell against the facility path at its centre, reading the same store | 333 / 333 identical (ensembles, percentiles, categories, agreement, threshold, governing metric) |
| **LOCA2 coverage** | 1.0 for every tract; no masked cells |
| **Weighting divergence.** Population vs area, service-life category | 0 tracts |

## Result

| Extreme heat, 363 tracts (population-weighted) | high | medium | low |
|---|---:|---:|---:|
| current (1961–1990 baseline) | 196 | 167 | 0 |
| service life (2070–2099) | 363 | 0 | 0 |

- **Every tract is `high` by end of century,** with `robust` agreement, and
  `high` already at the 17th percentile.
- **The governing metric is days above the local extreme-heat threshold** in
  every tract. Heatwave count, cooling degree days and days above 95 °F and
  100 °F also reach `high` (co-governing).
- **In the baseline climate,** the urban north and the eastern foothills are
  `high`; the Delta and the south of the county are `medium`.
- **Against the facility path:** 860 of the 861 Sacramento SPI facilities in
  statewide-run-017 are `high` at service life, governed by the same indicator.
  Their baseline mix is more `medium` (58%) than the tracts' (46%), because
  facilities sit where state buildings are, and the tracts are weighted by
  where people live.

## Limits

- **3 km resolution.** LOCA2 does not resolve urban heat islands, and many
  urban tracts are smaller than one cell (`tract_surface.md` §1).
- **Bands.** The heat bands were fitted to building distributions and are
  applied unchanged, so tract and facility categories stay comparable.
- **Heat only.** Cold, wind, drought and compound fire weather follow in
  PRs 2b and 4b.
- **Open decisions.** The coverage floor's basis (D11)
  and the within-tract spread (D4) are still open decisions in the proposal.
