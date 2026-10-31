"""YAML storage layer for Tier 2 :class:`FacilityDetail` records.

Tier 2 data lives **outside the framework repo** for the same
reasons a source property list does: it may be operationally
sensitive and varies by portfolio. The framework reads from a
directory specified by the ``CAL_RESILIENCE_DETAILS_DIR`` environment
variable, with one YAML file per facility named ``{bldg_id}.yaml``.

A facility with no file is treated as having no Tier 2 record;
the LEED row falls back to the ``requires_site_assessment``
placeholder for columns 5-7. Loading a missing file returns
``None`` rather than raising.

YAML serialisation uses ``yaml.safe_dump`` / ``yaml.safe_load``
exclusively. Pydantic's ``model_dump(mode="json")`` produces
enum-string values and ISO-date strings that round-trip cleanly
through PyYAML.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from cal_resilience.tier2.exceptions import Tier2ConfigError, Tier2ParseError
from cal_resilience.tier2.models import FacilityDetail

log = logging.getLogger(__name__)

DETAILS_DIR_ENV = "CAL_RESILIENCE_DETAILS_DIR"


class Tier2Storage:
    """Read and write Tier 2 records from a per-portfolio directory.

    Parameters
    ----------
    base_dir
        Override the directory rather than reading from the env var.
        Useful for tests; production callers should leave this as
        ``None`` and configure ``CAL_RESILIENCE_DETAILS_DIR``.
    """

    def __init__(self, base_dir: Path | str | None = None) -> None:
        if base_dir is None:
            self.base_dir = self._resolve_default_dir()
        else:
            self.base_dir = Path(base_dir).expanduser().resolve()

    # ------------------------------------------------------------------ #
    # Path helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _resolve_default_dir() -> Path:
        env = os.environ.get(DETAILS_DIR_ENV)
        if not env:
            raise Tier2ConfigError(
                f"{DETAILS_DIR_ENV} not set. Tier 2 records live outside "
                f"the framework repo (per docs/architecture/tier_2_schema.md). "
                f"Set in shell with:\n"
                f"    export {DETAILS_DIR_ENV}=/path/to/details/dir\n"
                f"or pass base_dir=Path(...) to Tier2Storage explicitly."
            )
        return Path(env).expanduser().resolve()

    def _path_for(self, bldg_id: str) -> Path:
        return self.base_dir / f"{bldg_id}.yaml"

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def exists(self, bldg_id: str) -> bool:
        """Return True if a Tier 2 record exists for the bldg_id."""
        return self._path_for(bldg_id).exists()

    def load(self, bldg_id: str) -> FacilityDetail | None:
        """Load a Tier 2 record. Return ``None`` if no file is present.

        Raises
        ------
        Tier2ParseError
            If the file exists but cannot be parsed as YAML or
            validated against the FacilityDetail schema.
        """
        path = self._path_for(bldg_id)
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as fh:
                data: dict[str, Any] | None = yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            raise Tier2ParseError(f"YAML parse error in {path}: {exc}") from exc
        if data is None:
            # Empty file — treat as an empty record with the bldg_id implied
            # by the filename. Less surprising than raising.
            return FacilityDetail(bldg_id=bldg_id)
        try:
            detail = FacilityDetail.model_validate(data)
        except ValidationError as exc:
            raise Tier2ParseError(f"FacilityDetail validation failed for {path}: {exc}") from exc
        if detail.bldg_id != bldg_id:
            log.warning(
                "Tier 2 file %s declares bldg_id=%r; using filename id %r",
                path,
                detail.bldg_id,
                bldg_id,
            )
        return detail

    def save(self, detail: FacilityDetail) -> Path:
        """Write a Tier 2 record to its canonical YAML file.

        Returns the path written. Creates ``self.base_dir`` if it
        doesn't exist.
        """
        self.base_dir.mkdir(parents=True, exist_ok=True)
        path = self._path_for(detail.bldg_id)
        data = detail.model_dump(mode="json", exclude_none=True)
        with path.open("w", encoding="utf-8") as fh:
            yaml.safe_dump(
                data,
                fh,
                sort_keys=False,
                default_flow_style=False,
                allow_unicode=True,
            )
        return path

    def list_facilities(self) -> list[str]:
        """Return the bldg_ids of every YAML record in ``base_dir``.

        Sorted, alphabetical. Hidden files and non-YAML files are
        ignored. Subdirectories are not recursed.
        """
        if not self.base_dir.exists():
            return []
        return sorted(
            p.stem
            for p in self.base_dir.glob("*.yaml")
            if p.is_file() and not p.name.startswith(".")
        )
