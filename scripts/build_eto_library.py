#!/usr/bin/env python
"""Build the projected reference-ETo dataset at CIMIS station locations (#257).

The release artefact described in #257: daily ASCE-EWRI (2005) reference
evapotranspiration for a grass surface, computed from LOCA2-Hybrid downscaled
projections at DWR CIMIS weather-station coordinates.

**This is not the statewide facility assessment.** It samples ~261 station
points, not 26,206 facilities, and needs only the station-cell cache. Nothing
about the facility portfolio, the drought cutoff or the water-supply work
touches it.

What run 015 left on disk is **ssp3-7.0 only**, plus the scenario-independent
historical baseline: the prefetch had no ``--scenario`` flag until #297, so it
could not have fetched anything else. Building the default three scenarios
against that cache skips every station, because the cache gate below demands
all six variables for *every* requested (horizon, scenario). Fetch the other
two first -- ``scripts/run_eto_library_ec2.sh`` does it -- or pass
``--scenarios ssp3-7.0`` for the half that is ready.

What it writes
--------------
Three files, smallest first, because the useful product is a climatology rather
than 77 million daily member-values:

``eto_annual.csv``
    One row per (station, horizon): ensemble percentiles of the annual ETo
    total, plus the count of members. ~780 rows.

``eto_monthly_climatology.csv``
    One row per (station, horizon, month): ensemble percentiles of the mean
    daily ETo in that calendar month. ~9,400 rows. This is the file most users
    want -- it carries the seasonal cycle, which is the part run 015 showed the
    model reproduces well (r = 0.976 on monthly means).

``daily.csv`` (only with ``--daily``)
    Daily ETo per station per (scenario, horizon), at the same five
    percentiles as the files above. **~20 M rows** -- 261 stations x 7
    combinations x ~30 years of days. (The figure was ~8.5 M while the build
    shipped a single scenario; three SSPs is seven combinations, not three.)

    Offered because some uses need a series rather than a climatology, but read
    two caveats, because five percentile series invite the misreading more than
    one median did.

    **A percentile series is not a member.** The percentile is taken across
    members independently on each day, so the series tracks a rotating envelope
    that no model produced -- it is not any run's dry year. Its day-to-day
    variability is damped relative to every member, because the members do not
    put their wet and dry days on the same dates. Driving a water balance with
    any of these series will understate extremes.

    **Percentiles do not commute with summation.** Summing daily ``eto_mm_p83``
    over a year does NOT give ``annual_mm_p83``. The annual file takes the
    percentile over each member's annual total; the daily file takes it per
    day. The daily sum is systematically larger than the annual p83 and
    systematically smaller than the annual p5. The monthly-vs-annual
    reconstruction check that holds for this dataset must NOT be extended to
    daily.

Percentiles follow ``ensemble_handling.md`` decision 1: 17/50/83 primary with a
5/95 overlay, **one vote per GCM** (decision 2). Each model's value is its
``r1i1p1f1`` run's, else the median of its runs, at every resolution (annual
total, monthly mean, daily value) before the percentile is taken.

Two properties that are easy to get wrong
-----------------------------------------
**ETo is computed per GCM member, then percentiles are taken.** Penman-Monteith
is nonlinear, so the equation evaluated at the mean of its arguments is not the
mean of the equation. Averaging the inputs first would produce plausible numbers
that are quietly wrong.

**Members are matched by GCM label, never by position.** The six variables
publish different member counts, so ``isel(simulation=k)`` addresses a different
model in each array and past the end of the shortest.

Coastal stations are sampled from a substitute cell
--------------------------------------------------
CIMIS stations sit where irrigation matters, and on the coast that means piers,
bluffs and spits. Four of the 261 -- Point San Pedro (Marin), Torrey Pines (San
Diego), Pacific Grove (Monterey) and Santa Barbara II -- snap to a LOCA2 cell
that is entirely ocean. An ocean cell carries no data whatsoever:
not zeros, not a land-sea mask to test, simply nothing to read.

The framework's answer is a capped nearest-land-cell substitution
(``off_grid_facilities.md``, #199). The prefetch probes each cell, finds the
nearest land cell within the cap, warms *that* cell, and writes its decision to
``data/interim/off_grid_substitutes.yaml``. Everything downstream reads the
census so it samples the cell that was actually warmed. All four stations here
resolved at ONE RING -- 2.74, 2.87, 2.92 and 3.48 km, against a 1/32° grid of
~3.1 km. That is the cap's justification: a displacement of one grid cell is
inside the method's own resolution, and beyond it the framework refuses rather
than guesses. Nothing here relaxes the cap.

This script did not read the census until #300. It snapped each station's own
coordinate, looked for a cache entry at a cell nobody had warmed, found none,
and dropped the station -- while the data sat on disk at the substitute cell.
The first full build reported "4 station(s) not cached" and shipped 257. The
loss was not random: every one was coastal, and coastal is exactly where the
validation found the largest daily-vs-hourly gap (-0.088 mm/day, against -0.013
in the desert), so the four stations that fell out were the four most
informative about the convention's limits.

What the substitution does and does not move:

* **Moves** the climate sampling point. ``sample_lat``/``sample_lon`` in the
  output record it.
* **Does not move** the station's identity. ``lat``/``lon`` stay the true
  station position, so a join against a CIMIS station list still works.
* **Does not move** elevation. ``elev_m`` enters Penman-Monteith through
  atmospheric pressure and belongs to the *station* -- the instrument this
  dataset is anchored to -- not to whichever cell supplied the weather.

Every row carries ``off_grid_substituted``; the four substituted stations also
carry ``substitute_displacement_km`` and ``substitute_source``. A user who
wants the strict subset can filter ``off_grid_substituted == False`` and get
the 257-station dataset back exactly. ``--no-substitutes`` reproduces the old
behaviour.

**Treat the four as sampled at reduced fidelity, not as equals -- and not as
inflated.** A cell one ring inland sits on the warm side of the marine-layer
boundary, the steepest ETo gradient in the state, so the expectation is that
they read high. Measured against the built dataset they do not: all four are at
the bottom of their neighbourhoods, because one ring inland on this coast is
still a shoreline cell. The bias relative to the station's TRUE position is
unverifiable by construction -- there is no on-grid value there to compare
against, which is why a substitute was needed at all.

Their warming signal is also muted (-0.7% to +11.6% baseline to end-century
ssp5-8.5, against a +13.0% on-grid median). That was checked and is a coastal
pattern rather than a substitution artefact: the most muted station in the whole
dataset, Port Hueneme at -1.79%, was never substituted. See
docs/methods/projected_eto_dataset.md.

Ensemble and scenario limits
----------------------------
PM needs six LOCA2 variables, and their intersection is smaller than the
framework's usual ensemble -- **and it differs by scenario**:

===========  ======  ===========
scenario     models  simulations
===========  ======  ===========
historical        9           31
ssp2-4.5          9           16
ssp3-7.0          8           25
ssp5-8.5          9           17
===========  ======  ===========

against 15 models / 70 simulations for the temperature-only variables.
``HadGEM3-GC31-LL`` publishes the full PM set for ssp245 and ssp585 but not for
ssp370, which is why ssp370 has one model fewer. Percentiles are taken over
**models**, one vote each, so the simulation counts do not weigh in: a model's
extra realisations collapse to one value first.

Each row's ``n_members`` is the number of models its percentiles were taken
over; ``n_runs`` is the number of simulations that went in. Percentiles
here are not comparable member-for-member with the framework's other
projections, nor across scenarios within this dataset.

Read ``docs/methods/projected_eto_dataset.md`` before publishing: it carries the
+5.5% high bias against CIMIS, the daily-vs-hourly convention that runs the
other way, and the 95-station validation limit. Those must ship with the data.

Usage::

    python scripts/build_eto_library.py --out-dir dist/eto_library
    python scripts/build_eto_library.py --out-dir dist/eto_library --daily
    python scripts/build_eto_library.py --stations 5 --out-dir /tmp/smoke
"""

from __future__ import annotations

import argparse
import io
import os
import pathlib
import re
import sys
import time

import numpy as np
import pandas as pd

from cal_resilience.hazards._ensemble import collapse_rows_to_gcm, collapse_to_gcm, gcm_of

STATION_LIST = "pub2/CIMIS Stations List (January20).xlsx"

#: The six variables ASCE PM needs. No precipitation term -- `pr` is a SPEI
#: input and rides along in the drought prefetch, unused here.
PM_VARIABLES = ("tasmin", "tasmax", "rsds", "hursmin", "hursmax", "wspeed")

#: All three SSPs LOCA2 publishes, not just the one the drought hazard scores.
#:
#: This is where the ETo library can do better than the weather library. That
#: one ships ssp2-4.5 and ssp5-8.5 as six-file **warming-level bridges** rather
#: than real runs, because Cal-Adapt's WRF dynamical downscaling only publishes
#: ssp370 (proposal 0003 Q5). ETo is built on LOCA2 statistical downscaling,
#: which publishes all three -- so these are real scenario runs and the bridge
#: framing does not apply.
SCENARIOS: tuple[str, ...] = ("ssp2-4.5", "ssp3-7.0", "ssp5-8.5")

#: (horizon, start, end) for the projection horizons, applied to each scenario.
PROJECTION_HORIZONS: tuple[tuple[str, int, int], ...] = (
    ("mid_century", 2031, 2060),
    ("end_century", 2070, 2099),
)

#: The historical baseline is scenario-independent and computed once.
BASELINE = ("baseline", "historical", 1961, 1990)


def horizons_for(scenarios: tuple[str, ...]) -> list[tuple[str, str, int, int]]:
    """(horizon, scenario, start, end), baseline first.

    The baseline appears ONCE regardless of how many scenarios are requested:
    it is the historical run, shared by all of them. Emitting it per scenario
    would triple the compute and imply three different baselines.
    """
    out = [BASELINE]
    out.extend((h, sc, y0, y1) for sc in scenarios for h, y0, y1 in PROJECTION_HORIZONS)
    return out


def _connect():
    import paramiko

    missing = [
        v
        for v in ("CIMIS_SFTP_HOST", "CIMIS_SFTP_USER", "CIMIS_SFTP_PASS")
        if not os.environ.get(v)
    ]
    if missing:
        raise SystemExit(f"missing environment variable(s): {', '.join(missing)}")
    last: Exception | None = None
    for attempt in range(1, 6):
        transport = paramiko.Transport((os.environ["CIMIS_SFTP_HOST"], 22))
        try:
            transport.connect(
                username=os.environ["CIMIS_SFTP_USER"], password=os.environ["CIMIS_SFTP_PASS"]
            )
            return transport, paramiko.SFTPClient.from_transport(transport)
        except (EOFError, paramiko.SSHException) as exc:
            last = exc
            transport.close()
            if attempt < 5:
                time.sleep(2**attempt)
    raise SystemExit(f"no SFTP session after 5 attempts: {last!r}")


def _stations() -> pd.DataFrame:
    """Station number -> name / county / lat / lon / elevation."""
    transport, sftp = _connect()
    try:
        buf = io.BytesIO()
        sftp.getfo(STATION_LIST, buf)
    finally:
        transport.close()
    buf.seek(0)
    df = pd.read_excel(buf).rename(
        columns={
            "Station Number": "station",
            "Name": "name",
            "County": "county",
            "Latitude": "lat",
            "Longitude": "lon",
            "ELEV": "elev_m",
        }
    )
    df = df.dropna(subset=["station", "lat", "lon", "elev_m"])
    df["station"] = df["station"].astype(int)
    return df[["station", "name", "county", "lat", "lon", "elev_m"]].reset_index(drop=True)


def _cached(src, variable: str, scenario: str, y0: int, y1: int, lat: float, lon: float) -> bool:
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    i, j = snap_to_loca2_cell(lat, lon)
    try:
        return src.cell_cache_path(
            variable,
            scenario,
            y0,
            y1,
            i,
            j,
            timescale="daily",
            downscaling_method="Statistical",
        ).exists()
    except (RuntimeError, AttributeError):
        return False


def station_slug(station: int, name: str) -> str:
    """Filesystem-safe directory name for a station: ``cimis006_davis``.

    Mirrors the shape of ``T24ClimateZone.file_slug`` (``cz03_oakland``) -- an
    identifier prefix plus a slugged name -- but NOT its implementation. That
    one only replaces spaces and hyphens, which on this network is unsafe
    rather than merely untidy: nine CIMIS names carry a forward slash
    ("Fresno/F.S.U. USDA", "Beach /Santa Cruz CO", "Shafter/USDA"), and a slug
    containing "/" writes outside the directory it was meant to name.

    **The station number carries the uniqueness; the name is decoration.**
    That is not a stylistic choice. Slugging the name alone collides on the
    real station list -- Lamont (9 and 93), Orland (14 and 61), Thermal (24
    and 50), San Diego (45 and 66), Santa Paula (58 and 198) are five distinct
    pairs of different places sharing a name. A name-first scheme is already
    broken on today's data, not merely fragile against tomorrow's.

    Three secondary properties, each guarding a real filesystem behaviour:
    everything is lowercased, so a case-insensitive filesystem (macOS,
    Windows) cannot collide two stations; the ``cimis`` prefix puts Windows
    reserved device names (``con``, ``aux``, ``nul``, ``com1``) out of reach;
    and stripping trailing underscores avoids a trailing dot or space, which
    Windows silently removes and thereby renames the directory.
    """
    import unicodedata

    folded = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "_", folded.lower()).strip("_")
    if len(slug) > 48:
        slug = slug[:48].rsplit("_", 1)[0] or slug[:48]
    # A name of pure punctuation slugs to nothing; the station number alone is
    # still a valid, unique directory.
    return f"cimis{int(station):03d}_{slug}" if slug else f"cimis{int(station):03d}"


def scenario_dir(scenario: str) -> str:
    """Scenario subdirectory: ``baseline``, ``ssp245``, ``ssp370``, ``ssp585``.

    Delegates to the weather library's ``_subdir_for_scenario`` rather than
    mapping the strings again here. The two release artefacts must not be able
    to disagree about what ``ssp245`` means, and sharing the resolver is what
    makes that impossible rather than merely unlikely -- the same argument
    ``_substitutes`` makes for reusing ``load_substitute_cells``.

    **The adapter is load-bearing, not cosmetic.** That function spells the
    baseline ``None``; this script spells it ``"historical"`` (see
    ``BASELINE``). Its mapping is ``.replace(".", "").replace("-", "")``, which
    is a no-op on ``"historical"`` -- so passing the raw string through returns
    ``"historical"`` and every baseline lands in a directory the convention
    does not have. Verified, not assumed.

    Imported function-locally because module scope would drag the whole
    ``cal_resilience.weather_library`` package -- pydantic models, the EPW
    writer, both TMY generators, the 1,200-line climate-zone registry -- onto
    the import path of this script and its tests, for a three-line string map.
    """
    from cal_resilience.weather_library.pipeline import _subdir_for_scenario

    return _subdir_for_scenario(None if scenario == "historical" else scenario)


def assert_slugs_are_unique(stations: pd.DataFrame) -> dict[int, str]:
    """``{station: slug}``, raising if any two stations share one.

    The uniqueness argument above rests on CIMIS station numbers being unique
    in DWR's spreadsheet. That is true today and costs nothing to check, and a
    collision would otherwise surface as one station's files silently
    overwriting another's -- a data-loss bug that looks like a successful
    build.
    """
    # Iterate ROWS, not a dict keyed by station. Keying first collapses a
    # duplicated station number before it can be seen -- and a duplicated
    # station number is precisely the failure this guard exists to catch,
    # since the uniqueness argument rests on that column.
    seen: dict[str, int] = {}
    slugs: dict[int, str] = {}
    clashes: list[str] = []
    for r in stations.itertuples():
        st = int(r.station)
        sl = station_slug(st, r.name)
        if sl in seen:
            clashes.append(f"{sl!r}: stations {seen[sl]} and {st}")
        seen[sl] = st
        slugs[st] = sl
    if clashes:
        raise SystemExit("station slug collision(s): " + "; ".join(clashes))
    return slugs


#: Daily totals in mm. 3 decimals is 1 micrometre/day -- far finer than a
#: method whose own validated accuracy is -0.038 mm/day at RMSE 0.286. Left
#: unset, pandas writes shortest-round-trip reprs (~17 chars per value), which
#: measures 2.8x larger on the same frame. Over ~20 M rows x 5 columns that is
#: the difference between ~1.6 GB and ~2.8 GB of CSV.
DAILY_FLOAT_FORMAT = "%.3f"

#: The three resolutions, in the order a reader meets them.
RESOLUTIONS = ("annual", "monthly", "daily")


def write_library_tree(
    out_dir: pathlib.Path,
    annual: list[dict],
    monthly: list[dict],
    daily: list,
    slugs: dict[int, str],
) -> list[dict]:
    """Fan the assembled frames out to ``<station>/<scenario>/`` and return manifest rows.

    **The tree is a PARTITION of the flat CSVs, never a recomputation.** Every
    per-station file is a slice of the same DataFrame the root file is written
    from, so the two cannot disagree about a value, and the existing
    verification (1,827 annual rows, 21,924 monthly, member counts, percentile
    ordering) keeps applying to the root file unchanged. Any future temptation
    to derive something here instead of slicing it breaks that guarantee
    silently -- there would be no error, just two numbers.

    Station-first (``cimis006_davis/ssp585/``) INVERTS the weather library's
    scenario-first layout, deliberately. There a file is a complete simulation
    input and the user's unit of work is "run my model against baseline, then
    against ssp370", so scenario is the slowest-varying axis. Here a file is a
    point time series and the unit is the station -- it is the join key back to
    CIMIS, and it is what ``off_grid_substituted``, ``coastal_damping``,
    ``elev_m`` and ``sample_lat/lon`` are all properties OF. Station-first puts
    the four scenario directories side by side in one listing, which is the
    baseline-vs-SSP comparison this dataset exists to support.

    The cost, which the bundle README states rather than hides: you cannot hand
    someone "just ssp585" as a subtree. The root CSVs answer that instead.

    ``baseline/`` is a peer of the SSP directories, never copied into them.
    ``horizons_for`` already guarantees one baseline regardless of scenario
    count; three byte-identical copies would invite a reader to diff them and
    wonder which is authoritative, and would break the partition invariant by
    turning 1,827 rows into 2,610 on concatenation.
    """
    rows: list[dict] = []
    a_df = pd.DataFrame(annual)
    m_df = pd.DataFrame(monthly)

    # (station, scenario) -> frames, grouped without a global concat. The daily
    # list holds one frame per (station, horizon, scenario); concatenating all
    # of them first would materialise a second full copy of a ~1.6 GB table.
    daily_by: dict[tuple, list] = {}
    for frame in daily or []:
        key = (int(frame["station"].iloc[0]), str(frame["scenario"].iloc[0]))
        daily_by.setdefault(key, []).append(frame)

    for station, slug in sorted(slugs.items()):
        a_st = a_df[a_df.station == station]
        if a_st.empty:
            continue  # skipped at the cache gate; it has no rows anywhere
        m_st = m_df[m_df.station == station]
        _write_station_json(out_dir / slug, a_st, slug)

        for scenario in sorted(a_st.scenario.unique()):
            sdir = out_dir / slug / scenario_dir(scenario)
            sdir.mkdir(parents=True, exist_ok=True)
            parts = {
                "annual": (a_st[a_st.scenario == scenario], None),
                "monthly": (m_st[m_st.scenario == scenario], None),
            }
            frames = daily_by.get((station, scenario))
            if frames:
                parts["daily"] = (pd.concat(frames, ignore_index=True), DAILY_FLOAT_FORMAT)

            for resolution, (df, fmt) in parts.items():
                if df is None or df.empty:
                    continue
                path = sdir / f"{slug}_{resolution}.csv"
                df.to_csv(path, index=False, float_format=fmt)
                rows.append(
                    {
                        "relative_path": str(path.relative_to(out_dir)),
                        "station": station,
                        "station_slug": slug,
                        "name": df.name.iloc[0] if "name" in df.columns else None,
                        "county": df.county.iloc[0] if "county" in df.columns else None,
                        "scenario": scenario,
                        "scenario_dir": scenario_dir(scenario),
                        "resolution": resolution,
                        "horizons": ";".join(sorted(df.horizon.unique())),
                        "rows": len(df),
                        "n_members": ";".join(str(x) for x in sorted(df.n_members.unique())),
                        "file_size_bytes": path.stat().st_size,
                        "sha256": _sha256(path),
                    }
                )
    return rows


def _write_station_json(station_dir: pathlib.Path, a_st: pd.DataFrame, slug: str) -> None:
    """Station-level provenance beside the CSVs.

    An EPW carries its provenance in COMMENTS headers. CSV has no header
    channel ``pandas.read_csv`` reads by default -- a ``#`` block breaks a
    naive read unless the caller passes ``comment="#"`` -- so the facts travel
    as JSON instead of being crammed into the table or left only in a sidecar.

    Carries the baseline annual median as a scalar on purpose: a user who
    copies out one scenario directory has no ``baseline/`` rows to difference
    against, and this makes the headline ratio recoverable anyway.
    """
    import json

    station_dir.mkdir(parents=True, exist_ok=True)
    first = a_st.iloc[0]
    base = a_st[a_st.horizon == "baseline"]
    med = [c for c in a_st.columns if c.startswith("annual_mm_p")]
    payload = {
        "station": int(first.station),
        "station_slug": slug,
        "name": str(first["name"]),
        "county": str(first.county),
        "latitude": float(first.lat),
        "longitude": float(first.lon),
        "elevation_m": float(first.elev_m),
        "sampling": {
            "latitude": float(first.sample_lat),
            "longitude": float(first.sample_lon),
            "off_grid_substituted": bool(first.off_grid_substituted),
            "displacement_km": (
                None
                if pd.isna(first.substitute_displacement_km)
                else float(first.substitute_displacement_km)
            ),
            "source": (
                None if pd.isna(first.substitute_source) else str(first.substitute_source)
            ),
            "note": (
                "elevation is the STATION's, not the substitute cell's: it enters "
                "Penman-Monteith through atmospheric pressure and belongs to the "
                "instrument this dataset is anchored to"
            ),
        },
        "warming": {
            "coastal_damping": bool(first.coastal_damping),
            "warming_pct": None if pd.isna(first.warming_pct) else float(first.warming_pct),
            "warming_residual_pp": (
                None if pd.isna(first.warming_residual_pp) else float(first.warming_residual_pp)
            ),
            "reference_scenario": (
                None
                if pd.isna(first.damping_reference_scenario)
                else str(first.damping_reference_scenario)
            ),
            "note": "descriptive, not a correction -- no ETo value is adjusted",
        },
        "baseline_annual_mm": (
            None if base.empty or not med else float(base.iloc[0][sorted(med)[2]])
        ),
        "n_members": {
            str(sc): int(g.n_members.iloc[0]) for sc, g in a_st.groupby("scenario")
        },
        "variables": list(PM_VARIABLES),
        "methodology": "../methodology.md",
    }
    (station_dir / "station.json").write_text(json.dumps(payload, indent=2) + "\n")


#: Repo memo copied into the bundle. Its intra-repo relative links are dead
#: inside a tarball, so they are rewritten to absolute URLs on the way in.
METHODOLOGY_SOURCE = pathlib.Path("docs/methods/projected_eto_dataset.md")
REPO_BLOB = "https://github.com/cal-resilience/cal-resilience/blob/main/"

DATA_LICENCE = """\
Projected reference-ETo dataset at CIMIS station locations
Creative Commons Attribution 4.0 International (CC BY 4.0)
https://creativecommons.org/licenses/by/4.0/

The DATA in this bundle is CC BY 4.0. The cal-resilience framework code that
produced it is BSD-3-Clause and is not covered by this file.

Attribution, per methodology.md:

  California Irrigation Management Information System. California Department
  of Water Resources. https://cimis.water.ca.gov. Accessed [Month Day, Year].

and cite Cal-Adapt / LOCA2-Hybrid as the climate input and ASCE-EWRI (2005)
for the reference-evapotranspiration equation.
"""


def write_bundle_docs(
    out_dir: pathlib.Path,
    annual: list[dict],
    manifest: list[dict],
    doi: str | None = None,
) -> None:
    """README, methodology copy and data licence, written into the bundle.

    ``projected_eto_dataset.md`` states the constraint this satisfies: the
    artefact ships as a GitHub Release plus a Zenodo DOI, so "nobody
    downloading it can follow a link into this repository -- every caveat
    below has to travel with the data, not be findable from it." A pointer to
    the repo is exactly what that forbids, so the memo is copied in full.
    """
    a = pd.DataFrame(annual)
    st = a.drop_duplicates("station")
    counts = {
        "stations": int(a.station.nunique()),
        "annual_rows": len(a),
        "substituted": int(st.off_grid_substituted.sum()),
        "damped": int(st.coastal_damping.sum()),
        "files": len(manifest),
        "scenarios": sorted(x for x in a.scenario.unique() if x != "historical"),
        "members": {sc: int(g.n_members.iloc[0]) for sc, g in a.groupby("scenario")},
        "has_daily": any(r["resolution"] == "daily" for r in manifest),
        "doi": doi,
    }
    (out_dir / "README.md").write_text(_readme(counts, st))
    (out_dir / "LICENSE-DATA.txt").write_text(
        DATA_LICENCE if not doi else DATA_LICENCE.replace(
            "Attribution, per methodology.md:",
            f"Cite the dataset:\n\n  https://doi.org/{doi}\n\n"
            "and the sources it derives from, per methodology.md:",
        )
    )
    _copy_methodology(out_dir)


def _copy_methodology(out_dir: pathlib.Path) -> None:
    """Copy the memo in, rewriting links that only resolve inside the repo.

    A plain copy ships four dead relative links -- to ensemble_handling.md,
    off_grid_facilities.md, drought_spei.md and the run-015 prototype log -- in
    the one document whose entire purpose is to be self-sufficient outside the
    repository.
    """
    import re as _re

    if not METHODOLOGY_SOURCE.exists():  # pragma: no cover - repo layout
        return
    text = METHODOLOGY_SOURCE.read_text()

    def _abs(m: "_re.Match[str]") -> str:
        target = m.group(2)
        if target.startswith(("http://", "https://", "#")):
            return m.group(0)
        # RESOLVE the path against the memo's own directory; do not strip the
        # leading dots. `"../prototype_runs/x".lstrip("./")` removes every
        # leading "." and "/" character, so the parent hop vanishes and
        # docs/prototype_runs/x is rewritten as docs/methods/prototype_runs/x
        # -- a URL that 404s, in the one document that exists to work outside
        # the repository.
        resolved = os.path.normpath(str(METHODOLOGY_SOURCE.parent / target))
        return f"[{m.group(1)}]({REPO_BLOB}{resolved})"

    text = _re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _abs, text)
    header = (
        "<!-- Copied verbatim from docs/methods/projected_eto_dataset.md in\n"
        "     github.com/cal-resilience/cal-resilience. Relative links have been\n"
        "     rewritten to absolute URLs so they resolve outside the repo. -->\n\n"
    )
    (out_dir / "methodology.md").write_text(header + text)


def _readme(c: dict, st: pd.DataFrame) -> str:
    sub = st[st.off_grid_substituted]
    damp = st[st.coastal_damping].sort_values("warming_pct")
    members = " / ".join(f"{k} {v}" for k, v in sorted(c["members"].items()))
    daily_note = (
        "`<slug>_daily.csv`   | one row per day |\n"
        if c["has_daily"]
        else "(daily series not included in this build)\n"
    )
    return f"""# Projected reference evapotranspiration at CIMIS station locations

Daily **ASCE-EWRI (2005) reference ETo** for a standard grass surface, computed
from LOCA2-Hybrid downscaled climate projections at the coordinates of
{c["stations"]} DWR CIMIS weather stations, under {len(c["scenarios"])} SSP
scenarios plus a 1961-1990 baseline.

**Read `methodology.md` before using this.** It ships in this bundle because
nothing here links back to a repository. What follows is the short version of
the things that most often go wrong.

---

## 1. ETo is not ETa

This is *reference* ET for a hypothetical, well-watered grass surface -- the
input a water balance or a drought index needs. It is **not** actual
evapotranspiration from real land cover, which depends on crop type, canopy
state and water availability. Satellite products such as OpenET measure ETa.
The two are routinely confused and the difference is large and variable.

## 2. Two biases that run in opposite directions

* **+5.5% high** against CIMIS observations at the annual scale (r = 0.943
  over 95 stations); monthly mean bias +0.199 mm/day, r = 0.976. Interannual
  variability ratio 0.93 -- the chain is under-dispersed by about 7%.
* **-0.046 mm/day** from the daily-vs-hourly ASCE convention. CIMIS publishes
  an hourly sum; this computes once per day with Cn = 900, Cd = 0.34, because
  LOCA2 publishes daily. Largest at the coast (-0.088), smallest in the desert
  (-0.013).

A user comparing a value here to a CIMIS observation sees **both at once**.

## 3. A percentile series is not a member

Every file carries five percentiles. The percentile is taken across ensemble
members independently at each timestep, so a p83 series is a rotating envelope
that no model produced -- it is not any run's dry year.

Two consequences:

* Day-to-day variability is damped relative to every individual member, because
  members do not put their wet and dry days on the same dates. Driving a water
  balance with one of these series **understates extremes**.
* **Percentiles do not commute with summation.** Summing daily `eto_mm_p83`
  over a year does not give `annual_mm_p83`, and is not close.

## 4. Ensemble size differs by scenario

    {members}

Penman-Monteith needs six LOCA2 variables and their intersection is smaller
than the 15 models / 70 simulations available for temperature alone.
HadGEM3-GC31-LL publishes the full set for ssp245 and ssp585 but not ssp370,
which is why ssp370 has one model fewer.

**One vote per model.** Each model's value is its `r1i1p1f1` run's, else the
median of its runs, before any percentile, so a model with several
realisations counts once. `n_members` on every row is the number of models;
`n_runs` is the number of simulations that went in.

**Percentiles are not comparable member-for-member across scenarios.**

## 5. {c["substituted"]} stations are sampled from a neighbouring cell

A station on a pier or a spit snaps to a LOCA2 cell that is entirely ocean, and
an ocean cell carries no data at all. Those stations are sampled from the
nearest land cell within one grid ring (~3.1 km):

{_station_table(sub, ["name", "county", "substitute_displacement_km"],
                ["station", "county", "displacement km"])}

`lat`/`lon` remain the station's true position -- its identity. `sample_lat`/
`sample_lon` are where the climate was read. **`elev_m` is not moved**:
elevation enters Penman-Monteith through atmospheric pressure and belongs to
the instrument, not to whichever cell supplied the weather.

Treat these as reduced fidelity -- but **not as inflated**. The a-priori
argument says a cell one ring inland should read warm; measurement contradicts
it. All of them sit at the bottom of their neighbourhoods. Filter
`off_grid_substituted == False` for the strict subset.

## 6. {c["damped"]} stations carry `coastal_damping`

LOCA2 damps the warming signal at the immediate shoreline, where sea surface
temperature dominates the boundary condition. These stations warm far less than
the network median:

{_station_table(damp, ["name", "county", "warming_pct"],
                ["station", "county", "warming %"])}

**Descriptive, not corrective -- no ETo value is adjusted.** The bar is 2
standard deviations below the cross-station median, chosen because it is the
tightest threshold at which the flag is 100% specific to coastal counties.

**This is not a substitution artefact.** Most of these stations were never
substituted, and the most damped station in the dataset is one that was not.
Reading the flag as a consequence of the substitution gets the causality
backwards.

## 7. What has not been validated

**The projections themselves.** LOCA2 historical ends in 2014, so validation
tests the machinery over a period where observations exist. Nothing here tests
a projected value, and nothing can. Validation also covers 95 stations, not the
whole network.

---

## Layout

    README.md                        this file
    methodology.md                   the full methods memo
    LICENSE-DATA.txt                 CC BY 4.0
    manifest.csv                     one row per data file
    SHA256SUMS.txt                   verify with: sha256sum -c SHA256SUMS.txt
    eto_annual.csv                   all stations, all scenarios ({c["annual_rows"]:,} rows)
    eto_monthly_climatology.csv      all stations, all scenarios
    <station>/station.json           station-level provenance
    <station>/baseline/              1961-1990, scenario-independent
    <station>/ssp245|ssp370|ssp585/  mid_century + end_century

{c["files"]:,} per-station files.

**Station-first, and the sibling weather library is scenario-first.** That is
deliberate, not an inconsistency. There a file is a complete simulation input
and the user swaps whole scenario directories; here a file is a point time
series and the station is the unit -- it is the join key back to CIMIS and the
thing the provenance columns are properties of. Putting the scenarios side by
side under one station is the baseline-vs-SSP comparison this dataset exists to
support.

The cost: you cannot take "just ssp585" as a subtree. Use the root CSVs and
filter on `scenario` instead.

**`baseline/` is scenario-independent and shared by all three SSPs.** It is not
copied into them, so a station directory holds exactly one baseline. If you
extract a single scenario directory, keep `baseline/` too -- or use
`warming_pct`, which is on every row, or `baseline_annual_mm` in
`station.json`.

| file | grain |
|---|---|
| `<slug>_annual.csv` | one row per horizon |
| `<slug>_monthly.csv` | one row per horizon per month |
| {daily_note}
Column units: `annual_mm_p*` is mm/year; `eto_mm_day_p*` is the mean mm/day
within a calendar month; `eto_mm_p*` in the daily file is a **daily total** in
mm. The last two are different quantities and deliberately do not share a stem.

## Citation and licence

{_citation(c)}
Also cite the sources this derives from: **CIMIS** in the form DWR supplied,
**Cal-Adapt / LOCA2-Hybrid** as the climate input, and **ASCE-EWRI (2005)** for
the equation. See `methodology.md`.

Data CC BY 4.0 (`LICENSE-DATA.txt`); framework code BSD-3-Clause.
"""


def _citation(c: dict) -> str:
    if not c.get("doi"):
        return (
            "**A DOI has not been minted for this build.** Cite the GitHub "
            "release it came from, and check the repository for a Zenodo DOI "
            "before citing it in published work.\n"
        )
    return (
        "> cal-resilience. (2026). *Projected reference evapotranspiration at "
        "CIMIS station\n> locations* [Data set]. Zenodo. "
        f"https://doi.org/{c['doi']}\n"
    )


def _station_table(df: pd.DataFrame, cols: list[str], headers: list[str]) -> str:
    if df.empty:
        return "_(none in this build)_"
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for r in df.itertuples():
        cells = []
        for c in cols:
            v = getattr(r, c, None)
            cells.append(
                "-" if v is None or (isinstance(v, float) and pd.isna(v))
                else (f"{v:+.2f}" if c == "warming_pct" else
                      f"{v:.2f}" if isinstance(v, float) else str(v))
            )
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def _sha256(path: pathlib.Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_checksums(out_dir: pathlib.Path) -> pathlib.Path:
    """``SHA256SUMS.txt`` over every file in the bundle, per file.

    Per file rather than per tarball because gzip embeds a timestamp, so an
    archive hash is not reproducible across two builds of identical data. The
    format is what ``sha256sum -c`` expects, so verification needs no tooling
    from this project.
    """
    out = out_dir / "SHA256SUMS.txt"
    lines = []
    for path in sorted(out_dir.rglob("*")):
        if path.is_file() and path != out:
            lines.append(f"{_sha256(path)}  {path.relative_to(out_dir)}")
    out.write_text("\n".join(lines) + "\n")
    return out


def _substitutes(path: pathlib.Path | None) -> dict[str, dict]:
    """``{bldg_id: {lat, lon, source, displacement_km}}`` from the off-grid census.

    A CIMIS station sitting on a pier, a bluff or a spit snaps to a LOCA2 cell
    that is entirely ocean, and an ocean cell carries no data at all -- not
    zeros, nothing. Four of the 261 stations are in that position: Point San
    Pedro, Torrey Pines, Pacific Grove and Santa Barbara II.

    The prefetch already solves this. It probes each cell, finds the nearest
    land cell within the cap, warms *that* cell instead, and writes the decision
    to ``data/interim/off_grid_substitutes.yaml`` so that everything downstream
    samples the same cell it warmed (#199). Before this function existed, this
    script did not read the census: it snapped the station's own coordinate,
    looked for a cache entry at a cell nobody had warmed, found none, and
    dropped the station. The data was on disk the whole time.

    The coordinates come from ``pipeline.load_substitute_cells`` rather than
    from a private parse of the same file. That is the point: the prefetch, the
    assessment and this script must agree on which cell a coastal station is
    sampled from, and sharing the resolver is what makes disagreement
    impossible rather than merely unlikely. ``displacement_km`` is read here
    directly because it is provenance the shared resolver does not return -- it
    never decides anything, it only travels into the output.

    Entries with ``substitute: null`` are the unresolved half of the census --
    no land cell within the cap -- and stay off-grid, exactly as if unlisted.
    A missing census is not an error: a run against a cache warmed without one
    simply has no substitutions to apply.
    """
    from cal_resilience.pipeline import load_substitute_cells

    if path is None:
        return {}
    resolved = load_substitute_cells(path)
    if not resolved:
        return {}

    displacement: dict[str, float] = {}
    try:
        import yaml

        with pathlib.Path(path).open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        for bldg_id, entry in (raw.get("facilities") or {}).items():
            km = (entry or {}).get("displacement_km")
            if km is not None:
                displacement[str(bldg_id)] = float(km)
    except Exception:  # pragma: no cover - provenance only, never load-bearing
        pass

    return {
        bldg_id: {
            "lat": lat,
            "lon": lon,
            "source": source,
            "displacement_km": displacement.get(bldg_id),
        }
        for bldg_id, (lat, lon, source) in resolved.items()
    }


def _apply_substitutes(stations: pd.DataFrame, subs: dict[str, dict]) -> pd.DataFrame:
    """Add the sampling coordinate and its provenance to every station row.

    ``lat``/``lon`` keep the station's true position -- that is its identity,
    and a user joining this dataset to a station list must not find a
    coordinate that moved. ``sample_lat``/``sample_lon`` are where the climate
    was read. For all but the substituted stations the two pairs are identical.

    ``elev_m`` is deliberately NOT moved to the substitute cell. Elevation
    enters Penman-Monteith through atmospheric pressure, and it is a property
    of the *station* -- the instrument whose observations this dataset is
    anchored to -- not of whichever grid cell supplied the weather. This
    follows the convention in ``off_grid_facilities.md``: the substitute moves
    the climate sampling point only.
    """
    ids = "CIMIS-" + stations["station"].astype(str)
    hit = ids.map(lambda b: subs.get(b))
    stations = stations.copy()
    stations["sample_lat"] = [
        h["lat"] if h else lat for h, lat in zip(hit, stations["lat"])
    ]
    stations["sample_lon"] = [
        h["lon"] if h else lon for h, lon in zip(hit, stations["lon"])
    ]
    stations["off_grid_substituted"] = [bool(h) for h in hit]
    stations["substitute_displacement_km"] = [
        h.get("displacement_km") if h else None for h in hit
    ]
    stations["substitute_source"] = [h.get("source") if h else None for h in hit]
    return stations


def _eto_per_member(
    src, lat: float, lon: float, elev_m: float, scenario: str, y0: int, y1: int
) -> tuple[pd.DatetimeIndex, np.ndarray, list[str]] | None:
    """Daily ETo for every GCM member. Returns (time, [member, day], labels)."""
    from cal_resilience.hazards._climate_utils import per_member_indicator
    from cal_resilience.hazards._drought_utils import kelvin_to_celsius
    from cal_resilience.hazards._penman_monteith import (
        daily_eto_penman_monteith,
        w_per_m2_to_mj_per_m2_day,
    )

    arrays = {}
    for var in PM_VARIABLES:
        da = src.fetch_point_cached(
            variable=var,
            lat=lat,
            lon=lon,
            scenario=scenario,
            start_year=y0,
            end_year=y1,
            timescale="daily",
            downscaling_method="Statistical",
        )
        arrays[var] = per_member_indicator(da)

    def labels(a) -> list[str]:
        return (
            [str(x) for x in a.coords["simulation"].values]
            if "simulation" in a.dims
            else ["single"]
        )

    # By LABEL, across EVERY variable. The six publish different member counts,
    # so a positional index addresses a different model in each array.
    base = labels(arrays["tasmin"])
    common = [g for g in base if all(g in set(labels(a)) for a in arrays.values())]
    if not common:
        return None

    time_index = pd.to_datetime(arrays["tasmin"]["time"].values)
    doy = time_index.dayofyear.to_numpy()
    rows = []
    for gcm in common:

        def pick(a, _g=gcm):
            return a.sel(simulation=_g) if "simulation" in a.dims else a

        # Per member. PM is nonlinear: evaluating it at the ensemble mean of its
        # arguments is not the ensemble mean of the equation.
        rows.append(
            daily_eto_penman_monteith(
                tmin_celsius=kelvin_to_celsius(pick(arrays["tasmin"]).values),
                tmax_celsius=kelvin_to_celsius(pick(arrays["tasmax"]).values),
                rh_min_percent=np.asarray(pick(arrays["hursmin"]).values, dtype=float),
                rh_max_percent=np.asarray(pick(arrays["hursmax"]).values, dtype=float),
                wind_speed_ms=np.asarray(pick(arrays["wspeed"]).values, dtype=float),
                solar_radiation_mj=w_per_m2_to_mj_per_m2_day(pick(arrays["rsds"]).values),
                day_of_year=doy,
                latitude_degrees=lat,
                elevation_m=elev_m,
            )
        )
    return time_index, np.vstack(rows), common


#: Residual below which a station is flagged ``coastal_damping``, in standard
#: deviations of the cross-station warming residual.
#:
#: -2.0 is chosen empirically rather than conventionally: it is the tightest bar
#: at which the flag is 100% specific to coastal counties. Measured on the
#: 261-station build -- at -1.5 sd, 16 of 19 flagged stations are coastal and
#: three inland ones leak in, so the name stops being true; at -2.0, 11 of 11
#: are coastal against a 35% base rate; at -2.5 it is 7 of 7 but narrower for no
#: gain in specificity.
DAMPING_SD = 2.0

#: Scenario the flag is computed against, strongest first. The signal is
#: largest under ssp5-8.5, so the anomaly is clearest there; a build that omits
#: it falls back, and the choice is recorded per row rather than assumed.
DAMPING_SCENARIO_PREFERENCE = ("ssp5-8.5", "ssp3-7.0", "ssp2-4.5")


def _coastal_damping(annual: list[dict], median_col: str) -> tuple[dict, dict, dict, str | None]:
    """Per-station warming, its residual, and the damping flag.

    LOCA2 damps the warming signal where sea surface temperature dominates the
    boundary condition, and at the immediate shoreline that damping is large
    enough to be startling: on the 261-station build, Port Hueneme warms -1.79%
    baseline to end-century under ssp5-8.5 against a +12.96% median. A user who
    sorts this dataset by warming will find California stations that barely warm
    at all, and the honest place to answer that is in the data rather than only
    in the memo.

    **The flag is descriptive, not a correction.** Nothing is adjusted; the
    values are what LOCA2 produces. It marks rows whose warming sits far below
    the statewide distribution, so a user can see the cohort rather than
    discover it.

    **It is not a substitution artefact and must not be read as one.** Of the 11
    stations flagged on the 261-station build, 9 were sampled at their own cell,
    and the single most damped station in the dataset -- Port Hueneme -- was
    never substituted. See docs/methods/projected_eto_dataset.md.

    The residual is taken against the cross-station MEDIAN rather than a
    regression on baseline ETo. A regression was tried; baseline ETo explains
    almost none of the variance (r = 0.14), so the fitted line is nearly
    constant and the median is the same answer a reader can check by hand.

    Returns (warming_pct, residual_pp, flag) keyed by station, plus the
    reference scenario used -- ``None`` when the build has no projection to
    compare against, in which case every flag is False.
    """
    import statistics

    by_station: dict[object, dict[tuple[str, str], float]] = {}
    for row in annual:
        by_station.setdefault(row["station"], {})[(row["scenario"], row["horizon"])] = row[
            median_col
        ]

    scenario = next(
        (
            sc
            for sc in DAMPING_SCENARIO_PREFERENCE
            if any(("historical", "baseline") in v and (sc, "end_century") in v
                   for v in by_station.values())
        ),
        None,
    )
    if scenario is None:
        return {}, {}, {st: False for st in by_station}, None

    warming: dict[object, float] = {}
    for st, v in by_station.items():
        base = v.get(("historical", "baseline"))
        end = v.get((scenario, "end_century"))
        if base and end:
            warming[st] = 100.0 * (end / base - 1.0)

    if len(warming) < 2:
        return warming, {}, {st: False for st in by_station}, scenario

    median = statistics.median(warming.values())
    residual = {st: w - median for st, w in warming.items()}
    sd = statistics.pstdev(residual.values())
    # Zero spread must flag nobody. Without this the cutoff is -0.0, every
    # residual is 0.0, and `0.0 <= -0.0` is True in Python -- so a degenerate
    # distribution would flag the ENTIRE dataset as anomalous. The failure is
    # silent and maximally wrong.
    if sd <= 0.0:
        return warming, residual, {st: False for st in by_station}, scenario
    cut = -DAMPING_SD * sd
    flag = {st: (residual.get(st) is not None and residual[st] <= cut) for st in by_station}
    return warming, residual, flag, scenario


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=pathlib.Path, default=pathlib.Path("dist/eto_library"))
    ap.add_argument("--stations", type=int, default=None, help="cap the station count (smoke test)")
    ap.add_argument(
        "--daily",
        action="store_true",
        help="also write the daily series at all five percentiles (~20 M rows). "
        "A percentile series is not a member, and daily percentiles do not "
        "sum to annual ones -- see the module docstring.",
    )
    ap.add_argument("--allow-fetch", action="store_true", help="permit live S3 fetches on a miss")
    ap.add_argument(
        "--doi",
        default=None,
        help="Zenodo DOI to cite inside the bundle, e.g. 10.5281/zenodo.1234567. "
        "Reserve it on Zenodo BEFORE the final build (Reserve DOI, do not "
        "publish) so the artefact can cite itself; a bundle that cannot tell a "
        "user how to cite it sends them back to a repository they do not have. "
        "Omitted, the README says the DOI is pending rather than staying silent.",
    )
    ap.add_argument(
        "--flat-only",
        action="store_true",
        help="write only the root CSVs, skipping the per-station tree, the "
        "manifest, the bundle docs and the checksums. For a quick data check; "
        "the result is not a publishable bundle.",
    )
    ap.add_argument(
        "--substitutes",
        type=pathlib.Path,
        default=pathlib.Path("data/interim/off_grid_substitutes.yaml"),
        help="off-grid census written by the prefetch (#199). Coastal stations "
        "whose LOCA2 cell is ocean are sampled from the nearest land cell "
        "recorded here. A missing file is not an error.",
    )
    ap.add_argument(
        "--no-substitutes",
        action="store_true",
        help="ignore the census and sample every station at its own cell. "
        "Stations over water will be skipped, which is what happened before "
        "#299 taught this script to read it.",
    )
    ap.add_argument(
        "--scenarios",
        default=",".join(SCENARIOS),
        help="comma-separated SSPs (default: all three LOCA2 publishes). The "
        "historical baseline is computed once regardless.",
    )
    args = ap.parse_args()
    scenarios = tuple(x.strip() for x in args.scenarios.split(",") if x.strip())
    horizons = horizons_for(scenarios)

    from cal_resilience.config import load_config
    from cal_resilience.data_sources import get_source, load_builtin_data_sources

    load_builtin_data_sources()
    src = get_source("cal_adapt")
    ens = load_config().ensemble
    pc = (ens.percentiles.low, ens.percentiles.median, ens.percentiles.high)
    ov = (ens.overlay_percentiles.low, ens.overlay_percentiles.high)
    # Monotone, for the daily file. Read from config like the other two
    # resolutions rather than hardcoded, or the daily percentiles silently
    # stop agreeing with the annual and monthly ones the day the convention
    # moves. One np.percentile call with a vector q also GUARANTEES monotone
    # output, where five independent calls only happen to produce it.
    levels = (ov[0], pc[0], pc[1], pc[2], ov[1])

    stations = _stations()
    print(f"  {len(stations)} CIMIS stations with coordinates")

    subs = {} if args.no_substitutes else _substitutes(args.substitutes)
    stations = _apply_substitutes(stations, subs)
    n_sub = int(stations.off_grid_substituted.sum())
    if n_sub:
        print(
            f"  {n_sub} station(s) sampled from a substitute land cell "
            f"(their own LOCA2 cell is ocean) -- from {args.substitutes}:"
        )
        for r in stations[stations.off_grid_substituted].itertuples():
            km = r.substitute_displacement_km
            km_s = f"{km:.2f} km" if km is not None else "distance not recorded"
            print(f"      {r.station:>4} {r.name[:28]:<28} {km_s}")
    elif not args.no_substitutes and not subs:
        print(
            f"  no off-grid census at {args.substitutes} -- every station is "
            f"sampled at its own cell"
        )

    # Cache-only by default. fetch_point_cached does NOT raise on a miss -- it
    # silently downloads, and 261 stations x 6 variables x 3 horizons over a
    # slow link presents as a hang rather than an error.
    if not args.allow_fetch:
        keep = [
            i
            for i, r in stations.iterrows()
            if all(
                _cached(src, v, sc, y0, y1, r.sample_lat, r.sample_lon)
                for v in PM_VARIABLES
                for _h, sc, y0, y1 in horizons
            )
        ]
        skipped = len(stations) - len(keep)
        stations = stations.loc[keep].reset_index(drop=True)
        if skipped:
            print(
                f"  {skipped} station(s) not cached for every requested "
                f"(horizon, scenario) — skipped.\n"
                f"      With the census applied, a skip means the cell was "
                f"never prefetched for some\n"
                f"      (variable, horizon, scenario) — not that the station "
                f"is over water; that case\n"
                f"      is handled by substitution. Re-run the prefetch for "
                f"the missing scenario."
            )
        if stations.empty:
            print(
                "\nNo station has all 6 variables cached for every requested "
                "(horizon, scenario).\n"
                "Prefetch first, one scenario at a time:\n"
                "    python scripts/make_cimis_station_portfolio.py\n"
                "    python scripts/prefetch_cal_adapt.py "
                "--portfolio data/interim/cimis_stations.parquet \\\n"
                "        --scope all --scenario ssp2-4.5 \\\n"
                f"        --variables {','.join(PM_VARIABLES)} --resume\n"
                "(--variables rather than --hazards drought: that one also pulls `pr` "
                "and the extended\ncontinuous SPEI ranges, none of which this dataset "
                "reads.)\n"
                "or pass --allow-fetch and expect a long wait."
            )
            return 2
    if args.stations:
        stations = stations.head(args.stations)
    # After every filter, so a --stations smoke test asserts over what it will
    # actually write rather than over the full network.
    slugs = assert_slugs_are_unique(stations)
    print(
        f"  scenarios: {', '.join(scenarios)}\n"
        f"  building for {len(stations)} station(s) x {len(horizons)} "
        f"(horizon, scenario) combinations\n"
    )

    annual, monthly, daily = [], [], []
    for n, r in enumerate(stations.itertuples(), 1):
        for horizon, scenario, y0, y1 in horizons:
            try:
                # Sampling coordinate for the climate; the station's OWN
                # elevation for the pressure term. See _apply_substitutes.
                got = _eto_per_member(
                    src,
                    float(r.sample_lat),
                    float(r.sample_lon),
                    float(r.elev_m),
                    scenario,
                    y0,
                    y1,
                )
            except Exception as exc:
                print(f"    station {r.station} {horizon}: unavailable ({exc})")
                continue
            if got is None:
                continue
            time_index, eto, members = got
            # One vote per GCM (ensemble_handling.md decision 2): a model's
            # r1i1p1f1 run, else the median of its runs, before any percentile.
            # A model without r1i1p1f1 (HadGEM3-GC31-LL here) would otherwise
            # vote once per run.
            gcms = tuple(dict.fromkeys(gcm_of(m) for m in members))
            common = {
                "station": r.station,
                "name": r.name,
                "county": r.county,
                "lat": float(r.lat),
                "lon": float(r.lon),
                "elev_m": float(r.elev_m),
                # Where the climate was actually read. Equal to lat/lon for
                # every station whose own cell carries data.
                "sample_lat": float(r.sample_lat),
                "sample_lon": float(r.sample_lon),
                "off_grid_substituted": bool(r.off_grid_substituted),
                "substitute_displacement_km": r.substitute_displacement_km,
                "substitute_source": r.substitute_source,
                "horizon": horizon,
                "scenario": scenario,
                "start_year": y0,
                "end_year": y1,
                # Models: what every percentile below is taken over.
                "n_members": len(gcms),
                # Runs that went in, before the per-model collapse.
                "n_runs": len(members),
            }

            # Annual total per member: sum each member, divide by years.
            years = time_index.year.to_numpy()
            n_years = len(np.unique(years))
            per_member_annual = collapse_to_gcm(eto.sum(axis=1) / n_years, members)[0]
            annual.append(
                {
                    **common,
                    f"annual_mm_p{pc[0]}": float(np.percentile(per_member_annual, pc[0])),
                    f"annual_mm_p{pc[1]}": float(np.percentile(per_member_annual, pc[1])),
                    f"annual_mm_p{pc[2]}": float(np.percentile(per_member_annual, pc[2])),
                    f"annual_mm_p{ov[0]}": float(np.percentile(per_member_annual, ov[0])),
                    f"annual_mm_p{ov[1]}": float(np.percentile(per_member_annual, ov[1])),
                }
            )

            months = time_index.month.to_numpy()
            for m in range(1, 13):
                sel = months == m
                if not sel.any():
                    continue
                per_member_month = collapse_to_gcm(eto[:, sel].mean(axis=1), members)[0]
                monthly.append(
                    {
                        **common,
                        "month": m,
                        f"eto_mm_day_p{pc[0]}": float(np.percentile(per_member_month, pc[0])),
                        f"eto_mm_day_p{pc[1]}": float(np.percentile(per_member_month, pc[1])),
                        f"eto_mm_day_p{pc[2]}": float(np.percentile(per_member_month, pc[2])),
                        f"eto_mm_day_p{ov[0]}": float(np.percentile(per_member_month, ov[0])),
                        f"eto_mm_day_p{ov[1]}": float(np.percentile(per_member_month, ov[1])),
                    }
                )

            if args.daily:
                # One call, vector q: a single partition pass, and monotone by
                # construction rather than by luck.
                # Each day's run values collapse to one per model first, by the
                # same rule, element-wise.
                q = np.percentile(collapse_rows_to_gcm(eto, members)[0], levels, axis=0)
                daily.append(
                    pd.DataFrame(
                        {
                            "station": r.station,
                            # WITHOUT this the file is ambiguous, not merely
                            # terse: three scenarios each contribute a
                            # `mid_century` block over the same 2031-2060 dates,
                            # so (station, horizon, date) is not a key and the
                            # three sets of values are indistinguishable. It was
                            # unique while the build shipped one scenario.
                            "scenario": scenario,
                            "horizon": horizon,
                            "date": time_index,
                            # `eto_mm`, not `eto_mm_day`: this is a daily TOTAL
                            # in mm, where the monthly file's `eto_mm_day_p*`
                            # is a mean rate within the month. Different
                            # quantities; they must not share a stem.
                            **{f"eto_mm_p{lv}": q[i] for i, lv in enumerate(levels)},
                            # Constant within a file, but this is what makes the
                            # 31/16/25/17 ensemble check possible on the daily
                            # artefact -- it could not be checked at all before.
                            "n_members": len(gcms),
                            # The two flags a reader must not miss. The rest of
                            # the provenance -- coordinates, displacement,
                            # warming residual -- lives in eto_annual.csv and
                            # joins on `station`; repeating it over ~20 M rows
                            # would cost more than it tells anyone.
                            "off_grid_substituted": bool(r.off_grid_substituted),
                        }
                    )
                )
        print(f"    [{n}/{len(stations)}] {str(r.name)[:30]}", flush=True)

    if not annual:
        print("\nNothing produced.")
        return 1

    # Station-level diagnostic, attached to every row of that station so the
    # CSVs stay self-describing when a user filters to one horizon.
    warming, residual, damping, ref = _coastal_damping(annual, f"annual_mm_p{pc[1]}")
    for row in (*annual, *monthly):
        st = row["station"]
        row["warming_pct"] = warming.get(st)
        row["warming_residual_pp"] = residual.get(st)
        row["coastal_damping"] = bool(damping.get(st, False))
        row["damping_reference_scenario"] = ref

    if daily:
        # Same station-level diagnostic as the other two files. Applied here
        # rather than in the loop because it needs cross-station statistics.
        for frame in daily:
            frame["coastal_damping"] = frame["station"].map(
                lambda st: bool(damping.get(st, False))
            )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    # The root CSVs stay exactly as they were: same names, same columns, same
    # order. They are the cross-station index -- the file you load to ask
    # "which stations warm least?", which is the one question the per-station
    # tree makes hard -- and keeping them unchanged means every verification
    # already written against them still applies.
    pd.DataFrame(annual).to_csv(args.out_dir / "eto_annual.csv", index=False)
    pd.DataFrame(monthly).to_csv(args.out_dir / "eto_monthly_climatology.csv", index=False)
    print(f"\n  wrote {args.out_dir / 'eto_annual.csv'} ({len(annual):,} rows)")
    print(f"  wrote {args.out_dir / 'eto_monthly_climatology.csv'} ({len(monthly):,} rows)")
    # NO combined daily file at the root. It measured 968 MB on the real build
    # -- duplicating, in one unusable lump, data the per-station tree already
    # carries in addressable pieces. It also forced `pd.concat` over every
    # frame, materialising a second full copy of a ~1.6 GB table: the memory
    # trap the per-station layout was supposed to remove and did not, because
    # this block outlived the change that made it redundant.
    #
    # The root keeps annual and monthly because they are small and are the
    # cross-station index. Daily is not an index at 20 M rows.
    #
    # It was also still named "eto_daily_median", which stopped being true when
    # the series gained five percentiles.
    if daily and args.flat_only:
        print(
            "\n  NOTE: --flat-only omits the daily series entirely. The daily "
            "data is written\n  per station per scenario, and there is no "
            "combined root file to fall back on."
        )

    if not args.flat_only:
        manifest = write_library_tree(args.out_dir, annual, monthly, daily, slugs)
        pd.DataFrame(manifest).to_csv(args.out_dir / "manifest.csv", index=False)
        write_bundle_docs(args.out_dir, annual, manifest, doi=args.doi)
        sums = write_checksums(args.out_dir)
        print(f"\n  wrote {len(manifest):,} per-station files across {len(slugs)} station(s)")
        print(f"  wrote {args.out_dir / 'manifest.csv'} and {sums.name}")

    a = pd.DataFrame(annual)
    med = f"annual_mm_p{pc[1]}"
    print("\n  median annual ETo across stations, by scenario and horizon:")
    for (sc, h), g in a.groupby(["scenario", "horizon"], sort=False):
        print(
            f"    {sc:12} {h:14} {g[med].median():7.0f} mm/yr   "
            f"({g.n_members.min()}-{g.n_members.max()} members)"
        )

    flagged = sorted(st for st, on in damping.items() if on)
    if flagged:
        names = {r["station"]: r["name"] for r in annual}
        print(
            f"\n  coastal_damping: {len(flagged)} station(s) warm more than "
            f"{DAMPING_SD} sd below the median under {ref}."
        )
        print("  Descriptive only -- nothing is corrected, and this is a LOCA2")
        print("  property at the shoreline, not a substitution artefact:")
        for st in sorted(flagged, key=lambda s: warming.get(s, 0.0)):
            sub = " (substituted)" if any(
                r["station"] == st and r.get("off_grid_substituted") for r in annual
            ) else ""
            print(f"      {str(names.get(st))[:30]:<30} {warming.get(st, float('nan')):+6.2f}%{sub}")


if __name__ == "__main__":
    sys.exit(main())
