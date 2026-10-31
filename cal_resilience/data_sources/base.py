"""Abstract base class for external data sources.

A :class:`DataSource` is the adapter between the rest of the pipeline and any
external provider of climate, hazard, or geospatial data. Hazard modules never
talk to climakitae, FEMA, CAL FIRE, or any shapefile directly — they go
through a ``DataSource`` subclass, which means:

* Replacing a provider (e.g. 5th Assessment → 6th Assessment) touches one file.
* Every output cell can cite its provenance because :meth:`describe` returns
  the same structured metadata regardless of which subclass was used.
* Offline or mocked tests can substitute a drop-in replacement without
  monkey-patching the hazards.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class DataSource(ABC):
    """Abstract interface every external data source must implement.

    Subclasses must set the class attributes :attr:`name` and
    :attr:`source_metadata_key` and must implement :meth:`is_available` and
    :meth:`describe`.

    Attributes
    ----------
    name
        Stable snake_case identifier used when registering and looking up
        the source, e.g. ``"cal_adapt"``.
    source_metadata_key
        Key into ``config/sources.yaml`` (``SourcesConfig.sources``) so
        :meth:`describe` can quote the canonical citation alongside any
        runtime-specific metadata.
    """

    name: str = ""
    source_metadata_key: str = ""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the source can currently be queried.

        Implementations should use this to short-circuit obvious failures
        (no network, missing auth, missing cache file) without raising — the
        pipeline uses it to skip hazards whose required sources are offline.
        """

    def is_offline_ready(self) -> bool:
        """Return True if the source can answer WITHOUT a network call.

        Distinct from :meth:`is_available`, which is True whenever the source
        can be queried *at all* — including live/S3 fallbacks. A cache-backed
        adapter overrides this to report whether its offline artifact is
        actually built, so the pipeline can keep a default (material-set) run
        fast and offline: a hazard whose required sources are not
        offline-ready is skipped rather than made to attempt slow live calls
        per facility. The default assumes readiness (sources with no cache
        concept, e.g. purely static or in-memory lookups, are always ready)."""
        return self.is_available()

    @abstractmethod
    def describe(self) -> dict:
        """Return a serialisable metadata dict for output provenance.

        The return value is embedded verbatim into every
        :class:`cal_resilience.hazards.base.IndicatorResult` produced from
        this source, so keep it small, stable, and free of PII. Typical keys
        include ``source_metadata_key``, ``vintage``, ``downscaling_method``,
        and ``url``.
        """
