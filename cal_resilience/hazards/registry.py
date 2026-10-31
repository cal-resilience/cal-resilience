"""Registry for :class:`HazardAssessor` subclasses.

Mirrors the data-source registry pattern: hazards register themselves at
import time via :func:`register`, and the pipeline enumerates them via
:func:`all` or constructs them on demand via :func:`get`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from cal_resilience.config import AppConfig
from cal_resilience.hazards.base import HazardAssessor

_REGISTRY: dict[str, type[HazardAssessor]] = {}

T = TypeVar("T", bound=HazardAssessor)


def register(hazard_id: str) -> Callable[[type[T]], type[T]]:
    """Class decorator that registers a hazard assessor under ``hazard_id``."""

    def decorator(cls: type[T]) -> type[T]:
        if hazard_id in _REGISTRY:
            raise ValueError(f"hazard {hazard_id!r} is already registered")
        if not issubclass(cls, HazardAssessor):
            raise TypeError(f"{cls.__name__} must subclass HazardAssessor")
        cls.hazard_id = hazard_id
        _REGISTRY[hazard_id] = cls
        return cls

    return decorator


def ensure_module_registered(module: object) -> None:
    """Idempotently register the ``HazardAssessor`` defined in ``module``.

    :func:`register` runs as a class-definition side-effect, which Python
    executes only on a module's *first* import — ``sys.modules`` caches the
    module thereafter, so re-importing it is a no-op. If the registry was
    cleared in between (tests do this via :func:`clear`), the decorator never
    fires again and the hazard would stay missing. This walks ``module`` for
    the assessor subclass it defines and re-adds it when its id is absent,
    making :func:`cal_resilience.hazards.load_builtin_hazards` safe to call
    repeatedly. Already-present ids are left untouched.
    """
    for obj in vars(module).values():
        if (
            isinstance(obj, type)
            and issubclass(obj, HazardAssessor)
            and obj.__module__ == getattr(module, "__name__", None)
        ):
            hazard_id = getattr(obj, "hazard_id", "")
            if hazard_id:
                _REGISTRY.setdefault(hazard_id, obj)


def get(hazard_id: str, config: AppConfig) -> HazardAssessor:
    """Instantiate the registered hazard assessor for ``hazard_id``."""
    if hazard_id not in _REGISTRY:
        raise KeyError(f"no hazard registered as {hazard_id!r}. Known: {sorted(_REGISTRY)}")
    return _REGISTRY[hazard_id](config)


def get_class(hazard_id: str) -> type[HazardAssessor]:
    """Return the registered class without instantiating it."""
    if hazard_id not in _REGISTRY:
        raise KeyError(f"no hazard registered as {hazard_id!r}")
    return _REGISTRY[hazard_id]


def all() -> list[str]:
    """Return the hazard_ids of every registered assessor."""
    return sorted(_REGISTRY)


def clear() -> None:
    """Empty the registry. Only useful for tests."""
    _REGISTRY.clear()
