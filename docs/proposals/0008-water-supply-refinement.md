# Proposal 0008 — Water-supply attribution refinement (v0.3.x → v0.4)

| | |
|---|---|
| Status | Accepted (2026-07-25; four review decisions recorded) — sub-sprint A in progress |
| Date | 2026-07-25 |
| Target release | v0.3.x (sub-sprints A/B) → v0.4 (sub-sprint C) |
| Target effort | ~6-9 contributor-weeks across three sub-sprints |
| Prerequisites | Proposal 0007 skeleton merged (PRs dev#99, dev#100, dev#102, dev#104) — **done** |
| Author | cal-resilience contributors |
| Cross-references | proposal 0007 (water-supply attribution — the skeleton this refines); `docs/methods/water_supply_drought.md`; epic dev#98; research issues dev#93 (R3), dev#94 (R4), dev#95 (R5), dev#96 (R6), dev#97 (R7), dev#105 (R8), dev#106 (R9) |

## Summary

Proposal 0007 shipped the water-supply drought **skeleton**: the chain
`facility → SABL polygon → PWSID → curated PWSID→basin map → Noah-MP basin
runoff → B2 expected-impact score`, with three provisional pilot utilities and
hand-estimated allocation shares. This proposal turns that skeleton into (a) an
**auditable, portfolio-scale allocation-share layer** grounded in structured
data (sub-sprint A), (b) **share provenance, honest coverage surfacing, and B2
validation** (sub-sprint B), and (c) a **groundwater (SGMA) branch and an
imported-water context layer** (sub-sprint C, v0.4).

The organising principle: under the B2 rule the allocation `share`s are
**load-bearing weights on total supply**, so share *quality* is the single
highest-leverage lever. The 2026-07 data-source reconnaissance
(maintainer working-side reconnaissance notes, outside the repo) found
the structured sources needed to derive shares empirically rather than by
UWMP-PDF estimation — chiefly the SWRCB **electronic Annual Report (eAR)**,
already wired as `SwrcbEarSource` (dev#104). Sub-sprint A is therefore ready to
start immediately.

## Motivation

The skeleton's shares are provisional and cover 3 PWSes. Two gaps limit its
value:

1. **Share quality.** B2's headline number scales directly with the shares, yet
   they were hand-estimated. The eAR publishes each PWSID's produced-water split
   (groundwater / surface / purchased) as CC-BY monthly data — an empirical,
   auditable basis. But eAR's "Purchased" category is ambiguous (a true
   unmodellable import like LADWP←MWD vs a *modellable* intra-utility wholesale
   transfer like SFPUC-retail←SFPUC/Hetch Hetchy), so it must be combined with
   UWMP tracing and NLDI basin identity to resolve shares — not used alone.
2. **Coverage.** ~3 of a ~50-80-PWS portfolio are mapped; ~30% of facilities
   depend partly on groundwater (a branch the skeleton flags but does not score);
   and import-heavy utilities read *lower* than true risk (the deliberate B2
   lower-bound), with the `unassessed_fraction` under-surfaced.

## Scope

Three dependency-ordered sub-sprints. Every new adapter is a `@register`'d
`DataSource` (offline-first cache + live fallback), wired into
`load_builtin_data_sources()` with a `config/sources.yaml` block — mirroring the
existing `_swrcb_sabl.py` / `_noah_mp_basins.py` / `_swrcb_ear.py`.

### Sub-sprint A — Allocation shares + portfolio scaling (R3 dev#93) — the headline

| Item | Deliverable | Effort |
|---|---|---|
| **A1** | `water_supply/share_derivation.py` + `scripts/derive_water_supply_shares.py` — turn eAR `source_mix` into derived, provenance-tagged shares | 3-4 d |
| **A2** | `_cnra_uwmp.py` (`@register("cnra_uwmp")`) — CNRA CKAN UWMP Tables 6-8/6-1/2-1 to disambiguate eAR "Purchased" (import vs wholesale) + 2045 mix | 4-6 d |
| **A3** | `_usgs_nldi.py` (`@register("usgs_nldi")`) — NLDI/NHDPlus: point → upstream basin/HUC + COMID join key (surface sub-branch) | 3-4 d |
| **A4** | `_dwr_small_systems.py` (`@register("dwr_small_systems")`) — DWR i07 (carries PWSID); SABL small-system fallback in the hazard's `_resolve` path (R7) | 2-3 d |
| **A5** | Scale `config/water_supply_sources.yaml` 3 → ~50-80 PWS via the A1-A4 pipeline, each row provenance-tagged | 5-8 d |

### Sub-sprint B — Provenance, surfacing & B2 validation (R5 dev#95, R7 dev#97)

| Item | Deliverable | Effort |
|---|---|---|
| **B1** | Per-source `provenance` block in `water_supply_sources.yaml` + loader validation + hazard `share_provenance` (do before A5 scales the file) | 2-3 d |
| **B2** | First-class output surfacing of `modelled_fraction` / `unassessed_fraction` + **named** imports (kept out of LEED cols 5-7) | 2-3 d |
| **B3** | `scripts/validate_b2_attribution.py` — compare B2 vs A/B1/C over the portfolio (focus on the `modelled_fraction < 0.25` regime); feeds an R5 memo addendum | 3-4 d |

### Sub-sprint C — Groundwater + imported-water (v0.4)

| Item | Deliverable | Issue | Effort |
|---|---|---|---|
| **C1** | `_dwr_sgma.py` — SGMA/B118 groundwater branch (new `modelled` category; hazard dispatches by source `kind`) | R8 dev#105 | 8-12 d |
| **C2** | `_usbr_rise.py` — CVP reservoir context (`Accept: application/vnd.api+json`) | R9 dev#106 | 4-5 d |
| **C3** | `_noaa_nwm.py` — NWM streamflow by COMID (reuses A3); `scripts/prefetch_noaa_nwm.py` | R9 dev#106 | 4-6 d |
| **C4** | `_cdec.py` — SWP operational context | R9 dev#106 | 2-3 d |

## Share-derivation design (A1) — the core method

Combine three sources in fixed precedence to resolve the Purchased ambiguity,
per PWSID:

1. **eAR `source_mix`** (the anchor: measured, PWSID-keyed volume split).
2. **UWMP (A2)** disambiguates `purchased` → Colorado/SWP import (`modelled:
   false`, named) vs wholesale (recurse **one hop** into the seller's modelled
   basins).
3. **NLDI (A3)** resolves the surface fraction to a Noah-MP GageID / COMID.

```
mix = eAR.source_mix(pwsid, years=AVG_WINDOW)          # 5 most-recent eAR years
  surface_water  -> NLDI / curated GageID -> modelled: true
  groundwater    -> v0.3.x modelled:false + GW-flag; v0.4 SGMA basin -> modelled:true
  purchased      -> UWMP: Colorado/SWP -> modelled:false named import
                          wholesale     -> recurse once into seller
  recycled/non_potable -> modelled:false
normalize shares to 1.0   (loader invariant)
```

**Multi-year averaging (mandatory).** The committed `share` is the volume-weighted
mean over the 5 most-recent eAR years (a single drought year is a poor anchor:
LADWP's own surface share fell ~40%→~15% in 2022 as purchases rose to
compensate). A `share_range` = (driest, wettest) year is recorded in provenance
and feeds R5 share-uncertainty propagation.

**Provenance block (per source, versioned):**
```yaml
- basin: "TLG"
  share: 0.94
  modelled: true
  provenance:
    derived_from: ["eAR:2018-2022", "UWMP:2020 Table 6-8"]
    method: "eAR volume-weighted mean, purchased disambiguated via UWMP"
    share_range: [0.88, 0.97]
    derived_on: "2026-07-25"
    confidence: "measured"        # measured | uwmp-inferred | hand-estimated
```
Every row becomes re-derivable (`derive_water_supply_shares.py --pwsid CA…`),
dated, and method-tagged — satisfying R5's "source, date, version the fractions".

## Methodology & schema impacts

- **B2 rule unchanged** (settled in 0007, memo-load-bearing). Sub-sprint C
  introduces a **new `modelled` category beyond surface** — a groundwater basin
  source (`kind: groundwater`, scored by the C1 indicator, not `RNFRATE`) — so
  `water_supply.py` must **dispatch by source `kind`**. This is flagged as a
  memo decision, not a silent change.
- **Groundwater indicator (C1, R8) — decided 2026-07-25: a composite, not a
  single metric.** Groundwater is a *managed* system — pumping decouples aquifer
  levels from climate — so a pure climate proxy (soil moisture) is misleading
  alone, and no future GW-level *projection* exists. The indicator is therefore a
  **Pattern-B/C structural assessment with a weak forward overlay**, reported
  honestly as a *current-sustainability* score (SGMA's 20-year horizon), not an
  ensemble projection:
  - **Primary (Pattern-B, authoritative): SGMA basin prioritization + COD
    status.** DWR's legally-operative sustainability designation
    (Very Low/Low → low, Medium → medium, High / critically-overdrafted → high).
    The anchor — statewide, categorical, what water managers actually use.
  - **Corroborating (Pattern-C, observed): GW-level decline rate + InSAR
    subsidence.** The multi-decade water-table decline (ft/yr) from the periodic
    measurements and, as its physical consequence, InSAR subsidence rate —
    substantiate the prioritization and can escalate the score (a High-priority
    basin actively subsiding is worse than one stabilising).
  - **Forward overlay (the only projecting piece): Noah-MP recharge proxy.**
    Projected change in basin `SOIL_M_Integrated` (or precip-minus-PET) as a
    *directional* "future recharge stress on top of existing overdraft" flag —
    explicitly weak (soil moisture ≠ managed aquifer storage), never the headline.

  Surfaced caveat: a GW-dependent facility's real forward view lives in the
  basin's Groundwater Sustainability Plan (GSP); this indicator is a
  current-conditions screen. Consistent with the framework's hybrid pattern
  (cf. wildfire: static FHSZ + projecting compound-triggering).
- **`config/thresholds.yaml`**: new `water_supply_drought.groundwater_*` bands
  (config, informed by R4 dev#94).
- **`docs/methods/water_supply_drought.md`**: add a share-provenance section and
  a groundwater section; move the groundwater bullet from *deferred* → *implemented*.

## Join-key spine

PWSID (SABL / eAR / i07 / UWMP-2-1 — links 1-2); COMID (NLDI ↔ NWM ↔ GAGES-II —
surface); `Basin_Subbasin_Number` (B118 ↔ SGMA ↔ UWMP-6-1 ↔ GW-levels —
groundwater). **Known gap:** no public PWSID↔water-right (eWRIMS APPL_ID) key —
POD-derived basins are heuristics requiring human confirmation, never
auto-committed.

## Dependencies & sequencing

- **A** depends only on the merged skeleton + eAR (dev#104) — ready now. A1 needs
  no prefetch (eAR is live CKAN); A5/B3 want the Noah-MP + SABL offline caches.
- **B** depends on A (needs the larger, provenance-tagged portfolio). B1 lands
  before A5 to avoid re-touching every row.
- **C** depends on A (the share layer tells which facilities are
  groundwater-dependent / import-heavy). Opens R8/R9.
- **R4 threshold calibration (dev#94)** runs orthogonally (Block-9 literature); A/B
  feed it empirical distributions but do not block on it.

## Risks

- eAR "Purchased" ambiguity → mitigated by A2 UWMP tracing (one recursion hop;
  fall back to "unassessed" when the seller's own mix is itself imported).
- Single-year drought swing → mandatory multi-year averaging + `share_range`.
- No public PWSID↔water-right key → eWRIMS heuristic only.
- SGMA prioritization service has no COD flag → source the 21-basin list
  separately; GW branch methodology is unsettled (R8).
- UWMP source strings are supplier-authored → a normalization dictionary is the
  main A2 cost.

## Explicitly deferred

CalSim/SWP allocation (delivery) modeling (proposal 0007 deferral dev#4 — RISE/NWM/
CDEC give operational/retrospective context only); eWRIMS name-based linking
beyond a heuristic; April-1 SWE-percentile + soil-moisture secondary indicators;
CaRDS / EPA Envirofacts (recon rejected as strictly weaker than eAR). The
hazard's `ca_material: false` flag flips to a default LEED row once A5's caches +
R4 thresholds land.

## Governance

The maintainer-COI rule holds: a judicial-branch portfolio stays reachable only
via `--agency` SPI or a generic `--portfolio` file; nothing here introduces a
first-class named-portfolio path. All shares/mappings key on PWSID.

## Decisions (2026-07-25)

The four review questions are resolved:

1. **Sub-sprint A scope → full portfolio (A5) in this sprint.** Build the A1-A4
   tooling, then run it across the full ~50-80-PWS portfolio (not just the 3
   pilots). A5 is an in-scope deliverable.
2. **Groundwater indicator (C1/R8) → composite** — SGMA prioritization + COD
   (Pattern-B primary) + observed GW-level decline & InSAR subsidence (Pattern-C
   corroborating) + Noah-MP recharge-proxy overlay (the sole weak forward
   signal); reported as a current-sustainability structural score, not an
   ensemble projection. See *Methodology & schema impacts* above; recorded on R8
   dev#105.
3. **B1 conditional surfacing → yes, alongside B2.** Render the B1
   "conditional-on-modelled" number next to the B2 total-supply headline (B2
   stays the headline; B1 is a companion so a reader sees both the
   fraction-of-total and the fraction-of-what-we-can-model). B3's validation
   harness compares both.
4. **Prefetch scope → the full LOCA2 set (~56 GB, 4 scenarios).** Now downloading
   the remaining ssp245 + ssp585 on top of the historical + ssp370 validation
   cache, so A5/B3 have the full ensemble across scenarios.

Sub-sprint A is now cleared to start; A1 (eAR share-derivation) is the entry
point.
