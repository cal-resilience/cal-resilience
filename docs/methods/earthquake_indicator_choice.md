# Earthquake indicator choice — pgam vs pgauh

This memo explains the framework's choice of indicator for the
earthquake hazard, the access path used to query it from the USGS
National Seismic Hazard Model (the 2018 edition, through the ASCE 7-22
design-parameter service), and the reasoning behind
selecting the ASCE 7-22 design PGA (`pgam`) rather than the strict
2%-in-50-years uniform-hazard PGA (`pgauh`).

## Reconnaissance

The legacy USGS web service `nshmp-haz-ws` (which the build prompt
anticipated) only hosts editions through E2014. Reconnaissance
during Round 4 found the ASCE 7-22 design parameters published through
the new USGS Earthquake Hazard Toolbox stack:

* **Front-end app** — https://earthquake.usgs.gov/nshmp/
* **Public API** — `https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate`
  with query parameters `latitude`, `longitude`, `riskCategory`,
  `siteClass`, and `title`. Until 2026-10 the framework called
  `ws/designmaps/asce7-22.json`, which now redirects there; the
  parameters and response are the same.

The endpoint returns a JSON document carrying ASCE 7-22 design
parameters, all built from the **2018 NSHM** (see *Model vintage*
below). Three at-point PGA
fields are present:

| Field | Meaning |
|---|---|
| `pgauh` | Uniform-hazard PGA at 2% probability of exceedance in 50 years (the strict 2%/50yr PGA). |
| `pga84th` | 84th-percentile deterministic ground motion (an upper-bound scenario for sites near major faults). May be null in low-to-moderate hazard areas where the deterministic cap does not apply. |
| `pgam` | The ASCE 7-22 design PGA, equal to `min(pgauh, pga84th)`. For low-to-moderate hazard areas this equals `pgauh`; for very-high hazard areas (e.g. directly above the Hayward Fault) it is capped by the 84th percentile. |

## Model vintage: 2018 (corrected 2026-10-27)

Until 2026-10-27 this memo, the adapter and the outputs said the values
came from the **2023** NSHM. They come from the **2018** NSHM, the model
ASCE 7-22 is built on:

- the service reports `metadata.modelVersion` `v5.0.x`, the 2018 model
  line (the 2023 model is `nshm-conus` 6.x);
- at USGS test sites the service's `pgauh` reproduces the 2018 gridded
  hazard curves (Rukstales and Petersen 2019), interpolated to 2% in 50
  years, to within rounding, and differs from the 2023 values (CONUS.2023.R2):

| site | service `pgauh` | 2018 grid | 2023 grid |
|---|---:|---:|---:|
| Eureka | 1.46 g | 1.461 g | 1.473 g |
| Concord | 1.11 g | 1.110 g | 0.847 g |
| Fresno | 0.27 g | 0.271 g | 0.336 g |
| Los Angeles | 0.85 g | 0.847 g | 0.874 g |
| Irvine | 0.54 g | 0.537 g | 0.548 g |

**The values were always 2018; only the label was wrong.** No score
changes. Statewide runs through run 018 carry the label "USGS NSHM 2023"
in their earthquake notes and provenance; read it as 2018. The output key
`usgs_nshm_2023` is kept unchanged, so existing outputs keep the same schema.

**2018 is the right model for buildings while ASCE 7-22 is the code in
force.** The indicator is `pgam` because it matches an ASCE 7-22 review
(*The choice*, below); a 2023 value would not. The 2023 NSHM is the basis of the next
code cycle (ASCE 7-28). The framework moves to it, for buildings and
tracts together, when California adopts that edition.

## The choice

```mermaid
flowchart TD
    N["USGS NSHM 2018<br/>(ASCE 7-22), static, 2%/50yr"] --> THREE["three values at the point"]
    THREE --> UH["pgauh<br/>uniform-hazard"]
    THREE --> D84["pga84th<br/>deterministic 84th"]
    THREE --> M["pgam<br/>DETERMINISTICALLY CAPPED"]

    M --> BC["PGA at the BC reference<br/>Vs30 = 760 m/s"]
    BC --> Q{"Tier 2 supplies<br/>site_class_asce_7?"}
    Q -->|no| PASS["passes through unchanged<br/>(v0.1 behaviour)"]
    Q -->|"class F"| FLAG["NOT amplified —<br/>flagged for a site-specific study"]
    Q -->|"A-E"| AMP["pga_site = F_PGA x pga_bc<br/>ASCE 7-16 Table 11.8-1"]

    PASS --> CLS["classify at 0.10 / 0.40 g"]
    FLAG --> CLS
    AMP --> CLS

    UH -.->|"provenance only"| P["source_metadata"]
    D84 -.->|"provenance only"| P

    style M fill:#1f4e5f,color:#fff
    style AMP fill:#1f4e5f,color:#fff
    style FLAG fill:#5f4b1f,color:#fff
```

`pgam` is the indicator because it is the published ASCE 7-22 design value — a
reader cross-referencing the standard finds matching numbers. `pgauh` alone
overstates hazard where deterministic ground motions cap it, and the cap is part
of the official methodology rather than a simplification.

**Amplification is a correction, not context.** The amplified value is what gets
classified. Without a Tier 2 site class the BC-reference figure passes through,
which is why deep-basin sites (LA, Bay Area, San Fernando Valley) are
systematically under-screened until one is supplied.

**Not in scope for v0.1:** liquefaction and surface fault rupture. Neither is
sampled — there is no CGS Seismic Hazard Zone or Alquist-Priolo adapter.
Liquefaction reaches the framework only as a *user-declared* Tier 2 field
(`liquefaction_zone_status`), never as a spatial lookup. Both are limitations,
not outputs.

The framework reports `pgam` as the `pga_2pct_50yr` indicator
value. Reasoning:

1. **`pgam` is the published authority for the design-basis PGA
   at the point per ASCE 7-22**, the standard the LEED v5
   Climate Resilience Assessment template references for
   earthquake design. A reader looking at the framework output
   and cross-referencing ASCE 7-22 will find matching numbers.
2. **`pgam` matches the build-prompt reference values for SF
   (0.4-0.6 g) and Sacramento (0.15-0.30 g)** exactly, validating
   the adapter against the documented expectations during
   reconnaissance.
3. **The deterministic cap is part of the official methodology**.
   `pgauh` alone overstates hazard at sites where deterministic
   ground motions provide an upper bound, in a way that the
   official seismic design standards are explicit about
   capping. A framework consumer who sees a "high" earthquake
   score expects the underlying number to be the published
   design value, not a more conservative upper-bound estimate.
4. **`pgauh` and `pga84th` are not lost** — both travel through
   the framework's source provenance dict and are written into
   each indicator result's `source_metadata`, so a deeper review
   can examine them when needed.

In practice, the choice between `pgam` and
`pgauh` does not affect a facility's category (the bands at
0.10 / 0.40 g are spaced widely enough that the cap-vs-uncap
delta of 0.05-0.20 g doesn't flip categories). The choice would
matter for portfolios with facilities at sites near Class A faults
where pga84th < pgauh substantially — for those portfolios the
indicator value is more interpretable and more actionable when it
matches what an ASCE 7-22 review would report.

## SF as the canonical example

San Francisco Civic Center sits about 18 km from the Hayward
Fault, where the deterministic cap kicks in:

| Field | Value at (37.7749, -122.4194), site class BC |
|---|---|
| `pgauh` | 0.75 g |
| `pga84th` | 0.54 g |
| `pgam` | 0.54 g (= min(0.75, 0.54)) |

The deterministic cap reflects the 84th-percentile ground motion
from the largest expected event on the nearest active fault — a
plausible upper bound on what an actual earthquake at the site
could produce. Reporting 0.75 g would imply a level of shaking
beyond what any single fault scenario would deliver; reporting
0.54 g communicates the design-basis value engineers actually
work with.

## Sacramento as the no-cap example

Sacramento is far from major California faults; its
`pgauh = pgam = 0.25 g` and `pga84th` is `null`. No
deterministic cap applies. The strict 2%/50yr PGA equals the
ASCE 7-22 design PGA — the indicator value is unambiguous.

## Site-class amplification (NEHRP) — delivered

The `pgam` above is at the reference site class **Vs30 = 760 m/s** (NEHRP
B/C boundary), so it *under-screens* a facility on softer soil — the memo's
recurring warning that deep-basin LA / Bay / San Fernando sites are
systematically under-represented. When a Tier 2 record supplies
`building.site_class_asce_7`, the assessor now multiplies the BC-reference PGA
by the ASCE 7 site coefficient **F_PGA** before classifying:

```
pga_site = F_PGA[site_class][bin(pga_bc)] x pga_bc      # then classify(pga_site)
```

* **Factors** are the ASCE 7-16 Table 11.8-1 F_PGA set, binned by PGA level, in
  the calibratable [`config/nehrp_site_amplification.yaml`](../../config/nehrp_site_amplification.yaml)
  (source cited there). Softer soil raises PGA (site class E can nearly double it
  at low PGA); harder rock (A/B) de-amplifies.
* **Site class F** (special soils — liquefiable, sensitive clays, peats) requires
  a site-specific ground-motion study per ASCE 7 §11.4.8 and is **not** amplified
  by a table lookup; the result is flagged for Class 2 in provenance instead.
* **Detail-driven, not inferred.** With no Tier 2 record (or no site class) the
  BC-reference value passes through unchanged — the v0.1 behaviour. The per-horizon
  `source_metadata` carries a `site_class_amplification` block
  (`site_class`, `F_PGA`, `pga_bc_g`, `pga_site_g`, datum, source) alongside the
  existing `pgauh_g` / `pga84th_g`.
* **Refines the Class-1 shaking score only.** Site class never feeds LEED columns
  5-7 (Sensitivity / Adaptive Capacity / Potential Impact), which stay detail-driven
  via the pipeline's §2–§10 path (`docs/methods/tier2_leed_columns.md`) — locked by
  a guardrail test.

Screening caveat: F_PGA is a simplified single-factor approximation relative to
the 760 m/s reference; a Class-2 study would use the period-dependent multi-period
site response. Blast radius today is test fixtures only (no production Tier 2 data).

## What v0.2 may still revisit

* **Risk Category III/IV.** ASCE 7 Risk Categories III (e.g.
  schools, jails) and IV (essential facilities — hospitals,
  emergency operations) apply slightly different deterministic-
  cap rules. The framework currently queries riskCategory=II;
  v0.2 may expose Risk Category as a per-facility parameter.
* **PGV (peak ground velocity).** Not currently scored. ASCE 7-22
  publishes PGV at 2%/50yr alongside PGA; could be a secondary
  indicator for portfolios with displacement-sensitive equipment.
* **Spectral acceleration at relevant building periods.** The
  framework's PGA-only screening doesn't capture period-dependent
  hazard. Tier 2 (Class 2) work would consult the full
  multi-period MCE_R spectrum the designmaps endpoint also
  returns.

## References

* Petersen, M.D., et al. (2020), *The 2018 update of the US
  National Seismic Hazard Model: Overview of model and
  implications*, Earthquake Spectra 36(1), 5-41. The model behind
  ASCE 7-22 and the values used here.
* Rukstales, K.S., and Petersen, M.D. (2019), *Data release for
  2018 update of the U.S. National Seismic Hazard Model*, USGS
  data release, https://doi.org/10.5066/P9WT5OVB.
* Altekruse, J.M., Powers, P.M., and Milner, K.R. (2026),
  CONUS.2023.R2 hazard curves and uniform-hazard ground motion
  values, USGS data release, https://doi.org/10.5066/P14VGAV4.
  Used only for the vintage check above.
* Petersen, M.D., et al. (2024), *The 2023 US 50-State National
  Seismic Hazard Model: Overview and implications*, Earthquake
  Spectra, https://doi.org/10.1177/87552930231215428.
* USGS Earthquake Hazard Toolbox —
  https://earthquake.usgs.gov/nshmp/.
* ASCE 7-22, Chapter 11 — Seismic Design Criteria, Sections
  11.4 (Site Coefficients) and 11.8 (Geologic Hazards). Defines
  the deterministic-cap methodology the designmaps endpoint
  applies.
* `cal_resilience/data_sources/usgs_nshm.py` — the adapter
  implementation.
* `docs/hazards/earthquake.md` — domain background and
  Class 1 / Class 2 boundary discussion.
