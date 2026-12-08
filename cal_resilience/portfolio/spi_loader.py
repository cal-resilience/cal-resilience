"""Portfolio loader for the DGS State Property Inventory (SPI).

This module turns the SPI Structure layer into a
:class:`cal_resilience.portfolio.schema.Portfolio` of
:class:`Facility` records that the rest of the framework can consume
exactly like any other portfolio.

Why this exists
---------------
The SPI is the largest open-data inventory of California state-owned
buildings (~26,000 structures across ~107 agencies) and is the
framework's default portfolio source. cal-resilience is
portfolio-agnostic — a user can also bring an arbitrary portfolio via
``--portfolio <path>`` — but SPI gives users a ready-made, statewide
inventory to run the framework against without writing a custom loader.

Mapping decisions
-----------------
The SPI Structure schema does not 1:1 align with the
:class:`Facility` model; the loader makes the following explicit
choices:

* ``bldg_id`` ← ``f"SPI-{Real_Property_Number}-{Structure_Number}"``.
  Unambiguous (the ``SPI-`` prefix self-identifies the source and won't
  collide with a workbook's ``SITE-09`` style) and stable across SPI
  refreshes.
* ``bldg_name`` ← ``Structure_Name`` (or ``Real_Property_Name`` when
  the structure record has no name of its own).
* ``organization`` ← ``Agency`` (the owning state agency).
* ``ownership`` is fixed to ``"Owned"`` because the Structure layer
  contains state-owned structures only — the SPI Lease layer is a
  separate dataset this loader does not consume.
* ``construction_year`` ← ``Yr_Built`` (where populated; SPI fills
  this for ~67% of structures).
* ``building_gross_sf`` ← ``Qty_of_Unit`` (always recorded in
  ``Unit_Type = "SQUARE FEET"``).
* ``property_type`` is mapped from ``Structure_Type`` via the
  conservative table in :data:`STRUCTURE_TYPE_TO_PROPERTY_TYPE`. SPI's
  taxonomy has many more values than cal-resilience's 9-value enum,
  so anything outside the recognised set folds to ``"Other"`` — the
  raw ``Structure_Type`` will be preserved on the Tier 2 sidecar
  when SPI is wired into the Tier 2 enrichment pass (Option B
  follow-up).
* Lat/lon come straight from SPI; geocoding is not invoked. The one
  exception is a dropped longitude sign, which is corrected and marked
  ``geocoding_source = "dgs_spi_lon_sign_corrected"`` (#353).

See :mod:`cal_resilience.data_sources.dgs_spi` for the underlying
adapter and ``notebooks/17_dgs_spi_reconnaissance.ipynb`` for the
reconnaissance grounding the mapping choices.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cal_resilience.data_sources.dgs_spi import SpiSource
from cal_resilience.portfolio.schema import Facility, Portfolio, PropertyType

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)

# Map of SPI Structure_Type -> Facility.property_type. The SPI
# vocabulary is much wider than the framework's 9-value enum; only
# values that map cleanly are listed. Everything else falls through
# to "Other". Mappings are conservative — a "RESIDENCE (SINGLE
# FAMILY)" structure on a state campus shouldn't get tagged
# "Courthouse", so when in doubt the loader prefers "Other".
STRUCTURE_TYPE_TO_PROPERTY_TYPE: dict[str, PropertyType] = {
    # --- Office variants ---
    "OFFICE (GENERAL)": "Office",
    "OFFICE (FIELD)": "Office",
    "OFFICE (INSTITUTIONAL)": "Office",
    "OFFICE (HEADQUARTERS)": "Office",
    "OFFICE BUILDING": "Office",
    "RELOCATABLE OFFICE": "Modular",
    # --- Storage / warehouse ---
    "STORAGE BUILDING": "Warehouse/Storage",
    "STORAGE": "Warehouse/Storage",
    "WAREHOUSE": "Warehouse/Storage",
    "RELOCATABLE STORAGE": "Modular",
    "CARGO CONTAINER": "Warehouse/Storage",
    # --- Modular / portable ---
    "MODULAR": "Modular",
    "RELOCATABLE": "Modular",
    "RELOCATABLE BUILDING": "Modular",
    "PORTABLE BUILDING": "Modular",
    # --- Justice / detention (rare in SPI but possible) ---
    "COURTHOUSE": "Courthouse",
    "COURT FACILITY": "Courthouse",
    "JAIL": "Jail",
    "DETENTION CENTER": "Jail",
    "CORRECTIONAL FACILITY": "Jail",
    # --- Parking ---
    "PARKING STRUCTURE": "Parking Structure",
    "PARKING GARAGE": "Parking Structure",
    "PARKING LOT": "Parking Lot",
    # --- Land-only entries ---
    "LAND": "Land",
    "VACANT LAND": "Land",
    "OPEN SPACE": "Land",
}


def _coerce_str(value: object) -> str | None:
    """Return a stripped str, or None for null-ish inputs."""
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.upper() in {"NAN", "NONE", "NULL"}:
        return None
    return s


def _zip_to_5digit(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return f"{int(value):05d}"
        except (ValueError, OverflowError):
            return None
    s = str(value).strip()
    if not s:
        return None
    digits = "".join(c for c in s if c.isdigit())
    return digits[:5].zfill(5) if digits else None


def _county_normalise(raw: object) -> str:
    """SPI counties are uppercase ('LOS ANGELES'); Facility expects title case."""
    s = _coerce_str(raw) or ""
    return s.title() if s else ""


def _structure_type_to_property(raw: object) -> PropertyType:
    """Map SPI ``Structure_Type`` to Facility ``property_type`` enum."""
    s = _coerce_str(raw)
    if s is None:
        return "Other"
    return STRUCTURE_TYPE_TO_PROPERTY_TYPE.get(s.upper(), "Other")


def _structure_record_to_facility(record: dict) -> Facility | None:
    """Convert one SPI Structure-layer attributes dict to a Facility.

    Returns None if the record is missing any field required by the
    schema (chiefly ``Real_Property_Number`` + ``Structure_Number``,
    which together form the bldg_id, plus ``Address`` and ``City``).
    """
    rp_num = record.get("Real_Property_Number")
    s_num = record.get("Structure_Number")
    if rp_num is None or s_num is None:
        return None
    address = _coerce_str(record.get("Address"))
    city = _coerce_str(record.get("City"))
    if not address or not city:
        return None

    bldg_id = f"SPI-{int(rp_num)}-{int(s_num)}"
    bldg_name = (
        _coerce_str(record.get("Structure_Name"))
        or _coerce_str(record.get("Real_Property_Name"))
        or bldg_id
    )

    construction_year_raw = record.get("Yr_Built")
    construction_year: int | None = None
    if construction_year_raw is not None:
        try:
            construction_year = int(construction_year_raw)
        except (ValueError, TypeError):
            construction_year = None

    sqft_raw = record.get("Qty_of_Unit")
    sqft: float | None = None
    # Per SPI Unit_Type the value is always SQUARE FEET, but check
    # defensively to avoid silently propagating non-sqft units.
    unit_type = _coerce_str(record.get("Unit_Type"))
    if sqft_raw is not None and (unit_type is None or unit_type.upper() == "SQUARE FEET"):
        try:
            sqft = float(sqft_raw)
        except (ValueError, TypeError):
            sqft = None

    lat = record.get("Latitude")
    lon = record.get("Longitude")
    try:
        lat_f = float(lat) if lat is not None else None
        lon_f = float(lon) if lon is not None else None
    except (ValueError, TypeError):
        lat_f, lon_f = None, None

    return Facility(
        bldg_id=bldg_id,
        bldg_name=bldg_name,
        service_location=_coerce_str(record.get("Real_Property_Name")),
        address=address,
        city=city,
        county=_county_normalise(record.get("County")),
        zip_code=_zip_to_5digit(record.get("Zip_Code")),
        organization=_coerce_str(record.get("Agency")),
        ownership="Owned",  # Structure layer is state-owned by definition
        title_holder=_coerce_str(record.get("Agency")),
        managing_party=_coerce_str(record.get("Agency")),
        property_type=_structure_type_to_property(record.get("Structure_Type")),
        construction_year=construction_year,
        building_gross_sf=sqft,
        latitude=lat_f,
        longitude=lon_f,
        geocoding_source="dgs_spi" if (lat_f is not None and lon_f is not None) else None,
        # DGS supplies the coordinate directly, so there is no provider score to
        # report: the 1.0 is an assumption about DGS's curation, not a measured
        # match quality. The basis says so rather than letting it read as a
        # provider metric (#188).
        geocoding_confidence=1.0 if (lat_f is not None and lon_f is not None) else None,
        geocoding_confidence_basis="assumed" if (lat_f is not None and lon_f is not None) else None,
        geocoding_precision="exact" if (lat_f is not None and lon_f is not None) else None,
    )


def load_dgs_spi_portfolio(
    *,
    agency: str | None = None,
    agency_or_group: str | None = None,
    county: str | None = None,
    source: SpiSource | None = None,
    refresh: bool = False,
) -> Portfolio:
    """Load the SPI Structure layer as a cal-resilience :class:`Portfolio`.

    Parameters
    ----------
    agency
        Case-insensitive substring filter on the SPI ``Agency`` field.
        e.g. ``"PARKS"`` returns Department of Parks & Recreation
        structures; ``"HIGHWAY PATROL"`` returns the California Highway
        Patrol subset. ``None`` returns every structure. **Mutually exclusive with
        ``agency_or_group``** — pass at most one.
    agency_or_group
        Banner-aware variant of ``agency``. The string is first looked
        up in :data:`agency_groups.DEFAULT_AGENCY_GROUPS_PATH`; if it
        matches a banner (e.g. ``"CDCR"``), the loader includes every
        member institution at exact match. If the string is not a
        banner, it falls through to the same substring-filter behavior
        as ``agency``. This is the path the CLI's ``--agency`` flag
        uses.
    county
        Case-insensitive substring filter on the SPI ``County`` field.
        e.g. ``"LOS ANGELES"`` or just ``"sacramento"``.
    source
        Override the underlying :class:`SpiSource` (useful for tests
        that want to point at a fixture cache or a mocked REST). When
        ``None`` (default), the loader builds a default
        :class:`SpiSource` with the standard cache layout.
    refresh
        Force a live REST pull even if the local cache is fresh.

    Returns
    -------
    Portfolio
        :class:`Facility` records mapped from the filtered SPI rows.
        ``Portfolio.source`` is set to ``"dgs_spi"``.

    Notes
    -----
    Structures missing required Facility fields (Real_Property_Number,
    Structure_Number, Address, or City) are skipped with an INFO log
    line. The skip rate against the live SPI snapshot is typically
    ~0% for those fields, but the loader is defensive against any
    transient data-quality glitches DGS publishes on a given day.
    """
    if agency is not None and agency_or_group is not None:
        raise ValueError("pass at most one of agency=, agency_or_group=; got both")
    src = source or SpiSource()
    gdf = src.load_structures(refresh=refresh)

    if agency_or_group is not None:
        from cal_resilience.portfolio.agency_groups import (
            load_agency_groups,
            resolve_agency,
        )

        try:
            groups = load_agency_groups()
        except FileNotFoundError:
            groups = {}
        if groups:
            try:
                available = src.list_agencies()
            except Exception as exc:
                # silent-ok: list_agencies failing (e.g. corrupt cache) shouldn't
                # crash the loader. Fall back to documented institutions
                # without prefix discovery.
                log.debug("SPI agency prefix discovery unavailable: %r", exc)
                available = None
            resolved = resolve_agency(agency_or_group, groups, available_agencies=available)
        else:
            resolved = [agency_or_group]

        if len(resolved) == 1 and resolved[0] == agency_or_group:
            # Non-banner passthrough: preserve the v0.1 substring-filter
            # semantics so `agency_or_group="PARKS"` still finds
            # "PARKS & RECREATION, DEPT OF".
            agency_pat = agency_or_group.upper()
            gdf = gdf[gdf["Agency"].fillna("").str.upper().str.contains(agency_pat)]
        else:
            # Banner resolution: match institution strings exactly so
            # `--agency CDCR` doesn't accidentally pull in unrelated
            # rows whose Agency string contains "CDCR" as a substring.
            resolved_upper = {s.upper() for s in resolved}
            gdf = gdf[gdf["Agency"].fillna("").str.upper().isin(resolved_upper)]

    if agency is not None:
        agency_pat = agency.upper()
        gdf = gdf[gdf["Agency"].fillna("").str.upper().str.contains(agency_pat)]
    if county is not None:
        county_pat = county.upper()
        gdf = gdf[gdf["County"].fillna("").str.upper().str.contains(county_pat)]

    # Manual coordinate overrides apply here too, not only on the geocoder
    # path. SPI supplies coordinates directly at an ASSUMED confidence of 1.0
    # (see _structure_record_to_facility), so a wrong one has nothing to catch
    # it -- and DGS does carry wrong ones. Statewide run 008 found
    # SPI-637-59678 at longitude +122.641156, which is in northeastern China;
    # every Pattern-A hazard reported it off-grid and the earthquake lookup
    # failed against a service that does not cover Asia.
    #
    # off_grid_facilities.md already tells the reader that this file "takes
    # precedence over any geocoder" and is the fix for a coordinate that is
    # simply incorrect. Until now that was true of user files and not of SPI,
    # which is the larger portfolio and the one nobody can hand-check.
    from cal_resilience.portfolio.coordinate_bounds import check_coordinate
    from cal_resilience.portfolio.geocoder import (
        DEFAULT_MANUAL_COORDINATES_PATH,
        load_manual_coordinates,
    )

    manual = load_manual_coordinates(DEFAULT_MANUAL_COORDINATES_PATH)

    facilities: list[Facility] = []
    skipped = 0
    overridden = 0
    sign_corrected: list[str] = []
    outside: list[str] = []
    for record in gdf.drop(columns=["geometry"], errors="ignore").to_dict(orient="records"):
        facility = _structure_record_to_facility(record)
        if facility is None:
            skipped += 1
            continue
        # The override file is reactive -- it fixes a facility only after a run
        # has failed on it. DGS's recurring error is a dropped longitude sign
        # (#353), so correct that one pattern here, and say so in provenance.
        # Anything else outside California is left as published; the pipeline
        # skips it rather than scoring it.
        if facility.has_coordinates:
            check = check_coordinate(facility.latitude, facility.longitude)
            if check == "lon_sign_flipped":
                facility = facility.model_copy(
                    update={
                        "longitude": -facility.longitude,
                        "geocoding_source": "dgs_spi_lon_sign_corrected",
                    }
                )
                sign_corrected.append(facility.bldg_id)
            elif check == "outside_california":
                outside.append(facility.bldg_id)
        override = manual.get(facility.bldg_id)
        if override and override.get("lat") is not None and override.get("lon") is not None:
            facility = facility.model_copy(
                update={
                    "latitude": float(override["lat"]),
                    "longitude": float(override["lon"]),
                    # The provenance must not keep claiming DGS supplied this.
                    "geocoding_source": "manual_coordinates",
                    "geocoding_confidence_basis": "hand-verified",
                }
            )
            overridden += 1
            # A hand-verified override wins over the automatic correction.
            for pending in (sign_corrected, outside):
                if pending and pending[-1] == facility.bldg_id:
                    pending.pop()
        facilities.append(facility)
    if sign_corrected:
        log.warning(
            "load_dgs_spi_portfolio: corrected a dropped longitude sign on %d SPI " "record(s): %s",
            len(sign_corrected),
            ", ".join(sign_corrected),
        )
    if outside:
        log.warning(
            "load_dgs_spi_portfolio: %d SPI record(s) have a coordinate outside "
            "California and will not be assessed: %s",
            len(outside),
            ", ".join(outside),
        )
    if overridden:
        log.info(
            "load_dgs_spi_portfolio: applied %d manual coordinate override(s) from %s",
            overridden,
            DEFAULT_MANUAL_COORDINATES_PATH,
        )
    if skipped:
        log.info(
            "load_dgs_spi_portfolio: skipped %d / %d records missing required fields",
            skipped,
            skipped + len(facilities),
        )
    log.info(
        "load_dgs_spi_portfolio: %d facilities " "(agency=%r, agency_or_group=%r, county=%r)",
        len(facilities),
        agency,
        agency_or_group,
        county,
    )
    return Portfolio(facilities=facilities, source="dgs_spi")
