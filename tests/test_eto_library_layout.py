"""Station and scenario directory naming for the ETo library bundle (#257).

The library ships one set of files per station per scenario, so two strings
become filesystem paths and both have a way of going wrong that a review does
not catch.

**The station number carries uniqueness; the name is decoration.** Slugging the
name alone collides on the real DWR station list -- Lamont (9 and 93), Orland
(14 and 61), Thermal (24 and 50), San Diego (45 and 66), Santa Paula (58 and
198) are five pairs of different places sharing a name. A name-first scheme is
already broken on today's data.

**Nine names carry a forward slash** ("Fresno/F.S.U. USDA", "Beach /Santa Cruz
CO", "Shafter/USDA"). A slug containing "/" writes outside the directory it was
meant to name, which is the one failure here that is worse than a crash.

**"historical" is not None.** The shared scenario mapper spells the baseline
``None`` and maps by stripping dots and hyphens, which is a no-op on the string
this script actually uses -- so an unadapted call returns "historical" and every
baseline lands in a directory the convention does not have. Silently.

Everything here is a pure function of two arguments, so nothing touches a cache
or a layer.
"""

from __future__ import annotations

import importlib.util
import inspect
import pathlib

import pandas as pd
import pytest

SPEC = importlib.util.spec_from_file_location("bel", "scripts/build_eto_library.py")
bel = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(bel)


class TestTheSlugIsUniqueByConstruction:
    def test_a_known_station_slugs_as_expected(self) -> None:
        """Positive control. Without it, every absence assertion below would
        also pass for a function that returned the empty string."""
        assert bel.station_slug(6, "Davis") == "cimis006_davis"

    @pytest.mark.parametrize(
        "pair",
        [
            ((9, "Lamont"), (93, "Lamont")),
            ((14, "Orland"), (61, "Orland")),
            ((24, "Thermal"), (50, "Thermal")),
            ((45, "San Diego"), (66, "San Diego")),
            ((58, "Santa Paula"), (198, "Santa Paula")),
        ],
    )
    def test_the_real_duplicate_names_stay_distinct(self, pair) -> None:
        """These five pairs exist in DWR's station list today. This is the test
        that a name-only slug fails."""
        (a_no, a_name), (b_no, b_name) = pair
        assert bel.station_slug(a_no, a_name) != bel.station_slug(b_no, b_name)

    def test_the_number_is_zero_padded_so_directories_sort(self) -> None:
        assert bel.station_slug(6, "Davis").startswith("cimis006_")
        assert bel.station_slug(198, "Santa Paula").startswith("cimis198_")


class TestTheSlugIsFilesystemSafe:
    @pytest.mark.parametrize(
        "name, expected",
        [
            ("Fresno/F.S.U. USDA", "cimis001_fresno_f_s_u_usda"),
            ("Beach /Santa Cruz CO", "cimis001_beach_santa_cruz_co"),
            ("CSP-MENDOCINO HEADLANDS-SEA ARCH", "cimis001_csp_mendocino_headlands_sea_arch"),
            ("Bryte (experimental)", "cimis001_bryte_experimental"),
            ("King City-Oasis Rd.", "cimis001_king_city_oasis_rd"),
        ],
    )
    def test_punctuation_is_collapsed(self, name, expected) -> None:
        assert bel.station_slug(1, name) == expected

    def test_no_slug_can_contain_a_path_separator(self) -> None:
        """The failure that is worse than a crash: a slug with "/" in it writes
        outside its own directory."""
        for name in ("Fresno/F.S.U. USDA", "a/b/c", "..", "../../etc/passwd"):
            slug = bel.station_slug(1, name)
            assert "/" not in slug and "\\" not in slug
            # Control: the function is still producing a real name, so the
            # absence above is not passing on an empty return.
            assert slug.startswith("cimis001")

    def test_it_is_lowercase_so_case_insensitive_filesystems_cannot_collide(self) -> None:
        assert bel.station_slug(1, "DAVIS") == bel.station_slug(1, "davis")

    def test_a_name_of_pure_punctuation_still_yields_a_usable_directory(self) -> None:
        slug = bel.station_slug(42, "---")
        assert slug == "cimis042"
        assert not slug.endswith("_")

    def test_it_is_stable_and_idempotent(self) -> None:
        once = bel.station_slug(6, "Davis")
        assert bel.station_slug(6, "Davis") == once
        assert bel.station_slug(6, once) == "cimis006_cimis006_davis"


class TestTheScenarioDirectory:
    @pytest.mark.parametrize(
        "scenario, expected",
        [
            ("historical", "baseline"),
            ("ssp2-4.5", "ssp245"),
            ("ssp3-7.0", "ssp370"),
            ("ssp5-8.5", "ssp585"),
        ],
    )
    def test_every_scenario_maps_to_the_house_directory(self, scenario, expected) -> None:
        assert bel.scenario_dir(scenario) == expected

    def test_historical_is_adapted_rather_than_passed_through(self) -> None:
        """The shared mapper strips dots and hyphens, which does nothing to
        "historical". Unadapted it returns "historical" and the baseline lands
        somewhere the convention does not have."""
        from cal_resilience.weather_library.pipeline import _subdir_for_scenario

        assert _subdir_for_scenario("historical") == "historical"  # the trap
        assert bel.scenario_dir("historical") == "baseline"  # what we do instead

    def test_it_delegates_rather_than_remapping(self) -> None:
        """The point of reuse is that the two release artefacts cannot disagree
        about what ssp245 means. A local reimplementation would pass every
        value test above while defeating that."""
        assert "_subdir_for_scenario" in inspect.getsource(bel.scenario_dir)


class TestTheCollisionGuard:
    def _frame(self, rows) -> pd.DataFrame:
        return pd.DataFrame(rows, columns=["station", "name"])

    def test_a_clean_list_returns_one_slug_per_station(self) -> None:
        got = bel.assert_slugs_are_unique(
            self._frame([(6, "Davis"), (9, "Lamont"), (93, "Lamont")])
        )
        assert got == {
            6: "cimis006_davis",
            9: "cimis009_lamont",
            93: "cimis093_lamont",
        }

    def test_a_duplicated_station_number_is_refused(self) -> None:
        """The guard exists because the uniqueness argument rests on station
        numbers being unique in DWR's spreadsheet. A collision would otherwise
        surface as one station's files overwriting another's -- data loss that
        looks like a successful build."""
        with pytest.raises(SystemExit, match="collision"):
            bel.assert_slugs_are_unique(self._frame([(6, "Davis"), (6, "Davis")]))


# ---------------------------------------------------------------------------
# The bundle tree
# ---------------------------------------------------------------------------
COMBOS = bel.horizons_for(bel.SCENARIOS)
PCTS = (5, 17, 50, 83, 95)


def _synthetic(n_stations: int = 3):
    """annual / monthly / daily frames with the real column set."""
    import numpy as np

    names = [("Davis", "Yolo"), ("Fresno/F.S.U. USDA", "Fresno"), ("Lamont", "Kern")]
    ann, mon, daily = [], [], []
    for st, (nm, cty) in enumerate(names[:n_stations], 1):
        for h, sc, y0, y1 in COMBOS:
            common = dict(
                station=st,
                name=nm,
                county=cty,
                lat=38.5,
                lon=-121.7,
                elev_m=18.0,
                sample_lat=38.5,
                sample_lon=-121.7,
                off_grid_substituted=(st == 2),
                substitute_displacement_km=2.74 if st == 2 else None,
                substitute_source="nearest_land_cell" if st == 2 else None,
                horizon=h,
                scenario=sc,
                start_year=y0,
                end_year=y1,
                n_members=17,
                warming_pct=12.0,
                warming_residual_pp=-0.5,
                coastal_damping=(st == 3),
                damping_reference_scenario="ssp5-8.5",
            )
            ann.append({**common, **{f"annual_mm_p{p}": 1000.0 + p for p in PCTS}})
            for m in range(1, 13):
                mon.append(
                    {**common, "month": m, **{f"eto_mm_day_p{p}": 3.0 + p / 100 for p in PCTS}}
                )
            idx = pd.date_range(f"{y0}-01-01", periods=5)
            daily.append(
                pd.DataFrame(
                    {
                        "station": st,
                        "scenario": sc,
                        "horizon": h,
                        "date": idx,
                        **{f"eto_mm_p{p}": np.full(5, 3.0 + p / 100) for p in PCTS},
                        "n_members": 17,
                        "off_grid_substituted": (st == 2),
                        "coastal_damping": (st == 3),
                    }
                )
            )
    return ann, mon, daily


@pytest.fixture
def bundle(tmp_path):
    ann, mon, daily = _synthetic()
    out = tmp_path / "eto_library"
    out.mkdir()
    pd.DataFrame(ann).to_csv(out / "eto_annual.csv", index=False)
    pd.DataFrame(mon).to_csv(out / "eto_monthly_climatology.csv", index=False)
    slugs = bel.assert_slugs_are_unique(
        pd.DataFrame(ann).drop_duplicates("station")[["station", "name"]]
    )
    manifest = bel.write_library_tree(out, ann, mon, daily, slugs)
    pd.DataFrame(manifest).to_csv(out / "manifest.csv", index=False)
    bel.write_bundle_docs(out, ann, manifest)
    bel.write_checksums(out)
    return out, manifest, ann, mon


class TestTheTreeIsAPartitionOfTheFlatFiles:
    """The invariant the whole restructure rests on.

    If the tree were ever derived rather than sliced, the two would disagree
    about a value with no error to show for it -- and every verification
    written against the root CSVs (1,827 rows, member counts, percentile
    ordering) would stop meaning anything about what users actually download.
    """

    def test_the_fixture_is_non_trivial(self, bundle) -> None:
        """Without this, an empty-vs-empty comparison below passes vacuously."""
        _, manifest, ann, _ = bundle
        assert len({r["station"] for r in manifest}) > 1
        assert len({r["scenario"] for r in manifest}) > 1
        assert len(ann) == 3 * len(COMBOS)

    def test_concatenating_the_annual_files_reproduces_the_root(self, bundle) -> None:
        out, manifest, _, _ = bundle
        tree = pd.concat(
            [
                pd.read_csv(out / r["relative_path"])
                for r in manifest
                if r["resolution"] == "annual"
            ],
            ignore_index=True,
        )
        root = pd.read_csv(out / "eto_annual.csv")
        k = ["station", "scenario", "horizon"]
        assert list(tree.columns) == list(root.columns)
        assert (
            tree.sort_values(k)
            .reset_index(drop=True)
            .equals(root.sort_values(k).reset_index(drop=True))
        )

    def test_concatenating_the_monthly_files_reproduces_the_root(self, bundle) -> None:
        out, manifest, _, _ = bundle
        tree = pd.concat(
            [
                pd.read_csv(out / r["relative_path"])
                for r in manifest
                if r["resolution"] == "monthly"
            ],
            ignore_index=True,
        )
        root = pd.read_csv(out / "eto_monthly_climatology.csv")
        k = ["station", "scenario", "horizon", "month"]
        assert (
            tree.sort_values(k)
            .reset_index(drop=True)
            .equals(root.sort_values(k).reset_index(drop=True))
        )


class TestTheTreeShape:
    def test_one_directory_per_station_and_four_per_scenario(self, bundle) -> None:
        out, _, _, _ = bundle
        stations = sorted(p.name for p in out.iterdir() if p.is_dir())
        assert stations == ["cimis001_davis", "cimis002_fresno_f_s_u_usda", "cimis003_lamont"]
        assert sorted(p.name for p in (out / stations[0]).iterdir() if p.is_dir()) == [
            "baseline",
            "ssp245",
            "ssp370",
            "ssp585",
        ]

    def test_the_baseline_is_a_peer_not_a_copy(self, bundle) -> None:
        """One baseline per station. Copying it into each SSP directory would
        turn the partition into a 3x over-count on concatenation."""
        out, manifest, _, _ = bundle
        base = [
            r for r in manifest if r["scenario_dir"] == "baseline" and r["resolution"] == "annual"
        ]
        assert len(base) == 3  # one per station, not one per station per SSP
        assert all(pd.read_csv(out / r["relative_path"]).shape[0] == 1 for r in base)

    def test_every_manifest_path_exists_and_its_digest_matches(self, bundle) -> None:
        out, manifest, _, _ = bundle
        assert manifest
        for r in manifest:
            path = out / r["relative_path"]
            assert path.exists()
            assert path.stat().st_size == r["file_size_bytes"]
            assert bel._sha256(path) == r["sha256"]

    def test_checksums_cover_every_file_but_themselves(self, bundle) -> None:
        out, _, _, _ = bundle
        listed = {ln.split("  ", 1)[1] for ln in (out / "SHA256SUMS.txt").read_text().splitlines()}
        on_disk = {
            str(p.relative_to(out))
            for p in out.rglob("*")
            if p.is_file() and p.name != "SHA256SUMS.txt"
        }
        assert listed == on_disk

    def test_a_station_json_travels_with_each_station(self, bundle) -> None:
        import json

        out, _, _, _ = bundle
        payload = json.loads((out / "cimis002_fresno_f_s_u_usda" / "station.json").read_text())
        assert payload["station"] == 2
        assert payload["sampling"]["off_grid_substituted"] is True
        # The baseline median travels as a scalar so a user who extracts one
        # scenario directory can still form the ratio.
        assert payload["baseline_annual_mm"] is not None


class TestTheDocumentationTravels:
    def test_the_methodology_is_copied_not_pointed_at(self, bundle) -> None:
        out, _, _, _ = bundle
        text = (out / "methodology.md").read_text()
        assert len(text) > 2000
        assert "reference evapotranspiration" in text.lower()

    def test_no_relative_link_survives_the_copy(self, bundle) -> None:
        """A relative link is dead inside a tarball, and this is the one
        document whose purpose is to work outside the repo."""
        import re

        out, _, _, _ = bundle
        targets = re.findall(r"\]\(([^)]+)\)", (out / "methodology.md").read_text())
        # Control: there ARE links, so the absence below is not vacuous.
        assert targets
        assert all(t.startswith(("http://", "https://", "#")) for t in targets)

    def test_every_rewritten_link_points_at_a_file_that_exists(self, bundle) -> None:
        """Absolute is not the same as correct.

        The first version of this check asserted only that nothing relative
        survived, and passed while `../prototype_runs/015_...` was being
        rewritten to `docs/methods/prototype_runs/015_...` -- absolute, and a
        404. The cause was `lstrip("./")`, which removes every leading "." and
        "/" character and so deletes the parent hop rather than resolving it.
        """
        import re

        out, _, _, _ = bundle
        prefix = "https://github.com/cal-resilience/cal-resilience/blob/main/"
        targets = [
            t
            for t in re.findall(r"\]\(([^)]+)\)", (out / "methodology.md").read_text())
            if t.startswith(prefix)
        ]
        assert targets, "no rewritten repo links found -- the rewrite did nothing"
        dead = [t for t in targets if not pathlib.Path(t[len(prefix) :]).exists()]
        assert not dead, f"rewritten links point at files that do not exist: {dead}"

    def test_the_readme_reports_what_was_actually_built(self, bundle) -> None:
        out, _, _, _ = bundle
        readme = (out / "README.md").read_text()
        assert "3 DWR CIMIS weather stations" in readme
        assert "ETo is not ETa" in readme
        assert "not a member" in readme
        assert "do not commute with summation" in readme

    def test_the_data_licence_is_separate_from_the_code_licence(self, bundle) -> None:
        out, _, _, _ = bundle
        text = (out / "LICENSE-DATA.txt").read_text()
        assert "CC BY 4.0" in text
        assert "BSD-3-Clause" in text


class TestThereIsNoCombinedDailyFileAtTheRoot:
    """968 MB of duplication, measured on the real build.

    The combined daily writer predated the per-station tree and outlived the
    change that made it redundant. It duplicated in one unusable lump what the
    tree already carries in addressable pieces, and it forced `pd.concat` over
    every frame -- materialising a second full copy of a ~1.6 GB table, which
    is the memory trap the per-station layout was supposed to remove.

    It also kept the name `eto_daily_median.csv.gz` after the series gained
    five percentiles, so it was advertising a median it no longer contained.
    """

    def test_the_root_holds_only_the_two_index_csvs(self, bundle) -> None:
        out, _, _, _ = bundle
        root_csvs = sorted(p.name for p in out.glob("*.csv"))
        assert root_csvs == ["eto_annual.csv", "eto_monthly_climatology.csv", "manifest.csv"]

    def test_no_gzipped_daily_lump_is_written(self, bundle) -> None:
        out, _, _, _ = bundle
        assert not list(out.glob("*.gz"))
        # Control: the daily data DOES exist, per station, so the absence above
        # is the combined file being gone rather than daily never being built.
        assert list(out.glob("*/*/*_daily.csv"))

    def test_the_source_no_longer_concatenates_every_daily_frame(self) -> None:
        """`pd.concat(daily)` over the whole list is the memory trap. The tree
        writer concatenates per (station, scenario), which is bounded."""
        src = pathlib.Path("scripts/build_eto_library.py").read_text()
        assert "pd.concat(daily, ignore_index=True)" not in src
        assert "eto_daily_median" not in src.replace(
            '# It was also still named "eto_daily_median", which stopped being true when', ""
        )


class TestTheBundleCanCiteItself:
    """A bundle whose README cannot say how to cite it sends the reader back to
    a repository they do not have -- which is the thing the travelling
    documentation exists to prevent."""

    def _docs(self, tmp_path, doi):
        ann, mon, daily = _synthetic()
        out = tmp_path / "b"
        out.mkdir()
        slugs = bel.assert_slugs_are_unique(
            pd.DataFrame(ann).drop_duplicates("station")[["station", "name"]]
        )
        man = bel.write_library_tree(out, ann, mon, daily, slugs)
        bel.write_bundle_docs(out, ann, man, doi=doi)
        return (out / "README.md").read_text(), (out / "LICENSE-DATA.txt").read_text()

    def test_a_reserved_doi_reaches_the_readme_and_the_licence(self, tmp_path) -> None:
        readme, licence = self._docs(tmp_path, "10.5281/zenodo.9999999")
        assert "https://doi.org/10.5281/zenodo.9999999" in readme
        assert "10.5281/zenodo.9999999" in licence

    def test_without_one_the_readme_says_so_rather_than_going_quiet(self, tmp_path) -> None:
        """Silence reads as an oversight; a stated absence reads as a build
        that has not been deposited yet."""
        readme, _ = self._docs(tmp_path, None)
        assert "DOI has not been minted" in readme
        # Control: the citation section still exists and names the sources.
        assert "ASCE-EWRI (2005)" in readme
        assert "doi.org" not in readme
