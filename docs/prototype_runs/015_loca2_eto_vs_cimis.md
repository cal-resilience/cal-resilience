# Run 015 — LOCA2-driven ETo against the CIMIS observed record

**Date:** 2026-09-14
**Stations:** 95 CIMIS stations, 434,611 paired station-days, 1995–2014
**Ensemble:** 31 LOCA2 simulations (9 models) per station
**Outputs:** `reports/loca2_vs_cimis_eto.csv`, `..._by_station.csv`

This is the validation dev#257
gates the projected-ETo artefact on, and the first actual measurement for
dev#247.

## What it tests, and what it does not

| | what it validates |
|---|---|
| run 013's CIMIS work | CIMIS station inputs → our PM code → CIMIS ETo. **The equation.** r = 0.9909 over 701,579 station-days. |
| **this run** | LOCA2 historical → our PM code → CIMIS observed. **The chain.** |

The artefact would be computed from LOCA2, so bias in `rsds`, `hursmin`,
`hursmax` or `wspeed` propagates into the published values and is invisible to
the first check. This is the one that matters for publication.

## Result

| metric | value |
|---|---|
| monthly mean bias | **+0.199 mm/day**, r = **0.976** |
| annual total | **+5.5%**, r = 0.943 |
| interannual variability | observed 212 mm, LOCA2 198 mm — ratio **0.93** |
| daily | bias +0.202, RMSE 1.053, r = 0.879 |

**The seasonal cycle is reproduced almost exactly.** LOCA2-driven ETo runs about
5.5% high on annual totals and slightly under-disperses year-to-year
variability. Both are modest, both are the kind of thing a dataset documents
rather than corrects.

Daily r = 0.879 is *better* than expected. The prior was that a downscaled model
has no skill at a specific day at a specific station — true for precipitation
and temperature extremes, evidently less so for ETo, which is smoother and more
radiation-driven.

## The reported aridity gradient was an artefact

The script's own summary printed `corr(bias, station mean ETo) = -0.518`, with
the wettest quartile at +0.595 mm/day against +0.115 for the driest. Read
straight, that is a strong geographically-structured bias and a problem for
publication.

It came from **two stations with one paired day each** — Ripley and Westmorland
North — whose observed ETo was **0.0 mm/day**, not a physical value, carrying
biases of +7.1 and +2.7. In the per-station rollup they weighed the same as a
station with 7,049 days.

| minimum record | stations | mean bias | corr(bias, obs) |
|---|---|---|---|
| 1 day (as first reported) | 95 | +0.288 | **−0.518** |
| 30 days | 93 | +0.188 | −0.106 |
| **365 days (the new default)** | **90** | **+0.193** | **−0.123** |
| 5 years | 78 | +0.205 | −0.150 |

At the 365-day default the quartiles read:

| aridity | stations | bias | as % of station mean |
|---|---|---|---|
| wettest | 23 | +0.209 | +7.3% |
| 2 | 22 | +0.285 | +8.5% |
| 3 | 22 | +0.179 | +4.7% |
| driest | 23 | +0.100 | **+2.1%** |

A mild tendency to run higher at wetter stations, not the −0.52 the raw summary
claimed. `--min-days` now defaults to 365 and the unfiltered per-station frame
is still written, so the exclusion is auditable.

**Pooled metrics were never affected** — two days in 434,611 change nothing.
Only the per-station rollups were vulnerable, and only they are filtered.

## Why 95 stations and not 261

Not a cache gap, and not our code. **DWR's ASCE archive covers far fewer
stations than the legacy one:**

| year | Phase3 (ASCE) | legacy (CIMIS Penman) | only in legacy |
|---|---|---|---|
| 2000 | 60 | 115 | 55 |
| 2010 | 93 | 134 | 43 |
| 2014 | 110 | 144 | 35 |

DWR appears to have recomputed ASCE ETo only for currently-active stations.
Every station that produced data here is `Active`; all 106 `Inactive` stations
with a warm LOCA2 cache produced none. Historical records for decommissioned
stations exist **only** under the retired Penman equation, which is not a valid
comparator for an ASCE implementation.

Of the 257 stations with a warm cache, 162 produced no paired days: 36
disconnected before 1995, 25 connected after 2014, and the remainder are absent
from the Phase3 archive for the window.

So 95 is the ceiling of what DWR publishes in ASCE form for 1995–2014, not a
shortfall to be fixed by prefetching more.

## What this means for the artefact (dev#257)

Prerequisite 2 is **met**. The chain validates: the seasonal cycle is right, the
magnitude is 5.5% high, and interannual variability is 7% under-dispersed.

Three things the dataset documentation must state:

1. **LOCA2-driven ETo runs ~5.5% high** against CIMIS observations over
   1995–2014, with a mild tendency toward larger relative bias at wetter
   stations (+7% vs +2%).
2. **The daily-vs-hourly convention.** CIMIS publishes an hourly sum; we compute
   daily with the daily-step coefficients. That alone accounts for about
   −0.046 mm/day of offset in the opposite direction (run 013's finding), so a
   user comparing our values to a CIMIS observation sees the two effects
   combined.
3. **Validation covers 95 stations, not the full network**, for the archive
   reason above.

## Caveats

* Historical only. LOCA2 historical ends 2014, so nothing here tests the
  projections the artefact would actually publish — it tests the machinery that
  produces them.
* 9 of 15 GCMs, the Penman-Monteith intersection
  ([`drought_spei.md`](../methods/drought_spei.md)).
* Interannual variability is compared as a ratio of standard deviations, which
  says nothing about whether individual years line up.
