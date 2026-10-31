"""PWSID -> Noah-MP source-basin mapping loader (v0.3 water supply).

Loads the curated, UWMP-calibrated ``config/water_supply_sources.yaml`` — the
second link in the attribution chain (facility -> PWSID via SABL -> source
basin(s) via this map -> Noah-MP drought). Applies and validates the
**expected-impact "B2"** schema (see ``docs/methods/water_supply_drought.md``
and issue R5, #95):

* each source carries an allocation ``share`` (a load-bearing weight on *total*
  supply), a ``modelled`` flag, and a ``kind`` (``surface`` | ``groundwater`` |
  ``import``),
* imported/unmodellable supply (Colorado, SWP) is kept for the share accounting
  but excluded from scoring, surfaced as an explicit ``unassessed_fraction``,
* **groundwater** supply is *not* a Noah-MP surface-runoff basin and is *not* an
  unassessable import: it is assessed by the parallel DWR SGMA branch (a storage
  quantity structurally distinct from runoff — see the calibration memo Q9.6), so
  it is excluded from both the modelled B2 sum and the unassessed fraction and is
  tracked in its own ``groundwater_fraction``,
* shares across all sources must sum to 1.0.

This is config, not an external provider, so it is a plain loader rather than a
registered :class:`DataSource`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

DEFAULT_SOURCES_PATH = Path("config/water_supply_sources.yaml")
_SHARE_SUM_TOL = 1e-6

# Supply-source kinds. ``surface`` is a Noah-MP runoff basin scored by the B2
# sum; ``groundwater`` is assessed by the parallel DWR SGMA branch (never folded
# into B2, Q9.6); ``import`` is unassessable (Colorado/SWP — needs CalSim).
_VALID_KINDS = frozenset({"surface", "groundwater", "import"})


@dataclass(frozen=True)
class BasinSource:
    """One source of supply for a utility."""

    basin: str  # a Noah-MP GageID (surface) / B118 basin number (groundwater) /
    #             an import label otherwise
    share: float  # fraction of *total* supply, [0, 1]
    modelled: bool  # True if `basin` is a Noah-MP GageID scored by the B2 sum
    kind: str = "surface"  # surface | groundwater | import


@dataclass(frozen=True)
class SourceMapping:
    """The resolved supply-source mix for one PWSID."""

    pwsid: str
    utility_name: str
    sources: tuple[BasinSource, ...]
    uwmp_reference: str | None
    source_mix_caveat: str | None

    @property
    def modelled_sources(self) -> tuple[BasinSource, ...]:
        return tuple(s for s in self.sources if s.modelled)

    @property
    def groundwater_sources(self) -> tuple[BasinSource, ...]:
        """Groundwater sources — assessed by the parallel SGMA branch, never in
        the B2 runoff sum (Q9.6)."""
        return tuple(s for s in self.sources if s.kind == "groundwater")

    @property
    def unassessed_sources(self) -> tuple[BasinSource, ...]:
        """Truly unassessable supply (imports). Groundwater is excluded — it is
        assessed by the SGMA branch, not left unassessed."""
        return tuple(s for s in self.sources if not s.modelled and s.kind != "groundwater")

    @property
    def modelled_fraction(self) -> float:
        """Σ share over modelled basins — the fraction of total supply scored."""
        return float(sum(s.share for s in self.modelled_sources))

    @property
    def groundwater_fraction(self) -> float:
        """Σ share over groundwater sources — the fraction assessed by SGMA."""
        return float(sum(s.share for s in self.groundwater_sources))

    @property
    def unassessed_fraction(self) -> float:
        """Fraction of total supply Noah-MP cannot model and SGMA does not cover
        (imports — Colorado, SWP)."""
        return float(sum(s.share for s in self.unassessed_sources))


class WaterSupplySources:
    """Loader + lookup over ``config/water_supply_sources.yaml`` plus any separate
    reviewed **batch tiers** (e.g. the eAR-derived small-system batch, a
    lower-confidence tier kept in its own file). When the default config is
    loaded, sibling ``water_supply_sources_*.yaml`` files are merged in; the
    primary (hand-curated / UWMP) entry wins on any PWSID conflict."""

    def __init__(self, path: str | Path | None = DEFAULT_SOURCES_PATH) -> None:
        self._path = Path(path) if path is not None else DEFAULT_SOURCES_PATH
        by = self._load(self._path)
        primary = set(by)
        # Merge separate batch tiers only for the default config (keeps tests that
        # pass an explicit tmp path hermetic).
        if self._path == DEFAULT_SOURCES_PATH:
            self._merge_tiers(by, primary, self._path.parent.glob(self._path.stem + "_*.yaml"))
        self._by_pwsid: dict[str, SourceMapping] = by

    def _merge_tiers(self, by: dict[str, SourceMapping], primary: set[str], tier_paths) -> None:
        """Merge batch tiers into ``by`` under an explicit precedence rule.

        The primary (hand-curated / UWMP) file always wins a PWSID conflict with a
        tier. Two *tiers* defining the same PWSID is an error: the old merge let
        the alphabetically-first filename win, so precedence was decided by a file
        name nobody chose for that purpose. Resolve such a conflict by deleting the
        PWSID from one tier (or promoting it into the primary file).
        """
        tier_of: dict[str, str] = {}
        for batch in sorted(tier_paths):
            for pwsid, entry in self._load(batch).items():
                if pwsid in primary:
                    continue  # primary wins
                if pwsid in tier_of:
                    raise ValueError(
                        f"{pwsid} is defined in two batch tiers ({tier_of[pwsid]} and "
                        f"{batch.name}). Tier-vs-tier conflicts are not resolved by "
                        f"filename order; remove it from one tier or promote it into "
                        f"the primary file."
                    )
                tier_of[pwsid] = batch.name
                by[pwsid] = entry

    def _load(self, path: Path) -> dict[str, SourceMapping]:
        with open(path) as fh:
            raw = yaml.safe_load(fh) or {}
        out: dict[str, SourceMapping] = {}
        for pwsid, entry in raw.items():
            out[str(pwsid)] = _parse_entry(str(pwsid), entry)
        return out

    def lookup(self, pwsid: str) -> SourceMapping | None:
        """Return the source mapping for ``pwsid``, or ``None`` if unmapped."""
        return self._by_pwsid.get(pwsid)

    def __contains__(self, pwsid: object) -> bool:
        return pwsid in self._by_pwsid

    def pwsids(self) -> list[str]:
        return sorted(self._by_pwsid)


def _parse_entry(pwsid: str, entry: object) -> SourceMapping:
    if not isinstance(entry, dict):
        raise ValueError(f"water_supply_sources[{pwsid!r}] must be a mapping, got {type(entry)}")
    raw_sources = entry.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError(f"water_supply_sources[{pwsid!r}] must list at least one source")

    sources: list[BasinSource] = []
    for i, s in enumerate(raw_sources):
        if not isinstance(s, dict) or "basin" not in s or "share" not in s:
            raise ValueError(
                f"water_supply_sources[{pwsid!r}].sources[{i}] needs 'basin' and 'share'"
            )
        share = float(s["share"])
        if not (0.0 <= share <= 1.0):
            raise ValueError(
                f"water_supply_sources[{pwsid!r}].sources[{i}] share {share} out of [0,1]"
            )
        modelled = bool(s.get("modelled", False))
        kind = _resolve_kind(pwsid, i, s.get("kind"), modelled)
        sources.append(
            BasinSource(basin=str(s["basin"]), share=share, modelled=modelled, kind=kind)
        )

    total = sum(s.share for s in sources)
    if abs(total - 1.0) > _SHARE_SUM_TOL:
        raise ValueError(
            f"water_supply_sources[{pwsid!r}] shares sum to {total:.6f}, must sum to 1.0 "
            f"(modelled + imports). Fix the UWMP allocation in the YAML."
        )

    return SourceMapping(
        pwsid=pwsid,
        utility_name=str(entry.get("utility_name", pwsid)),
        sources=tuple(sources),
        uwmp_reference=_opt_str(entry.get("uwmp_reference")),
        source_mix_caveat=_opt_str(entry.get("source_mix_caveat")),
    )


def _resolve_kind(pwsid: str, i: int, raw_kind: object, modelled: bool) -> str:
    """Resolve a source's ``kind``. When absent it defaults to ``surface`` for a
    modelled Noah-MP basin and ``import`` otherwise (backward-compatible with the
    pre-groundwater YAML). A ``groundwater`` source must be ``modelled: false`` —
    it is scored by the SGMA branch, not the B2 runoff sum (Q9.6)."""
    if raw_kind is None:
        return "surface" if modelled else "import"
    kind = str(raw_kind).strip().lower()
    if kind not in _VALID_KINDS:
        raise ValueError(
            f"water_supply_sources[{pwsid!r}].sources[{i}] kind {kind!r} not in "
            f"{sorted(_VALID_KINDS)}"
        )
    if kind == "groundwater" and modelled:
        raise ValueError(
            f"water_supply_sources[{pwsid!r}].sources[{i}] groundwater source must be "
            f"'modelled: false' — groundwater is scored by the parallel SGMA branch, "
            f"not the B2 runoff sum (calibration memo Q9.6)"
        )
    if kind == "surface" and not modelled:
        raise ValueError(
            f"water_supply_sources[{pwsid!r}].sources[{i}] surface source must be "
            f"'modelled: true' (it is a Noah-MP runoff basin scored by B2)"
        )
    return kind


def _opt_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
