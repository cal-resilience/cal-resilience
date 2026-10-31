"""Unit tests for :mod:`cal_resilience.portfolio.agency_groups`.

Covers:

* YAML parsing (good shapes, missing fields, bad strategy, empty literal)
* The default ``config/agency_groups.yaml`` shape -- every banner loads
* :func:`resolve_agency` for the four paths: literal banner,
  prefix-with-live, prefix-fallback, non-banner passthrough
* Case-insensitive banner-name lookup
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cal_resilience.portfolio.agency_groups import (
    DEFAULT_AGENCY_GROUPS_PATH,
    AgencyGroup,
    AgencyGroupsError,
    load_agency_groups,
    resolve_agency,
)

# ---------------------------------------------------------------------------
# load_agency_groups -- happy path + default file
# ---------------------------------------------------------------------------


class TestLoadAgencyGroupsDefault:
    def test_default_file_exists_and_loads(self) -> None:
        groups = load_agency_groups()
        assert "CDCR" in groups
        assert "DSH" in groups
        assert "CSU" in groups
        assert "UC" in groups
        assert "Caltrans" in groups
        assert "Parks" in groups

    def test_cdcr_is_prefix_strategy(self) -> None:
        groups = load_agency_groups()
        cdcr = groups["CDCR"]
        assert cdcr.strategy == "prefix"
        assert cdcr.match == "CDCR -"
        # Fallback list is documented
        assert len(cdcr.institutions) >= 5

    def test_csu_is_literal_with_23_campuses(self) -> None:
        groups = load_agency_groups()
        csu = groups["CSU"]
        assert csu.strategy == "literal"
        assert csu.match is None
        # 23 CSU campuses per proposal 0005 v2
        assert len(csu.institutions) == 23

    def test_default_path_constant_resolves_to_real_file(self) -> None:
        assert DEFAULT_AGENCY_GROUPS_PATH.exists()


# ---------------------------------------------------------------------------
# load_agency_groups -- validation
# ---------------------------------------------------------------------------


class TestLoadAgencyGroupsValidation:
    def _write_yaml(self, tmp_path: Path, content: str) -> Path:
        p = tmp_path / "agency_groups.yaml"
        p.write_text(content)
        return p

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_agency_groups(tmp_path / "does_not_exist.yaml")

    def test_top_level_must_be_mapping(self, tmp_path: Path) -> None:
        p = self._write_yaml(tmp_path, "- one\n- two\n")
        with pytest.raises(AgencyGroupsError, match="must be a mapping"):
            load_agency_groups(p)

    def test_banner_spec_must_be_mapping(self, tmp_path: Path) -> None:
        p = self._write_yaml(tmp_path, "CDCR: not_a_mapping\n")
        with pytest.raises(AgencyGroupsError, match="must be a mapping"):
            load_agency_groups(p)

    def test_unknown_strategy_rejected(self, tmp_path: Path) -> None:
        p = self._write_yaml(
            tmp_path,
            "CDCR:\n  strategy: regex\n  institutions: [a]\n",
        )
        with pytest.raises(AgencyGroupsError, match="unknown strategy"):
            load_agency_groups(p)

    def test_prefix_strategy_without_match_rejected(self, tmp_path: Path) -> None:
        p = self._write_yaml(
            tmp_path,
            "CDCR:\n  strategy: prefix\n  institutions: [a]\n",
        )
        with pytest.raises(AgencyGroupsError, match="missing required 'match'"):
            load_agency_groups(p)

    def test_literal_with_no_institutions_rejected(self, tmp_path: Path) -> None:
        p = self._write_yaml(
            tmp_path,
            "EMPTY:\n  strategy: literal\n  institutions: []\n",
        )
        with pytest.raises(AgencyGroupsError, match="no institutions"):
            load_agency_groups(p)

    def test_institutions_must_be_list(self, tmp_path: Path) -> None:
        p = self._write_yaml(
            tmp_path,
            'CDCR:\n  strategy: literal\n  institutions: "not a list"\n',
        )
        with pytest.raises(AgencyGroupsError, match="must be a list"):
            load_agency_groups(p)


# ---------------------------------------------------------------------------
# resolve_agency
# ---------------------------------------------------------------------------


@pytest.fixture()
def groups() -> dict[str, AgencyGroup]:
    """In-memory banner inventory for resolution tests -- avoids the YAML
    parse cost and stays independent of the default file's exact values."""
    return {
        "CDCR": AgencyGroup(
            name="CDCR",
            strategy="prefix",
            match="CDCR -",
            institutions=("CDCR - SAN QUENTIN", "CDCR - FOLSOM"),
        ),
        "CSU": AgencyGroup(
            name="CSU",
            strategy="literal",
            match=None,
            institutions=("CSU, FRESNO", "CSU, POMONA"),
        ),
    }


class TestResolveAgencyLiteralBanner:
    def test_returns_documented_institutions(self, groups: dict[str, AgencyGroup]) -> None:
        assert resolve_agency("CSU", groups) == ["CSU, FRESNO", "CSU, POMONA"]

    def test_case_insensitive_banner_lookup(self, groups: dict[str, AgencyGroup]) -> None:
        assert resolve_agency("csu", groups) == ["CSU, FRESNO", "CSU, POMONA"]
        assert resolve_agency("CsU", groups) == ["CSU, FRESNO", "CSU, POMONA"]

    def test_available_agencies_ignored_for_literal(self, groups: dict[str, AgencyGroup]) -> None:
        """Literal strategy does not consult the live list -- the YAML is
        authoritative."""
        live = ["CSU, FRESNO", "CSU, POMONA", "CSU, NEW CAMPUS"]
        assert resolve_agency("CSU", groups, available_agencies=live) == [
            "CSU, FRESNO",
            "CSU, POMONA",
        ]


class TestResolveAgencyPrefixBanner:
    def test_prefix_discovery_returns_matching_live_agencies(
        self, groups: dict[str, AgencyGroup]
    ) -> None:
        live = [
            "CDCR - SAN QUENTIN",
            "CDCR - FOLSOM",
            "CDCR - NEW PRISON",
            "OTHER AGENCY",
        ]
        resolved = resolve_agency("CDCR", groups, available_agencies=live)
        # Sorted alphabetically by the resolver
        assert resolved == ["CDCR - FOLSOM", "CDCR - NEW PRISON", "CDCR - SAN QUENTIN"]

    def test_prefix_falls_back_to_documented_when_no_live_list(
        self, groups: dict[str, AgencyGroup]
    ) -> None:
        assert resolve_agency("CDCR", groups) == [
            "CDCR - SAN QUENTIN",
            "CDCR - FOLSOM",
        ]

    def test_prefix_falls_back_when_live_list_misses_everything(
        self, groups: dict[str, AgencyGroup]
    ) -> None:
        """If the live SPI snapshot doesn't contain the expected prefix
        at all (e.g. SPI schema drift), the resolver logs and falls
        back to the documented fallback rather than returning [] which
        would silently produce a zero-facility portfolio."""
        live = ["TOTALLY UNRELATED AGENCY"]
        assert resolve_agency("CDCR", groups, available_agencies=live) == [
            "CDCR - SAN QUENTIN",
            "CDCR - FOLSOM",
        ]


class TestResolveAgencyNonBanner:
    def test_unknown_name_treated_as_literal_passthrough(
        self, groups: dict[str, AgencyGroup]
    ) -> None:
        """An agency name that isn't a banner is returned as a one-element
        list so the downstream SPI loader's case-insensitive substring
        filter can handle it the way the v0.1 ``agency`` parameter did."""
        assert resolve_agency("PARKS & RECREATION, DEPT OF", groups) == [
            "PARKS & RECREATION, DEPT OF"
        ]

    def test_unknown_name_passthrough_ignores_available_agencies(
        self, groups: dict[str, AgencyGroup]
    ) -> None:
        live = ["PARKS & RECREATION, DEPT OF", "OTHER"]
        assert resolve_agency("PARKS", groups, available_agencies=live) == ["PARKS"]
