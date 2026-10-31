# Proposal 0009 — Surface-source crosswalk (map surface & wholesale supply to Noah-MP basins)

| | |
|---|---|
| Status | Phases 0–2 shipped (2026-07-27; PRs dev#134/dev#136/dev#137) — surface B2 coverage 3 → 51 utilities; Phase 3 = coverage accounting (this doc). Remaining long-tail is structural gaps. |
| Date | 2026-07-27 |
| Target release | v0.3.x (Phase 0–1) → v0.4 (Phase 2–3) |
| Target effort | ~4–6 contributor-days, leverage-concentrated (not 259 blind lookups) |
| Prerequisites | Groundwater-primary path + statewide batch merged (PRs dev#129–dev#133); the statewide sweep + `crosswalk_worklist.csv` |
| Author | cal-resilience contributors |
| Cross-references | proposal 0007 (skeleton), 0008 (refinement); `docs/methods/water_supply_drought.md`; epic dev#98; R3 dev#93 |

## Summary

The groundwater half of statewide water-supply mapping is done: 231 UWMP
utilities that are **groundwater-plurality** now score via the SGMA
groundwater-primary path (PRs dev#129–dev#133). This proposal is the **surface half** —
making **surface-plurality** utilities score via the **B2 runoff-deficit**
headline.

Everything downstream of the mapping already exists (B2, ensemble brackets, KGE,
plurality guard, reviewed-batch promotion). The one blocker is the **crosswalk**:
mapping a utility's surface-source or wholesale-seller *name* to a **Noah-MP
GageID**. Unlike the groundwater path — where SGMA gave a clean spatial join
(SABL centroid → B118 basin) — Noah-MP's reservoir/gage set has no direct spatial
join for an arbitrary surface diversion, so the name→GageID crosswalk is the
whole cost. It is bounded and leverage-concentrated.

## What Noah-MP covers (the target set)

142 GageIDs = **103 USGS numeric gages + 39 named reservoir codes** — the major
Sierra/Cascade water-supply reservoirs: SHA (Shasta), ORO (Oroville), FOL
(Folsom/American), NML (New Melones/Stanislaus), DNP (Don Pedro/Tuolumne), TLG
(Tuolumne), EXC (McClure/Merced), MIL (Millerton/San Joaquin), PNF (Pine
Flat/Kings), TRM (Terminus/Kaweah), ISB (Isabella/Kern), PAR (Pardee/Mokelumne),
NHG (New Hogan/Calaveras), plus the Owens Valley subbasins.

**Coverage boundary:** this is a Sierra/Cascade/Owens set. Coast-Range and coastal
sources (Russian River, Salinas, Napa, Nacimiento, small coastal diversions) are
largely **not covered** — some may have a USGS gage among the 103 numerics, many
have none. Uncovered sources are a **structural gap** → they stay `unassessed`,
never forced. Phase 0 quantifies this.

## The backlog (2026-07 statewide sweep)

From `crosswalk_worklist.csv`: **129 surface-direct utilities** and **130
wholesale sellers** unresolved; **70 surface-dominant** (≥30% unresolved surface)
utilities are the priority. Leverage is concentrated:

- `wholesale` unnamed (69) — UWMP filed with no seller detail → **unresolvable**, structural gap.
- SFPUC / SFPUC RWS (8+3) → **TLG** *(curated)*; "Purchases from MID" (8) → **DNP** (Tuolumne).
- PG&E / PG&E Agreements (7+7) → hydro water rights, source-specific.
- **Import resellers** to reclassify → `import`: San Diego CWA (6), AVEK (6), MWD of Orange County (3), Three Valleys MWD (3).
- Sonoma County Water Agency (3+3) → Russian River (coverage check); SCVWD (4) → mostly import/local.

## Plan (phased, leverage-first)

**Phase 0 — coverage reference + import reclassification (fast, high-value).**
(a) Build a **GageID → river/reservoir reference** for all 142 (39 named known;
decode the 103 USGS numerics via site metadata) so we know, per source, whether a
gage exists. (b) **Reclassify import-resellers** (San Diego CWA, AVEK, MWDOC,
Three Valleys) to `import` in `IMPORT_KEYWORDS` — they resell SWP/Colorado water
cal-resilience cannot model. Removes ~20–30 utilities from the surface backlog and
is more correct. Re-run the sweep to measure the shift.

**Phase 1 — named wholesalers → GageID (cascades).** Map the genuine surface
wholesalers (MID→DNP, Sonoma CWA→Russian River if covered, PG&E hydro→per-source);
one seller cascades to many retail utilities. Agent-assisted with citations +
maintainer review.

**Phase 2 — surface-direct utilities → GageID (by portfolio leverage).** Map the
top ~50 surface-dominant utilities' UWMP-named diversions → GageID (Georgetown
Divide→FOL, West Sacramento→SHA/FOL, Calaveras CWD→NML/NHG, Groveland→TLG/DNP, …).

**Phase 3 — long tail + gap documentation.** Small/coastal utilities; document
structural coverage gaps explicitly as `unassessed` with a reason.

### Matching mechanism
Semantic (source name → reservoir code) primary; spatial (SABL centroid / UWMP
diversion coord → nearest Noah-MP gage watershed, using cached `Summarized_Basins`
coords) as fallback/validation, low-confidence matches flagged for review.

## Coverage accounting (2026-07, after Phases 0–2)

Phases 0–2 shipped (PRs dev#134, dev#136, dev#137). Statewide sweep of the 519 UWMP
utilities, `modelled_fraction ≥ 0.50`:

| Stage | utilities scoring on surface B2 |
|---|---|
| Baseline (3 hand-curated pilots) | 3 |
| + Phase 1 (named wholesalers) | 17 |
| + Phase 2 (surface-direct utilities) | **51** |

(plus ~13 more at partial coverage, and the separate 231-utility groundwater-primary batch.)

**What remains unmapped — and why it is a structural gap, not a to-do:**

- **Unnamed "wholesale" (~69 utilities).** The UWMP filed a *Purchased or Imported
  Water* row with **no seller detail**, so there is nothing to resolve — the
  wholesaler is unknown. Surfaced as `unassessed`. Only a UWMP data-quality fix (at
  the source) could close these.
- **PG&E hydro (~14 utilities).** "PG&E" / "PG&E Agreements" name a *retailer*, not
  a watershed; PG&E's raw water spans many basins (Pit, Feather, Yuba, Mokelumne,
  …). Not resolvable to a single GageID at the seller level; would need per-utility
  point-of-diversion research (diminishing returns).
- **Coverage-gap rivers (no Noah-MP gage).** Russian River (Sonoma CWA, Cloverdale,
  Healdsburg), Putah Creek / Lake Berryessa (Fairfield, Solano Project), coastal
  streams (Santa Cruz / San Lorenzo, SLO / Whale Rock), upper Klamath (Yreka), Bear
  River (NID secondary). Noah-MP is a Sierra/Cascade/Owens set; these Coast-Range /
  coastal / far-north sources are outside it. Surfaced as `unassessed`, never forced.
- **Small surface utilities (long tail).** ~90 small systems each serving few
  facilities; per-utility research has diminishing portfolio value. Mapped
  opportunistically as portfolios demand.

The design principle holds throughout: an unmapped source is a **visible
`unassessed` fraction with a stated reason**, never a fabricated gage match — the
same honesty as the imported-water and groundwater-gap treatment.

## Tooling (mostly exists)

- Extend `config/water_supply_curated_basins.yaml` (`surface_basins`,
  `wholesale_sellers`) + reclassification keywords.
- `resolve_shares` already consumes both crosswalk tables — no change beyond the
  reclassification hook.
- Add `--select surface_primary` to `scripts/promote_water_supply_batch.py` and
  promote surface-plurality utilities in reviewed batches, like the groundwater batch.
- Re-run `statewide_sweep.py` after each phase to measure `modelled_fraction` gain.

## Validation & acceptance

- Coverage: `modelled_fraction` gain per phase; count of surface-plurality
  utilities that now score.
- Correctness: B2 sane on known cases (SFPUC/TLG high under late-century drought;
  an American-River utility tracks FOL).
- Skill: KGE band surfaced per gage (already wired); low-KGE gages flagged.
- Stress test: a **surface-dependent** portfolio (Sierra-foothill / Central-Valley
  agency) — the analog of the UC/CDCR groundwater stress tests.
- Honest gaps: coastal/no-gage sources remain `unassessed` with a stated reason.

## Risks

Coverage gaps (coastal sources without a gage) — accepted as structural
`unassessed`, surfaced loudly. Diversion-point ambiguity — screening tolerance,
flagged via KGE. Wholesaler source drift (part local-surface, part import) —
represented as split shares. Every crosswalk entry cites its UWMP/water-rights
source; promoted entries stay flagged provisional (R3) until reviewed.

## Relationship to the groundwater work

Same shape, second axis: enrichment → plurality guard → reviewed-batch promotion →
offline-cache determinism → portfolio stress test. Surface adds the one hard step
the groundwater path did not have — the name→GageID crosswalk — because SGMA gave
a spatial join Noah-MP's gage set does not directly provide.
