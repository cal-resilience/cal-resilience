# Runbook — external data acquisition

Cal Resilience needs a small library of geospatial layers from state and
federal agencies (CAL FIRE FHSZ, FEMA NFHL, USGS landslide and seismic,
OPC SLR + DEM, CGS tsunami). None of these are committed to the repo —
they live under `data/interim/` (gitignored) — but every dataset's
canonical URL, vintage, and SHA-256 are tracked in
[`config/sources.yaml`](../../config/sources.yaml) so anyone with a
fresh checkout can reproduce the layer with a single command.

## How to acquire

```bash
# What's the current state of every external source?
python scripts/acquire_data.py --status

# Acquire one source by id
python scripts/acquire_data.py calfire_fhsz

# Acquire every source missing or stale
python scripts/acquire_data.py --all

# Re-acquire a source after the agency releases a new vintage
python scripts/acquire_data.py calfire_fhsz --force
```

Source ids are the keys under `sources:` in `config/sources.yaml`.
Adding `--force` skips the cache and re-downloads even if the file
exists.

## How verification works

The first acquisition of a source records the SHA-256 of every
downloaded file (and of the final processed artefact) into
`config/sources.yaml`. Subsequent acquisitions verify on-disk bytes
against the recorded hash and refuse to use a layer that has drifted.
That's how the framework defends against silent provider updates and
local corruption. To accept a new vintage, edit the relevant
`vintage:` entry, set the `sha256:` fields back to `null`, and rerun
with `--force`.

The patched checksums are committed to the repo (in `sources.yaml`)
even though the data is gitignored. That is the audit trail —
"what bytes did the team look at when they wrote this assessment".

## Where files live on disk

Per source, files land in `data/interim/<source_id>/`. For CAL FIRE
FHSZ the layout after `acquire_data.py calfire_fhsz` is:

```
data/interim/calfire_fhsz/
├── sra.geojson              # ArcGIS REST page-by-page, ~80 MB
├── lra.geojson              # ArcGIS REST page-by-page, ~5 MB
└── fhsz_combined.geoparquet # processor output, ~30 MB; what the source loads
```

Disk-space rule of thumb: budget ~250 MB for the full set of sources
once everything is acquired. CAL FIRE is the largest at ~120 MB
combined intermediate + processed; FEMA NFHL adds ~80 MB; the others
are <20 MB each.

## How processors work

Some sources need more than a single download — CAL FIRE pages two
ArcGIS REST MapServer layers and merges them; OPC needs a CRS reproject
on the DEM tile. Those steps live in
[`cal_resilience/data_sources/_acquisition.py`](../../cal_resilience/data_sources/_acquisition.py)
under `PROCESSORS`. Adding a processor for a new source is one
decorator + one function, plus a `download.processor:` entry in
`sources.yaml`.

## Vintage updates

When CAL FIRE adopts the 2024 SRA + 2025 LRA update via a
non-token-restricted endpoint:

1. Edit `sources.yaml > sources.calfire_fhsz.download.processor_config`
   to point at the new layer URLs.
2. Bump `vintage:` to `2024` (or the new year).
3. Set `sources.calfire_fhsz.download.processed.sha256` back to `null`.
4. Run `python scripts/acquire_data.py calfire_fhsz --force`.
5. Commit the updated `sources.yaml` (with the new sha256) so
   collaborators get the new layer with the next pull + acquire.

## Per-source methodology notes

A few sources have non-trivial acquisition stories worth their own
methods note:

* [FEMA NFHL — OBJECTID-batched pagination and the omitted
  polygon](../methods/fema_nfhl_acquisition.md). FEMA's public
  ArcGIS REST endpoint returns intermittent HTTP 500 on the
  standard `resultOffset` paged query. The framework switches to
  OBJECTID-batched retrieval at batch size 250 with multi-pass
  deferred retry. One polygon (OBJECTID 23180704) refused all
  retrieval attempts and is documented as a known data gap.

## Troubleshooting

* **"sha256 mismatch"** — the bytes on disk no longer match what
  `sources.yaml` recorded. Either an upstream update happened or the
  file was corrupted. Investigate before adding `--force`.
* **HTTP 5xx or timeouts** — most state services have transient
  outages. Wait a minute and retry; the framework is idempotent for
  partial downloads. For FEMA NFHL specifically the failure mode is
  systematic rather than transient — see the methods note above.
* **"processor X is not registered"** — the YAML names a processor
  that is not implemented yet. Check `PROCESSORS` in
  `_acquisition.py`.
