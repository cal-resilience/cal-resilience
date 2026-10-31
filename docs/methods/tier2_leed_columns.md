# Tier 2 → LEED v5 columns 5-7 — Sensitivity, Adaptive Capacity, Potential Impact

## Decision status

- **Decided**: 2026-07 for v0.2 (delivered ahead of the v0.2 release
  across PRs dev#59–dev#63).
- **Scope**: LEED v5 Climate Resilience Assessment columns 5
  (Sensitivity), 6 (Adaptive Capacity), and 7 (Potential Impact),
  derived from Tier 2 `FacilityDetail` records. Before this work the
  three columns emitted the `requires_site_assessment` placeholder for
  every facility.
- **Amendable via config**: every driver → level mapping and every
  numeric threshold lives in a `calibratable: true` YAML under
  `config/`. A reviewer amends the YAML and this memo; the derivation
  code does not change.

This memo is written for contributors and methods reviewers. It assumes
familiarity with the Class 1 / Class 2 boundary in
[`docs/scope.md`](../scope.md) and the Tier 2 data model in
[`docs/architecture/tier_2_schema.md`](../architecture/tier_2_schema.md).

## Context

The LEED v5 template asks for seven scored fields per hazard. Four are
Class 1 columns filled from public hazard data at facility coordinates
(`current`, `service_life`, `exposure`, `risk`). The remaining three —
Sensitivity, Adaptive Capacity, Potential Impact — are Class 2 columns
that require building-level information a portfolio property list does
not carry: operational patterns, HVAC sizing, retrofit history,
business-continuity status, incident history.

The framework's settled position is **detail-driven, not inferred**
(`cal_resilience/scoring/leed_v5.py`, "Detail-driven, not inferred"):
inferring these columns from construction era and property type alone
produces something less trustworthy than an explicit placeholder, so the
framework refuses to. A column-5/6/7 value is populated **only** for a
facility that has a Tier 2 `FacilityDetail` record with the relevant
fields answered (with provenance). Facilities without detail keep the
`requires_site_assessment` placeholder, rendered in the workbook with a
distinctive grey italic fill so a reader can tell a real score from a
deferral at a glance.

Property type is never used to infer these columns. Tier 1 → Tier 2
inference (`Tier2Inferencer`) supplies a few low-confidence categorical
fields, but the derivations below read the merged `FacilityDetail` and
fire only on populated fields.

**SPI record enrichment does not change this (issue dev#77).** `assess
--enrich-from-spi` writes authoritative agency-record values —
`year_built`, `gross_floor_area_sf` — from a facility's Tier 1/SPI record
into **Section 1** of the `FacilityDetail`, with a medium-confidence
provenance badge. That is *record* data, not property-type inference, and
Section 1 is not one of the §2–§10 sections these columns read. So a
facility enriched from SPI alone still emits the `requires_site_assessment`
placeholder for columns 5-7 — the enrichment cannot light them up, by
design. A regression test in `tests/test_tier2_enrichment.py` pins this.
The 2026-07 decision: agency-record fields are acceptable to write with a
confidence badge; property type is "not detailed enough" to drive columns
5-7, so the detail-driven-only rule stays absolute.

**Blast radius today is test fixtures only.** No production Tier 2 data
exists yet — the only records that exercise these paths are the
synthetic dummy facilities under `tests/fixtures/tier_2/`. Every mapping
below is therefore a first-cut calibratable default whose edits flow
through code review.

## Cross-cutting philosophy: conservative, worst-of families

```mermaid
flowchart LR
    D["Tier 2 facility detail<br/>sections 2, 6, 7, 8, 9"]

    D -->|"section 2"| C5["Column 5<br/>Sensitivity"]
    D -->|"sections 6, 7, 8"| C6["Column 6<br/>Adaptive Capacity"]
    C5 --> C7["Column 7<br/>Potential Impact"]
    C6 --> C7
    D -->|"sections 9, 2"| C7

    C7 --> R["Risk<br/>exposure x potential impact"]

    style C7 fill:#1f4e5f,color:#fff
```

Order matters: column 7 consumes the column 5 and 6 values derived immediately
before it. Within each family the **worst** driver wins rather than an average,
so a single serious weakness is never diluted by several mild strengths.

A hazard that sets one of these itself wins; the derivation only fills a gap.

The three derivations share a conservative bias: **do not overstate
resilience.**

- **Sensitivity** combines its drivers **worst-of** — the strongest
  applicable sensitivity driver wins.
- **Adaptive Capacity** caps its generic protective dimensions at the
  **weakest link** — the weakest critical system limits the score. (One
  deliberate exception below lets hazard-specific hardening lift the
  floor.)
- **Potential Impact** escalates **worst-of** — a demonstrated incident
  or a coverage gap can only raise the consequence, never lower it.

A populated field that indicates *absence* or *weakness* resolves to
`low` (a known gap). An *unpopulated* field is skipped, not counted as a
gap — unknown is not the same as weak. When no applicable field is
populated, the derivation returns `None` and the writer emits the
placeholder.

The shared machinery lives in
[`cal_resilience/hazards/_tier2.py`](../../cal_resilience/hazards/_tier2.py):
`_hazard_in_scope` (does a driver apply to this hazard), `_field_level`
(map one populated field value to `low`/`medium`/`high`), and `_combine`
(`best_of` → max, else worst-of → min). Levels are ranked
`low` = 1, `medium` = 2, `high` = 3.

Each driver's `applies_to` is a list of the literal `all`, a named
hazard group (expanded from the config's `hazard_groups`), or a bare
hazard id. Field-value → level specs take one of a few shapes:
`when_true` / `when_false` (boolean), `levels` (enum, with a `null`
entry meaning no contribution), `count` (classify a list length against
`{high, medium}` cutoffs), or `at_least` (classify a numeric value
against `{high, medium}` cutoffs).

## Column 5 — Sensitivity

**Config**: [`config/sensitivity_drivers.yaml`](../../config/sensitivity_drivers.yaml).
**Function**: `derive_sensitivity(detail, hazard_id)`.

Each applicable, populated driver independently proposes a level; the
**highest wins** (worst-of). Drivers read the Section 2 operational
section by default, or a hazard-specific section named by the driver's
`section:` key (§3/§4/§5 siting). Returns `None` — placeholder — when the
facility has no detail or no applicable driver is populated for this
hazard.

**§2 operational drivers:**

| Driver (§2 field) | Applies to | Value → level |
|---|---|---|
| `operational_pattern` | thermal (extreme heat, extreme cold) | `24_7` → high; `mixed` / `court_hours` → medium; `business_hours` → low |
| `serves_detained_populations` | evacuation hazards¹ | true → high |
| `serves_vulnerable_populations` | evacuation + thermal | true → medium |
| `essential_services_classification` | all hazards | `emergency_response` / `judicial_continuity` → medium; `administrative` → low; `support` → no contribution |

**§3/§4/§5 hazard-specific siting drivers** (combine worst-of alongside §2,
so a facility that is operationally sensitive *and* sited in a hazard zone
scores by the stronger of the two):

| Driver | Section | Applies to | Value → level |
|---|---|---|---|
| `liquefaction_zone_status` | §3 | earthquake | `inside` → high; `outside` → low |
| `surface_fault_rupture_zone_status` | §3 | earthquake | `inside_ap_zone` → high; `outside` → low |
| `basement_present` | §4 | flooding, sea level rise | true → high |
| `wui_classification` | §5 | wildfire | `interface` / `intermix` → high; `urban` / `outside_wui` → low |

¹ evacuation = flooding, sea level rise, tsunami, wildfire, wildfire
smoke, landslides, earthquake.

The reasoning encoded in the config: a 24/7 facility is occupied through
an overnight heat extreme; detained persons cannot self-evacuate (the
most acute condition, so high); vulnerable populations need elevated
assistance but are not confined (medium). Essential-services criticality
is kept to a secondary medium bump here — its high-consequence weight
belongs to Potential Impact (column 7), not Sensitivity. Siting in a
mapped liquefaction/fault zone, a below-grade basement, or the WUI raises
susceptibility for the matching hazard.

## Column 6 — Adaptive Capacity

**Config**: [`config/adaptive_capacity_drivers.yaml`](../../config/adaptive_capacity_drivers.yaml).
**Function**: `derive_adaptive_capacity(detail, hazard_id)`.

Two-tier combination:

1. **Generic protective dimensions** (no `tier` key) combine
   **weakest-link**: Adaptive Capacity is capped by the MIN across the
   applicable generic dimensions — the weakest critical system holds the
   score down.
2. **Hazard-specific hardening dimensions** (`tier: hardening`) sit in a
   top-level **best-of**: the strongest present hardening dimension can
   **lift** the score above the generic weakest-link floor for its own
   hazard.

The result is `MAX(weakest_link(generic), best_of(hardening))` — so a
completed seismic retrofit or a Class-A roof can raise Adaptive Capacity
above the generic floor, but a hardening gap never drags it below the
generic floor.

Each dimension first resolves to its own level via a per-dimension
`combine` over its populated fields:

- `best_of` — redundant alternatives; the strongest present option wins
  (e.g. any one adequate backup-power path suffices).
- `worst_of` — complementary components; the weakest present component
  limits performance (e.g. single-pane glazing caps the envelope).

### Generic dimensions (weakest-link across them)

| Dimension (§) | Applies to | Internal combine | Example fields → level |
|---|---|---|---|
| `backup_power` (§7) | power-dependent² | best_of | generator / microgrid present → high; battery / PV → medium; explicit absence → low |
| `thermal_envelope` (§6) | thermal | worst_of | glazing (single → low, double-clear → medium, low-e → high); cooling redundancy (n / n+1 / 2n); passive-cooling count; wall/roof R-value; HVAC remaining-useful-life |
| `operations` (§8) | all | best_of | dedicated staff; BMS sophistication; commissioning status; energy-audit completed |
| `water_storage` (§7) | drought | best_of | potable storage gallons; greywater / rainwater systems |

² power-dependent = extreme heat, extreme cold, wildfire, wildfire
smoke, flooding, sea level rise, landslides, tsunami, earthquake, high
wind.

### Hardening dimensions (top-level best-of; can lift the floor)

| Dimension (§) | Applies to | Example fields → level |
|---|---|---|
| `seismic_hardening` (§3) | earthquake | retrofit completed → high; non-structural bracing (compliant / partial / none); ASCE 41 performance level |
| `flood_proofing` (§4) | flooding, sea level rise | flood-proofing measures count; stormwater design return period |
| `wildfire_hardening` (§5) | wildfire | Chapter 7A compliance; roof class (a → high, b → medium, c/unrated → low); vent screening; eaves; cladding fire resistance; defensible-space zones |

### Numeric thresholds

The R-value / remaining-useful-life / gallon / return-period cuts (e.g.
wall insulation R ≥ 16 → high, R ≥ 11 → medium; potable storage
≥ 10,000 gal → high, ≥ 1,000 → medium) classify **explicit** Tier 2
values a facility supplied. They are first-cut reference points (Title
24 envelope vintages, years-to-replacement, on-site storage) and are
calibratable — see the inline notes in the YAML. Note the distinction
from `tier_2_implementation.md`, which defers *era-based inference* of
these same numbers: here the framework classifies a value the facility
reported, it does not guess one from construction year.

## Column 7 — Potential Impact

**Config**: [`config/potential_impact_drivers.yaml`](../../config/potential_impact_drivers.yaml).
**Function**:
`derive_potential_impact(detail, hazard_id, service_life, sensitivity, adaptive_capacity)`.

A hybrid of a formula base over the already-computed columns, escalated
by Section 9 / Section 2 detail signals:

```
base   = worst_of(service_life, sensitivity)   # service_life = end-of-life Class-1 score
base  -= adaptive_capacity_reduction[adaptive] # subtract-by-rank: low 0, medium 1, high 2
result = worst_of(base, *escalations)          # §9 / §2 can only RAISE
result = clamp(result, low, high)              # rank clamped to [1, 3]
```

**Detail-gating.** Consistent with columns 5-6, this returns `None` —
placeholder — unless a Tier 2 signal anchors it: either `sensitivity` is
present (§2 populated) **or** a §9/§2 escalation fired. The Class-1
`service_life` score alone never yields a column-7 value — an
end-of-life hazard rating with no facility detail behind it stays a
placeholder rather than masquerading as an evidenced impact score.

**Escalation signals** (each proposes a level; worst-of, so they only
raise):

| Signal | Source | → level |
|---|---|---|
| Prior incident matching this hazard | §9 incident history | high |
| Insurance coverage gap | §9 insurance status | uninsured → high; partial → medium; self-insured / fully-insured / unknown → no escalation |
| Essential-services criticality | §2 | emergency_response → high; judicial_continuity → medium; administrative / support → no escalation |

Incident matching is a case-insensitive substring test of the free-form
`incident_type` against a per-hazard keyword list (`incident_keywords`
in the YAML), so a flood incident does not escalate wildfire impact.

## Where the columns are applied

The three derivations are applied uniformly in
[`cal_resilience/pipeline.py`](../../cal_resilience/pipeline.py) (search
`derive_sensitivity`), not repeated inside each hazard's `assess()`.
Two rules govern the application:

- **Hazard-set value wins; the pipeline only fills a gap.** If a hazard
  module sets one of these values itself (a future hazard-specific
  refinement), that value is kept; the generic derivation runs only when
  the hazard left the field `None`.
- **Order matters: 5 → 6 → 7.** Sensitivity and Adaptive Capacity are
  derived first, then Potential Impact, because the column-7 formula
  consumes the column-5 and column-6 values derived just above it.

## Calibration

Every mapping and threshold in the three YAMLs is a first-cut
calibratable default (`calibratable: true`). To retune the methodology:

- Sensitivity driver directions / levels →
  `config/sensitivity_drivers.yaml`.
- Adaptive-capacity dimensions, `best_of` / `worst_of` per dimension,
  `tier: hardening` membership, and numeric cuts →
  `config/adaptive_capacity_drivers.yaml`.
- Potential-impact reduction weights, escalation levels, and incident
  keywords → `config/potential_impact_drivers.yaml`.

Edits flow through code review. Because the only data exercising these
paths today is synthetic test fixtures, calibration against sourced
tables (Title 24 envelope vintages, ASCE 41 performance bands, insurance
conventions) is expected before real portfolio data is onboarded.

## Limitations and follow-ups

- **FFE-relative flood sensitivity.** Column 5 now consumes §3/§4/§5
  siting (liquefaction/fault, basement, WUI). A finer §4 signal — the
  finish-floor elevation vs. critical-equipment elevation *relative*
  comparison — is deferred; the first cut uses `basement_present`. (The
  §9-supporting-Sensitivity ambiguity in an earlier schema draft is
  resolved: §9 feeds Potential Impact, and the schema table now says so.)
- **Section 10 completed-intervention boost.** Section 10 (resilience
  interventions) is a documented *supporting* signal for both Adaptive
  Capacity and Potential Impact in the schema, but is **not consumed
  yet**. It is intended as a supporting boost, not a primary
  weakest-link dimension.
- **Provenance / confidence badges (implemented).** Each populated
  column-5/6/7 cell carries an openpyxl comment listing the contributing
  Tier 2 fields (field → source [confidence]) plus a conservative
  confidence badge — the **minimum** confidence across those contributors
  — surfaced as an italic "tint" when the evidence is soft (low/unknown).
  The `derive_*_scored` variants report the *winning* contributors (the
  fields whose level set the worst-of/best-of result).
- **FFE-relative flood refinement.** The finish-floor vs. critical-
  equipment elevation comparison feeds Potential Impact (a direct §4
  escalation); extending the same relative signal to Sensitivity is a
  possible future refinement.

## References

- [`docs/architecture/tier_2_schema.md`](../architecture/tier_2_schema.md)
  — the Tier 2 data model and the "Mapping to LEED v5 columns 5-7"
  table this methodology implements.
- [`docs/architecture/tier_2_implementation.md`](../architecture/tier_2_implementation.md)
  — the implementation companion (storage, provenance, inference, the
  hazard-integration status these columns close).
- [`docs/scope.md`](../scope.md) — the Class 1 / Class 2 boundary that
  makes columns 5-7 Class 2.
- [`ensemble_handling.md`](ensemble_handling.md) — the Class 1 ensemble
  convention behind the `service_life` score that the Potential Impact
  formula consumes.

## Implementation reference

- [`cal_resilience/hazards/_tier2.py`](../../cal_resilience/hazards/_tier2.py)
  — `derive_sensitivity`, `derive_adaptive_capacity`,
  `derive_potential_impact`, and the shared `_hazard_in_scope` /
  `_field_level` / `_combine` helpers.
- [`config/sensitivity_drivers.yaml`](../../config/sensitivity_drivers.yaml),
  [`config/adaptive_capacity_drivers.yaml`](../../config/adaptive_capacity_drivers.yaml),
  [`config/potential_impact_drivers.yaml`](../../config/potential_impact_drivers.yaml)
  — the tunable driver → level mappings.
- [`cal_resilience/pipeline.py`](../../cal_resilience/pipeline.py) — the
  gap-fill application point (hazard-set value wins; order 5 → 6 → 7).
- [`cal_resilience/scoring/leed_v5.py`](../../cal_resilience/scoring/leed_v5.py)
  — placeholder fallback and the "Detail-driven, not inferred" rationale.
