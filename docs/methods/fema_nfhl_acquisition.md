# FEMA NFHL acquisition for the California flooding hazard

This memo documents how the framework acquires the FEMA National
Flood Hazard Layer (NFHL) for California, the non-trivial pagination
problem that surfaced during Round 3, and the OBJECTID-batched
retry strategy the acquisition pipeline adopted in response. It
supplements the runbook
[`docs/runbook/data_acquisition.md`](../runbook/data_acquisition.md)
with the FEMA-specific methodology.

## What the layer is

The FEMA NFHL is the authoritative national digital flood map. It
encodes Special Flood Hazard Areas (SFHAs) — polygons where the
1% annual chance flood (the "100-year" flood) is mapped — along
with several other flood-zone classes. The framework's flooding
hazard reads two zone subsets:

* **Coastal V/VE** — wave-action SFHA along the Pacific coast.
* **Riverine A/AE/AH/AO/AR/A99** — riverine, lake, and sheet-flow
  SFHAs.

For California, the published 2026 NFHL contains 44,960 SFHA
polygons (V=1,407, A=43,553) at scale 1:24,000 or finer per FEMA's
flood map specifications.

## Available access patterns

FEMA publishes the NFHL through three channels:

1. **MSC bulk download** — the FEMA Map Service Center distributes
   per-state shapefile bundles. As of 2026-04, the California
   statewide bundle was not consistently available through the MSC
   download path (FEMA periodically retires statewide bundles in
   favor of per-county distributions).
2. **ArcGIS REST service** — FEMA hosts the NFHL on its public
   ArcGIS REST endpoint at
   `https://hazards.fema.gov/gis/nfhl/rest/services/public/NFHL/MapServer/28`
   (layer 28 is the SFHA polygon layer). This supports paged
   `query` requests with bounding-box filters.
3. **National bulk download** — a single multi-gigabyte file
   spanning the entire continental US. Overkill for California
   and slow to retrieve.

The framework uses the **ArcGIS REST service** as the primary
acquisition path for two reasons: it returns only California
polygons (clipped server-side by bounding-box query), and it
returns GeoJSON ready for direct ingest without shapefile-to-GeoJSON
preprocessing.

## The standard-pagination failure mode

The naive approach is to issue paged `query` calls with
`resultRecordCount=1000` (FEMA's documented per-page limit) and
`resultOffset` increasing by 1000 each call. This pattern works
for most national-scale ArcGIS REST services. For FEMA NFHL, it
fails: a substantial fraction of `resultOffset > 0` paged queries
return `HTTP 500` rather than valid GeoJSON.

The failure is reproducible and persistent — the same
`resultOffset` value will return HTTP 500 across many retry
attempts within a single session. This is a known quirk of the
FEMA endpoint reported in geospatial-Python community discussion
(see GIS Stack Exchange threads on FEMA NFHL pagination, ~2022
forward). The internal FEMA service appears to apply a polygon-
batched pagination internally that does not align with the public
`resultOffset`/`resultRecordCount` contract; queries that cross
internal-batch boundaries return HTTP 500.

## OBJECTID-batched retry strategy

The acquisition pipeline (`cal_resilience/sources/_acquisition.py
> fema_nfhl_processor`) avoids the failure mode by querying in
**OBJECTID-ordered batches of 250 features** rather than by paged
`resultOffset`:

1. First call: `query` with `where=1=1`,
   `returnIdsOnly=true` — returns the full ordered list of
   OBJECTIDs in the California bounding-box selection (~45,000
   integers, ~1 MB JSON).
2. Subsequent calls: `query` with `where=OBJECTID IN
   (oid_1, oid_2, ..., oid_250)` for each 250-OBJECTID batch.
   This is the batch size that empirically stays under FEMA's
   internal page boundary.
3. Per-batch JSON cache to disk: each successful 250-feature
   batch writes to `data/interim/fema_nfhl/_batches/<oid_min>_<oid_max>.json`
   so a partial run can resume cleanly.
4. Multi-pass deferred retry: batches that return HTTP 500 are
   deferred to a retry pass. Up to **6 passes total** with
   30-150 second waits between passes. Empirically all
   recoverable batches succeed within 3 passes; the second and
   third passes catch the residual ~5% that fail on the first
   pass.

The acquisition pipeline reports per-batch progress to the log
and prints a summary at the end (count of successful batches,
count of permanently-failed batches, total polygon count).

## The omitted polygon

One specific polygon — **OBJECTID 23180704** — refused all
retrieval attempts across all passes. Even individual-id queries
(`where=OBJECTID=23180704`) returned HTTP 500. The polygon is
omitted from the v0.1 California layer.

What is known about the omission:

* The neighboring OBJECTIDs (23180700-23180710) are AE-zone
  polygons in the riverine SFHA bundle, suggesting OBJECTID
  23180704 is also AE.
* The bounding-box of the surrounding batch falls in
  Southeast California (rough Imperial / San Bernardino county
  area based on the OBJECTID ordering, which is roughly
  geographic in FEMA's published data).
* The polygon's geometry is unknown — FEMA's REST service did
  not return it in any form.

**Framework stance.** The framework's flooding hazard at a
facility falling within OBJECTID 23180704 would incorrectly
return `low` rather than `high` for the riverine indicator. For
a portfolio with no facilities in
Imperial / San Bernardino unincorporated areas, this is unlikely
to affect any scored facility. For broader portfolios in
Southeast California, this should be flagged as a known data
gap. The framework does not attempt to interpolate or otherwise
fill in the missing polygon.

## Known issue: deterministic HTTP 500 on oversized-polygon batches

Separate from the transient 500s above, a batch can 500
*deterministically* — failing identically on every retry and every
pass. The cause is a **server-side response-size limit**, not a corrupt
feature: a handful of California SFHA polygons carry hundreds of
thousands of vertices (e.g. OBJECTID 902813 ≈ 591k), and when several
land in the same OBJECTID batch their combined GeoJSON exceeds what the
FEMA endpoint will serialize, so it returns HTTP 500. Every ID in the
batch serializes fine on its own; only the *combination* overflows.

Before this was understood, one such batch could wedge the whole run: the
old multi-pass loop re-deferred the failing batch on every pass with
escalating backoff and never completed. The acquisition is now
**self-healing** — `_fetch_batch_bisected()` recursively halves a
persistently-failing batch down to single features, retries a lone giant
at reduced coordinate precision (`geometryPrecision`), and only as a last
resort skips + logs an ID that is still unserializable (written to
`data/interim/fema_nfhl/skipped_objectids.json`). The run always
completes regardless of `page_size`.

**Workaround / tuning.** If you see repeated bisecting (or want to avoid
it), lower `page_size` in `config/sources.yaml` under
`sources.fema_nfhl.download.processor_config` — it defaults to **100**;
dropping to 50 makes oversized-polygon clusters even less likely to
co-occur in one batch, at the cost of more requests. This supersedes the
manual "omitted polygon" handling described above: OBJECTID 23180704 (a
prior vintage) was hand-omitted only because the code had no bisect/skip
mechanism at the time.

## Reproducibility

A fresh acquisition is one command:

```bash
python scripts/acquire_data.py fema_nfhl --force
```

Expected wall-clock: **1-3 hours** depending on FEMA endpoint
health. The 1-hour case applies when most batches succeed on
the first pass; the 3-hour case applies when transient HTTP 500
responses cause most batches to land on pass 2 or 3, with
deferred retry waits accumulating.

If a freshly-run acquisition omits more than a single polygon
(beyond OBJECTID 23180704), this is a sign that FEMA's endpoint
is in a temporarily degraded state or that the pagination
strategy needs to be retuned (e.g. lowering the per-batch
OBJECTID count from 250 to 100). Document the new failure mode
in this file before adjusting parameters.

## v0.2 enhancements

The following are sequenced for v0.2, not v0.1:

* **Re-attempt OBJECTID 23180704** with refined parameters —
  alternative endpoints (state-level NFHL mirrors), MSC
  per-county shapefile path for the relevant county, or
  manually-extracted polygon from a FEMA flood map study report.
* **Switch to MSC bulk-download path** when FEMA restores
  per-state bundle availability for California. The MSC path
  avoids the ArcGIS REST quirk entirely.
* **Sub-county FEMA Risk MAP studies** for the post-2026 NFHL
  releases (FEMA continually issues updated flood studies for
  individual counties; the framework's vintage tracking would
  flag drift).

## References

* FEMA NFHL ArcGIS REST endpoint —
  https://hazards.fema.gov/gis/nfhl/rest/services/public/NFHL/MapServer
* FEMA Map Service Center —
  https://msc.fema.gov/portal/home
* GIS Stack Exchange — search "FEMA NFHL pagination 500" for
  community discussion of the standard-pagination failure mode.
* `docs/hazards/flooding.md` — domain documentation for the
  flooding hazard that consumes this acquisition.
* `docs/prototype_runs/006_round3_complete.md` — the prototype
  run that first exercised this layer end-to-end.
