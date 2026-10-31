"""Loader for a property-list Excel workbook.

A property-list workbook has a predictable structure: a short header
preamble (title, sort order, generation date, blank row) followed by a
table whose columns are stable across versions. The loader is tolerant of
minor header variations (column renames, order changes) as long as a
recognizable set of identifying columns is present.

This is the structured-workbook ingest path used by the ``geocode``
command. For arbitrary user files (CSV / GeoJSON / Excel with lat/lon),
see :mod:`cal_resilience.portfolio.locations_loader`.

This module intentionally does no geocoding. Geocoding is a separate,
slower, network-bound step handled by :mod:`cal_resilience.portfolio.geocoder`.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd

from cal_resilience.portfolio.schema import Facility, Portfolio

log = logging.getLogger(__name__)

# Canonical column mapping: the loader accepts the source-workbook column name
# (key) and maps it to the Facility field name (value). If the source workbook
# adds or renames columns, edit this map — no code changes needed elsewhere.
COLUMN_MAP: dict[str, str] = {
    "Line": "line_number",
    "County": "county",
    "Region": "region",
    "Service Location": "service_location",
    "Bldg ID": "bldg_id",
    "Bldg Name": "bldg_name",
    "Address": "address",
    "City": "city",
    "Zip Code": "zip_code",
    "Org": "organization",
    "Owned/ Leased": "ownership",
    "Owned/Leased": "ownership",  # accept either spacing variant
    "Title Holder": "title_holder",
    "Managing Party": "managing_party",
    "% Share": "share_pct",
    "Exclusive Court SF (ECSF)": "exclusive_court_sf",
    "Building Gross SF (BGSF)": "building_gross_sf",
    "Property Type": "property_type",
    "Orig Construction": "construction_year",
}

# Minimum columns we must recognise for the workbook to be considered valid.
REQUIRED_COLUMNS = {"County", "Bldg ID", "Bldg Name", "Address", "City"}


def _find_header_row(df: pd.DataFrame, max_scan: int = 15) -> int:
    """Locate the header row by scanning the first `max_scan` rows for the
    sentinel column label ``County``.

    Different workbook editions place the header on different rows (the
    preamble length varies), so rather than hard-coding the row number we
    scan for the required column labels.
    """
    for i in range(min(max_scan, len(df))):
        row_values = {str(v).strip() for v in df.iloc[i].dropna().tolist()}
        if REQUIRED_COLUMNS.issubset(row_values):
            return i
    raise ValueError(
        f"Could not find header row. Scanned first {max_scan} rows for "
        f"columns {REQUIRED_COLUMNS}. Is this a property-list workbook?"
    )


def _normalize_ownership(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value).strip()
    # Collapse minor spacing/casing variants
    normalized = s.replace(" ", "").lower()
    if normalized == "owned":
        return "Owned"
    if normalized == "leased":
        return "Leased"
    if "owned" in normalized and "leased" in normalized:
        return "Owned/Leased"
    return s  # return as-is; schema validator will catch unknown values


def _row_to_facility(row: dict[str, Any]) -> Facility | None:
    """Convert one row (column name → value) into a Facility.

    Returns None when the row clearly isn't a facility (blank row, totals
    footer, etc.) so the caller can skip it without error.
    """
    # Translate column names using the map — only carry forward columns we
    # actually need. Unknown columns are dropped.
    translated: dict[str, Any] = {}
    for src_col, value in row.items():
        if src_col in COLUMN_MAP:
            translated[COLUMN_MAP[src_col]] = value

    # Skip empty rows (common at the bottom of the workbook for totals).
    if not translated.get("bldg_id") or pd.isna(translated.get("bldg_id")):
        return None
    if not translated.get("address") or pd.isna(translated.get("address")):
        return None

    translated["bldg_id"] = str(translated["bldg_id"]).strip()

    if "ownership" in translated:
        translated["ownership"] = _normalize_ownership(translated["ownership"])

    # Construction year might be an int, float, 'UNK', or NaN — let the
    # Facility validator clean it up.
    try:
        return Facility.model_validate(translated)
    except Exception as exc:
        log.warning("skipping row with bldg_id=%s: %s", translated.get("bldg_id"), exc)
        return None


def load_property_list(
    path: Path | str,
    *,
    sheet: str | int = 0,
    max_header_scan: int = 15,
) -> Portfolio:
    """Load a property-list workbook and return a :class:`Portfolio`.

    Parameters
    ----------
    path
        Path to the .xlsx file.
    sheet
        Sheet name or index (default: first sheet).
    max_header_scan
        How many rows to scan at the top of the sheet to locate the header.

    Raises
    ------
    ValueError
        If the header row cannot be located.
    """
    path = Path(path)
    log.info("loading property list from %s", path)

    # Read once with no header to locate the header row, then re-read with
    # the correct header index. This is cheap for files of this size.
    raw = pd.read_excel(path, sheet_name=sheet, header=None)
    header_idx = _find_header_row(raw, max_scan=max_header_scan)
    log.debug("header row found at index %d", header_idx)

    df = pd.read_excel(path, sheet_name=sheet, header=header_idx)

    # Drop rows that are entirely empty (pandas sometimes pads the bottom).
    df = df.dropna(how="all")

    facilities: list[Facility] = []
    for record in df.to_dict(orient="records"):
        facility = _row_to_facility(record)
        if facility is not None:
            facilities.append(facility)

    log.info("parsed %d facilities", len(facilities))
    return Portfolio(facilities=facilities, source=path.name)
