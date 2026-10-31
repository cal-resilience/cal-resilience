"""External data source adapters (Cal-Adapt, CAL FIRE, FEMA, USGS, OPC, …)."""

from __future__ import annotations

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import (
    get_class,
    get_source,
    list_sources,
    register,
)


def load_builtin_data_sources() -> None:
    """Import every bundled data-source module to trigger registry side-effects.

    Hazard plugins look up data sources by name via :func:`get_source`; the
    concrete :class:`DataSource` subclasses register themselves at import
    time. Without this hook the registry stays empty in scripts that do not
    import data-source modules directly.

    Re-entrant: the ``@register`` side-effect only fires on a module's first
    import (``sys.modules`` caches it), so after a :func:`registry.clear` a
    plain re-import would leave the registry empty — and because
    ``Pipeline.assess_portfolio`` builds assessors under
    ``contextlib.suppress(KeyError)``, the resulting ``get_source`` failures
    surface as silent per-hazard "not registered" entries rather than an
    error. Each imported module is therefore passed through
    :func:`registry.ensure_module_registered`, which re-adds its sources when
    their names are missing, so calling this repeatedly always yields a fully
    populated registry.
    """
    import importlib

    from cal_resilience.data_sources import registry

    modules = [
        "cal_resilience.data_sources.cal_adapt",
        "cal_resilience.data_sources._nasa_power",
        "cal_resilience.data_sources.calfire_fhsz",
        "cal_resilience.data_sources.fema_nfhl",
        "cal_resilience.data_sources.opc_slr",
        "cal_resilience.data_sources.cgs_tsunami",
        "cal_resilience.data_sources.tidal_connectivity",
        "cal_resilience.data_sources.cgs_landslide",
        "cal_resilience.data_sources.usgs_nshm",
        "cal_resilience.data_sources._noah_mp_basins",
        "cal_resilience.data_sources._swrcb_sabl",
        "cal_resilience.data_sources._dwr_small_systems",
        "cal_resilience.data_sources._swrcb_ear",
        "cal_resilience.data_sources._cnra_uwmp",
        "cal_resilience.data_sources._usgs_nldi",
        "cal_resilience.data_sources._dwr_sgma",
        "cal_resilience.data_sources._cdec",
        "cal_resilience.data_sources._usbr_rise",
    ]
    for name in modules:
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        registry.ensure_module_registered(module)


__all__ = [
    "DataSource",
    "get_class",
    "get_source",
    "list_sources",
    "load_builtin_data_sources",
    "register",
]
