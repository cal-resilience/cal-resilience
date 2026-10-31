"""Area-based assessment: the statewide census-tract surface (proposal 0012).

The facility pipeline assesses points. This package assesses areas, starting
with California 2020 census tracts. The rules are in
``docs/methods/tract_surface.md``; code that departs from them is a memo
question, not a silent change.

Modules:

* :mod:`~cal_resilience.areas.grid`: LOCA2 1/32-degree cells as polygons,
  indexed exactly as :func:`cal_resilience.data_sources.cal_adapt.snap_to_loca2_cell`.
* :mod:`~cal_resilience.areas.census`: the 2020 tract and block layers.
* :mod:`~cal_resilience.areas.weights`: block x cell and tract x cell weights,
  population-weighted (primary) and land-area-weighted.
"""
