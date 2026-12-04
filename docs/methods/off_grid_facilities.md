# Off-grid facilities — when a building has no climate data

**Status:** shipped v0.1.x · **Applies to:** every Pattern A hazard

LOCA2-Hybrid is masked to land. A facility whose coordinate falls over water
snaps to a grid cell with **no data at all** — not sparse, not arid, empty. This
memo covers how the framework detects that, what it does about it, and where the
line is between a defensible substitution and a fabricated one.

## The problem, measured

Verified live at (37.9400, −122.4876), in San Francisco Bay:

```
snapped cell: (1214, -3920)
shape=(365, 70)  finite=0.0%
```

Zero finite values across 365 days and 70 ensemble members.

In one real 420-facility portfolio, **four facilities (~1%)** were in this state:
an Oakland estuary point, the San Francisco Embarcadero, and points off Ventura
and Catalina. Extrapolated to the 26,207-facility statewide portfolio that is on
the order of **250 buildings**.

Before this was handled, every Pattern A hazard scored them anyway — and
disagreed with itself about how:

| hazard | reported | should have been |
|---|---|---|
| `high_wind` | `NA` | `NA` ✓ |
| `extreme_cold` | `low` | NA — off a frost count over an all-NaN array |
| `drought` | **`high`** | NA — off a failed SPEI fit |

Same facility, same empty input, three different answers, one of them the most
alarming category the framework can emit.

## Two distinct causes, and only one is an error

**A wrong geocode.** A building is not in the water; the coordinate is simply
incorrect. Fix the coordinate — [`data/raw/manual_coordinates.yaml`](../../data/raw/manual_coordinates.yaml)
exists for exactly this and takes precedence over any geocoder.

**A correct coordinate the grid cannot resolve.** A waterfront building on the
Embarcadero, or one on Catalina, may be exactly where the geocode says. The
nearest LOCA2 cell *centre* is simply water. This is a resolution artefact, not a
data-quality problem, and treating it as an error would be wrong.

The framework cannot tell these apart, so it does not try. It handles the second
case conservatively and reports enough for a human to recognise the first.

## The decision

```mermaid
flowchart TD
    A["probe the cell<br/>(baseline tasmax, from cache)"] --> B{"any finite<br/>values?"}
    B -->|yes| OWN["sample its own cell"]
    B -->|no| D{"user declared<br/>a substitute?"}
    D -->|yes| USE["use it — explicit,<br/>needs no distance justification"]
    D -->|no| E{"land cell within<br/>ONE ring (~3 km)?"}
    E -->|yes| NEAR["nearest land cell,<br/>displacement recorded"]
    E -->|no| OFF["off_grid_no_data —<br/>Pattern A hazards report NA"]

    style OFF fill:#5f1f1f,color:#fff
```

### Which neighbour, when more than one has data

The search is ring by ring, but **exhaustive within a ring** — it does not stop
at the first cell with data. Every candidate on the perimeter is measured and
the closest wins.

At California latitudes the ordering is fixed by geometry, because 1/32° of
longitude is shorter on the ground than 1/32° of latitude:

| neighbour | 32.9°N | 36.6°N | 38.0°N |
|---|---|---|---|
| E / W | 2.92 km | 2.79 km | 2.74 km |
| N / S | 3.48 km | 3.48 km | 3.48 km |
| diagonals | 4.54 km | 4.46 km | 4.43 km |

An east or west neighbour always beats a north or south one, which always beats
a diagonal. The four substituted CIMIS stations in the projected-ETo dataset are
exactly this: three moved E or W, and Pacific Grove fell through to S because
neither side had data — Monterey Bay one way, the Pacific the other.

**Ties resolve west, then south — by iteration order, not by design.** East and
west are *always* exactly equidistant, as are north and south. The comparison is
strict, so the first candidate visited wins, and the loop visits SW, S, SE, W,
E, NW, N, NE. Whenever both the east and west neighbours carry data, west is
chosen; whenever both north and south do, south is.

This is arbitrary and is documented rather than fixed. It is deterministic and
reproducible, which is the property that actually matters for a screening
framework, and changing the order would silently move every substituted facility
already published. In practice the tie is usually broken honestly before it is
reached — a facility is off-grid because it is coastal, and a coastal cell
normally has ocean on one side. A site on a narrow spit or beside an inland
water body can hit a real tie, and **the census records only the chosen cell,
not that a tie existed**.

### The cap is a methodological claim

One ring, and no further. The justification is specific rather than
conventional:

**A displacement smaller than the grid spacing sits inside the method's own
resolution.** LOCA2-Hybrid is published at 1/32° — about 3 km. Two points 3 km
apart are, as far as this dataset is concerned, the same place; a waterfront
building's climate genuinely *is* the adjacent land cell's. Sampling it is not a
substitution in any meaningful sense.

**Beyond one ring it becomes one.** A building on Catalina is ~30 km from the
mainland. Scoring it off Los Angeles would substitute a different climate and
call it the building's. The cap is what makes the framework **refuse** rather
than quietly do that — Catalina stays off-grid and reports `NA`.

### The substitute moves the climate sampling point only

Flood, landslide, seismic and tsunami overlays use the building's **real**
coordinate. So do wildfire's fire hazard zone and its 0–500 m measure; only
wildfire's compound fire weather, a climate indicator, moves to the substitute.

> **Correction (2026-12-03): wildfire.** Through statewide-run-018 wildfire,
> which reads both climate and the fire hazard zones, received the substituted
> coordinate whole. For the 1,121 substituted buildings in that run (4.3%,
> mostly Marin, Sonoma, Monterey and Santa Cruz) the fire hazard zone and the
> 0–500 m measure were read 2.6–4.5 km from the building. The statewide run
> after statewide-run-018 is the first with the overlays at the building.

This distinction matters as much as the cap. A ~3 km displacement is inside
LOCA2's resolution; it is nowhere near inside the resolution of a FEMA flood
zone, a CGS landslide polygon or an Alquist-Priolo fault zone, which are
parcel-scale. Moving a building 3 km can flip its flood zone outright. An early
implementation did move the overlays, and a Catalina facility came back
`susceptibility=moderate` off a landslide polygon at a point it is not at.

## Where this is recorded

Resolution happens **once**, in the prefetch, and is written to
`data/interim/off_grid_substitutes.yaml`. The assessment reads that file rather
than re-deriving the answer.

That is deliberate. If both sides independently searched for a substitute, they
could disagree — and the failure mode is silent: the assessment would sample a
cell nobody prefetched, cache-miss every spec, and fall back to live fetches. On
one run that cost **+67 minutes for four facilities**.

Three tiers, in precedence order:

1. **user-declared** — a human decided; needs no distance justification
2. **prefetch census** — the capped search chose it; defensible only inside the cap
3. **live search** — the fallback when no census exists; correct but slow, and it
   now warns

The census records the **whole** off-grid population, including facilities
nothing could be found for (`substitute: null`), so the population is countable
rather than inferred from an absence.

Rebuild it without a cold prefetch with
`scripts/prefetch_cal_adapt.py --resolve-substitutes-only`.

## What an analyst sees

Every `(facility, hazard)` row in the summary CSV carries:

| column | values |
|---|---|
| `climate_sampling` | `own_cell` · `substitute_cell` · `off_grid_no_data` · `n/a` |
| `climate_sampling_km` | displacement, where substituted |
| `climate_sampling_source` | `declared` · `nearest_land_cell` |

`n/a` is an affirmative statement, not a gap: it means the hazard does not read
`cal_adapt`, so an off-grid cell **cannot** have affected it. Without it, an
analyst seeing a facility flagged off-grid has no way to know its flood zone is
sound, and the natural response is to distrust the whole row.

`--off-grid-csv` writes the crosswalk as a standalone table. It is written even
when empty — a reported zero, not an ambiguous absence.

## Limitations

* **The cap is a convention, not a calibrated threshold.** One ring is justified
  by the grid spacing, not by a study of how climate varies across a 3 km
  coastal gradient. A marine-influenced site may differ more from its inland
  neighbour than the cap assumes.
* **Nothing validates that a substitute is *hydrologically* or *climatically*
  similar** — only that it is close and has data.
* **The probe reads one spec** (baseline `tasmax`). A cell with data for that and
  gaps elsewhere would not be caught here; the NaN-propagation guarantees in the
  aggregation layer are what cover that case.
* **Off-grid status is not itself a risk signal.** A building genuinely offshore
  is a data question, not a climate finding, and the framework says nothing about
  what its exposure would be.

## References

* Issue dev#199 — detection, fallback, and the aggregation class it exposed
* Issue dev#210 — the analyst-facing crosswalk
* [`cal_adapt_data_acquisition.md`](cal_adapt_data_acquisition.md) — the prefetch
  phase that resolves substitutes
* [`../adding_a_hazard.md`](../adding_a_hazard.md) — the absence-preserving
  invariant every hazard must honour
