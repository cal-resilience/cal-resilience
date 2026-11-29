# Tier 2 implementation companion

This document is the implementation companion to the Tier 2
schema specification at
[`docs/architecture/tier_2_schema.md`](tier_2_schema.md). The
schema doc says **what** the data model is; this doc says **how**
the framework reads, validates, and surfaces it.

## Where Tier 2 fits

`cal_resilience` operates on a two-tier data model:

* **Tier 1** — `Facility` records (portfolio property list:
  bldg_id, address, county, lat/lon, construction year, property
  type). Tier 1 is what every California building portfolio can
  produce on demand.
* **Tier 2** — `FacilityDetail` records (building-level
  characteristics: envelope, mechanical systems, operational
  patterns, retrofit history, resilience interventions). Tier 2
  varies by portfolio owner and lives outside the framework repo
  for operational-sensitivity reasons.

Joining is by `bldg_id`. Every Tier 2 field is optional; populated
fields carry provenance (source, confidence, last_updated,
last_reviewed_by, notes) via the
[`FieldMetadata`](../../cal_resilience/tier2/metadata.py) wrapper.

## Package layout

The Tier 2 framework foundation lives at
[`cal_resilience/tier2/`](../../cal_resilience/tier2/):

| Module | What it provides |
|---|---|
| `models.py` | `FacilityDetail` aggregate + 10 section sub-models + `IncidentRecord` + `ResilienceIntervention` |
| `metadata.py` | `FieldMetadata[T]` generic provenance wrapper |
| `enums.py` | 35 enum types (ASCE 7 / IBC / NEHRP / WUI / ASHRAE / AACE 56R-08, etc.) |
| `storage.py` | `Tier2Storage` — YAML reader/writer, env-var resolution |
| `registry.py` | `Tier2Registry` — in-memory cache of loaded records |
| `inference.py` | `Tier2Inferencer` (low-confidence Tier 1 → Tier 2 rules) + `Tier2Resolver` (explicit > inferred merge) |
| `exceptions.py` | `Tier2ConfigError`, `Tier2ParseError` |

`cal_resilience/portfolio/detail.py` is now a thin re-export of
`cal_resilience.tier2.models.FacilityDetail` so existing hazard
signatures (`detail: FacilityDetail | None = None`) continue to
import without churn.

## Storage convention

Tier 2 records live **outside the framework repo** for two reasons:

1. **Operational sensitivity.** Building-level data
   (security postures, business continuity status, incident
   history) is owner-confidential. Pinning it under the public
   framework repo would be a privacy regression.
2. **Per-portfolio variation.** The schema is portfolio-agnostic,
   but the records themselves vary by portfolio. A state agency's
   records live in its own facilities-management system;
   a hospital system's records live elsewhere. The framework provides the
   data model and the I/O layer; the records themselves are the
   owner's data.

The framework reads from a directory specified by the
`CAL_RESILIENCE_DETAILS_DIR` environment variable, with one YAML
file per facility named `{bldg_id}.yaml`:

```bash
export CAL_RESILIENCE_DETAILS_DIR=/path/to/details/dir
ls $CAL_RESILIENCE_DETAILS_DIR
# SITE-07.yaml
# SITE-05.yaml
# SITE-02.yaml
# ...
```

A facility with no file is treated as having no Tier 2 record;
the LEED row falls back to `requires_site_assessment` for columns
5-7. Loading a missing file returns `None` (not an error).

YAML is human-editable. Pydantic's `model_dump(mode='json',
exclude_none=True)` produces enum-string and ISO-date values that
round-trip cleanly through `yaml.safe_load` / `yaml.safe_dump`.
Empty sub-sections are omitted from output for brevity.

## Field provenance

Every populated field is wrapped in
[`FieldMetadata`](../../cal_resilience/tier2/metadata.py) carrying:

* **`value`** — the underlying typed value.
* **`source`** — free-form citation, URL, agency record id, or
  inference-rule description.
* **`confidence`** — `high` / `medium` / `low` / `unknown`.
* **`last_updated`** — ISO date the source was last refreshed.
* **`last_reviewed_by`** — name/role of the last reviewer.
* **`notes`** — optional free-form notes.

Provenance is the difference between an honest LEED workbook and
a misleading one. When v0.2 hazard integration consumes Tier 2 to
populate columns 5-7 (Sensitivity, Adaptive Capacity, Potential
Impact), each cell carries the provenance of the underlying field
so the reviewer sees not just "the answer" but "where the answer
came from and how confident the framework is in it."

## Inference layer

A subset of Tier 2 fields are plausibly inferable from Tier 1
data with `confidence: low`. The v0.1
[`Tier2Inferencer`](../../cal_resilience/tier2/inference.py)
implements the **minimal** subset — categorical and boolean
rules only:

* **Section 1 building.risk_category_asce_7** from
  `Facility.property_type` per ASCE 7 Table 1.5-1: Jail/detention
  → IV, Courthouse/court → III, others → II.
* **Section 3 earthquake.seismic_design_code_year** = `Facility.
  construction_year` with `MEDIUM` confidence (the year is well-
  known but the *applicable* code year may differ if the facility
  was retrofitted later).
* **Section 5 wildfire.chapter_7a_compliant = False** for
  pre-2008 construction. Post-2008 not inferred — explicit Tier
  2 must confirm.

Era-based numerical rules (envelope R-values from Title 24
vintages, lateral-system from era, approximate seismic-design
levels from year) are deferred. They need vintage lookup tables
that haven't been sourced yet; that's a follow-up session before
v0.2 hazard integration begins.

[`Tier2Resolver`](../../cal_resilience/tier2/inference.py)
combines an explicit Tier 2 record with inferred fallbacks:
explicit values win; inferred values fill gaps. Field-by-field
merge across all 9 simple sections (interventions list always
comes from explicit). `resolve(None, inferred)` returns the
inferred record unchanged — the path for facilities with no Tier
2 file on disk.

## Hazard integration roadmap (v0.2 proper) — delivered for columns 5-7

**Status: delivered (PRs dev#59–dev#63).** LEED columns 5 (Sensitivity),
6 (Adaptive Capacity), and 7 (Potential Impact) are now **fully
derived from Tier 2 `FacilityDetail` records**, replacing the
`requires_site_assessment` placeholder wherever a facility has the
relevant detail populated. The per-column derivation methodology —
worst-of §2 operational drivers for Sensitivity, a two-tier
weakest-link-plus-hardening-best-of for Adaptive Capacity, and a
hybrid formula-plus-escalation for Potential Impact, all
detail-gated and conservative — is documented in
[`docs/methods/tier2_leed_columns.md`](../methods/tier2_leed_columns.md),
with the tunable driver → level mappings in `config/sensitivity_drivers.yaml`,
`config/adaptive_capacity_drivers.yaml`, and
`config/potential_impact_drivers.yaml`.

The v0.1 framework foundation was **necessary but not sufficient**
for honest LEED column 5-7 values. Each hazard module's `assess()`
already accepted a `detail: FacilityDetail | None = None`
parameter from the v0.1 scope refactor; rather than repeating the
logic in eleven `assess()` methods, the three columns are derived
uniformly in `cal_resilience/pipeline.py` (a hazard that sets a
value itself still wins — the pipeline only fills a gap; the
columns are derived in order 5 → 6 → 7 because column 7 consumes
the column-5/6 values). Facilities without Tier 2 still produce
valid LEED rows (placeholder behaviour preserved); facilities with
partial Tier 2 produce partial column-5-7 answers; facilities with
full Tier 2 produce fully-evidenced rows.

### Remaining follow-ups

The columns are derived, but several supporting refinements the
roadmap originally bundled here are still open:

1. **Sensitivity §3/§4/§5 hazard-specific drivers.** Column 5
   currently reads only Section 2. Hazard-specific sensitivity
   drivers are a documented follow-up; the schema's mapping table
   also lists §9 as a *supporting* section for Sensitivity, but §9
   is presently wired to Potential Impact escalation only.
2. **Section 10 completed-intervention supporting boost.** Section 10
   (resilience interventions) is a documented supporting signal for
   Adaptive Capacity and Potential Impact but is **not consumed
   yet** — it is intended as a supporting boost, not a primary
   weakest-link dimension.
3. **Provenance / confidence badges in the workbook.** The intended
   per-cell confidence badge (high / medium / low) traceable to the
   underlying field is not yet surfaced; the derivations combine
   several fields with worst-of / best-of logic and no combined
   provenance badge is rendered.
4. **`potential_impact` not yet in template-mode output.** The
   template-mode column map `TEMPLATE_COLS` in
   `cal_resilience/scoring/excel_writer.py` covers columns through
   Adaptive Capacity (G/H) but does **not** include
   `potential_impact`; the derived column-7 value flows through the
   non-template LEED row and machine-readable outputs, not the
   strict LEED-template sheet.

## CLI surface

Three Tier 2 subcommands are wired into the existing
`cal-resilience` Typer app:

```bash
cal-resilience tier2 validate <yaml_path>
cal-resilience tier2 list [--show-completeness]
cal-resilience tier2 inspect <bldg_id>
```

`validate` exits 0 / 1 with detailed Pydantic errors — useful
before committing a hand-edited record. `list` enumerates every
bldg_id with a YAML in `$CAL_RESILIENCE_DETAILS_DIR` and (with
`--show-completeness`) reports per-record field counts. `inspect`
pretty-prints a single facility's record with provenance for
each populated field.

## Sample data

Sample dummy facility records demonstrating the schema at varying
completeness levels live in
[`tests/fixtures/tier_2/`](../../tests/fixtures/tier_2/):

| bldg_id | Completeness | Demonstrates |
|---|---:|---|
| `DEMO-A1` | 68 / 82 fields | substantial population across all 10 sections, intervention record |
| `DEMO-B1` | 14 / 82 fields | partial Tier 2 (the expected production case) |
| `DEMO-C1` | 2 / 82 fields | sparse records |
| `DEMO-D1` | 0 / 82 fields | minimal — bldg_id + last_record_review only |

These are **fictitious facilities**. Every populated field's
`source` reads `"Synthetic — sample dummy facility for
documentation"` so the synthetic status is visible at a glance.
**No realistic facility data**. The dummies exist purely to
exercise the schema and demonstrate the framework patterns to
contributors and reviewers.

Real Tier 2 data lives outside the repo per the storage
convention.

## Testing strategy

The framework foundation has thorough unit-test coverage:

| Test file | Count | Scope |
|---|---:|---|
| `tests/test_tier_2_models.py` | 14 | Pydantic models, FieldMetadata, round-trip, intervention records |
| `tests/test_tier_2_storage.py` | 16 | Tier2Storage env resolution, save/load, edge cases, registry caching |
| `tests/test_tier_2_inference.py` | 14 | Risk-category inference (parametric across 6 property types), Chapter 7A, seismic-year, resolver scenarios |
| `tests/test_tier_2_fixtures.py` | 5 | Sample dummy fixtures load + completeness + synthetic-source visibility |
| `tests/test_tier_2_cli.py` | 9 | CLI subcommands via Typer's CliRunner |
| **Total** | **58** | |

v0.2 hazard integration will add a layer of integration tests
asserting that hazard module `assess()` calls with explicit Tier
2 produce expected column-5-7 values.

## References

* [`docs/architecture/tier_2_schema.md`](tier_2_schema.md) —
  schema specification (the "what").
* [`docs/scope.md`](../scope.md) — Class 1 / Class 2 / Class 3
  boundary.
* [`notebooks/15_tier_2_walkthrough.ipynb`](../../notebooks/15_tier_2_walkthrough.ipynb) —
  worked example for contributors.
* Arup (2024). *A Universal Taxonomy for Natural Hazard and
  Climate Risk and Resilience Assessments.*
* USGBC, *LEED v5 BD+C Climate Resilience Assessment Template.*
* AACE International. *Cost Estimate Classification System,
  Recommended Practice 56R-08.*
