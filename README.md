# BOLT Test Suite

The `bolt-test-suite` repository contains a BOLT regression suite used as an
external LLVM project.

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution requirements
and the pull request checklist.

## Repository Structure

Each test normally consumes a separately published artifact built from
its repository recipe. Post-merge checks test newly built candidates before
publication. This document uses `bzip2` as the reference example for the
release-backed model: recipe → packaged local release → lit test consumption.

The key infrastructure files and `bzip2` example files are:

- `scripts/derive-release-artifact.py`
- `scripts/package-release-artifact.py`
- `scripts/package-release-handoff.py`
- `scripts/verify-release-handoff.py`
- `scripts/publish-release-artifacts.py`
- `scripts/audit-release-recipes.py`
- `scripts/select-changed-release-recipes.py`
- `scripts/check-release-artifacts.py`
- `scripts/download-release-artifacts.py`
- `scripts/verify-release-artifacts.py`
- `scripts/prepare-release-artifact.py`
- `scripts/validate-release-recipes.py`
- `test/AArch64/Recipes/bzip2-aarch64.recipe.json`
- `test/AArch64/Recipes/bzip2-aarch64.Dockerfile`
- `test/AArch64/bzip2.test`
- `docs/release-ci.md`
- `docs/runners-ci.md`

## What The Scripts Do

| File | Description |
| --- | --- |
| `derive-release-artifact.py` | Reads a recipe manifest and derives the local naming and directory layout for a release artifact tree. |
| `package-release-artifact.py` | Builds the recipe container image, exports its filesystem, strips container runtime artifacts, archives the result as a `.tar.zst`, writes `SHA256SUMS`, and writes `artifact.json`.<br><br>The release workflows then use `package-release-handoff.py` and `verify-release-handoff.py` to transfer those assets from the read-only self-hosted builder to the separately permissioned publisher. The verifier checks the GitHub artifact digest, source commit, metadata, and all internal checksums before `publish-release-artifacts.py` can modify a release. |
| `check-release-artifacts.py` | Used by post-merge CI. It checks whether releases required by selected tests are public and have the expected assets. A missing or draft release is selected for a candidate build when its recipe can be built. |
| `prepare-release-artifact.py` | Used by lit tests. It reads `artifact.json`, verifies the archive checksum, replaces the caller provided extraction directory with fresh archive contents, and prints the resolved binary path. |
| `audit-release-recipes.py` | Used by PR CI. It performs static safety checks on recipe manifests, Dockerfiles, and lit tests without building or executing recipe code. External Docker base images must use fully qualified registry names pinned to lowercase SHA-256 digests. |
| `select-changed-release-recipes.py` | Used by post-merge CI. It compares two commits and selects recipe manifests that need artifact publishing and/or release-backed lit testing. Adding, modifying, or renaming a recipe Dockerfile selects its manifest for both a new artifact build and its associated lit test. A changed manifest selects its test, and a new or changed release identity selects a build. |
| `download-release-artifacts.py` | Used by lit and CI. It reads recipe manifests, derives the expected GitHub Release tag and asset names, downloads those published assets, and writes the local `releases/` layout consumed by lit. |
| `verify-release-artifacts.py` | Used by CI after downloading releases. It walks the recipe manifests, verifies each downloaded archive through `prepare-release-artifact.py`, extracts each artifact into a verification cache, and confirms the recipe derived binary path exists. |
| `validate-release-recipes.py` | Used by CI and local developers. It validates all recipe manifests, derives release identities, and rejects duplicate per-binary release tags or archive names before expensive artifact builds run. |

## CI And Release Publishing

The repository has five GitHub Actions workflows:

- `CI` validates scripts and recipe metadata on pull requests and pushes.
  PR checks audit recipes statically, but do not build or execute recipe
  Dockerfiles. Trusted workflows handle binary builds and release testing.
- `Release artifact` is a manual workflow for building and publishing real
  release binaries.
- `Post-merge release checks` runs after pushes to `main`. When a merge adds or
  changes a recipe Dockerfile, it builds a candidate artifact and runs the
  associated release-backed lit test against that candidate. Only a passing
  candidate is published. A test-only change uses the existing published
  artifact when it is available; a missing or draft release triggers a build.
  If the checks fail, the workflow comments when it can find the merged PR.
- `Build LLVM/BOLT and test published releases` builds LLVM and BOLT before
  running the release-backed lit tests.
- `Test published releases with external LLVM build` runs the release-backed
  lit tests with an existing LLVM and BOLT build.

Release artifacts are published as GitHub Releases. Each recipe maps to one
independent binary release. For example, the current `bzip2` recipe derives
this release tag:

```text
binary/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs
```

Release tags follow
`binary/<program-version>_<target-triple>_<compiler-version>_<compiler-options-description>`.
The target-triple token omits an unspecified vendor component but keeps a known
vendor component.

A release tag identifies the latest approved build of that recipe identity.
When a Dockerfile changes without changing the manifest fields that form
the tag, post-merge CI tests the new build first and then replaces the
assets at the same tag. The previous public release remains available if
the candidate build or test fails.

Repository maintainers and release administrators can find manual publication,
permission, and failure-recovery procedures in
[`docs/release-ci.md`](docs/release-ci.md). Runner administration is documented
separately in [`docs/runners-ci.md`](docs/runners-ci.md).

## Prerequisites

### For building a local recipe artifact

- `git`
- `python3`
- `docker` with `buildx`
- `tar` with `--zstd` support
- `sha256sum`
- `zstd`

The current recipes build `linux/arm64`. On a non-AArch64 host, Docker must
already be set up to build that platform.

> [!NOTE]
> Downloading published artifacts requires `gh` and network access to the repository.

### For running the tests with LLVM/BOLT

- `git`
- CMake and Ninja
- `python3`
- A working host C and C++ compiler toolchain capable of building LLVM
- Enough local resources for an LLVM/BOLT build

The LLVM build is the expensive part of this setup. A fresh optimized build is
CPU and memory intensive, consumes multiple gigabytes of disk space, and may
take from tens of minutes to hours depending on the host. Reuse a compatible
existing LLVM build when possible.

You can configure LLVM using this repository as an external project.
An example is given below:

```bash
git clone https://github.com/llvm/llvm-project
git clone <repository-url> bolt-test-suite

cmake -G Ninja \
  -S llvm-project/llvm \
  -B bolt-build \
  -DCMAKE_BUILD_TYPE=Release \
  -DLLVM_TARGETS_TO_BUILD="AArch64" \
  -DLLVM_ENABLE_PROJECTS="clang;lld;bolt" \
  -DLLVM_EXTERNAL_PROJECTS="bolt-test-suite" \
  -DLLVM_EXTERNAL_BOLT_TEST_SUITE_SOURCE_DIR="$PWD/bolt-test-suite"

cmake --build bolt-build --target llvm-bolt FileCheck

test -x bolt-build/bin/llvm-lit
bolt-build/bin/llvm-lit --version
bolt-build/bin/llvm-bolt --version
bolt-build/bin/FileCheck --version

export PATH="$PWD/bolt-build/bin:$PATH"
```

When configured this way, LLVM adds the `check-bolt-test-suite` lit target. The test
suite requires `llvm-lit`, `llvm-bolt`, and `FileCheck` from the configured
build; the checks above fail early if those tools are unavailable.

## Build A Local `bzip2` Release

The following walkthrough uses `bzip2`; the same process applies to every
recipe.

Choose a local artifact root. The examples below use:

```bash
ARTIFACT_ROOT=/tmp/bolt-test-suite-artifacts
```

### 1. Derive the release layout

```bash
mkdir -p "$ARTIFACT_ROOT/derived"

python3 scripts/derive-release-artifact.py \
  test/AArch64/Recipes/bzip2-aarch64.recipe.json \
  --artifact-root "$ARTIFACT_ROOT" \
  > "$ARTIFACT_ROOT/derived/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs.json"
```

### 2. Build and package the local release

```bash
python3 scripts/package-release-artifact.py \
  --source-commit "$(git rev-parse HEAD)" \
  "$ARTIFACT_ROOT/derived/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs.json"
```

This creates a local release tree under:

```text
$ARTIFACT_ROOT/releases/binary/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs/
```

The release directory should contain:

- `bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs.tar.zst`
- `SHA256SUMS`
- `artifact.json`

The packaging script also uses:

```text
$ARTIFACT_ROOT/work/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs/
```

as a temporary local work area.

### 3. Optional sanity check

You can validate the fetch-and-extract side directly before running lit:

```bash
python3 scripts/prepare-release-artifact.py \
  --release-root "$ARTIFACT_ROOT" \
  --artifact-id bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs \
  --output-dir "$ARTIFACT_ROOT/test-cache/bzip2"
```

If successful, the command prints the extracted binary path, which should be:

```text
$ARTIFACT_ROOT/test-cache/bzip2/bin/bzip2
```

## Download Published Release Artifacts

CI downloads published GitHub Release assets into the same release-root layout
that local packaging creates:

```bash
ARTIFACT_ROOT=/tmp/bolt-test-suite-artifacts

python3 scripts/download-release-artifacts.py \
  --repo OWNER/REPO \
  --release-root "$ARTIFACT_ROOT" \
  --overwrite
```

For `bzip2`, this populates:

```text
$ARTIFACT_ROOT/releases/binary/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs/
```

with the archive, checksum file, and `artifact.json` from the published GitHub
Release. Verify every downloaded recipe-backed artifact with:

```bash
python3 scripts/verify-release-artifacts.py \
  --release-root "$ARTIFACT_ROOT" \
  --output-root "$ARTIFACT_ROOT/test-cache" \
  --overwrite
```

Each time you run `prepare-release-artifact.py`, it checks the release archive
and extracts its files again. Once extraction succeeds, it replaces the files
from the previous run. This ensures tests use the current archive contents even
when the archive name stays the same. If extraction fails, the previous files
remain in place.

## Run The Release Backed Tests

After configuring LLVM as shown above, build your LLVM tree so `llvm-bolt` is
available in the build you want to test. For normal usage, lit downloads
published release artifacts automatically into:

```text
/tmp/bolt-test-suite-release-root
```

Then run the generated LLVM target from the `bolt-build` directory:

```bash
ninja -C "$PWD/bolt-build" check-bolt-test-suite
```

You can also run a test explicitly with `llvm-lit`; this still triggers the
default download before running release backed tests:

```bash
llvm-lit \
  --filter='bzip2\.test$' \
  "$PWD/bolt-build/tools/bolt-test-suite" \
  -a
```

If you want lit to consume an existing local release root instead of
downloading published assets, provide it through a lit parameter or the
environment:

```bash
llvm-lit \
  --param=release_artifacts_root="$ARTIFACT_ROOT" \
  "$PWD/bolt-build/tools/bolt-test-suite" \
  -a

export BOLT_TEST_SUITE_RELEASE_ARTIFACTS_ROOT="$ARTIFACT_ROOT"
```

If `gh` cannot infer the GitHub repository from the source checkout, pass
`--param=release_artifacts_repo=OWNER/REPO` or set
`BOLT_TEST_SUITE_RELEASE_ARTIFACTS_REPO=OWNER/REPO`.

The `bzip2` test uses the release root to locate:

```text
releases/binary/bzip2-1.0.8_aarch64-linux-gnu_clang-18_pic-pie-g-lld-emit-relocs/artifact.json
```

and then calls `prepare-release-artifact.py` to verify and extract the archive
before invoking `llvm-bolt` on the resolved `bin/bzip2`.

## Notes For Adding More Tests

Use the `bzip2` files as a template for additional tests:

1. Add a recipe manifest JSON under `test/AArch64/Recipes/`.
2. Add the matching Dockerfile recipe.
3. Run `validate-release-recipes.py` to confirm the new recipe derives a unique
   per-binary release identity.
4. Use `derive-release-artifact.py` and `package-release-artifact.py` to produce
   a local release tree.
5. Write the lit test so it resolves the binary through
   `prepare-release-artifact.py`.
