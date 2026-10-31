# Moved

This proposal has been superseded by
[`0003-future-weather-library-and-site-screening.md`](0003-future-weather-library-and-site-screening.md)
(v2, 2026-05-08).

The v2 reorientation:

- Frames the v0.1.x weather-file work as a published California Future
  Weather Library on Title 24 climate zones (was: per-facility EPW
  orchestration)
- Module renamed from `weather_files` to `weather_library` (planned
  during v0.1.2 implementation)
- Capability A polygon-aware site screening shifts from v0.2 to v0.4
  (the v0.1.5 site selection prototype handles the practical case in
  the meantime)
- Capability A/B definitions swap from prior usage: in v2,
  Capability A = polygon-aware site screening (v0.4); Capability B =
  California Future Weather Library (v0.1.x). The point-based
  site-screening case is handled by the v0.1.5 site selection
  prototype.

See the v2 proposal for the substantive change rationale and
"Differences from v1" section.
