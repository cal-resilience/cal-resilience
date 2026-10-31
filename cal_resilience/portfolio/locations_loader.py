"""Portfolio loader for user-supplied locations files.

Lets a user point cal-resilience at their own list of sites — a CSV,
GeoJSON, or Excel workbook — without having to pre-build a geocoded
Parquet in the internal :class:`Facility` schema. This is the "bring
your own portfolio" path that sits alongside the built-in SPI loader;
the resolver in :mod:`cal_resilience.portfolio.resolve` dispatches file
paths here by extension.

Accepted formats (by extension)
--------------------------------
* ``.csv``           — header row + one site per row.
* ``.xlsx`` / ``.xls`` — first sheet (a header row + one site per row).
* ``.geojson`` / ``.json`` — a GeoJSON ``FeatureCollection`` of Points;
  each feature's ``properties`` supply the metadata columns and its
  geometry supplies the coordinates.

Columns / properties (case-insensitive, tolerant aliases)
---------------------------------------------------------
* coordinates — ``lat``/``latitude``/``y`` and ``lon``/``lng``/``long``/
  ``longitude``/``x`` (GeoJSON geometry supplies these directly)
* ``id`` / ``bldg_id`` / ``site_id`` / ``facility_id`` (optional)
* ``name`` / ``bldg_name`` / ``facility_name`` / ``site_name`` (optional)
* ``address`` / ``street`` (optional; used for geocoding when no coords)
* ``city``, ``county`` (optional)
* ``property_type`` / ``type`` / ``use`` (optional; must match the
  Facility property-type enum or it is dropped to ``None``)
* ``construction_year`` / ``year_built`` / ``yr_built`` / ``year`` (optional)

Geography
---------
If a row carries valid coordinates they are used verbatim
(``geocoding_source="user_file"``, ``geocoding_confidence=1.0``). If it
has no coordinates but an address, and ``geocode=True``, the row is
geocoded via :func:`geocode_portfolio` (Nominatim / Mapbox cascade) —
without a manual-override layer or on-disk geocode cache (those are keyed
on caller-specific bldg_ids and do not apply to arbitrary user files).
Rows with neither usable coordinates nor an address are skipped with an
INFO log line.

Identifiers
-----------
Every facility's ``bldg_id`` is framework-prefixed ``USER-{id}`` (using
the file's id column when present, otherwise the 1-based row number), so
it self-identifies its source exactly like ``SPI-…``.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, get_args

import pandas as pd

from cal_resilience.portfolio.schema import Facility, Portfolio, PropertyType

log = logging.getLogger(__name__)

_VALID_PROPERTY_TYPES = set(get_args(PropertyType))

# Canonical field -> accepted header aliases (all matched case-insensitively
# after stripping and lowercasing).
_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    # Note: deliberately NOT aliasing bare "x"/"y" — too many unrelated
    # files carry x/y columns (projected metres, pixel coords) that would
    # be silently misread as decimal-degree lat/lon.
    "latitude": ("lat", "latitude"),
    "longitude": ("lon", "lng", "long", "longitude"),
    "id": ("id", "bldg_id", "site_id", "facility_id"),
    "name": ("name", "bldg_name", "facility_name", "site_name"),
    "address": ("address", "street", "addr"),
    "city": ("city",),
    "county": ("county",),
    "property_type": ("property_type", "type", "use"),
    "construction_year": ("construction_year", "year_built", "yr_built", "year"),
}


def _coerce_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    s = str(value).strip()
    if not s or s.upper() in {"NAN", "NONE", "NULL"}:
        return None
    return s


def _coerce_float(value: object) -> float | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _coerce_id(value: object) -> str | None:
    """Stringify an id column value for the ``USER-{id}`` bldg_id.

    Renders integral floats without the trailing ``.0`` pandas introduces
    when an integer id column contains any blank cell (which types the
    whole column ``float64``) — so ``123`` stays ``USER-123``, not
    ``USER-123.0``.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = str(value).strip()
    if not s or s.upper() in {"NAN", "NONE", "NULL"}:
        return None
    return s


def _property_type(value: object) -> PropertyType | None:
    """Map a user-supplied type to the Facility enum, else None.

    We deliberately do NOT fold unknown values to "Other" — a user
    typo shouldn't silently mislabel a site. Unknown -> None (untyped).
    """
    s = _coerce_str(value)
    if s is None:
        return None
    for valid in _VALID_PROPERTY_TYPES:
        if s.lower() == valid.lower():
            return valid  # type: ignore[return-value]
    return None


def _resolve_aliases(columns: list[str]) -> dict[str, str]:
    """Map canonical field name -> the actual column name present, if any."""
    lower_to_actual = {str(c).strip().lower(): c for c in columns}
    resolved: dict[str, str] = {}
    for canonical, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in lower_to_actual:
                resolved[canonical] = lower_to_actual[alias]
                break
    return resolved


def _rows_from_csv(path: Path) -> list[dict[str, Any]]:
    df = pd.read_csv(path)
    return _normalize_rows(df)


def _rows_from_excel(path: Path, sheet: str | int = 0) -> list[dict[str, Any]]:
    df = pd.read_excel(path, sheet_name=sheet)
    return _normalize_rows(df)


def _rows_from_geojson(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        doc = json.load(fh)
    features = doc.get("features") if isinstance(doc, dict) else None
    if features is None:
        raise ValueError(f"{path} is not a GeoJSON FeatureCollection (no 'features')")
    rows: list[dict[str, Any]] = []
    for feat in features:
        props = dict(feat.get("properties") or {})
        geom = feat.get("geometry") or {}
        if geom.get("type") == "Point":
            coords = geom.get("coordinates") or []
            if len(coords) >= 2:
                # GeoJSON is [lon, lat]. For a Point feature the geometry
                # IS the authoritative location, so it takes precedence
                # over any lon/lat carried (possibly staler) in properties.
                props["lon"] = coords[0]
                props["lat"] = coords[1]
        elif geom:
            log.info(
                "locations_loader: feature geometry %r is not a Point; "
                "using properties coordinates if present, else skipping",
                geom.get("type"),
            )
        rows.append(props)
    # Build a DataFrame so alias resolution works uniformly across formats.
    return _normalize_rows(pd.DataFrame(rows))


def _normalize_rows(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Translate an arbitrary DataFrame to canonical-keyed row dicts."""
    if df.empty:
        return []
    alias = _resolve_aliases(list(df.columns))
    rows: list[dict[str, Any]] = []
    for record in df.to_dict(orient="records"):
        rows.append({canonical: record.get(actual) for canonical, actual in alias.items()})
    return rows


def _row_to_facility(row: dict[str, Any], index: int) -> Facility | None:
    """Convert one canonical row dict to a Facility.

    Returns None when the row has neither coordinates nor an address —
    such a row can be neither placed nor geocoded, so it is unusable.
    """
    lat = _coerce_float(row.get("latitude"))
    lon = _coerce_float(row.get("longitude"))
    address = _coerce_str(row.get("address"))

    has_coords = lat is not None and lon is not None
    if not has_coords and address is None:
        return None

    raw_id = _coerce_id(row.get("id"))
    bldg_id = f"USER-{raw_id}" if raw_id is not None else f"USER-{index}"
    bldg_name = _coerce_str(row.get("name")) or bldg_id
    county = _coerce_str(row.get("county"))

    return Facility(
        bldg_id=bldg_id,
        bldg_name=bldg_name,
        address=address or "",
        city=_coerce_str(row.get("city")) or "",
        county=county.title() if county else "",
        property_type=_property_type(row.get("property_type")),
        # Pass the raw value through to Facility's construction_year
        # field_validator, which already coerces int/float/str and maps
        # UNK/UNKNOWN -> None. Reused rather than re-implemented here.
        construction_year=row.get("construction_year"),
        latitude=lat,
        longitude=lon,
        geocoding_source="user_file" if has_coords else None,
        # Supplied by the caller, so 1.0 is an assumption rather than a provider
        # score -- recorded as such (#188).
        geocoding_confidence=1.0 if has_coords else None,
        geocoding_confidence_basis="assumed" if has_coords else None,
        geocoding_precision="exact" if has_coords else None,
    )


def load_locations_file(
    path: Path | str,
    *,
    geocode: bool = True,
    geocoder: Any | None = None,
    sheet: str | int = 0,
) -> Portfolio:
    """Load a user locations file (CSV / GeoJSON / Excel) as a Portfolio.

    Parameters
    ----------
    path
        The locations file. Format is chosen by extension: ``.csv``,
        ``.xlsx`` / ``.xls``, or ``.geojson`` / ``.json``.
    geocode
        When True (default), rows that have an address but no coordinates
        are geocoded via :func:`geocode_portfolio`. When False, such rows
        are kept but left ungeocoded (they will be excluded from hazard
        assessment until coordinates are supplied).
    geocoder
        Optional geocoder to use for address-only rows. When None and
        geocoding is needed, a default :class:`NominatimGeocoder` is
        built. Injectable so tests can run fully offline.
    sheet
        Worksheet name or index for Excel inputs (default: first sheet).

    Returns
    -------
    Portfolio
        :class:`Facility` records; ``Portfolio.source`` is ``"user_file"``.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        rows = _rows_from_csv(path)
    elif suffix in {".xlsx", ".xls"}:
        rows = _rows_from_excel(path, sheet=sheet)
    elif suffix in {".geojson", ".json"}:
        rows = _rows_from_geojson(path)
    else:
        raise ValueError(
            f"unsupported locations file extension {suffix!r} for {path}; "
            "use .csv, .xlsx/.xls, or .geojson/.json"
        )

    facilities: list[Facility] = []
    skipped = 0
    for i, row in enumerate(rows, start=1):
        facility = _row_to_facility(row, i)
        if facility is None:
            skipped += 1
            continue
        facilities.append(facility)
    if skipped:
        log.info(
            "load_locations_file: skipped %d / %d rows with neither " "coordinates nor an address",
            skipped,
            skipped + len(facilities),
        )

    portfolio = Portfolio(facilities=facilities, source="user_file")

    # County-gated hazards (notably sea-level rise, which short-circuits
    # any facility whose county is not in the CA tidal-county allowlist)
    # silently report not_exposed when county is unknown. Surface that so
    # a coastal site supplied by lat/lon alone isn't quietly under-screened.
    n_no_county = sum(1 for f in facilities if not f.county)
    if n_no_county:
        log.warning(
            "load_locations_file: %d/%d facilities have no county; "
            "county-gated hazards (notably sea-level rise) will report "
            "not_exposed for them. Add a 'county' column to screen these.",
            n_no_county,
            len(facilities),
        )

    needs_geocoding = any(not f.has_coordinates for f in facilities)
    if geocode and needs_geocoding:
        from cal_resilience.portfolio.geocoder import (
            NominatimGeocoder,
            geocode_portfolio,
        )

        gc = geocoder or NominatimGeocoder(user_agent="cal-resilience-locations")
        portfolio = geocode_portfolio(
            portfolio,
            gc,
            cache_path=None,
            manual_coordinates_path=None,
            progress=False,
        )

    log.info(
        "load_locations_file: %d facilities from %s (%d skipped)",
        len(portfolio),
        path.name,
        skipped,
    )
    return portfolio
