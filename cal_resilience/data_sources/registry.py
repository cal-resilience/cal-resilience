"""A minimal registry for :class:`DataSource` subclasses.

Sources register themselves at import time using :func:`register`; hazards
look them up by stable string key via :func:`get_source`. The registry keeps
*classes* rather than instances, and returns a memoised instance per key so
network/IO-heavy sources are initialised lazily and shared across hazards in
a single run.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from cal_resilience.data_sources.base import DataSource

_REGISTRY: dict[str, type[DataSource]] = {}
_INSTANCES: dict[str, DataSource] = {}

T = TypeVar("T", bound=DataSource)


def register(name: str) -> Callable[[type[T]], type[T]]:
    """Class decorator that registers a :class:`DataSource` subclass.

    The ``name`` is the key callers use at :func:`get_source` time. It must
    be unique; attempting to register the same name twice is a programming
    error and raises :class:`ValueError`.
    """

    def decorator(cls: type[T]) -> type[T]:
        if name in _REGISTRY:
            raise ValueError(f"data source {name!r} is already registered")
        if not issubclass(cls, DataSource):
            raise TypeError(f"{cls.__name__} must subclass DataSource")
        cls.name = name
        _REGISTRY[name] = cls
        return cls

    return decorator


def ensure_module_registered(module: object) -> None:
    """Idempotently register the :class:`DataSource` subclasses in ``module``.

    :func:`register` runs as a class-definition side-effect, which Python
    executes only on a module's *first* import — ``sys.modules`` caches the
    module thereafter, so re-importing it is a no-op. If the registry was
    cleared in between (tests do this via :func:`clear`), the decorator never
    fires again and the source would stay missing, so every later
    ``get_source`` raises for the rest of the process. This walks ``module``
    for the source classes it defines and re-adds any whose name is absent,
    making :func:`cal_resilience.data_sources.load_builtin_data_sources` safe
    to call repeatedly. Already-present names are left untouched.

    Mirrors ``hazards.registry.ensure_module_registered``. Unlike a hazard
    module, a data-source module may define more than one source, so this
    re-adds all of them rather than stopping at the first.
    """
    for obj in vars(module).values():
        if (
            isinstance(obj, type)
            and issubclass(obj, DataSource)
            and obj.__module__ == getattr(module, "__name__", None)
        ):
            name = getattr(obj, "name", "")
            if name:
                _REGISTRY.setdefault(name, obj)


def get_source(name: str, **kwargs: object) -> DataSource:
    """Return the (memoised) instance of the registered source ``name``.

    Parameters
    ----------
    name
        Registry key.
    **kwargs
        Passed through to the source's constructor on first instantiation
        only. Subsequent calls for the same name ignore kwargs and return
        the cached instance. Callers that need a fresh instance should use
        the class directly via :func:`get_class`.
    """
    if name not in _INSTANCES:
        if name not in _REGISTRY:
            raise KeyError(f"no data source registered as {name!r}. " f"Known: {sorted(_REGISTRY)}")
        _INSTANCES[name] = _REGISTRY[name](**kwargs)  # type: ignore[call-arg]
    return _INSTANCES[name]


def get_class(name: str) -> type[DataSource]:
    """Return the registered class without instantiating it."""
    if name not in _REGISTRY:
        raise KeyError(f"no data source registered as {name!r}")
    return _REGISTRY[name]


def list_sources() -> list[str]:
    """Return the names of all registered sources."""
    return sorted(_REGISTRY)


def clear() -> None:
    """Empty the registry and instance cache. Only useful for tests."""
    _REGISTRY.clear()
    _INSTANCES.clear()
