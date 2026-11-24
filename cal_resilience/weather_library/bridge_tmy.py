"""Bridge-scenario TMY generator using climakitae's ``warming_level``.

Per proposal 0003 v2 Decision 8, bridge-scenario EPWs (SSP2-4.5 and
SSP5-8.5) are produced with the same climakitae ``TMY`` class as the
primary SSP3-7.0 path, but parameterised on a warming level rather
than an explicit scenario identifier.

climakitae's TMY class accepts ``warming_level`` (degrees Celsius from
pre-industrial 1850-1900) as a scenario-agnostic alternative to
``(start_year, end_year)``. The class reuses the same WRF dynamical-
downscaling output and the same TMY3 weighted-month algorithm under
the hood, so no novel daily-to-hourly disaggregation code is required
for v0.1.x.

Mid-century warming-level mapping (IPCC AR6 WGI Table 4.5 / SPM.6
multi-model mean of ``tas`` anomaly vs 1850-1900):

* SSP2-4.5 mid-century -> 1.7 C
* SSP5-8.5 mid-century -> 2.1 C

The output ``TMYResult`` matches the schema produced by
:class:`cal_resilience.weather_library.tmy.TMYGenerator` so the
downstream EPW writer is unchanged.

This module deliberately mirrors ``tmy.py`` rather than subclassing
``TMYGenerator``: the two generators share a result type but their
internal call surfaces against climakitae differ (warming level vs.
year-range), and subclassing would obscure the differing parameter
contract.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cal_resilience.weather_library.tmy import TMYResult

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)


# Bridge scenarios the warming_level path can produce. SSP3-7.0 is
# the primary path and uses TMYGenerator (year-range parameterised);
# baseline (None) is also primary. Anything else is a bridge.
BRIDGE_SCENARIOS: frozenset[str] = frozenset({"ssp2-4.5", "ssp5-8.5"})


# (scenario, horizon_label) -> warming level in degrees C above
# 1850-1900 pre-industrial reference. Source: IPCC AR6 WGI Table 4.5
# / SPM.6 multi-model mean of `tas` anomaly. Mid-century-only for
# v0.1.x per proposal 0003 v2 Decision 5.
WARMING_LEVEL_BY_BRIDGE: dict[tuple[str, str], float] = {
    ("ssp2-4.5", "mid_century"): 1.7,
    ("ssp5-8.5", "mid_century"): 2.1,
}


def warming_level_for_bridge(scenario: str, horizon_label: str) -> float:
    """Look up the IPCC AR6 warming level for a bridge (scenario, horizon).

    Raises
    ------
    KeyError
        If ``(scenario, horizon_label)`` is not in
        :data:`WARMING_LEVEL_BY_BRIDGE`. The v0.1.x manifest only
        covers mid-century bridges; end-century / late-century
        bridges would need an additional row here plus a Decision 8
        amendment in proposal 0003 v2.
    """
    try:
        return WARMING_LEVEL_BY_BRIDGE[(scenario, horizon_label)]
    except KeyError as e:
        raise KeyError(
            f"no warming_level mapped for bridge "
            f"(scenario={scenario!r}, horizon_label={horizon_label!r}); "
            f"v0.1.x only covers mid-century SSP2-4.5 and SSP5-8.5. "
            f"Extend WARMING_LEVEL_BY_BRIDGE with the IPCC AR6 value "
            f"and update proposal 0003 v2 Decision 8."
        ) from e


class BridgeTMYGenerator:
    """Run climakitae's TMY in warming_level mode for bridge scenarios.

    Mirrors :class:`cal_resilience.weather_library.tmy.TMYGenerator` so
    the pipeline can pick one or the other purely by inspecting the
    request scenario. The bridge generator only handles SSP2-4.5 and
    SSP5-8.5; baseline and SSP3-7.0 stay on the year-range path.

    Parameters
    ----------
    verbose
        Pass-through to climakitae's ``TMY(verbose=...)``. Default
        False; flip to True when debugging a specific bridge run.
    """

    def __init__(self, verbose: bool = False) -> None:
        self.verbose = verbose

    def generate(
        self,
        latitude: float,
        longitude: float,
        scenario: str,
        horizon_label: str,
        ensemble_aggregation: str = "median",
    ) -> TMYResult:
        """Generate a bridge TMY at the warming level that matches
        the requested SSP scenario + horizon.

        Parameters
        ----------
        latitude, longitude
            Coordinates of the representative weather station (use
            the same snapped TMY3 station coords as the primary
            path).
        scenario
            Bridge scenario id; one of ``"ssp2-4.5"`` or
            ``"ssp5-8.5"`` per :data:`BRIDGE_SCENARIOS`.
        horizon_label
            Horizon label; v0.1.x supports ``"mid_century"`` only.
        ensemble_aggregation
            Aggregation method for the per-simulation TMYs. Defaults
            to ``"median"`` (v0.1 convention). Plumbed through to
            :func:`tmy.TMYGenerator._aggregate`.

        Returns
        -------
        TMYResult
            Same shape as the primary path so the downstream EPW
            writer is unchanged. ``simulations_used`` tags carry
            climakitae's WRF simulation ids (the warming_level path
            uses the same WRF model ensemble as the primary path).
        """
        if scenario not in BRIDGE_SCENARIOS:
            raise ValueError(
                f"BridgeTMYGenerator received non-bridge scenario "
                f"{scenario!r}; supported: {sorted(BRIDGE_SCENARIOS)}"
            )
        if ensemble_aggregation not in {"median", "mean"}:
            raise ValueError(
                f"unsupported ensemble_aggregation {ensemble_aggregation!r}; "
                f"v0.1 supports 'median' or 'mean'"
            )
        warming_level = warming_level_for_bridge(scenario, horizon_label)
        tmy = self._build_tmy(latitude, longitude, warming_level)
        log.info(
            "Bridge TMY generation: lat=%.4f lon=%.4f scenario=%s "
            "horizon=%s warming_level=%.1f C",
            latitude,
            longitude,
            scenario,
            horizon_label,
            warming_level,
        )
        tmy.generate_tmy()
        per_simulation = dict(tmy.tmy_data_to_export)
        if not per_simulation:
            raise RuntimeError(
                f"climakitae TMY produced no per-simulation data for "
                f"lat={latitude} lon={longitude} scenario={scenario} "
                f"horizon={horizon_label} warming_level={warming_level} C; "
                f"check the WRF catalog warming-level coverage."
            )
        # Reuse the primary path's aggregation logic so per-simulation
        # row-count quirks (climakitae's smooth_month_transition_hours
        # producing 8759/8760/8783 rows) are handled identically across
        # primary and bridge outputs.
        from cal_resilience.weather_library.tmy import TMYGenerator

        aggregated = TMYGenerator._aggregate(per_simulation, method=ensemble_aggregation)
        return TMYResult(
            aggregated=aggregated,
            per_simulation=per_simulation,
            simulations_used=tuple(per_simulation.keys()),
            aggregation_method=ensemble_aggregation,
        )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _build_tmy(
        self,
        latitude: float,
        longitude: float,
        warming_level: float,
    ):  # -> climakitae TMY  (lazy-imported to avoid hard dep at module load)
        from climakitae.explore.typical_meteorological_year import TMY

        from cal_resilience.weather_library.tmy import (
            _ensure_climakitae_earth_relative_winds,
            _ensure_climakitae_exact_simulation_match,
            _ensure_climakitae_standard_time_patch,
            _ensure_climakitae_time_dedup_patch,
        )

        # Repair climakitae's deterministic duplicate-timestamp failures and
        # keep local standard time (no DST) on the warming-level bridge path
        # too (both patches are global + idempotent; applied here so a
        # bridge-first run is covered even if no regular TMY ran earlier in
        # the process).
        _ensure_climakitae_time_dedup_patch()
        _ensure_climakitae_standard_time_patch()
        _ensure_climakitae_earth_relative_winds()
        _ensure_climakitae_exact_simulation_match()

        return TMY(
            warming_level=warming_level,
            latitude=latitude,
            longitude=longitude,
            verbose=self.verbose,
        )


__all__ = [
    "BRIDGE_SCENARIOS",
    "WARMING_LEVEL_BY_BRIDGE",
    "BridgeTMYGenerator",
    "warming_level_for_bridge",
]
