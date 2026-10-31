#!/usr/bin/env python
"""Build a GageID -> river/reservoir reference for the 142 Noah-MP basins.

The surface crosswalk (proposal 0009) maps a utility's surface-source or
wholesale-seller NAME to a Noah-MP GageID. To do that a human/agent needs to know
what each GageID *is*. This builds that reference:
  * the 103 numeric GageIDs -> USGS station name (fetched from the USGS site
    service),
  * the 39 named reservoir codes -> reservoir + river (a curated decode of the
    CDCR-style codes).
Output: config/noah_mp_gage_reference.yaml — a reviewable, committed reference.

    conda run -n cal-resilience python scripts/build_noah_mp_gage_reference.py
"""

from __future__ import annotations

import urllib.request
from pathlib import Path
from urllib.parse import urlencode

import yaml

from cal_resilience.data_sources import get_source, load_builtin_data_sources

OUT = Path("config/noah_mp_gage_reference.yaml")
USGS_SITE = "https://waterservices.usgs.gov/nwis/site/"

# Curated decode of the 39 named (CDCR-style reservoir) GageIDs -> (reservoir, river).
NAMED: dict[str, tuple[str, str]] = {
    "SHA": ("Shasta", "Sacramento River"),
    "ORO": ("Oroville", "Feather River"),
    "FOL": ("Folsom", "American River"),
    "NML": ("New Melones", "Stanislaus River"),
    "DNP": ("Don Pedro", "Tuolumne River"),
    "TLG": ("La Grange / Hetch Hetchy", "Tuolumne River"),
    "EXC": ("Exchequer (McClure)", "Merced River"),
    "MIL": ("Millerton (Friant)", "San Joaquin River"),
    "PNF": ("Pine Flat", "Kings River"),
    "TRM": ("Terminus (Kaweah)", "Kaweah River"),
    "ISB": ("Isabella", "Kern River"),
    "PAR": ("Pardee", "Mokelumne River"),
    "NHG": ("New Hogan", "Calaveras River"),
    "CLE": ("Trinity/Clear Creek", "Trinity River"),
    "FTO": ("Full Natural Flow", "Tuolumne River"),
    "MHB": ("McClure/Merced area", "Merced River"),
    "MKM": ("Mokelumne", "Mokelumne River"),
    "MRC": ("Merced", "Merced River"),
    "SCC": ("Stony/Sacramento area", "Sacramento River"),
    "TNL": ("Tulloch/New Melones area", "Stanislaus River"),
    "YRS": ("New Bullards Bar (Yuba)", "Yuba River"),
    # Owens Valley / LA Aqueduct subbasins.
    "Bishop": ("Owens Valley - Bishop", "Owens River"),
    "BigPine": ("Owens Valley - Big Pine", "Owens River"),
    "Laws": ("Owens Valley - Laws", "Owens River"),
    "LongValley": ("Owens Valley - Long Valley", "Owens River"),
    "RoundValley": ("Owens Valley - Round Valley", "Owens River"),
    "MtnBishop": ("Owens headwaters - Bishop Ck", "Owens River"),
    "MtnBigPine": ("Owens headwaters - Big Pine Ck", "Owens River"),
    "MtnLaws": ("Owens headwaters - Laws", "Owens River"),
    "MtnLongValley": ("Owens headwaters - Long Valley", "Owens River"),
    "MtnRoundValley": ("Owens headwaters - Round Valley", "Owens River"),
    "MtnAlabamaGatesToHaiwee": ("Owens - Alabama Gates to Haiwee", "Owens River"),
    "MtnTinemahaToAlabamaGates": ("Owens - Tinemaha to Alabama Gates", "Owens River"),
    "Mtn0048": ("Owens headwaters - reach 0048", "Owens River"),
    "OwensBasinSelectedMtnTribs": ("Owens - selected Mtn tributaries", "Owens River"),
    "OwensBasinTo0047": ("Owens basin to reach 0047", "Owens River"),
    "OwensBasinTo0048": ("Owens basin to reach 0048", "Owens River"),
    "TinemahaTo0047": ("Owens - Tinemaha to 0047", "Owens River"),
    "TinemahaToHaiwee": ("Owens - Tinemaha to Haiwee", "Owens River"),
}


def _fetch_usgs_names(sites: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    # Batch in groups of ~100 to keep the URL sane.
    for i in range(0, len(sites), 100):
        chunk = sites[i : i + 100]
        params = {"sites": ",".join(chunk), "format": "rdb", "siteStatus": "all"}
        url = f"{USGS_SITE}?{urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=90) as fh:
                text = fh.read().decode("utf-8", "replace")
        except Exception as exc:
            print(f"  USGS fetch failed for chunk {i}: {exc}", flush=True)
            continue
        # RDB: comment lines start with '#', then a header row, then a types row.
        lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
        if len(lines) < 2:
            continue
        header = lines[0].split("\t")
        try:
            i_no = header.index("site_no")
            i_nm = header.index("station_nm")
        except ValueError:
            continue
        for ln in lines[2:]:
            cols = ln.split("\t")
            if len(cols) > max(i_no, i_nm):
                out[cols[i_no]] = cols[i_nm]
    return out


def main() -> int:
    load_builtin_data_sources()
    gages = sorted(get_source("noah_mp_basins").list_gage_ids())
    numeric = [g for g in gages if g.replace("-", "").isdigit()]
    usgs = _fetch_usgs_names(numeric)
    ref: dict[str, dict] = {}
    for g in gages:
        if g in NAMED:
            reservoir, river = NAMED[g]
            ref[g] = {"kind": "named_reservoir", "name": reservoir, "river": river}
        elif g in usgs:
            ref[g] = {"kind": "usgs_gage", "name": usgs[g], "river": None}
        else:
            ref[g] = {"kind": "unknown", "name": None, "river": None}

    n_named = sum(1 for v in ref.values() if v["kind"] == "named_reservoir")
    n_usgs = sum(1 for v in ref.values() if v["kind"] == "usgs_gage")
    n_unk = sum(1 for v in ref.values() if v["kind"] == "unknown")
    OUT.write_text(
        "# Noah-MP GageID -> river/reservoir reference (proposal 0009, surface crosswalk).\n"
        "# named_reservoir: curated decode of the CDCR-style codes.\n"
        "# usgs_gage: station_nm fetched from the USGS site service (waterservices.usgs.gov).\n"
        "# Use this to map a utility's UWMP surface-source name -> the right GageID.\n\n"
        + yaml.safe_dump({"gages": ref}, sort_keys=True, allow_unicode=True)
    )
    print(
        f"wrote {OUT}: {len(ref)} gages ({n_named} named reservoirs, {n_usgs} USGS-named, "
        f"{n_unk} unknown)",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
