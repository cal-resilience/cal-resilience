"""In-memory cache of loaded :class:`FacilityDetail` records.

The :class:`Tier2Registry` wraps a :class:`Tier2Storage` and caches
read results so a single pipeline run doesn't re-parse YAML for
the same ``bldg_id`` repeatedly. Storage is the source of truth;
this is just a read cache.
"""

from __future__ import annotations

import logging

from cal_resilience.portfolio.schema import Facility
from cal_resilience.tier2.models import FacilityDetail
from cal_resilience.tier2.storage import Tier2Storage

log = logging.getLogger(__name__)


class Tier2Registry:
    """Read cache for ``Tier2Storage``.

    Parameters
    ----------
    storage
        The underlying storage. Tests typically construct a
        ``Tier2Storage(base_dir=tmp_path)`` and pass it here.
    """

    def __init__(self, storage: Tier2Storage) -> None:
        self.storage = storage
        self._cache: dict[str, FacilityDetail | None] = {}

    def get(self, bldg_id: str) -> FacilityDetail | None:
        """Return the Tier 2 record for the bldg_id, or ``None``.

        Subsequent calls with the same ``bldg_id`` return the cached
        record without re-reading the YAML.
        """
        if bldg_id not in self._cache:
            self._cache[bldg_id] = self.storage.load(bldg_id)
        return self._cache[bldg_id]

    def hydrate_facility(self, facility: Facility) -> tuple[Facility, FacilityDetail | None]:
        """Pair a Facility with its Tier 2 record (or ``None``).

        Returned tuple is suitable for hazard scoring code that
        needs both Tier 1 and Tier 2 data side by side. The Facility
        itself is returned unchanged; only the Tier 2 record is
        looked up.
        """
        return facility, self.get(facility.bldg_id)

    def invalidate(self, bldg_id: str | None = None) -> None:
        """Clear the cache for a single bldg_id, or for all entries.

        Used when YAML files have been edited mid-run; the next
        ``get()`` re-reads.
        """
        if bldg_id is None:
            self._cache.clear()
        else:
            self._cache.pop(bldg_id, None)
