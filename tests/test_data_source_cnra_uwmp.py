"""Tests for the CNRA UWMP adapter (proposal 0008 A2, #109)."""

from __future__ import annotations

import pytest

from cal_resilience.data_sources._cnra_uwmp import (
    TABLE_2_1_RETAIL,
    TABLE_6_8_RETAIL,
    CnraUwmpSource,
    _classify_purchased_detail,
)


class _StubUwmp(CnraUwmpSource):
    def __init__(self, pwsid_org: dict[str, str], supplies: dict[str, list[dict]]):
        super().__init__()
        self._map = pwsid_org
        self._supplies = supplies

    def _records(self, resource_id: str, filters: dict) -> list[dict]:  # type: ignore[override]
        if resource_id == TABLE_2_1_RETAIL:
            return [
                {"PUBLIC_WATER_SYSTEM_NUMBER": pw, "ORG_ID": org, "WATER_SUPPLIER_NAME": pw}
                for pw, org in self._map.items()
            ]
        if resource_id == TABLE_6_8_RETAIL:
            org = filters.get("ORG_ID")
            return self._supplies.get(str(org), [])
        return []


def _sup(cat: str, detail: str | None, af: float) -> dict:
    return {
        "WATER_SUPPLY": cat,
        "ADDITIONAL_WATER_SUPPLY_DETAIL": detail,
        "ACTUAL_VOLUME_AF": af,
        "WATER_SUPPLIER_NAME": "Test",
    }


@pytest.fixture()
def uwmp() -> _StubUwmp:
    return _StubUwmp(
        pwsid_org={"CA1910067": "100", "CA3810011": "200"},
        supplies={
            # LADWP-like: MWD import + Owens surface + groundwater
            "100": [
                _sup(
                    "Purchased or Imported Water", "Metropolitan Water District (Colorado/SWP)", 300
                ),
                _sup("Surface water", "Los Angeles Aqueduct (Owens)", 100),
                _sup("Groundwater", "San Fernando Basin", 100),
            ],
            # SFPUC-like: purchased from its own regional (wholesale) system
            "200": [
                _sup("Purchased or Imported  Water", "SFPUC Regional Water System", 970),
                _sup("Groundwater", "Westside Basin", 30),
            ],
        },
    )


def test_pwsid_to_org(uwmp: _StubUwmp) -> None:
    assert uwmp.org_id_for("CA1910067") == "100"
    assert uwmp.org_id_for("CA0000000") is None


def test_import_vs_wholesale_classification(uwmp: _StubUwmp) -> None:
    # LADWP: the MWD purchase is an import (keyword) — not wholesale.
    ladwp = uwmp.supply_mix("CA1910067")
    assert ladwp is not None
    assert ladwp.import_fraction == pytest.approx(0.60, abs=1e-3)  # 300/500
    assert ladwp.wholesale_fraction == pytest.approx(0.0)
    assert any("Metropolitan" in s for s in ladwp.import_sources)

    # SFPUC: purchased from its own regional system is a WHOLESALE transfer
    # (no import keyword) — flagged for basin resolution, not an import.
    sf = uwmp.supply_mix("CA3810011")
    assert sf is not None
    assert sf.wholesale_fraction == pytest.approx(970 / 1000, abs=1e-3)
    assert sf.import_fraction == pytest.approx(0.0)
    assert "SFPUC Regional Water System" in sf.wholesale_sellers


def test_classify_purchased_detail_keywords() -> None:
    assert _classify_purchased_detail("CVP Contract Water") == "import"
    assert _classify_purchased_detail("Article 21 Water") == "import"  # SWP
    assert _classify_purchased_detail("Colorado River Aqueduct") == "import"
    assert _classify_purchased_detail("City of Sacramento") == "wholesale"
    assert _classify_purchased_detail(None) == "wholesale"


def test_import_resellers_reclassified() -> None:
    # MWD member agencies / SWP contractors resell imported water -> import, not
    # unresolved wholesale (proposal 0009 Phase 0).
    assert _classify_purchased_detail("San Diego County Water Authority") == "import"
    assert _classify_purchased_detail("Purchases from AVEK") == "import"
    assert _classify_purchased_detail("Municipal Water District of Orange County") == "import"
    assert _classify_purchased_detail("Three Valleys Municipal Water District") == "import"
    assert _classify_purchased_detail("From SDCWA (includes raw and drinking water)") == "import"
    # A genuine surface wholesaler is still wholesale.
    assert _classify_purchased_detail("Modesto Irrigation District") == "wholesale"


def test_swp_written_other_ways_is_import() -> None:
    # UWMP 2020 details that name the State Water Project without "SWP" or
    # "State Water Project" (Vacaville, Santa Barbara).
    assert _classify_purchased_detail("State Project Water") == "import"
    assert _classify_purchased_detail("Table A Allocation.  See Note 1.") == "import"


@pytest.mark.parametrize(
    "detail",
    [
        "West Basin Municipal Water District",
        "Western Municipal Water District - Mills WTP",
        "IEUA",
        "Water Facilities Authority (WFA)",
        "Purchased from Zone 7 Water Agency",
        "Supplier: Imperial Irrigation District",
        "Treated IID water",
        "KCWA",
        "SGPWA",
        "CCWA and the City of Santa Maria",
        "Groundwater recharge, purchased from MWA",
        "Purchased from CCWD",
    ],
)
def test_more_import_resellers(detail: str) -> None:
    # Resellers of imported water as UWMP 2020 Table 6-8 writes them.
    assert _classify_purchased_detail(detail) == "import"


def test_reclamation_is_not_assumed_to_be_cvp() -> None:
    # Reclamation also runs local projects (Cachuma), so USBR stays wholesale.
    assert _classify_purchased_detail("United States Bureau of Reclamation (USBR)") == "wholesale"


def test_surface_is_modelled_candidate(uwmp: _StubUwmp) -> None:
    ladwp = uwmp.supply_mix("CA1910067")
    surface = [s for s in ladwp.sources if s.classification == "surface"]
    assert len(surface) == 1 and surface[0].modelled is True


def test_unmapped_pwsid_returns_none(uwmp: _StubUwmp) -> None:
    assert uwmp.supply_mix("CA0000000") is None


def test_live_disabled_raises() -> None:
    with pytest.raises(RuntimeError, match="live query is disabled"):
        CnraUwmpSource(allow_live_query=False).supply_mix("CA1910067")


def test_describe_serialisable(uwmp: _StubUwmp) -> None:
    import json

    json.dumps(uwmp.describe())
