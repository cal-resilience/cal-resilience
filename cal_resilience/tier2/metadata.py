"""FieldMetadata wrapper carrying provenance per Tier 2 field.

Every populated Tier 2 field carries source / confidence / dates so
the LEED workbook columns 5-7 can show the evidence basis for each
cell. Hazard scoring code reads ``FieldMetadata.value`` for the
underlying value and surfaces ``source`` / ``confidence`` to the
output writer for honesty about how the cell was derived.

The FieldMetadata wrapper is generic over the value type. In
practice the value is one of: a primitive (int / float / bool / str),
a Pydantic enum, a list, or a dict (e.g. for the GeoJSON
``building_footprint`` field). YAML serialisation is straightforward
because Pydantic handles the round-trip.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from cal_resilience.tier2.enums import ConfidenceLevel


class FieldMetadata[T](BaseModel):
    """Wraps a Tier 2 value with its provenance metadata.

    Attributes
    ----------
    value
        The underlying value. Type varies per field.
    source
        Where the value came from. Free-form prose with a citation,
        URL, agency record id, or "site visit YYYY-MM-DD" string.
        Inferred values use a stable phrase like
        ``"Inference rule: <rule description>"``.
    confidence
        ``high``, ``medium``, ``low``, or ``unknown``. Inferred values
        always carry ``confidence='low'``; site-verified values are
        ``high``; agency-records-derived values are typically
        ``medium`` to ``high``.
    last_updated
        ISO date the source was last refreshed.
    last_reviewed_by
        Free-form name/role of the person who last verified the
        value (e.g. ``"sloana"``, ``"Owner FMS, J. Smith"``).
    notes
        Optional free-form notes about the field's derivation,
        edge cases, or follow-up needed.
    """

    model_config = ConfigDict(frozen=True)

    value: T
    source: str = Field(..., min_length=1)
    confidence: ConfidenceLevel = ConfidenceLevel.UNKNOWN
    last_updated: date | None = None
    last_reviewed_by: str | None = None
    notes: str | None = None
