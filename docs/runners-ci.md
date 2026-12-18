# Runners and CI

This document is for repository maintainers and CI runner administrators. It
covers the artifact/binary builder and release-test runner roles, their required
tools, permissions, storage, and network access, and the supported LLVM build
models.

The workflows use the `bolt-test-suite` runner label. Before the first recipe
merge, a runner with the required labels available to the public
`llvm/bolt-test-suite` repository is needed.

For release identities, publication behavior, and artifact consumption, see
[`release-ci.md`](release-ci.md).

## Runner Roles

### Artifact Builder

The artifact building jobs run recipe Dockerfiles and package their output as
release archives. They currently select a self-hosted runner with these labels:

```yaml
runs-on:
  - self-hosted
  - bolt-test-suite
  - binary-artifact-builder
```

The runner must provide:

- Python 3.
- GitHub Actions runner 2.327.1 or newer for the pinned Node 24 actions.
- Docker with the `buildx` plugin.
- GNU `tar` with Zstandard support, `sha256sum`, and `zstd`.
- Writable temporary storage for container exports, extracted files, and
  release archives.
- Network access to GitHub, the configured container registry, distribution
  package repositories, and the public source URLs declared by recipes.
- Support for each recipe's target platform. Current recipes build
  `linux/arm64`, so a non-AArch64 host needs a working buildx builder with
  ARM64 emulation.

The workflows validate the required command-line tools before starting an
artifact build. The builder has read-only repository permissions and cannot
publish releases; it uploads one unarchived handoff tar for verification by a
GitHub-hosted publisher. No particular cloud provider, machine image, home
directory, or temporary-directory layout is part of the builder contract.

### Release Test Runner

Release-backed tests verify release archives, then run BOLT against the
extracted binaries. Standalone tests download published assets; post-merge
tests use candidate assets for selected builds. The self-hosted test jobs
currently select:

```yaml
runs-on:
  - self-hosted
  - bolt-test-suite
```

They require GitHub Actions runner 2.327.1 or newer for the pinned Node 24
actions, Python 3, the GitHub CLI, GNU `tar`, `zstd`, writable temporary
storage, and an LLVM/BOLT toolchain containing:

```text
llvm-lit
FileCheck
llvm-bolt
```

The current defaults expect an LLVM source tree at `~/llvm-project/llvm` and an
LLVM build at `~/release-build`. The manual external-build workflow exposes
inputs to override these paths. The post-merge workflow sets them in its job
environment. An upstream runner does not need to use the same paths.

## LLVM Build Models

The repository supports two ways to provide LLVM/BOLT for release-backed
tests.

The `Build LLVM/BOLT and test published releases` workflow runs on a
GitHub-hosted runner. It checks out `llvm/llvm-project`, configures LLVM with
BOLT and this repository as an external project, and builds the
`check-bolt-test-suite` target. The required LLVM/BOLT tools are therefore built
as part of that workflow before the tests run.

The self-hosted `Test published releases with external LLVM build` workflow
and the post-merge test job instead use a pre-existing LLVM source tree and
build directory. This has been the preferred model while testing the
repository because it avoids rebuilding LLVM for every iteration and makes
release-backed test runs substantially faster.
