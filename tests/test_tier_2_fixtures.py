"""Verify the sample dummy facility fixtures load cleanly."""

from __future__ import annotations

from pathlib import Path

import pytest

from cal_resilience.tier2 import (
    DETAILS_DIR_ENV,
    Tier2Storage,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "tier_2"


@pytest.fixture()
def storage(monkeypatch: pytest.MonkeyPatch) -> Tier2Storage:
    monkeypatch.setenv(DETAILS_DIR_ENV, str(FIXTURES_DIR))
    return Tier2Storage()


class TestSampleFixtures:
    def test_99_a1_high_completeness(self, storage: Tier2Storage) -> None:
        d = storage.load("DEMO-A1")
        assert d is not None
        assert d.bldg_id == "DEMO-A1"
        # Substantial population — adjust the lower bound only if more
        # fields are intentionally added to the high-completeness sample.
        assert d.populated_field_count() >= 60
        # Spot-check a few fields.
        assert d.building.stories_above_grade.value == 6
        assert d.envelope.hvac_system_type is not None
        assert d.resilience_systems.backup_generator_present.value is True
        assert len(d.interventions) >= 1
        # Synthetic-status visibility on every populated source.
        for section in (
            d.building,
            d.operational,
            d.earthquake,
            d.flood,
            d.wildfire,
            d.envelope,
            d.resilience_systems,
            d.operations,
            d.insurance_history,
        ):
            for field_name in type(section).model_fields:
                value = getattr(section, field_name)
                if value is not None:
                    assert "Synthetic" in value.source, (
                        f"non-synthetic source on {type(section).__name__}.{field_name}: "
                        f"{value.source!r}"
                    )

    def test_99_b1_medium_completeness(self, storage: Tier2Storage) -> None:
        d = storage.load("DEMO-B1")
        assert d is not None
        # Roughly half-populated.
        assert 8 <= d.populated_field_count() <= 25

    def test_99_c1_low_completeness(self, storage: Tier2Storage) -> None:
        d = storage.load("DEMO-C1")
        assert d is not None
        assert 1 <= d.populated_field_count() <= 5

    def test_99_d1_minimal_record(self, storage: Tier2Storage) -> None:
        d = storage.load("DEMO-D1")
        assert d is not None
        assert d.populated_field_count() == 0
        assert d.bldg_id == "DEMO-D1"

    def test_list_finds_all_four_samples(self, storage: Tier2Storage) -> None:
        listed = storage.list_facilities()
        assert "DEMO-A1" in listed
        assert "DEMO-B1" in listed
        assert "DEMO-C1" in listed
        assert "DEMO-D1" in listed
