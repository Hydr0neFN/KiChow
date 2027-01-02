# Releasing KiChow

KiChow is released from GitHub (`https://github.com/Hydr0neFN/KiChow`). The release also goes to
[PyPI](https://pypi.org/project/kichow/) (see [PyPI](#pypi)). There is no npm package yet.

## Steps

1. Bump the version in `pyproject.toml`, `src/copper_kicad/__init__.py`, `server.json`,
   `plugin/.claude-plugin/plugin.json`, `plugin/.codex-plugin/plugin.json`, `plugin/.mcp.json`,
   `.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, `mcpb/manifest.json`, and
   `npm/package.json`. Update `uv.lock` with `uv lock` (or update the project entry's version).
2. Update `CHANGELOG.md`.
3. Build the wheel:

   ```bash
   uv build --wheel
   cd dist && sha256sum kichow-<version>-py3-none-any.whl > SHA256SUMS.txt
   ```

   This writes `dist/kichow-<version>-py3-none-any.whl` and `dist/SHA256SUMS.txt`. The one-line installers need the second
   file. If you build the wheel again, write the sum again.

   `KiChow-Setup.exe` comes from CI, not from this computer: the workflow
   [`windows-setup.yml`](../.github/workflows/windows-setup.yml) builds it and tests it on a clean Windows (install, update,
   repair, take over from uv, remove). Take the artifact `KiChow-Setup` of the run of the commit that you release, and name the
   file `KiChow-Setup.exe`: the README links to this name. Add its sum to `SHA256SUMS.txt`.
4. Run the checks and test suite:

   ```bash
   python scripts/rebrand.py --check
   python tests/test_distribution.py
   python tests/test_protocol.py
   python tests/test_compat.py
   ```

   CI must be green for the commit that you release. Its job "install, use, remove" (`scripts/remove_check.py`) installs
   KiChow on a real KiCad, uses it, runs `kichow uninstall --all` and fails for each path that is not as before.
5. Tag `v<version>` and push the tag.
6. Create the GitHub release for `v<version>` and attach `dist/kichow-<version>-py3-none-any.whl`, `dist/KiChow-Setup.exe`
   and `dist/SHA256SUMS.txt`. The sums must be of the files that the release carries. This also uploads the version
   to [PyPI](#pypi), where a version can never be replaced: do the checks of step 4 first.
   `plugin/.mcp.json` points directly to that release asset URL:
   `https://github.com/Hydr0neFN/KiChow/releases/download/v<version>/kichow-<version>-py3-none-any.whl`.
7. `python scripts/check_release_urls.py` must report 0 problems: it fetches every address in the README, the install guide
   and the plugin files, the wheel and `SHA256SUMS.txt`, and compares the sum with the wheel.

## PyPI

The workflow [`publish.yml`](../.github/workflows/publish.yml) builds the wheel and the source package from the tag and uploads them
when a release is published. A pre-release is not uploaded, also not when you turn it into a release later: then start the
workflow by hand (see below). There is no token: PyPI trusts this workflow
([Trusted Publishing](https://docs.pypi.org/trusted-publishers/)). The publisher on PyPI has these values: project `kichow`,
owner `Hydr0neFN`, repository `KiChow`, workflow `publish.yml`, environment `pypi`. In the settings of the
GitHub repository, the environment `pypi` accepts only tags `v*`.

- To upload by hand or to try again: `gh workflow run publish.yml --ref v<version>`. It uploads any tag, also one of a
  pre-release. Tags up to v1.2.1 do not have the workflow. PyPI never takes the same version twice.
- PyPI shows the README of the package. `pyproject.toml` changes its relative links into links to the tag of the version.

## Java and the router

KiChow downloads one fixed Java and one fixed Freerouting. Their versions and checksums are in
`src/copper_kicad/pcb/freerouting.py` (`JAVA_VERSION`, `JAVA_SHA256`, `FREEROUTING_SHA256`). For a newer one, take the checksums
from the release on GitHub and compare them with a second source, such as nixpkgs, Scoop or the Docker image. Then run one autoroute
with an empty `COPPER_HOME`.

## Inherited packaging

`installer/`, `mcpb/` and `npm/` come from Copper for KiCad. <!-- old name: Copper for KiCad -->
They carry the KiChow name. Only the Windows installer (`installer/windows/`, see step 3) is released. The others are not released yet.

## Take in a new Copper version <!-- old name -->

The branch `copper-renamed` holds only the original program, after a run of [`scripts/rebrand.py`](../scripts/rebrand.py).
Git compares the new version with the last one on that branch, so `main` gets only what the original really changed:

```bash
git remote add upstream https://github.com/claynicholson/copper-kicad-mcp.git   # once (old name)
git fetch upstream --tags
git checkout copper-renamed
git merge --no-commit -s ours <tag>      # the history of the original
git read-tree -m -u <tag>                # and its files
git checkout main -- scripts/rebrand.py
python scripts/rebrand.py
git add -A && git diff --cached          # was a sentence about the metal changed? See the note in rebrand.py
git commit -m "The original <tag> with the name KiChow"
git checkout -b take-in-<tag> main
git merge copper-renamed
```

Solve the conflicts: there are always some in the version numbers and in the install guide. Run
`python scripts/rebrand.py --check` and the tests, push both branches and open a pull request. Merge it with a merge commit,
not with a squash: the next version needs this history.

## When KiCad releases a new version

KiCad point releases arrive every few weeks and do not wait for a KiChow release. For each one: install it, run
`python tests/test_compat.py`, regenerate and diff `tests/data/cli-10.0.json`, read the release notes, then update
`KNOWN_ISSUES` (and `FORMATS` for a new series) in `src/copper_kicad/kicad/compat.py` and the evidence marks in
`docs/COMPATIBILITY.md`. `.github/workflows/kicad-matrix.yml` runs the suites on the KiCad Docker images,
eight jobs per KiCad version (`tests/run_suites.py`).

## Codex plugin metadata

Codex reads `.agents/plugins/marketplace.json` (the repo root `.claude-plugin/marketplace.json` is its
legacy-compatible location). Each entry needs `policy.installation` (`AVAILABLE`), `policy.authentication`
(`ON_INSTALL`) and `category`. Users add the marketplace with `codex plugin marketplace add Hydr0neFN/KiChow`
and install the plugin from the Plugins directory in the Codex app; the CLI has no install command. Re-check the
current documentation at https://developers.openai.com/codex/plugins/build.md before each release.
