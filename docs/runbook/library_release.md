# Runbook — publishing a data library release

Covers both data libraries the project ships:

| | California Future Weather Library | Projected reference-ETo library |
|---|---|---|
| artifact | 207 EPW files | 3,132 CSVs + docs + manifest |
| generator | `scripts/run_step8_epw_generation.py` | `scripts/build_eto_library.py` (via `scripts/run_eto_library_ec2.sh`) |
| build output | `data/processed/weather_files/v0_1_x/` | `dist/eto_library/` |
| release page | [`weather_library_release.md`](../weather_library_release.md) | [`eto_library_release.md`](../eto_library_release.md) |
| tag | `weather-library-v0.1.2` | `eto-library-v0.2.0` |
| DOI | `10.5281/zenodo.24637942` (all versions: `10.5281/zenodo.21361853`) | `10.5281/zenodo.22906386` (all versions; v0.2.0: `10.5281/zenodo.23465320`) |

Both output paths are gitignored (`.gitignore:9`, `:68`). **Data is never
committed** — proposal 0003 v2 Q4. The repo tracks generators and release
records only.

This runbook exists because the first release's procedure was not written
down. The only surviving trace was a single line in a pre-public checklist,
and reconstructing the rest from memory a few months later was slower and less
certain than it needed to be.

---

## 0. Before anything: the DOI ordering problem

**Read this first — getting it wrong means rebuilding or shipping a bundle
that cannot cite itself.**

Every caveat has to travel with the data, because nobody downloading a tarball
can follow a link into this repository. That principle applies to the citation
too: a bundle whose `README.md` cannot tell a user how to cite it sends them
back to a repo they do not have.

But the DOI does not exist until Zenodo mints it, and the bundle is built
before it is uploaded. Zenodo resolves this with **Reserve DOI**, which hands
you the identifier *before* publishing:

1. Create the deposition and **Reserve DOI** — do not publish yet
2. Put the DOI into the bundle's README template and the release page
3. **Rebuild** so the DOI is inside the artifact
4. Re-verify, then upload that tarball and publish

For the ETo library the rebuild is the build step alone (~15 min with a warm
prefetch), and the builder takes the DOI directly:

```bash
python scripts/build_eto_library.py --out-dir dist/eto_library --daily \
  --doi 10.5281/zenodo.NNNNNNN
```

Without `--doi` the README states plainly that no DOI has been minted, rather
than going quiet — silence reads as an oversight, a stated absence reads as a
build that has not been deposited yet.

---

## 1. Build and verify

**Weather library** — see [`weather_library_generation.md`](weather_library_generation.md).

**ETo library**, on the EC2 instance:

```bash
source ~/miniforge3/etc/profile.d/conda.sh     # Miniforge's -b install does not touch the profile
cd ~/cal-resilience && git pull
git log --oneline -1                            # confirm the commit you expect

export CIMIS_SFTP_HOST=<cimis-sftp-host>        # from your DWR CIMIS SFTP access
export CIMIS_SFTP_USER=<cimis-sftp-username>
export CIMIS_SFTP_PASS=...                      # never write these to a file in the repo

DAILY=1 bash scripts/run_eto_library_ec2.sh 2>&1 | tee run_eto_library.log
```

The runner verifies before packaging — it reconciles `manifest.csv` against
files on disk and runs `sha256sum -c` over the whole tree, refusing to tar a
bundle that does not check out. Expect:

```
manifest rows: 3132   data files on disk: 3132
stations: 261
sha256: all files verify
```

**Check `git log` before launching.** Two releases have been lost to a build
running pre-fix code after a `git pull` that did not happen; both times the
symptom was a stale artifact that looked plausible.

**Delete artifacts the current build no longer writes.** A build overwrites
what it produces but will not remove a file it has stopped producing, and a
stale leftover gets swept into the tarball and breaks the checksums.

### Independent verification

Do not rely on the build's own checks alone. Open the artifact:

```bash
tar -xzf eto_library.tar.gz && cd eto_library
sha256sum -c SHA256SUMS.txt          # every file, not the tarball
```

For the ETo library, `scripts/…` has no audit entry point yet; the v0.1.0
release was verified by opening all 3,132 files and reading all 20,042,973
rows — checking NaN, non-positive values, percentile ordering, month
completeness, date order and gaps, and that each file's station, scenario,
horizon and `n_members` match what its path claims. Worth repeating on any
release whose build code changed.

**Hash the files, not the archive.** Gzip embeds a timestamp, so re-taring
identical data yields a different digest. `SHA256SUMS.txt` is per file for
this reason.

---

## 2. Zenodo deposition

New dataset (not a revision of an existing one):

1. **zenodo.org** → log in (GitHub or ORCID).
2. **New upload.** Use *New version* only when revising an existing record —
   that keeps the concept DOI and mints a new version DOI.
3. Upload the tarball **and** `SHA256SUMS.txt` as separate files, so a user can
   verify without unpacking. 50 GB per record; both libraries are far inside it.
4. **Reserve DOI** (see §0).
5. Metadata — upload type **Dataset**, CC-BY-4.0, version matching the tag.
   Draft metadata for the ETo library lives in the working directory
   (`zenodo_eto_library.json`), untracked.
6. **Related works** — add the repository as *is supplement to*, and the
   upstream data sources as *is derived from* (CIMIS and Cal-Adapt for ETo;
   Cal-Adapt for the weather library). **This step was missed on the first
   release** and had to be added afterwards.
7. **Publish.**

Two properties worth knowing before you need them:

* **Metadata edits after publishing do not change the DOI.** A missed Related
  Work is fixable in place.
* **Files are immutable.** A wrong tarball needs a *New version*, which gets a
  new version DOI under the same concept DOI.
* Zenodo mints **two** DOIs: a concept DOI resolving to the latest version, and
  a per-version DOI. **Cite the concept DOI** in the release page so it keeps
  working across future versions.

Zenodo's GitHub integration does not help here — it archives repository source
snapshots, not release assets — so the data upload is manual for both
libraries.

---

## 3. GitHub Release

```bash
gh release create eto-library-v0.1.0 \
  --title "Projected reference-ETo library v0.1.0" \
  --notes-file <notes.md> \
  eto_library.tar.gz \
  dist/eto_library/SHA256SUMS.txt \
  dist/eto_library/README.md
```

Matching what the weather library releases carry: the tarball, `SHA256SUMS.txt`
and the bundle `README.md` as separate assets, so a browser can read the
caveats without downloading 317 MB.

The data tag is **independent of the code tag** — a library release does not
imply a framework release.

---

## 4. Close the loop

1. Put the **concept DOI** into the release page's Citation section.
2. Confirm the Related Works entry points at the repository.
3. If the DOI was reserved but the bundle was built before it (§0), either
   rebuild or state the omission in the release notes.
4. Tell whoever is waiting — for example, anyone building on the ETo library.

---

## What goes wrong

Recorded from the releases actually performed, so the next one can skip them:

| | |
|---|---|
| Build ran on stale code | `git pull` silently not taken. Check `git log --oneline -1` before launching. |
| Stale artifact re-sent | The tarball's mtime changes on a re-tar even when nothing was rebuilt. Check timestamps *inside* the log, not on the file. |
| Leftover file from a previous build | Swept into the tarball, breaks `SHA256SUMS.txt`. Delete artifacts the current code no longer writes. |
| Related Works missed on Zenodo | Fixable in place; metadata edits do not change the DOI. |
| Packaging check off by one | A `find -name '*_annual.csv'` also matched the root `eto_annual.csv`. Count by depth, not by name. |
| Bundle cannot cite itself | Reserve the DOI before the final build (§0). |
