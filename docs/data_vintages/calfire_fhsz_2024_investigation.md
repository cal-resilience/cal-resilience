# CAL FIRE FHSZ vintage refresh — 2024 SRA / 2025 LRA

**Investigation date:** 2026-04-25
**Outcome:** partial — SRA refreshed to 2024 from a public ArcGIS Online
mirror; statewide LRA 2025 not publicly available as a single layer,
LRA stays on the 2011 statewide layer.

## Context

Prototype run 002 (`docs/prototype_runs/002_eight_facility_wildfire_extreme_heat.md`)
flagged that the wildfire hazard module was running against CAL FIRE
SRA 2007 + LRA 2011 — published via the California State Geoportal —
because the official OSFM 2024 SRA update sat behind a
token-restricted ArcGIS endpoint. Open question: is there a
maintainer-friendly public path to the 2024 vintage?

## What was checked

| Endpoint | Result |
|---|---|
| OSFM FHSZ landing page | 403 to programmatic fetch; no direct download links visible |
| `data.cnra.ca.gov/dataset/fire-hazard-severity-zone-viewer` | links to viewer; no direct shapefile download |
| `gis.data.cnra.ca.gov/maps/CALFIRE-Forestry::fhsz-in-sra` | 404 to the slug used in earlier searches |
| `data.ca.gov/dataset/fire-hazard-severity-zones-in-sra-effective-april-1-2024-with-lra-recommended-2007-2011` | 404 |
| `services1.arcgis.com/jUJYIo9tSA7EHvfZ/.../FHSZ_SRA_LRA_Combined` | 499 Token Required |
| `services.gis.ca.gov/.../Fire_Severity_Zones/MapServer/{0,1}` | **public**, but vintages SRA 2007 / LRA 2011 |
| ArcGIS Online item search "CALFIRE Fire Hazard Severity Zones 2024" | found id `e8307140b8084dc99c2129f51ab6f05d` — public FeatureServer, 18,423 polygons |

## What was found

**SRA 2024 (used).** The Alpine County Wildfire Coordinator publishes
the CALFIRE 2024 SRA layer as a public ArcGIS Online FeatureServer:

```
https://services1.arcgis.com/9z9tEfqo0TExR9C8/arcgis/rest/services/CALFIRE_Fire_Hazard_Severity_Zones_2024/FeatureServer/0
```

Counts: 18,423 polygons, all `SRA="SRA"`. Distribution:

| Class | n |
|---:|---:|
| Very High | 8,411 |
| High | 5,824 |
| Moderate | 4,188 |

`FHSZ_Descr` field carries the class string. Same processor logic the
2007 layer used works after a small column-rename tolerance addition
(see commit body — `_acquisition.py::_process_calfire_fhsz` now
accepts `FHSZ_Descr` / `FHSZ_Description` ahead of the legacy
spellings).

**LRA 2025 (not adopted).** CAL FIRE OSFM publishes the 2025 LRA
recommendation as a **set of per-county FeatureServers** rather than
a single statewide service. Examples found:

* LACoFD admin layer for LA County only
* City of Big Bear Lake LRA 2025 layer
* Several Bay Area county-specific mirrors (Napa, Sonoma)
* No statewide mirror that includes every county's recommended VHFHSZ

Stitching ~30 county layers into one unified GeoParquet would work
but is materially more work than this session's time budget allows
and would require a different processor pattern (parallel fetches +
schema harmonisation across county-specific column conventions).
The 2011 LRA statewide layer remains the best single-source option
until CAL FIRE publishes a 2025 statewide mirror.

## Hybrid choice

`config/sources.yaml::calfire_fhsz` now reads:

* `processor_config.sra_layer_url` → 2024 SRA (Alpine County mirror)
* `processor_config.lra_layer_url` → 2011 LRA (State Geoportal)
* `vintage` → `"SRA 2024 + LRA 2011 (mixed)"`
* `vintage_status` → `"sra_refreshed_2024_lra_pending_2025_statewide_mirror"`

The `vintage_status` field is new and is intended as a
machine-readable signal: a future acquisition-framework feature could
surface "stale vintage" warnings to a CLI status table without
requiring the user to read a doc. Out of scope for this commit; flagged
here for the maintainer.

## What this changes for assessments

The 2024 SRA expanded substantially vs 2007 — about 1,200 extra polygons
overall, with notable additions in foothill counties that have urbanised
since 2007. Spot-check on the eight prototype facilities is captured in
the commit body and verified again in
`docs/prototype_runs/003_post_session_validation.md`.

## When CAL FIRE publishes a statewide LRA 2025

1. Find the FeatureServer / MapServer URL for the statewide LRA layer.
   Verify it is paginated, public, and exposes a class column the
   `_acquisition.py::_process_calfire_fhsz` processor recognises.
2. Replace `sources.yaml::calfire_fhsz.processor_config.lra_layer_url`.
3. Update `vintage` to `"SRA 2024 + LRA 2025"` and clear the
   `vintage_status` flag.
4. Set `processed.sha256` to `null` and run
   `python scripts/acquire_data.py calfire_fhsz --force`.
5. Re-run prototype-run validation; expect changes mostly in city
   centres of fire-affected counties (Santa Rosa, Paradise, Pacific
   Palisades).

## What we do not do

We did not scrape, auth-bypass, or screen-scrape any restricted
endpoint. Every URL referenced above either returns a 200 to an
anonymous request or is documented as 4xx. The Alpine County mirror
is hosted on the public `arcgis.com` infrastructure under
`access: public` per its item record.
