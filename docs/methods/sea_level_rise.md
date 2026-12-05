# Sea level rise — the coastal-connectivity gate

**Status:** shipped v0.1.x · **Pattern:** C (deterministic spatial) · **Applies to:** `sea_level_rise`

Exposure is a comparison: is the facility's elevation below the projected mean
sea level for a horizon, plus a storm-surge buffer? That comparison is only
meaningful if the ocean can actually *reach* the facility. This memo is about
that precondition — the gate — not about the comparison itself.

## Why a gate exists at all

Run 007b (2026-05-18) flagged facilities in El Centro and Indio as
SLR-exposed. Both sit below sea level, so the elevation comparison was
arithmetically correct. Both are also 50–120 mi inland in the Salton Sink, with
no hydrologic path to the Pacific.

Elevation alone cannot distinguish "below sea level" from "reachable by the
sea". Something has to.

## The first gate, and why it was not enough

The first fix was an allowlist of the 22 California counties touching the
Pacific, San Francisco Bay, or the Sacramento–San Joaquin Delta. It works: the
Salton Sink is excluded, and it has never produced a false positive of that
class since.

It is coarse in the other direction. Los Angeles County qualifies because the
county touches the Pacific at San Pedro, so **every** LA County facility passed
— including facilities 17–41 km inland in Norwalk, El Monte and West Hollywood.
Statewide, the allowlist admitted **3,639 distinct coordinates** to the
elevation lookup.

A county is not a hydrologic unit, and the code said so from the day it was
written: *"v0.2 should replace this with a proper distance-to-tidal-water
layer."*

## The gate now: NOAA's ocean-connected extent

[NOAA's Sea Level Rise Viewer](https://coast.noaa.gov/slrdata/) publishes, for
California, rasters of **ocean-connected** inundation extent in seven regions.
The files are named `connectRaster` because NOAA performs the hydrologic
connectivity analysis itself — distinguishing water that can reach a cell from
low-lying ground that merely sits below a level.

That is exactly the question the county allowlist proxied, answered by the
agency that publishes the underlying elevation model.

```mermaid
flowchart TD
    A["facility coordinate"] --> B{"connectivity layer<br/>present?"}
    B -->|no| C{"county in<br/>CA_TIDAL_COUNTIES?"}
    B -->|yes| D{"inside NOAA<br/>ocean-connected extent<br/>(10 ft above MHHW)?"}
    C -->|no| OUT["not_exposed<br/>(county_allowlist_fallback)"]
    C -->|yes| E
    D -->|no| OUT2["not_exposed<br/>(not_tidally_connected)"]
    D -->|yes| E{"exposure datum above<br/>the projection ceiling?"}
    E -->|yes| OUT3["not_exposed<br/>(above_max_projected_level)"]
    E -->|no| SCORE["compare datum vs<br/>projected MSL + surge"]

    style OUT fill:#4a4a2f,color:#fff
    style OUT2 fill:#5f1f1f,color:#fff
    style OUT3 fill:#5f1f1f,color:#fff
```

### Why the 10 ft level, of the 21 published

The gate must be a **superset**. The two errors are not symmetric:

* too loose — costs an elevation comparison that returns the right answer anyway
* too tight — silently reports `not_exposed` for a facility that is exposed

Only the second is dangerous, and it is invisible in the output. So every
ambiguity resolves toward inclusion, and the gate uses the highest level NOAA
publishes.

### Which facilities each gate admits

Measured on the 26,207-facility statewide portfolio:

| gate | distinct coordinates admitted |
|---|---|
| county allowlist | 3,639 |
| **NOAA ocean-connected extent** | **203** |

A 94.4% reduction. The elevation lookup is a live USGS query
([`off_grid_facilities.md`](off_grid_facilities.md) covers the analogous
prefetch problem), so this is also the difference between hours of serial
lookups and minutes.

## The datum problem — stated, not resolved

Three vertical references meet at this hazard, and they are not the same:

| quantity | datum |
|---|---|
| OPC 2024 projections | feet above **year-2000 mean sea level** |
| NOAA connected-extent levels | feet above **mean higher high water** |
| USGS EPQS / 3DEP ground elevation | **NAVD88** ([confirmed with USGS](https://www.usgs.gov/faqs/what-are-projection-horizontal-and-vertical-datum-and-resolution-3d-elevation-program-3dep)) |

MHHW sits roughly 2.5–4.5 ft above MSL along the California coast, varying by
location, so NOAA's 10 ft level is about 12.5–14.5 ft above MSL. The framework's
own ceiling — OPC High at 2100 (6.6 ft) plus the 6 ft storm-surge buffer — is
12.6 ft (13.4 ft through statewide-run-018, on a draft table; see below). The gate therefore brackets the ceiling in northern California and sits
close to it in the south.

**The elevation comparison itself mixes NAVD88 against MSL.** That is
pre-existing, predates this gate, and is not corrected here: fixing it in the
same change would make the before/after regression diff uninterpretable. It is
recorded as an open question rather than silently patched.

## Correction (2026-12-03): the scenario table

Through statewide-run-018 `config/opc_slr_projections.yaml` was a draft,
marked for reconciliation, that did not match OPC 2024. It had four
scenarios instead of five, and its High row read 1.8 ft (2050) and 7.4 ft
(2100) against OPC's 1.2 ft and 6.6 ft. The table is now OPC 2024's statewide
scenarios. High stays the scored scenario: long-lived civic buildings meet
OPC's criterion for it ("extreme risk aversion"), and several labels that
said Intermediate-High have been corrected.

In statewide-run-018, 101 buildings were exposed at 2050 and 555 at 2100.
With the adopted High values, 15 of the 101 and 157 of the 555 lie above the
corrected threshold. The NAVD88-against-MSL question above is unchanged.

## Mid-century (decided 2026-12-04)

Each horizon is compared against the OPC 2024 **High** projection for its own
evaluation year: 2050 for mid-century (2031–2060), 2100 for end-century
(2070–2099), year-2000 mean sea level (zero) for the 1961–1990 baseline.
Mid-century was already evaluated against the 2050 value; since
statewide-run-020 it is also published as a category
(`ensemble_handling.md`, "Horizons"). The gate is the same at every horizon:
a building outside the ocean-connected extent is not exposed at 2050 either.

## What an analyst sees

`coastal_connectivity` in provenance is affirmative on every path — it is never
absent, because a missing key cannot be distinguished from a gate that never
ran:

| value | meaning |
|---|---|
| `tidally_connected` | passed the layer; the elevation comparison ran |
| `not_tidally_connected` | outside NOAA's connected extent |
| `tidal_county_below_ceiling` | passed the county fallback; comparison ran |
| `not_tidal_county` | outside the county allowlist (fallback in use) |
| `above_max_projected_level` | above every water level the framework projects |

`coastal_gate` records which tier answered — `noaa_connected_extent` or
`county_allowlist_fallback` — so a fallback result can never pass for a layer
result.

## Limitations

* **The 10 ft ceiling is the published maximum, not a calibrated bound.** In
  southern California, where MHHW is lowest, 10 ft above MHHW may sit marginally
  below the framework's 12.6 ft MSL ceiling. The residual band is narrow and the
  facilities in it are already at the extreme tail of the OPC High scenario, but
  it is a gap rather than a proof.
* **Connectivity is evaluated at present-day topography.** Levee failure, marsh
  migration and channel change over a 75-year horizon can all create
  connectivity that does not exist today. The layer is a screening gate, not a
  hydrodynamic model.
* **No distance is reported.** The gate is boolean. "How far is this facility
  from tidal water" is a useful number for a Class 2 study and is not produced
  here.
* **A missing layer falls back rather than failing.** The county allowlist is
  coarser but correct in the direction that matters. The fallback is always
  named in provenance.
* **Open water reads as connected.** Verified: a point in mid-San-Francisco-Bay
  returns a data value, not nodata. This is deliberate — off-grid facilities are
  waterfront by definition and must not be excluded by their coordinate falling
  in the water.

## References

* Issue dev#226 — the live-lookup and county-gate blockers
* [NOAA Sea Level Rise Viewer data](https://coast.noaa.gov/slrdata/) — the layer
* OPC (2024). *State of California Sea-Level Rise Guidance: 2024 Science and
  Policy Update* — the projection table
* [`off_grid_facilities.md`](off_grid_facilities.md) — waterfront coordinates and
  the substitution cap
* [`tier2_leed_columns.md`](tier2_leed_columns.md) — the finished-floor datum
  that the ceiling gate must test against, not bare ground elevation
