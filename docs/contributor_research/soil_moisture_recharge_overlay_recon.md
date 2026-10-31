# Noah-MP `SOIL_M` recharge overlay — reconnaissance

**Issue:** dev#163 (child of dev#152, v0.4 water supply) · **Status:** blocked, code
deferred · **Date:** 2026-08-18

## Summary

dev#163 proposed adding a Noah-MP `SOIL_M` recharge overlay to the groundwater
branch, alongside the DWR SGMA band and the LOCA2 future-recharge proxy. It
cannot be built as scoped, and the obstacle is not effort — it is that the two
sides of the join use **different basin taxonomies**, with no crosswalk and no
way to derive one from the data.

The issue was written on the reasonable assumption that a `SOIL_M` series could
be read for a utility's groundwater basin the way a runoff series is read for its
surface basin. It cannot. This memo records why, what was measured, and what
would have to exist first.

**Recommendation: defer the code, keep dev#163 open against a crosswalk.** The
groundwater branch already carries four signals and is not left thin by the
absence of a fifth.

## The taxonomy gap

| | identifier | example | source |
|---|---|---|---|
| groundwater source | **DWR Bulletin 118 basin number** | `5-021.57` | curated UWMP map, `kind: groundwater` |
| Noah-MP `SOIL_M` | **GageID** | `11143500`, `FOL`, `MtnBigPine` | `Summarized_Basins.nc` |

A B118 basin is an **aquifer** — a valley-floor groundwater body. A Noah-MP
GageID is a **streamflow gage's contributing watershed**. They are different
objects with different boundaries, and one is not a relabelling of the other.

### The product carries no geometry

The obvious fix is a spatial join. It is not available. `Summarized_Basins.nc`
has exactly two coordinates:

```
DIMS  : {'GageID': 142, 'Time': 22372}
COORDS: ['GageID', 'Time']
```

No latitude, no longitude, no area, no polygon, no bounding box. The 37 data
variables are all `(GageID, Time)`. `config/noah_mp_gage_reference.yaml`, built
for the surface crosswalk, carries a station *name* and river per GageID and no
coordinates either.

So a Noah-MP basin cannot be located in space from anything the repository
holds. The B118 side, by contrast, is fully geometric —
`data/interim/dwr_sgma/sgma_basins.geoparquet` has 515 basin polygons. The gap
is entirely on the Noah-MP side.

## Why the obvious workaround does not work

The workaround is to read `SOIL_M` at the utility's *own modelled surface
basins* and treat that as a recharge proxy for its groundwater. Measured against
the curated map:

| | utilities | share of groundwater utilities |
|---|---:|---:|
| in the curated map | 283 | — |
| with ≥1 groundwater source | 250 | 100% |
| …that **also** have ≥1 modelled surface basin | **19** | **7.6%** |
| …that have **no** modelled surface basin at all | **231** | **92.4%** |

The overlay would fire for 19 utilities and be unavailable for 231.

The 231 are not an arbitrary remainder. They are the **groundwater-primary**
utilities — the ones with no modelled surface basin, whose entire headline score
*is* the groundwater band. The workaround is therefore absent from exactly the
population where the groundwater branch carries the whole assessment, and
present only where a surface B2 headline already exists to carry it.

A second reason to distrust it: co-location is assumed, not checked. A utility
drawing from a Sierra reservoir and pumping a valley aquifer has a surface basin
whose soil moisture says little about its aquifer's recharge. Nothing in the
mapping asserts the two are near each other.

## What a crosswalk would require

To join the 83 distinct B118 groundwater basins to the 142 Noah-MP gage basins,
one of these has to exist:

1. **Noah-MP basin polygons** from the upstream product (CEC / Cal-Adapt
   hydrology). Not in the NetCDF; would need to be sourced separately. This is
   the clean path — a polygon-polygon overlap gives a defensible, auditable
   relation with a quantified overlap fraction.
2. **USGS station coordinates** for the 103 numeric GageIDs, which
   `scripts/build_noah_mp_gage_reference.py` could fetch from the site service it
   already uses. This yields *points*, not watersheds. A gage point is the
   watershed **outlet**, typically at a mountain front, while the B118 aquifer is
   the valley floor downstream — so point-in-polygon would mostly miss, and
   missing is not the same as absent. The 39 named reservoir GageIDs would need
   hand-curation regardless.
3. **Hand curation** of 83 basins, as the UWMP source map itself was curated.
   Tractable in size, but it makes a hydrological claim per row — "this aquifer
   is recharged by this watershed" — that needs a stated basis. It is a
   methodology task, not a data-entry one.

Only option 1 produces a relation that can be checked rather than asserted.

## Incidental finding: the wrong variable is in use for recharge

The product carries **two** soil-moisture variables, equally well populated:

| variable | finite | min | median | max |
|---|---:|---:|---:|---:|
| `SOIL_M_Top_Layer` | 0.901 | 0.0100 | 0.2445 | 0.6489 |
| `SOIL_M_Integrated` | 0.901 | 0.0961 | 0.2829 | 0.6486 |

Both are fractions. The shipped soil-moisture **deficit** indicator (dev#162) uses
`SOIL_M_Top_Layer`, which is correct for what it measures — surface and
agricultural drought live in the top layer.

For **recharge** it is the wrong choice. Recharge is water passing *below* the
root zone, so `SOIL_M_Integrated` — the full soil column — is the physically
relevant variable. Whoever implements the overlay after a crosswalk exists
should use `SOIL_M_Integrated`; this is recorded here so the finding is not lost
between now and then.

This does **not** imply a change to dev#162. Its indicator is a surface-drought
diagnostic, not a recharge signal, and `Top_Layer` is right for it.

## A related observation on surface coverage

Across the entire curated map, only **10 distinct GageIDs** appear as modelled
basins, out of 142 available. The surface crosswalk is far thinner than the
Noah-MP product allows. That is a separate matter from dev#163 — it belongs with R3
(dev#93) / proposal 0009 coverage accounting — but it is the kind of number worth
having written down, since it bounds how much of the product the framework is
currently able to use at all.

## Why deferring is not a loss

The groundwater branch already carries four signals:

1. **DWR SGMA band** (B118 priority) — current sustainability
2. **Observed groundwater-level decline** — Pattern C, escalate-only
3. **InSAR subsidence** — Pattern C, escalate-only
4. **LOCA2 future-recharge proxy** — precipitation change at the SABL
   service-area centroid; the branch's *future* signal

A `SOIL_M` overlay would sit closest to (4), and the two are driven by the same
underlying precipitation forcing — LOCA2 directly for (4), and LOCA2-forced
Noah-MP for `SOIL_M`. The marginal information is real but partly redundant:
soil moisture integrates precipitation against evapotranspiration and so adds a
demand-side term (4) lacks. That is worth having, and not worth a taxonomy
bridge asserted rather than derived.

Per Block 9's posture on null results: reporting that the signal cannot
currently be computed is a better output than computing something adjacent and
labelling it recharge.

## Reproducing these numbers

```bash
# no geometry in the product
python -c "
import xarray as xr
ds = xr.open_dataset('data/interim/noah_mp_basins/LOCA2/TaiESM1/historical/r1i1p1f1/Summarized_Basins.nc')
print(dict(ds.sizes)); print(list(ds.coords))"

# coverage of the co-located workaround
python -c "
import yaml, pathlib
d = yaml.safe_load(pathlib.Path('config/water_supply_sources.yaml').read_text())
u = {k: v for k, v in d.items() if isinstance(v, dict) and 'sources' in v}
gw = [v for v in u.values() if any(s.get('kind') == 'groundwater' for s in v['sources'])]
both = [v for v in gw if any(s.get('modelled') is True for s in v['sources'])]
print(len(u), len(gw), len(both), len(gw) - len(both))"
```

## References

- Issue dev#163 — this overlay
- Issue dev#152 — v0.4 water-supply tracking
- [`../methods/water_supply_drought.md`](../methods/water_supply_drought.md) —
  the groundwater branch, R8
- [`water_supply_drought_methodology_block_9.md`](water_supply_drought_methodology_block_9.md)
  — Q9.6 keeps the groundwater branch strictly parallel to B2
- Proposal 0009 — surface crosswalk and coverage accounting
