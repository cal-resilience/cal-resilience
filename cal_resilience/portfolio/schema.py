"""Data schemas for the facility portfolio.

The canonical unit of analysis is a single :class:`Facility` — a building,
parking structure, or other parcel in a portfolio. Each facility carries
the identifiers needed to cite results, the geographic info needed to
sample climate data, and optional metadata used by the adaptive-capacity
heuristic (construction year, property type).

A :class:`Portfolio` is just a typed, iterable collection of facilities with
convenience methods for filtering and serialization. Pydantic validation
guards against silently losing records when the source workbook schema
changes.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, field_validator

#: How precisely a coordinate locates the facility -- an ordinal every provider
#: is mapped onto, so it can be compared and thresholded across them (#188).
#:
#: The raw provider score cannot be: Mapbox `relevance` measures how well the
#: result matched the query, while Nominatim `importance` measures how notable
#: the *place* is (a Wikipedia-pagerank-derived figure). An ordinary office
#: building scores ~0.00001 on Nominatim while being perfectly geocoded, so
#: filtering on the raw number silently drops most of a Nominatim portfolio and
#: keeps every Mapbox row.
#:
#: * ``exact`` -- a building/address-level match, or a curated coordinate.
#: * ``interpolated`` -- placed along a street segment; good to a block.
#: * ``approximate`` -- resolved only to a locality, postcode or larger area.
#: * ``unknown`` -- the provider gave no usable granularity signal.
#:
#: Screening only ever needs "is this building-level or not", so ``exact`` vs
#: the rest is the distinction that matters. For LOCA2's ~3 km cells even
#: ``interpolated`` is immaterial; ``approximate`` is not.
GeocodePrecision = Literal["exact", "interpolated", "approximate", "unknown"]

OwnershipType = Literal["Owned", "Leased", "Owned/Leased"]
PropertyType = Literal[
    "Courthouse",
    "Office",
    "Jail",
    "Parking Lot",
    "Parking Structure",
    "Modular",
    "Warehouse/Storage",
    "Land",
    "Other",
]


class Facility(BaseModel):
    """A single facility.

    Coordinates are optional because some source portfolios do not include
    them — they are populated by the geocoding step. Facilities without
    coordinates cannot be climate-assessed and are excluded from
    portfolio-level analytics until geocoded.
    """

    # ----- Identifiers (from the source workbook) ---------------------
    line_number: int | None = None
    bldg_id: str
    bldg_name: str
    service_location: str | None = None

    # ----- Address ----------------------------------------------------
    address: str
    city: str
    county: str
    zip_code: str | None = None

    # ----- Admin / ownership -----------------------------------------
    region: str | None = None
    organization: str | None = None
    ownership: OwnershipType | None = None
    title_holder: str | None = None
    managing_party: str | None = None
    share_pct: float | None = None  # 0-100, owner's share of the property

    # ----- Physical characteristics ----------------------------------
    property_type: PropertyType | None = None
    construction_year: int | None = None
    building_gross_sf: float | None = None

    # ----- Geography (filled in by geocoder) -------------------------
    latitude: float | None = None
    longitude: float | None = None
    geocoding_source: str | None = None
    #: RAW provider score, on the provider's own scale. NOT comparable across
    #: providers and NOT a quality metric -- see :data:`GeocodePrecision`.
    #: ``geocoding_confidence_basis`` names which metric it is. Threshold on
    #: ``geocoding_precision`` instead (#188).
    geocoding_confidence: float | None = None
    #: Which metric ``geocoding_confidence`` holds: ``mapbox_relevance``,
    #: ``nominatim_importance``, or ``assumed`` for curated/supplied coordinates.
    geocoding_confidence_basis: str | None = None
    #: Provider-independent granularity ordinal. This is the field to filter on.
    geocoding_precision: GeocodePrecision | None = None
    #: Set by the pipeline, never by a portfolio: the substitute LOCA2 cell a
    #: hazard that also reads parcel-scale overlays takes its climate from,
    #: while the overlays keep ``latitude`` / ``longitude``
    #: (``docs/methods/off_grid_facilities.md``). Not exported.
    climate_sampling_point: tuple[float, float] | None = Field(default=None, exclude=True)

    @field_validator("bldg_id", mode="before")
    @classmethod
    def _coerce_bldg_id(cls, v: object) -> str:
        return str(v).strip() if v is not None else ""

    @field_validator("zip_code", mode="before")
    @classmethod
    def _coerce_zip(cls, v: object) -> str | None:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return None
        # Excel stores numeric zips as floats (94102.0); render as 5-digit string.
        if isinstance(v, float):
            return f"{int(v):05d}"
        if isinstance(v, int):
            return f"{v:05d}"
        return str(v).strip()

    @field_validator("construction_year", mode="before")
    @classmethod
    def _coerce_year(cls, v: object) -> int | None:
        if v is None:
            return None
        if isinstance(v, (int, float)) and not pd.isna(v):
            return int(v)
        s = str(v).strip()
        if s.upper() in {"UNK", "UNKNOWN", "", "NAN"}:
            return None
        try:
            return int(s)
        except ValueError:
            return None

    @property
    def has_coordinates(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    @property
    def full_address(self) -> str:
        parts = [self.address, self.city, "CA"]
        if self.zip_code:
            parts.append(self.zip_code)
        return ", ".join(str(p) for p in parts if p)


class Portfolio(BaseModel):
    """An ordered collection of facilities.

    Provides convenient accessors for filtering by county/region/owned status
    and for serializing to Parquet / CSV / GeoJSON.
    """

    facilities: list[Facility] = Field(default_factory=list)
    source: str | None = None  # e.g. "property_list.xlsx"

    # ------------------------------------------------------------------
    # Iteration & indexing
    # ------------------------------------------------------------------
    def __iter__(self) -> Iterator[Facility]:  # type: ignore[override]
        return iter(self.facilities)

    def __len__(self) -> int:
        return len(self.facilities)

    def __getitem__(self, i: int) -> Facility:
        return self.facilities[i]

    # ------------------------------------------------------------------
    # Filters
    # ------------------------------------------------------------------
    def with_coordinates(self) -> Portfolio:
        return Portfolio(
            facilities=[f for f in self.facilities if f.has_coordinates],
            source=self.source,
        )

    def by_county(self, county: str) -> Portfolio:
        return Portfolio(
            facilities=[f for f in self.facilities if f.county.lower() == county.lower()],
            source=self.source,
        )

    def by_region(self, region: str) -> Portfolio:
        return Portfolio(
            facilities=[f for f in self.facilities if (f.region or "") == region],
            source=self.source,
        )

    def owned_only(self) -> Portfolio:
        return Portfolio(
            facilities=[f for f in self.facilities if f.ownership == "Owned"],
            source=self.source,
        )

    # ------------------------------------------------------------------
    # I/O
    # ------------------------------------------------------------------
    def to_dataframe(self) -> pd.DataFrame:
        return pd.DataFrame([f.model_dump() for f in self.facilities])

    def to_parquet(self, path: Path | str) -> None:
        self.to_dataframe().to_parquet(path, index=False)

    def to_csv(self, path: Path | str) -> None:
        self.to_dataframe().to_csv(path, index=False)

    @classmethod
    def from_dataframe(cls, df: pd.DataFrame, source: str | None = None) -> Portfolio:
        facilities = [Facility.model_validate(row) for row in df.to_dict(orient="records")]
        return cls(facilities=facilities, source=source)

    @classmethod
    def from_parquet(cls, path: Path | str) -> Portfolio:
        df = pd.read_parquet(path)
        return cls.from_dataframe(df, source=str(path))

    @classmethod
    def from_facilities(
        cls, facilities: Iterable[Facility], source: str | None = None
    ) -> Portfolio:
        return cls(facilities=list(facilities), source=source)

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    def summary(self) -> dict[str, object]:
        df = self.to_dataframe()
        return {
            "n_facilities": len(df),
            # nan-ok: counting present rows is the intent; NaN is what it measures
            "n_geocoded": int(df["latitude"].notna().sum()) if "latitude" in df else 0,
            "counties": int(df["county"].nunique()) if "county" in df else 0,
            "by_property_type": (
                df["property_type"].value_counts().to_dict() if "property_type" in df else {}
            ),
            "by_ownership": (df["ownership"].value_counts().to_dict() if "ownership" in df else {}),
        }
