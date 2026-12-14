# Proposal 0006 — SPI portfolio extensions (v0.2+ work)

| | |
|---|---|
| Status | Partly delivered: agency aliases, cross-portfolio comparison and the analytics first landing shipped; Tier 2 enrichment from SPI metadata (capability 3) and polygon-aware SPI via MBF (capability 5) remain (see `docs/ROADMAP.md`) |
| Author | (to be assigned) |
| Target release | v0.2 (between v0.1.x patches and proposal 0004 publication) |
| Affects | `cal_resilience.portfolio.spi_loader`, `cal_resilience.tier2`, `cal_resilience.cli`, `docs/methods/`, new `cal_resilience.analytics.cross_portfolio` |
| Estimated effort | 4-6 contributor-weeks total, splittable across three parallel tracks |
| Depends on | v0.1.x SPI repositioning patch (see proposal 0005) |

## Summary

After v0.1.x establishes SPI as the framework's default portfolio,
five capability extensions become natural next steps. They build
on the architectural foundation of the v0.1.x repositioning
without requiring further structural changes:

1. **Agency name aliases.** Support common abbreviations (CDCR, DSH,
   CSU) as filter aliases for the full SPI agency strings.
2. **Cross-portfolio comparison.** Analyze how facilities in one
   portfolio (e.g., an agency subset) overlap with another (e.g., a
   user-supplied list).
3. **SPI metadata to Tier 2 enrichment.** Auto-populate Tier 2
   schema fields from SPI's structure metadata (square footage,
   year built, agency, structure type).
4. **SPI portfolio analytics.** Statewide-level summaries —
   heat exposure distribution by agency, flood exposure by county,
   wildfire risk by structure type.
5. **Polygon-aware SPI integration via Microsoft Building
   Footprints.** Match SPI structures to building footprint
   polygons for sub-grid-cell hazard assessment.

The five extensions are independent and can be implemented in any
order or in parallel. Each is bounded, methodologically clean, and
adds substantive value to the framework's California-state-portfolio
use case.

## Why these are v0.2+ and not v0.1.x

The v0.1.x patch establishes the architecture: SPI as default,
filtering by agency/county, configurable primary keys, and
user-supplied portfolio files. That's enough for the framework to
ship a v0.1.x release that meaningfully serves
California-state-portfolio users.

These five extensions improve the experience and capabilities
substantially but aren't blocking for v0.1.x. They benefit from
the v0.1.x architecture being in place because:

- Aliases require knowing what the canonical SPI strings are
  (settled in v0.1.x)
- Cross-portfolio comparison requires both portfolios being
  first-class loaders (settled in v0.1.x)
- Tier 2 enrichment requires the Tier 2 schema being mature
  (Round 4 shipped the foundation; v0.2 work refines it)
- Analytics requires output formats that integrate well with
  the existing pipeline (settled in v0.1.x)
- Polygon-aware integration requires deciding the polygon-handling
  pattern at the framework level (proposal 0003 v2 Capability A work, v0.4)

Together they make v0.2 a substantive release rather than just
an incremental patch.

## Capability 1 — Agency name aliases

### What it does

The v0.1.x agency filter requires exact case-insensitive match
against SPI's actual string values (e.g., "California Department
of Corrections and Rehabilitation"). Users naturally want to
type abbreviations: CDCR, DSH, DGS, CSU, etc.

This capability adds an alias mapping that resolves common
abbreviations to the canonical SPI strings.

### Implementation

A `cal_resilience/portfolio/agency_aliases.py` module containing:

```python
"""Agency name aliases for the SPI portfolio.

Maps common abbreviations to the canonical SPI agency strings.
The canonical strings come from SPI's Agency field and must match
exactly (case-insensitive) for filtering to work.
"""

AGENCY_ALIASES = {
    'CDCR': 'California Department of Corrections and Rehabilitation',
    'DSH': 'California Department of State Hospitals',
    'DGS': 'California Department of General Services',
    'CSU': 'California State University System',
    'UC': 'University of California',
    'CCC': 'California Community Colleges',
    'CALTRANS': 'California Department of Transportation',
    'DDS': 'California Department of Developmental Services',
    'DSS': 'California Department of Social Services',
    'CHHS': 'California Health and Human Services Agency',
    # ... full mapping documented from SPI's 107 agency values
}


def resolve_agency_alias(value: str) -> str:
    """Resolve an alias to the canonical SPI agency string.

    Returns the canonical string if value is a known alias.
    Returns value unchanged if not an alias.
    """
    return AGENCY_ALIASES.get(value.upper(), value)
```

The agency filter in `spi_loader._apply_filters` consults this
mapping before doing case-insensitive comparison.

### Effort

About 1-2 contributor-weeks. Most of the work is documenting the
107 agency values from SPI and curating the alias mapping. The
code itself is trivial.

## Capability 2 — Cross-portfolio comparison

### What it does

Two portfolios can have substantial geographic overlap — for
example, a user-supplied list of campus buildings and the SPI
agency subset for the same system cover many of the same structures.
This capability surfaces the overlap and lets users analyze:

- Which facilities in portfolio A also appear in portfolio B
- For overlapping facilities, do the metadata match (year built,
  square footage, etc.)?
- Coverage gaps (facilities in A missing from B, and vice versa)
- Hazard score comparison: does the same facility get the same
  scores via portfolio A's centroid vs portfolio B's centroid?

### Implementation

New `cal_resilience.analytics.cross_portfolio` module:

```python
"""Cross-portfolio comparison utilities."""

from typing import List, Set, Tuple

from cal_resilience.portfolio.schema import Facility


def find_geographic_overlap(
    portfolio_a: List[Facility],
    portfolio_b: List[Facility],
    distance_threshold_km: float = 0.5,
) -> List[Tuple[Facility, Facility]]:
    """Find facility pairs across portfolios within distance_threshold_km."""
    # ... haversine matching


def compare_metadata(
    pair: Tuple[Facility, Facility],
) -> dict:
    """Compare metadata fields across a paired facility."""
    # ... structured comparison


def coverage_gap_analysis(
    portfolio_a: List[Facility],
    portfolio_b: List[Facility],
) -> dict:
    """Analyze coverage gaps between portfolios."""
    # ... reports facilities in A but not B and vice versa
```

CLI command:

```bash
cal-resilience analyze cross-portfolio \
    --primary-portfolio spi \
    --comparison-portfolio /path/to/other_portfolio.csv \
    --output cross_portfolio_analysis.json
```

### Effort

About 1-2 contributor-weeks. The geographic matching uses standard
haversine distance; the metadata comparison is structural; the
gap analysis is straightforward set operations.

## Capability 3 — SPI metadata to Tier 2 enrichment

### What it does

SPI's Structure layer has 22 fields including building
characterization data:

- `Yr_Built` (~67% populated)
- `Qty_of_Unit` in square feet (~100% populated)
- `Structure_Type` and `Structure_Type_Code`
- `Agency` (owning state agency)
- `Elevation` in metres

Cal-resilience's Tier 2 schema captures similar fields:
- `year_built`
- `gross_floor_area`
- `building_type`
- `agency_owner`
- `site_elevation_m`

This capability auto-populates Tier 2 schema fields from SPI's
structure metadata when an SPI portfolio is loaded. Users get
Tier 2 facility enrichment without needing to enter data
manually.

### Implementation

A new `cal_resilience/portfolio/tier2_enrichment.py` module with
mapping logic from SPI fields to Tier 2 schema:

```python
"""SPI to Tier 2 metadata enrichment.

Maps SPI's structure metadata fields to cal-resilience's Tier 2
schema. Where SPI doesn't populate a field, the Tier 2 schema
falls back to its existing inference logic.
"""

from cal_resilience.tier2.models import FacilityDetail


SPI_TO_TIER2_FIELD_MAP = {
    'Yr_Built': 'year_built',
    'Qty_of_Unit': 'gross_floor_area',  # SQUARE FEET
    'Structure_Type': 'building_type',
    'Agency': 'agency_owner',
    'Elevation': 'site_elevation_m',
    # ... full mapping
}


def enrich_facility_from_spi(
    facility: Facility,
    spi_metadata: dict,
) -> FacilityDetail:
    """Create a Tier 2 FacilityDetail from a Facility plus SPI metadata.

    Returns a FacilityDetail with SPI-derived fields populated.
    Inference logic still applies for fields SPI doesn't populate.
    """
    # ... extract SPI fields and map to Tier 2 schema
```

This integrates with the existing Tier 2 framework — SPI-derived
detail records become first-class FacilityDetail objects.

### Effort

About 1 contributor-week. The mapping itself is small, but
methodology decisions (e.g., how to handle missing SPI fields,
when to override SPI values with inference, how to validate SPI
fields) require thought.

## Capability 4 — SPI portfolio analytics

### What it does

26,000 facilities is too many for individual review. This
capability adds portfolio-level summary outputs:

- **Statewide heat exposure distribution.** Histogram of CDD-65
  values across the SPI portfolio at baseline / mid-century /
  end-century horizons.
- **Agency-level risk dashboard.** For each agency (107 total),
  the count and percentage of structures at low/medium/high
  exposure for each hazard.
- **County-level risk maps.** Choropleth of California showing
  aggregated risk metrics by county.
- **Structure-type risk patterns.** Office buildings vs hospitals
  vs prisons — how does risk distribution differ?

### Implementation

A new `cal_resilience/analytics/spi_summary.py` module:

```python
"""Portfolio-level summary analytics for SPI."""

import pandas as pd
import numpy as np
from typing import List

from cal_resilience.scoring.types import LeedV5Result


def heat_exposure_distribution(
    results: List[LeedV5Result],
    horizon: str,
) -> pd.DataFrame:
    """Compute heat exposure distribution across the portfolio."""
    # ... extract CDD-65 values, compute histogram


def agency_dashboard(
    results: List[LeedV5Result],
) -> pd.DataFrame:
    """Compute risk metrics aggregated by agency."""
    # ... pivot by agency × hazard × exposure level


def county_risk_map(
    results: List[LeedV5Result],
    output_path: str,
) -> None:
    """Generate a choropleth map of county-level risk."""
    # ... use geopandas to render
```

CLI commands:

```bash
cal-resilience analyze portfolio-summary \
    --output reports/spi_portfolio_summary.html

cal-resilience analyze agency-dashboard \
    --agency CDCR \
    --output reports/cdcr_dashboard.xlsx
```

### Effort

About 2 contributor-weeks. The data manipulation is standard
pandas/geopandas work. The challenge is choosing the right
visualizations and output formats — this benefits from
practitioner input.

## Capability 5 — Polygon-aware SPI integration via Microsoft Building Footprints

### What it does

SPI provides only point coordinates. Microsoft Building Footprints
provides ~11.5 million California building polygons under the ODbL
licence (share-alike for derived databases). (Corrected 2026-10-10: an
earlier revision said ~130 million under CC-BY; ~130 million is the US
total. Proposal 0013 compares it with FEMA USA Structures, CC BY 4.0.) This capability matches SPI structures to MBF polygons,
enabling sub-grid-cell hazard assessment for buildings whose
footprints are smaller than Cal-Adapt's ~3km grid cells.

### Methodology considerations

Most state-owned structure footprints are smaller than one LOCA2
grid cell. For Pattern A (continuous-ensemble) hazards, polygon-
aware assessment of a single building footprint provides minimal
additional information beyond centroid sampling. The methodological
case is:

- **Strong** for Pattern C hazards (FEMA flood zones, FHSZ wildfire,
  OPC SLR) where a building footprint partially intersecting a
  hazard polygon has different risk than a building entirely
  inside or entirely outside.
- **Weak** for Pattern A hazards where the climate variables
  vary at grid-cell scale.

The capability ships polygon-aware Pattern C hazard assessment
for SPI structures matched to MBF polygons, with documentation
that Pattern A hazards continue to use centroid sampling.

### Implementation

A new `cal_resilience/data_sources/microsoft_building_footprints.py`
adapter, plus extensions to spi_loader to match structures to
footprints:

```python
"""Microsoft Building Footprints adapter."""

class MicrosoftBuildingFootprintsSource:
    """Adapter for the Microsoft Building Footprints California subset."""

    def __init__(self, cache_dir: Path):
        # ... loads CA subset from MBF release
        pass

    def find_polygon_for_point(
        self, lat: float, lon: float, max_distance_km: float = 0.1
    ) -> Polygon | None:
        """Find the building polygon closest to (lat, lon)."""
        # ... spatial index lookup


def match_spi_to_footprints(
    spi_facilities: List[Facility],
    footprints: MicrosoftBuildingFootprintsSource,
) -> List[FacilityWithFootprint]:
    """Match SPI structures to MBF polygons by proximity."""
    # ... matching logic
```

### Effort

About 2 contributor-weeks. The MBF data is large (multi-GB) and
the spatial matching is non-trivial. Methodology questions
(e.g., what happens when no footprint is within range; how to
handle multi-building campuses; whether to validate matches by
square footage) require careful thought.

## Roadmap placement

Slots into the existing roadmap as v0.2 work, between proposal
0003 (site screening + EPW) and proposal 0004 (Phase C
publication).

**v0.1.x (current scope, ongoing):**
- Architecture D migration
- Capability B EPW completion
- SPI repositioning (proposal 0005)

**v0.1.5 (within v0.1.x patch sequence per proposal 0003 v2):**
- Site selection prototype (point-based site screening) — supersedes
  the v1 Capability A point-based framing

**v0.2 (after v0.1.x stabilizes):**
- This proposal (0006) capabilities 1-4 in any order
- Capability 5 (polygon-aware via MBF) optionally deferred to v0.4

**v0.3 (after v0.2 ships):**
- Proposal 0004 Phase C publication
- Proposal 0007 water supply (v0.3)
- LA County pilot

**v0.4 (after v0.3 ships):**
- Proposal 0003 v2 Capability A polygon-aware site screening
- Proposal 0003 v2 Capability A integration with Tier 2 enrichment
- Capability 5 if deferred from v0.2

## Open design decisions

Three questions to answer before each capability's first PR:

**For Capability 1:** Should aliases be configurable (user-defined
in YAML) or hardcoded in the framework? Recommendation: hardcoded
with a comment-out mechanism for users with non-standard naming.

**For Capability 2:** Cross-portfolio matching uses haversine
distance. What threshold? Different defaults for urban vs rural?
Recommendation: 0.5 km default, configurable.

**For Capability 3:** When SPI data conflicts with manual user
input (e.g., user enters year_built that differs from SPI's), which
wins? Recommendation: user input always overrides SPI; both values
preserved with provenance.

## References

- Microsoft Building Footprints license:
  https://github.com/microsoft/USBuildingFootprints
- Cal-resilience proposal 0005 — SPI repositioning v0.1.x patch
- Cal-resilience proposal 0003 v2 — California Future Weather Library
  and Site Screening (`docs/proposals/0003-future-weather-library-and-site-screening.md`)
- Cal-resilience proposal 0004 — Phase C publication plan
