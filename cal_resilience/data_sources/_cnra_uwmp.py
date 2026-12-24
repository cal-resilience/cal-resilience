"""CNRA Urban Water Management Plan (UWMP) supply-table adapter.

Sub-sprint A2 of proposal 0008 (#109). Disambiguates the eAR ``purchased``
fraction (#93/#108) — which can be a genuinely unmodellable *import*
(Colorado River / State Water Project / CVP, typically via MWD) or a
*modellable intra-utility wholesale transfer* (e.g. SFPUC retail receiving Hetch
Hetchy from the SFPUC regional system) — using DWR's structured UWMP export
tables on the CNRA open-data CKAN.

Two DataStore-active tables (verified 2026-07-25):

- **Table 2-1 Retail: Public Water Systems** — the ``PUBLIC_WATER_SYSTEM_NUMBER``
  (PWSID) ↔ ``ORG_ID`` join (UWMP tables key on ORG_ID, everything else keys on
  PWSID).
- **Table 6-8 Retail: Water Supplies - Actual** — per-supplier supply rows:
  ``WATER_SUPPLY`` category (Groundwater / Surface water / *Purchased or Imported
  Water* / Recycled / …), ``ADDITIONAL_WATER_SUPPLY_DETAIL`` (the specific
  seller/source name), ``ACTUAL_VOLUME_AF``.

The ``Purchased or Imported Water`` rows are classified by their detail string:
import keywords (CVP, SWP / "Article 21", Colorado, Metropolitan/MWD,
desalination) → an unmodellable import; anything else is a **wholesale** seller
whose ultimate basin still needs resolution (a curated seller→basin map, the R3
data-assembly task). The classifier is a *starter* — the wholesale→basin
resolution is deliberately left to human review (see the module's
``IMPORT_KEYWORDS`` + the A5 mapping work).
"""

from __future__ import annotations

import json
import logging
import urllib.request
from dataclasses import dataclass, field
from typing import ClassVar
from urllib.parse import urlencode

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

CKAN_DATASTORE_URL = "https://data.cnra.ca.gov/api/3/action/datastore_search"

# DataStore resources (CNRA UWMP export; verified 2026-07-25).
TABLE_2_1_RETAIL = "a5f8e815-fe51-4ada-a295-96eefbd0e20d"  # PWSID <-> ORG_ID
TABLE_6_8_RETAIL = "c38733fd-df9a-4aa9-8c33-d4c4a2f34758"  # supplies actual (retail)

# WATER_SUPPLY category (UWMP) -> our normalized category.
_CATEGORY_MAP: dict[str, str] = {
    "Groundwater": "groundwater",
    "Surface water": "surface_water",
    "Purchased or Imported  Water": "purchased",  # NB: UWMP uses a double space
    "Purchased or Imported Water": "purchased",
    "Recycled Water": "recycled",
    "Desalinated Water": "desalinated",
    "Supply from Storage": "storage",
    "Transfers": "transfer",
    "Exchanges": "exchange",
}

# Substrings (case-insensitive) in ADDITIONAL_WATER_SUPPLY_DETAIL that mark a
# purchased row as a genuinely unmodellable IMPORT (Colorado / SWP / CVP, usually
# wholesaled through MWD). Anything else is treated as a wholesale seller whose
# basin needs curated resolution. Starter list — extend under A5 review.
IMPORT_KEYWORDS: tuple[str, ...] = (
    "cvp",
    "central valley project",
    "swp",
    "state water project",
    # SWP written other ways in UWMP 2020 details (Vacaville "State Project Water",
    # Santa Barbara "Table A Allocation" = an SWP contract allocation).
    "state project water",
    "table a allocation",
    "article 21",
    "colorado",
    "metropolitan",
    "mwd",
    "imported",
    "desalinat",
    # MWD member agencies / SWP contractors that resell imported (Colorado + SWP)
    # water cal-resilience cannot model — reclassified from unresolved-wholesale to
    # import (proposal 0009 Phase 0; surfaced by the 2026-07 statewide sweep).
    "san diego county water authority",
    "municipal water district of orange county",
    "mwdoc",
    "three valleys",
    "antelope valley-east kern",
    "avek",
    "central basin municipal water district",
    "calleguas",
    "sdcwa",  # San Diego County Water Authority abbreviation ("From SDCWA ...")
    # More resellers of imported water, as UWMP 2020 Table 6-8 writes them
    # (water-mapping backlog, December 2026). Each matched only resale rows in
    # the statewide table. Not added: "USBR" (Reclamation also runs local
    # projects such as Cachuma, so it does not always mean CVP).
    "west basin",  # West Basin MWD, an MWD member agency
    "western municipal water district",  # MWD member agency
    "ieua",  # Inland Empire Utilities Agency, MWD member agency
    "inland empire utilities",
    "water facilities authority",  # treats MWD water for its members
    "water facility authority",
    "wfa",
    "zone 7",  # Zone 7 Water Agency, mostly SWP (South Bay Aqueduct)
    "imperial irrigation",  # IID, Colorado River via the All-American Canal
    "iid water",
    "kcwa",  # Kern County Water Agency, SWP contractor
    "kern county water agency",
    "sgpwa",  # San Gorgonio Pass Water Agency, SWP contractor
    "san gorgonio pass",
    "ccwa",  # Central Coast Water Authority, SWP
    "central coast water authority",
    "mojave water agency",  # SWP contractor; its recharge water is SWP
    "from mwa",
    "contra costa water district",  # CVP Delta diversions
    "ccwd",
)


@dataclass(frozen=True)
class UwmpSource:
    """One UWMP Table 6-8 supply row, normalized + classified."""

    category: str  # groundwater | surface_water | purchased | recycled | ...
    detail: str | None  # ADDITIONAL_WATER_SUPPLY_DETAIL (seller/source name)
    volume_af: float
    classification: str  # import | wholesale | surface | groundwater | recycled | other
    modelled: bool  # whether cal-resilience can model this source today


@dataclass(frozen=True)
class UwmpSupplyMix:
    """A PWSID's UWMP supply composition, with the purchased fraction resolved."""

    pwsid: str
    org_id: str
    utility_name: str | None
    sources: tuple[UwmpSource, ...] = field(default_factory=tuple)

    @property
    def total_af(self) -> float:
        return float(sum(s.volume_af for s in self.sources))

    def _fraction(self, predicate) -> float:
        total = self.total_af
        if total <= 0:
            return 0.0
        return float(sum(s.volume_af for s in self.sources if predicate(s)) / total)

    @property
    def import_fraction(self) -> float:
        """Fraction of supply that is unmodellable import (Colorado/SWP/CVP)."""
        return self._fraction(lambda s: s.classification == "import")

    @property
    def wholesale_fraction(self) -> float:
        """Purchased-from-a-named-seller fraction (basin resolution pending)."""
        return self._fraction(lambda s: s.classification == "wholesale")

    @property
    def wholesale_sellers(self) -> tuple[str, ...]:
        return tuple(
            sorted({s.detail for s in self.sources if s.classification == "wholesale" and s.detail})
        )

    @property
    def import_sources(self) -> tuple[str, ...]:
        return tuple(
            sorted({s.detail for s in self.sources if s.classification == "import" and s.detail})
        )


@register("cnra_uwmp")
class CnraUwmpSource(DataSource):
    """CNRA UWMP supply-table lookup — disambiguates the eAR purchased fraction."""

    name: ClassVar[str] = "cnra_uwmp"
    source_metadata_key: ClassVar[str] = "cnra_uwmp"

    def __init__(self, *, allow_live_query: bool = True, timeout: int = 60) -> None:
        self._allow_live = allow_live_query
        self._timeout = timeout
        self._org_by_pwsid: dict[str, str] | None = None

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        return self._allow_live

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "provider": "California DWR Urban Water Management Plans (CNRA open data)",
            "tables": {"pwsid_join": "2-1 Retail", "supplies": "6-8 Retail"},
        }

    # ------------------------------------------------------------------ #
    # Supply-mix API
    # ------------------------------------------------------------------ #
    def org_id_for(self, pwsid: str) -> str | None:
        """Map a PWSID to its UWMP ORG_ID via Table 2-1 (cached)."""
        if self._org_by_pwsid is None:
            self._org_by_pwsid = self._load_pwsid_org_map()
        return self._org_by_pwsid.get(pwsid)

    def supply_mix(self, pwsid: str) -> UwmpSupplyMix | None:
        """Return the UWMP supply composition for ``pwsid`` (retail Table 6-8),
        with purchased rows classified import vs wholesale. ``None`` if the PWSID
        is not in Table 2-1 or reports no supplies."""
        org_id = self.org_id_for(pwsid)
        if org_id is None:
            return None
        rows = self._records(TABLE_6_8_RETAIL, {"ORG_ID": org_id})
        if not rows:
            return None
        utility_name = rows[0].get("WATER_SUPPLIER_NAME")
        sources: list[UwmpSource] = []
        for row in rows:
            category = _CATEGORY_MAP.get(str(row.get("WATER_SUPPLY", "")).strip(), "other")
            detail = _clean(row.get("ADDITIONAL_WATER_SUPPLY_DETAIL"))
            volume = _to_float(row.get("ACTUAL_VOLUME_AF"))
            if volume <= 0:
                continue
            classification, modelled = _classify(category, detail)
            sources.append(
                UwmpSource(
                    category=category,
                    detail=detail,
                    volume_af=volume,
                    classification=classification,
                    modelled=modelled,
                )
            )
        if not sources:
            return None
        return UwmpSupplyMix(
            pwsid=pwsid, org_id=str(org_id), utility_name=utility_name, sources=tuple(sources)
        )

    # ------------------------------------------------------------------ #
    # Fetch (overridable for tests)
    # ------------------------------------------------------------------ #
    def _load_pwsid_org_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for row in self._records(TABLE_2_1_RETAIL, {}):
            pwsid = _clean(row.get("PUBLIC_WATER_SYSTEM_NUMBER"))
            org = row.get("ORG_ID")
            if pwsid and org is not None:
                out[pwsid] = str(org)
        return out

    def _records(self, resource_id: str, filters: dict) -> list[dict]:
        if not self._allow_live:
            raise RuntimeError(
                "CnraUwmpSource live query is disabled; inject records via a "
                "subclass/stub for offline use"
            )
        params: dict = {"resource_id": resource_id, "limit": 5000}
        if filters:
            params["filters"] = json.dumps(filters)
        url = f"{CKAN_DATASTORE_URL}?{urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as fh:
                payload = json.load(fh)
        except OSError as exc:
            raise RuntimeError(f"CNRA UWMP query failed ({resource_id}): {exc}") from exc
        if not payload.get("success", False):
            raise RuntimeError(f"CNRA UWMP query unsuccessful: {payload.get('error')}")
        return payload.get("result", {}).get("records", [])


def _classify(category: str, detail: str | None) -> tuple[str, bool]:
    """Return (classification, modelled) for a normalized supply row.

    Surface/groundwater are attributed directly. A ``purchased`` row is an
    unmodellable **import** if its detail matches an import keyword, else a
    **wholesale** transfer whose basin needs curated resolution (not modelled
    here). Recycled/desalinated/etc. are local, not modelled.
    """
    if category == "surface_water":
        return "surface", True
    if category == "groundwater":
        return "groundwater", False  # v0.4 SGMA branch (R8)
    if category == "purchased":
        text = (detail or "").lower()
        if any(k in text for k in IMPORT_KEYWORDS):
            return "import", False
        return "wholesale", False  # basin resolution pending (A5 curated map)
    return "other", False


def _classify_purchased_detail(detail: str | None) -> str:
    """Public helper: 'import' vs 'wholesale' for a purchased detail string."""
    return _classify("purchased", detail)[0]


def _clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_float(value: object) -> float:
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
