"""SWRCB electronic Annual Report (eAR) production-by-source adapter.

The SWRCB electronic Annual Report publishes, per public water system (PWSID)
and month, the volume of water **produced by source** — Groundwater (wells),
Surface Water, Purchased/received from another PWS, Recycled, and Sold. It is the
structured, CC-BY cross-check for the allocation ``share``s in
``config/water_supply_sources.yaml`` (issue R3, #93), which under the
expected-impact "B2" rule are load-bearing weights on total supply.

**Important interpretation caveat (why this augments rather than replaces the
curated UWMP map):** the ``Purchased`` category is ambiguous. It can be a
genuinely unmodellable *import* (e.g. LADWP buying MWD Colorado-River / State
Water Project water) **or** an intra-utility *wholesale transfer that is
modellable* (e.g. the SFPUC retail division receiving Hetch Hetchy / Tuolumne
water from the SFPUC regional system). The eAR alone cannot tell these apart —
resolving a ``Purchased`` fraction to a source basin still needs the
seller's own supply mix (UWMP tracing). The eAR therefore classifies supply
*type* and quantifies the split; it does not resolve basins.

A second caveat: a single year is noisy. In a drought year a utility with its
own surface supply buys more imported water (LADWP's own Owens/aqueduct surface
share fell to ~15% in 2022 from a ~40% normal-year level, with purchases rising
to compensate), so :meth:`source_mix` supports averaging across years.

Access: the CKAN DataStore API on data.ca.gov (no auth). One resource per year;
per-PWSID queries are small. Live-query by default with an injectable fetch
hook for tests.
"""

from __future__ import annotations

import json
import logging
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlencode

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

CKAN_DATASTORE_URL = "https://data.ca.gov/api/3/action/datastore_search"

# "Produced Water - YEAR {year} by Month and Water Source" DataStore resources
# (data.ca.gov dataset f4d572d2-...; DataStore-active per-year CSVs — the
# combined 2013-2022 CSV is download-only). Verified 2026-07-24.
YEAR_RESOURCE_IDS: dict[int, str] = {
    2013: "57eca2f1-6055-4642-9810-0e2932471f9c",
    2014: "44838c07-b3b8-4cf3-b1ff-40e3a21a7879",
    2015: "c2e00395-3a29-4d61-a3fc-5bc1c54500c7",
    2016: "81a5ec59-3148-4eea-bbe9-8c7f34d299bf",
    2017: "2102d23a-8eed-4ea8-b8f0-a1499ec24bc9",
    2018: "1b6374a3-fa5d-40ea-bedd-d8fb336257ea",
    2019: "4e544c30-42e0-41f5-9341-adab94c1a0c2",
    2020: "2a1b28fc-9fbb-4268-9c5b-e157cd4837ca",
    2021: "296a3a40-efc7-4e93-b983-2a5e1c8cb479",
    2022: "37d0bcd4-8ccc-41f3-ba80-49940e219fe8",
}
LATEST_YEAR = max(YEAR_RESOURCE_IDS)
_YEAR_BY_RESOURCE: dict[str, int] = {rid: yr for yr, rid in YEAR_RESOURCE_IDS.items()}

# Offline bulk cache (one parquet per year). Built by scripts/prefetch_swrcb_ear.py;
# the per-PWSID live CKAN query (~one call per system per year) is infeasible over
# the ~4,500 non-UWMP small systems, so a bulk prefetch + local filter is the path.
DEFAULT_CACHE_DIR = Path("data/interim/swrcb_ear")
# Columns kept in the cache — the only fields source_mix reads.
CACHE_COLUMNS = ("PWSID", "TypeCode", "Water Produced or Delivered", "CALCULATED Quantity in AF")

# eAR TypeCode -> category. Sold / NonPotableSold are outflows, excluded from the
# produced-supply denominator.
_CATEGORY_BY_TYPECODE: dict[str, str] = {
    "GW": "groundwater",
    "SW": "surface_water",
    "Purchased": "purchased",
    "Recycled": "recycled",
    "NonPotable": "non_potable",
}
_EXCLUDED_TYPECODES = {"Sold", "NonPotableSold"}

# The categories cal-resilience can potentially model as source basins today
# (surface water) vs. those it cannot without further tracing/branches.
MODELLABLE_CATEGORIES = ("surface_water",)


@dataclass(frozen=True)
class EarSourceMix:
    """A PWSID's produced-water source split from the eAR."""

    pwsid: str
    years: tuple[int, ...]
    total_af: float
    fractions: dict[str, float] = field(default_factory=dict)  # category -> [0,1]

    def fraction(self, category: str) -> float:
        return float(self.fractions.get(category, 0.0))

    @property
    def surface_water(self) -> float:
        return self.fraction("surface_water")

    @property
    def groundwater(self) -> float:
        return self.fraction("groundwater")

    @property
    def purchased(self) -> float:
        return self.fraction("purchased")

    @property
    def modelled_candidate_fraction(self) -> float:
        """Fraction from categories cal-resilience can model as a source basin
        today (surface water). NB: excludes ``purchased``, which may hide a
        modellable wholesale transfer — see the module docstring."""
        return sum(self.fraction(c) for c in MODELLABLE_CATEGORIES)


@register("swrcb_ear")
class SwrcbEarSource(DataSource):
    """SWRCB eAR production-by-source lookup (source-share cross-check for R3)."""

    name: ClassVar[str] = "swrcb_ear"
    source_metadata_key: ClassVar[str] = "swrcb_ear"

    def __init__(
        self,
        *,
        allow_live_query: bool = True,
        timeout: int = 60,
        cache_dir: str | Path | None = DEFAULT_CACHE_DIR,
    ) -> None:
        self._allow_live = allow_live_query
        self._timeout = timeout
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._year_cache: dict[int, object] = {}  # year -> DataFrame

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        if self._cache_dir is not None and self._cache_dir.exists():
            return True
        return self._allow_live

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "provider": "California SWRCB electronic Annual Report (eAR)",
            "dataset": "Urban Water Produced & Delivered (data.ca.gov)",
            "years": (min(YEAR_RESOURCE_IDS), LATEST_YEAR),
            "purchased_is_ambiguous": True,
        }

    # ------------------------------------------------------------------ #
    # Source-mix API
    # ------------------------------------------------------------------ #
    def source_mix(
        self, pwsid: str, years: int | tuple[int, ...] | None = None
    ) -> EarSourceMix | None:
        """Return a PWSID's produced-water source split.

        ``years`` may be a single year, a tuple of years, or ``None`` for the
        latest available year. Multiple years are volume-weighted (summed AF per
        category across years, then normalised) so a drought outlier does not
        dominate. Returns ``None`` if the system reported no produced water.
        """
        year_list = self._resolve_years(years)
        af_by_category: dict[str, float] = defaultdict(float)
        for year in year_list:
            for rec in self._query(YEAR_RESOURCE_IDS[year], pwsid):
                if rec.get("Water Produced or Delivered") != "Water Produced":
                    continue
                code = str(rec.get("TypeCode", ""))
                if code in _EXCLUDED_TYPECODES:
                    continue
                category = _CATEGORY_BY_TYPECODE.get(code)
                if category is None:
                    continue
                af_by_category[category] += _to_float(rec.get("CALCULATED Quantity in AF"))

        total = sum(af_by_category.values())
        if total <= 0:
            return None
        fractions = {cat: af / total for cat, af in af_by_category.items()}
        return EarSourceMix(
            pwsid=pwsid,
            years=tuple(year_list),
            total_af=float(total),
            fractions=fractions,
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _resolve_years(years: int | tuple[int, ...] | None) -> list[int]:
        if years is None:
            return [LATEST_YEAR]
        candidates = (years,) if isinstance(years, int) else tuple(years)
        valid = [y for y in candidates if y in YEAR_RESOURCE_IDS]
        if not valid:
            raise ValueError(
                f"no eAR resource for year(s) {candidates}; available {sorted(YEAR_RESOURCE_IDS)}"
            )
        return valid

    def _query(self, resource_id: str, pwsid: str) -> list[dict]:
        """Fetch all produced-water records for one PWSID + year.

        Offline-first: when the bulk year cache exists, filter it locally (the
        only viable path over thousands of small systems). Falls back to the live
        per-PWSID CKAN query. Overridable in tests.
        """
        year = _YEAR_BY_RESOURCE.get(resource_id)
        if year is not None and self._cache_dir is not None:
            path = self._cache_dir / f"{year}.parquet"
            if path.exists():
                df = self._load_year(year, path)
                hits = df[df["PWSID"].astype(str) == str(pwsid)]
                return hits.to_dict("records")
        if not self._allow_live:
            raise RuntimeError(
                "SwrcbEarSource live query is disabled; enable allow_live_query "
                "or inject records via a subclass/stub for offline use"
            )
        params = {
            "resource_id": resource_id,
            "filters": json.dumps({"PWSID": pwsid}),
            "limit": 1000,
        }
        url = f"{CKAN_DATASTORE_URL}?{urlencode(params)}"
        log.debug("eAR CKAN query: %s", url)
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as fh:
                payload = json.load(fh)
        except OSError as exc:
            raise RuntimeError(f"eAR CKAN query failed for {pwsid} ({resource_id}): {exc}") from exc
        if not payload.get("success", False):
            raise RuntimeError(f"eAR CKAN query unsuccessful for {pwsid}: {payload.get('error')}")
        return payload.get("result", {}).get("records", [])

    def _load_year(self, year: int, path: Path):
        """Load and memoise one year's bulk eAR parquet."""
        if year not in self._year_cache:
            import pandas as pd

            self._year_cache[year] = pd.read_parquet(path)
        return self._year_cache[year]


def _to_float(value: object) -> float:
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
