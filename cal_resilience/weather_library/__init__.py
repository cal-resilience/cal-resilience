"""California EPW (EnergyPlus Weather) file generation.

cal-resilience's Capability B — Title 24-framed California weather
files generated from Cal-Adapt 5th Assessment WRF dynamical
downscaling using climakitae's TMY (Typical Meteorological Year)
method.

The v0.1 deliverable is **15 EPW files**:

* 5 Title 24 representative-city climate zones (CZ 3 Oakland, CZ 9
  Burbank-Glendale, CZ 12 Sacramento, CZ 13 Fresno, CZ 16 Blue
  Canyon)
* 1 SSP scenario (SSP 3-7.0; the only one Cal-Adapt's WRF catalog
  publishes)
* 2 future horizons (mid_century 2031-2060, end_century 2070-2099)
* + 5 baselines (1961-1990, scenario-independent)

Total: 5 baselines + 5 zones x 1 SSP x 2 horizons = 15 EPWs.

The single-scenario reality is documented in
`docs/methods/tmy_methodology.md`; SSP 3-7.0 is the cal-resilience
framework's default planning scenario and the California state-
agency planning convention.

Public surface
--------------
Three public symbols cover the typical use case:

* :class:`T24ClimateZone` — a Title 24 climate zone descriptor
  (zone id, city, IATA, lat/lon, elevation).
* :data:`T24_ZONES_V0_1` — registry of the five v0.1 zones.
* :class:`WeatherLibraryPipeline` — the orchestrator that produces
  the 15-EPW deliverable end-to-end.

Lower-level building blocks (:class:`TMYGenerator`,
:class:`EPWWriter`) are also exposed for callers that want
finer-grained control.

See also
--------
* ``docs/methods/tmy_methodology.md`` — full methodology and
  WeatherShift comparison (external-methodology-review-ready).
* ``docs/proposals/0003-site-screening-and-weather-files.md`` —
  the Capability A/B split and the hybrid WeatherShift framing.
* ``notebooks/14_tmy_capability_reconnaissance.ipynb`` — the
  reconnaissance notebook used to design this package.
"""

from __future__ import annotations

from cal_resilience.weather_library._types import (
    EPWGenerationRequest,
    EPWGenerationResult,
)
from cal_resilience.weather_library.bridge_tmy import (
    BRIDGE_SCENARIOS,
    WARMING_LEVEL_BY_BRIDGE,
    BridgeTMYGenerator,
    warming_level_for_bridge,
)
from cal_resilience.weather_library.cec_hdd_cdd import (
    CecCityDegreeDays,
    load_cec_hdd_cdd,
    lookup_cec_target,
    lookup_cec_target_strict,
)
from cal_resilience.weather_library.climate_zones import (
    T24_ZONES_V0_1,
    T24ClimateZone,
    cities_for_zone,
    get_city_by_slug,
    get_zone,
    iter_all_cities,
    reference_city,
)
from cal_resilience.weather_library.epw import EPWHeaderRecords, EPWWriter
from cal_resilience.weather_library.pipeline import (
    PipelineFailure,
    PipelineRunReport,
    WeatherLibraryPipeline,
    default_v0_1_requests,
    requests_pending,
)
from cal_resilience.weather_library.t24_cities import (
    T24City,
    cities_by_zone,
    load_ca_t24_cities,
    reference_cities_by_zone,
)
from cal_resilience.weather_library.tmy import (
    DEFAULT_WRF_SIMULATIONS,
    TMYGenerator,
    TMYResult,
    simulation_slug,
)
from cal_resilience.weather_library.tmy3_catalog import (
    TMY3Station,
    haversine_km,
    load_ca_tmy3_stations,
    nearest_tmy3_station,
)
from cal_resilience.weather_library.validators import (
    DEFAULT_DEGREE_DAY_BASE_F,
    DEFAULT_DEGREE_DAY_METHOD,
    DegreeDayMethod,
    EpwFileValidation,
    EpwStructuralResult,
    HddCddResult,
    HddCddValidation,
    compute_hdd_cdd_f,
    validate_epw_file,
    validate_epw_structure,
    validate_hdd_cdd,
    validate_hdd_cdd_for_city,
)

__all__ = [
    "BRIDGE_SCENARIOS",
    "DEFAULT_DEGREE_DAY_BASE_F",
    "DEFAULT_DEGREE_DAY_METHOD",
    "DEFAULT_WRF_SIMULATIONS",
    "T24_ZONES_V0_1",
    "WARMING_LEVEL_BY_BRIDGE",
    "BridgeTMYGenerator",
    "CecCityDegreeDays",
    "DegreeDayMethod",
    "EPWGenerationRequest",
    "EPWGenerationResult",
    "EPWHeaderRecords",
    "EPWWriter",
    "EpwFileValidation",
    "EpwStructuralResult",
    "HddCddResult",
    "HddCddValidation",
    "PipelineFailure",
    "PipelineRunReport",
    "T24City",
    "T24ClimateZone",
    "TMY3Station",
    "TMYGenerator",
    "TMYResult",
    "WeatherLibraryPipeline",
    "cities_by_zone",
    "cities_for_zone",
    "compute_hdd_cdd_f",
    "default_v0_1_requests",
    "get_city_by_slug",
    "get_zone",
    "haversine_km",
    "iter_all_cities",
    "load_ca_t24_cities",
    "load_ca_tmy3_stations",
    "load_cec_hdd_cdd",
    "lookup_cec_target",
    "lookup_cec_target_strict",
    "nearest_tmy3_station",
    "reference_cities_by_zone",
    "reference_city",
    "requests_pending",
    "simulation_slug",
    "validate_epw_file",
    "validate_epw_structure",
    "validate_hdd_cdd",
    "validate_hdd_cdd_for_city",
    "warming_level_for_bridge",
]
