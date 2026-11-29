"""Unit tests for cal_resilience.tier2.storage and registry."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from cal_resilience.portfolio.schema import Facility
from cal_resilience.tier2 import (
    DETAILS_DIR_ENV,
    BuildingCharacterization,
    FacilityDetail,
    FieldMetadata,
    OperationalSensitivity,
    Tier2ConfigError,
    Tier2ParseError,
    Tier2Registry,
    Tier2Storage,
)
from cal_resilience.tier2.enums import (
    ConfidenceLevel,
    OperationalPattern,
    RiskCategoryASCE7,
)


def _make_detail(bldg_id: str = "SITE-07") -> FacilityDetail:
    return FacilityDetail(
        bldg_id=bldg_id,
        last_record_review=date(2026, 4, 26),
        building=BuildingCharacterization(
            stories_above_grade=FieldMetadata(
                value=14, source="public records", confidence=ConfidenceLevel.HIGH
            ),
            risk_category_asce_7=FieldMetadata(
                value=RiskCategoryASCE7.III,
                source="Inference: courthouse",
                confidence=ConfidenceLevel.LOW,
            ),
        ),
        operational=OperationalSensitivity(
            operational_pattern=FieldMetadata(
                value=OperationalPattern.COURT_HOURS,
                source="building program",
                confidence=ConfidenceLevel.HIGH,
            ),
        ),
    )


class TestStorageEnvResolution:
    def test_missing_env_var_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(DETAILS_DIR_ENV, raising=False)
        with pytest.raises(Tier2ConfigError, match=DETAILS_DIR_ENV):
            Tier2Storage()

    def test_env_var_resolved(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(DETAILS_DIR_ENV, str(tmp_path))
        storage = Tier2Storage()
        assert storage.base_dir == tmp_path.resolve()

    def test_explicit_base_dir_overrides_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Set an env var to one path, instantiate with another;
        # the explicit one wins.
        other = tmp_path / "other"
        other.mkdir()
        monkeypatch.setenv(DETAILS_DIR_ENV, "/nonexistent")
        storage = Tier2Storage(base_dir=other)
        assert storage.base_dir == other.resolve()


class TestRoundTrip:
    def test_save_load_roundtrip(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        original = _make_detail()
        path = storage.save(original)
        assert path.exists()
        assert path.suffix == ".yaml"
        loaded = storage.load("SITE-07")
        assert loaded is not None
        assert loaded.bldg_id == "SITE-07"
        assert loaded.building.stories_above_grade.value == 14
        assert loaded.building.risk_category_asce_7.value == RiskCategoryASCE7.III
        assert loaded.operational.operational_pattern.value == OperationalPattern.COURT_HOURS

    def test_load_missing_returns_none(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        assert storage.load("DEMO-Z9") is None

    def test_exists_check(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        assert storage.exists("SITE-07") is False
        storage.save(_make_detail())
        assert storage.exists("SITE-07") is True

    def test_empty_yaml_treated_as_empty_record(self, tmp_path: Path) -> None:
        # A file with just whitespace or comments parses to None;
        # storage returns an empty FacilityDetail with the implied id.
        path = tmp_path / "X-1.yaml"
        path.write_text("# nothing here yet\n")
        storage = Tier2Storage(base_dir=tmp_path)
        loaded = storage.load("X-1")
        assert loaded is not None
        assert loaded.bldg_id == "X-1"
        assert loaded.populated_field_count() == 0

    def test_invalid_yaml_raises_parse_error(self, tmp_path: Path) -> None:
        path = tmp_path / "BAD-1.yaml"
        path.write_text("bldg_id: 'BAD-1'\n  : malformed indent: [\n")
        storage = Tier2Storage(base_dir=tmp_path)
        with pytest.raises(Tier2ParseError):
            storage.load("BAD-1")

    def test_invalid_schema_raises_parse_error(self, tmp_path: Path) -> None:
        path = tmp_path / "X-2.yaml"
        # Valid YAML but invalid schema (extra forbidden field).
        path.write_text("bldg_id: 'X-2'\nbogus_field: 42\n")
        storage = Tier2Storage(base_dir=tmp_path)
        with pytest.raises(Tier2ParseError):
            storage.load("X-2")


class TestListFacilities:
    def test_lists_only_yaml_files(self, tmp_path: Path) -> None:
        # Add a few YAML files plus some unrelated stuff.
        for bid in ("SITE-07", "SITE-05", "SITE-02"):
            (tmp_path / f"{bid}.yaml").write_text(f"bldg_id: '{bid}'\n")
        (tmp_path / "README.md").write_text("notes")
        (tmp_path / ".hidden.yaml").write_text("bldg_id: 'hidden'\n")
        (tmp_path / "subdir").mkdir()
        storage = Tier2Storage(base_dir=tmp_path)
        result = storage.list_facilities()
        assert result == ["SITE-02", "SITE-05", "SITE-07"]  # sorted, no hidden, no md

    def test_missing_dir_returns_empty(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path / "absent")
        assert storage.list_facilities() == []


class TestRegistryCaching:
    def test_get_caches_load(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        storage.save(_make_detail())
        registry = Tier2Registry(storage)
        first = registry.get("SITE-07")
        second = registry.get("SITE-07")
        assert first is second  # same object instance, not just equal

    def test_get_caches_misses(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        registry = Tier2Registry(storage)
        # Both calls return None; second should hit the cache.
        assert registry.get("missing") is None
        # Sneak a file in after the first lookup; cache should still
        # show None until invalidate is called.
        storage.save(_make_detail("missing"))
        assert registry.get("missing") is None
        registry.invalidate("missing")
        loaded = registry.get("missing")
        assert loaded is not None
        assert loaded.bldg_id == "missing"

    def test_hydrate_facility(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        storage.save(_make_detail("SITE-07"))
        registry = Tier2Registry(storage)
        facility = Facility(
            bldg_id="SITE-07",
            bldg_name="SF Civic Center",
            address="100 Example St",
            city="San Francisco",
            county="San Francisco",
            property_type="Courthouse",
            latitude=37.7749,
            longitude=-122.4194,
        )
        fac, detail = registry.hydrate_facility(facility)
        assert fac is facility
        assert detail is not None
        assert detail.bldg_id == "SITE-07"

    def test_hydrate_facility_missing_returns_none_detail(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        registry = Tier2Registry(storage)
        facility = Facility(
            bldg_id="999-Z9",
            bldg_name="Imaginary",
            address="",
            city="",
            county="",
            property_type="Other",
        )
        fac, detail = registry.hydrate_facility(facility)
        assert fac is facility
        assert detail is None

    def test_invalidate_all(self, tmp_path: Path) -> None:
        storage = Tier2Storage(base_dir=tmp_path)
        storage.save(_make_detail("A-1"))
        storage.save(_make_detail("B-1"))
        registry = Tier2Registry(storage)
        registry.get("A-1")
        registry.get("B-1")
        registry.invalidate(None)
        assert registry._cache == {}  # type: ignore[attr-defined]
