"""LEED v5 hazard plugin modules.

Calling :func:`load_builtin_hazards` imports every bundled hazard module
so the pipeline can enumerate them via
:func:`cal_resilience.hazards.registry.all`.
"""

from __future__ import annotations

from cal_resilience.hazards import registry
from cal_resilience.hazards.base import (
    HazardAssessor,
    HazardResult,
    IndicatorResult,
    ScoreLevel,
)


def load_builtin_hazards() -> None:
    """Import every bundled hazard module to trigger registry side-effects.

    Imports are done lazily (inside the function) so tests can exercise the
    base classes without pulling in optional dependencies used by concrete
    hazards. Missing stub modules are silently skipped to keep partial
    installations usable during iterative development.

    Re-entrant: the ``@register`` side-effect only fires on a module's first
    import (``sys.modules`` caches it), so after a :func:`registry.clear` a
    plain re-import would leave the registry empty. Each imported module is
    passed through :func:`registry.ensure_module_registered`, which re-adds
    its assessor when the id is missing — so calling this repeatedly (e.g. a
    fresh ``Pipeline`` after a test cleared the registry) always yields a
    fully populated registry.
    """
    import importlib

    from cal_resilience.hazards import registry

    modules = [
        "cal_resilience.hazards.extreme_heat",
        "cal_resilience.hazards.extreme_cold",
        "cal_resilience.hazards.drought",
        "cal_resilience.hazards.flooding",
        "cal_resilience.hazards.wildfire",
        "cal_resilience.hazards.wildfire_smoke",
        "cal_resilience.hazards.landslides",
        "cal_resilience.hazards.sea_level_rise",
        "cal_resilience.hazards.tsunami",
        "cal_resilience.hazards.earthquake",
        "cal_resilience.hazards.high_wind",
        "cal_resilience.hazards.water_supply",
    ]
    for name in modules:
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        registry.ensure_module_registered(module)


__all__ = [
    "HazardAssessor",
    "HazardResult",
    "IndicatorResult",
    "ScoreLevel",
    "load_builtin_hazards",
    "registry",
]
