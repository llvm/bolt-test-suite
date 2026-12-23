# Release CI

This document is for repository maintainers and release administrators. It
covers privileged publication and repository settings; general contributors do
not need release write permission or the manual release workflow. Contributor
setup and local testing are documented in the [README](../README.md) and
[CONTRIBUTING.md](../CONTRIBUTING.md).

This repository uses recipe manifests to build release-backed binary artifacts.
Each recipe is one release identity: one binary name, one version, one target
triple, one compiler identity, one compiler-options description, and one
GitHub Release.

## CI Jobs

The lightweight `CI` workflow performs pre-merge checks on GitHub-hosted
runners. It validates the Python scripts, checks every recipe manifest, derives
release metadata, and runs packaging in dry-run mode without building or
executing recipe code.

After a change is merged to `main`, the `Post-merge release checks` workflow
builds changed recipes and transfers the results through a short lived,
digest addressed Actions handoff. The test job verifies and materializes that
handoff into its release artifact root, then runs the associated lit tests
against the candidates. The publisher replaces the public releases only after
the tests pass. The candidates are not draft GitHub Releases, so a failed build
or test leaves the current public releases untouched.

The `Release artifact` workflow is manual-only. Its read only self hosted job
performs the Docker/buildx package step and verifies the generated archives.
It transfers a digest addressed handoff to a separate GitHub hosted publisher;
only that publisher receives `contents: write`.

The publisher accepts handoffs only from `refs/heads/main` in the repository
running the workflow. Before invoking the GitHub CLI it verifies the transferred
artifact digest, safe archive layout, per file checksums, portable metadata,
selected recipes, and source commit against a fresh checkout of the same commit.
Manual and post merge publishers share a non-cancelling concurrency group.
The post merge availability check also selects a build when a test needs a
release that is missing or draft, even if the recipe itself did not change.

## Per-Binary Releases

Each recipe produces an independent GitHub Release. Do not group unrelated
binaries into a shared release.

For the current `bzip2` recipe, the release identity is:

```text
binary/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs
```

If a future recipe is added, it should produce its own release, for
example:

```text
binary/<program-version>_<target-triple>_<compiler-version>_<compiler-options-description>
```

Each release should contain these three assets for that recipe:

```text
<program-version>_<target-triple>_<compiler-version>_<compiler-options-description>.tar.zst
SHA256SUMS
artifact.json
```

Before publishing, inspect the packaged archive for any upstream license or
notice files required for redistribution. Add required files to the
`/opt/<name>/` install tree so the final stage includes them in the
archive.

The target-triple token keeps a known vendor component, for example
`arm64-apple-darwin`, but omits an unspecified vendor component. The current
AArch64 Linux artifact is named with `aarch64-linux-gnu`.

The validation script fails if multiple recipes derive the same release tag,
archive filename, or asset basename.

## Updating An Existing Recipe

Adding, modifying, or renaming a Dockerfile referenced by a recipe manifest
selects that recipe for a candidate build and its associated lit test. The
post-merge order is:

1. Build and package the candidate on the artifact builder.
2. Verify the digest addressed handoff and materialize it on the test runner.
3. Run the selected lit test against the candidate artifact.
4. If the test passes, verify the handoff again in the publisher and replace
   the release at the recipe's canonical tag.

The current public release remains available when the build, handoff
verification, or lit test fails. Before replacing an existing release, the
publisher downloads and verifies its assets and records its tag reference.
If deletion, creation, upload, or final verification fails, it attempts to
restore and verify the previous release from that local copy. A sustained
GitHub or network outage can prevent restoration after deletion. The
publisher reports both failures in that case. The one day Actions handoff
permits a failed publication job to be rerun without rebuilding the recipe
while that handoff remains available.

Release tags intentionally mean "latest approved build for this recipe
identity." They are not revisions and do not preserve every historical build.
If identity fields such as the version, target, compiler, or compiler-options
description change, the manifest derives a different tag. Otherwise, a passing
Dockerfile rebuild replaces the assets and moves the same tag to the merged
commit. Consequently, checking out an older repository commit and downloading
its canonical release tag may retrieve the newest approved artifact for that
identity.

Do not enable GitHub's immutable releases setting for this repository: normal
post-merge Dockerfile updates must be able to replace an existing canonical
release. Test only changes run against the current public release when it is
available. If that release is missing or draft, post-merge CI builds, tests,
and publishes a candidate.

## Manual Release Flow

Build and publish one recipe:

```text
Actions -> Release artifact -> Run workflow
recipe: test/AArch64/Recipes/bzip2-aarch64.recipe.json
```

Build and publish every recipe independently:

```text
Actions -> Release artifact -> Run workflow
recipe: all
```

Early runs should keep `draft=true`. Use `overwrite=true` only when
intentionally replacing a failed or obsolete test release.
Run the manual workflow from `main`; its publish job does not run for other
refs.

## Publishing Releases

Publishing uses the same manual `Release artifact` workflow as draft creation,
but sets `draft=false`. Because that creates a public GitHub Release, the
workflow requires `publish_confirm=publish` whenever `draft=false` is selected.
Publish the current `bzip2` recipe as a public release:

```text
Actions -> Release artifact -> Run workflow
recipe: test/AArch64/Recipes/bzip2-aarch64.recipe.json
artifact_root: /tmp/bolt-test-suite-artifacts
draft: false
overwrite: false
publish_confirm: publish
```

Do not use `overwrite=true` for normal publishing. If a matching draft release
already exists, the workflow refreshes its assets and publishes that draft as a
normal public release. If a matching public release still carries stale release
state metadata from an older workflow run, rerunning this publish flow refreshes
the assets and clears that metadata.

After publishing, verify the GitHub Release page shows the expected tag and
assets:

```text
binary/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs
bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs.tar.zst
SHA256SUMS
artifact.json
```

## Consuming Published Releases In CI

The standalone published release test workflows do not build or publish
release artifacts. They download the assets already attached to each recipe's
published GitHub Release:

```bash
python3 scripts/download-release-artifacts.py \
  --repo OWNER/REPO \
  --release-root "$RUNNER_TEMP/bolt-test-suite-release-root" \
  --overwrite
```

The downloader recreates the local layout consumed by lit:

```text
$RUNNER_TEMP/bolt-test-suite-release-root/releases/binary/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs/
```

After download, CI runs `verify-release-artifacts.py` for the selected recipes.
The verifier calls `prepare-release-artifact.py`, checks archive checksums,
extracts each archive, and confirms the expected binary exists before lit runs.

## Local Validation

Run the same lightweight validation used by CI:

```bash
python3 -m py_compile scripts/*.py lit.cfg.py
python3 scripts/test-audit-release-recipes.py
python3 scripts/test-check-release-artifacts.py
python3 scripts/test-prepare-release-artifact.py
python3 scripts/test-release-handoff.py
python3 scripts/test-publish-release-artifacts.py
python3 scripts/test-select-changed-release-recipes.py
python3 scripts/test-release-workflows.py
python3 scripts/validate-release-recipes.py \
  --write-derived-dir /tmp/bolt-test-suite-derived --list
python3 scripts/audit-release-recipes.py
for derived_json in /tmp/bolt-test-suite-derived/*.json; do
  python3 scripts/package-release-artifact.py --dry-run \
    --source-commit "$(git rev-parse HEAD)" "$derived_json"
done
```
