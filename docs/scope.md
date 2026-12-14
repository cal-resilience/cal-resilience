# Scope — what Cal Resilience produces, and what it deliberately does not

This document is the canonical statement of the framework's scope. A
reviewer, contributor, or future user should be able to read it once
and know precisely what the framework's outputs represent and where
the boundaries lie.

## What Cal Resilience produces

Cal Resilience produces a portfolio-scale climate and natural-hazard
exposure screening at the Arup Universal Taxonomy's **Class 1**
level: hazard characterization at moderate spatial resolution
(roughly 3 km for downscaled climate data, point-in-polygon for
geospatial layers), point-location exposure assessment at the
facility's geocoded coordinate, and categorical low/medium/high
ratings per hazard per facility per time horizon. The output is a
LEED v5 BD+C Climate Resilience Assessment workbook plus
per-facility CSV / GeoJSON summaries. Every cell traces back to its
source `(source, scenario, horizon, variable, aggregation)` so the
assessment is byte-for-byte reproducible from the same inputs.

## The Arup taxonomy and the LEED v5 template

The framework's outputs map to two external standards:

* **Arup Risk Class progression** (Arup 2024, *A Universal Taxonomy
  for Natural Hazard and Climate Risk and Resilience Assessments*).
  Four Risk Classes describe assessment depth:
  * **Class 0** (qualitative screening, no data): below this
    framework's depth.
  * **Class 1** (basic risk screening using public data): **what
    this framework produces.**
  * **Class 2** (enhanced risk assessment incorporating site-
    specific data): supported for facilities that have a Tier 2
    `FacilityDetail` record (LEED columns 5–7; see
    `docs/methods/tier2_leed_columns.md`); every other facility
    stays at Class 1.
  * **Class 3** (advanced site-specific modeling — fragility curves,
    structural simulation, physics-based inundation analysis):
    always out of scope for this framework.

  The Class 1 / Class 2 distinction follows **Tier 1 / Tier 2 data
  availability**, not portfolio-versus-site context. Candidate-
  site screening (the point-based `screen-sites` prototype; polygon-aware
  screening is planned for v0.4) is also Class 1.

* **LEED v5 Climate Resilience Assessment Template** (USGBC, BD+C
  Climate Resilience Assessment, 2024). The template asks each
  project to score every hazard across seven dimensions: Current,
  Service Life, Exposure, Sensitivity, Adaptive Capacity, Risk, and
  Potential Impact.

## What columns the LEED workbook fills

Cal Resilience populates **four of the seven LEED columns** from
public geospatial and climate data evaluated at facility
coordinates:

* **Current** — baseline-horizon (1961-1990) hazard score
* **Service Life** — end-of-design-life (typically 2070-2099) score
* **Risk** — exposure × likelihood derived from Class 1 hazard
  indicators
* **Exposure** — current-day exposure (in this framework, identical
  to Current)

The remaining **three columns require building-level information**
that is not present in a portfolio property list and cannot be
honestly inferred from address, square footage, construction year,
or property type alone. They are populated with the placeholder
value `requires_site_assessment` unless building-level data is
supplied through the Tier 2 schema:

* **Sensitivity**
* **Adaptive Capacity**
* **Potential Impact**

## Why columns 5-7 cannot be honestly answered at Class 1

Each placeholder column requires Class 2 data:

* **Sensitivity** depends on building occupancy patterns, equipment
  criticality, populations served, and operational hours during
  hazard events. A 24/7 jail and a 9-to-5 administrative building
  have different sensitivity profiles even with identical hazard
  exposure. The portfolio property list contains property type but
  not operational pattern, population served, or system criticality.

* **Adaptive Capacity** depends on HVAC sizing and condition,
  envelope retrofits, backup power and water systems, recent
  capital improvements, maintenance budget, and operations-staff
  capability. None of these can be inferred from address, square
  footage, construction year, or property type alone. Two
  office buildings built in the same year by the same agency in the same
  county can have very different adaptive capacity.

* **Potential Impact** synthesizes the above with business-
  continuity considerations and downstream services affected. These
  second-order consequences are operational, not geographic, and
  cannot be inferred from facility metadata alone.

A v0.1 framework that filled these columns from era-and-property-
type heuristics would be telling its readers something less
trustworthy than `requires_site_assessment`. The placeholder is the
honest answer.

## The roadmap for filling these columns honestly

The **Tier 2 building-detail schema**, specified in
[`docs/architecture/tier_2_schema.md`](architecture/tier_2_schema.md)
and implemented in `cal_resilience/tier2/` (`cal-resilience tier2`
commands), fills them. When populated for a facility, the schema lets the framework answer
columns 5-7 with proper provenance: each Tier 2 field carries
metadata for `source`, `last_updated`, `last_reviewed_by`, and
`confidence` (high / medium / low / unknown), and the LEED workbook
surfaces that provenance to the reader.

Tier 2 is **optional per facility**. Facilities without Tier 2
records continue to receive the placeholder treatment; facilities
with partial Tier 2 records receive partial column-5-7 answers,
with provenance indicating which fields drove the result. The
framework's purpose is not to substitute for site-level assessment
but to identify which facilities warrant the more intensive Class 2
assessment that *can* answer columns 5-7 honestly.

Candidate-site screening (`cal-resilience screen-sites`, point-based
today; polygon-aware in v0.4) operates at the same Class 1 depth on
arbitrary candidate coordinates rather than a known portfolio. Same hazard library, same column boundaries; different
input boundary and decision context.

## Why this honesty matters

The framework's scope clarity is itself a methodological position:
a Class 1 screening that pretends to do Class 2 work would be more
harmful than a Class 1 screening that is clear about its limits. A
facilities planner reading the LEED workbook should see exactly
what evidence each column is based on and should treat the
placeholder columns as an invitation to commission the appropriate
site-level assessment for high-priority facilities, not as a defect
in the screening. The Tier 1 / Tier 2 split also matches how
building portfolios are managed: address and property type live in
the portfolio system, while HVAC sizing, retrofit history, and
operational sensitivity live in O&M, capital-planning, or
business-continuity records that are facility-system-specific.

## References

* Arup (2024). *A Universal Taxonomy for Natural Hazard and Climate
  Risk and Resilience Assessments.* The Class 0 / Class 1 / Class 2
  / Class 3 progression underlying this document.
* U.S. Green Building Council. *LEED v5 BD+C Climate Resilience
  Assessment Template.* The seven-column scoring grid this
  framework populates; columns 5-7 come from Tier 2 data where supplied.
* [`docs/architecture/tier_2_schema.md`](architecture/tier_2_schema.md)
  — the schema for filling columns 5-7 honestly.
* [`ARCHITECTURE.md`](../ARCHITECTURE.md) §1-§2 — the framework's
  scientific framing.
