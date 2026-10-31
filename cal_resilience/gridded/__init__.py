"""Gridded LOCA2-Hybrid data for the statewide tract surface (proposal 0012).

- :mod:`.runs`: which stores to read. The facility path's run selection,
  applied to catalog labels before any data is read.
- :mod:`.store`: the local land-cell store, ``data[run, time, cell]`` per
  variable and experiment.
- :mod:`.gather`: reads each selected store's California cells into the store,
  resumable per run.
- :mod:`.cache_store`: builds a store from the facility per-cell cache (local
  development) and serves it back through the facility fetch interface (the
  parity harness).
"""
