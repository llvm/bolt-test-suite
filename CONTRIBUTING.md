# Contributing to bolt-test-suite

Thank you for your interest in improving BOLT's large binary regression tests.
This repository is part of the LLVM community. All contributors must follow
the LLVM [Developer Policy], [Code of Conduct], and [AI Tool Use Policy].
> [!NOTE]
> The current LLVM policies take precedence if this guide becomes out of date.

For general LLVM contribution instructions, including how to create and update
a pull request, see [Contributing to LLVM]. Questions about BOLT development
can be raised in the [BOLT category on LLVM Discourse] or on [LLVM Discord].

## Adding a binary test

A new binary test must include a justification for adding the test and its
binary input.

A pull request containing a new binary must include all three of the following:

1. A manifest at `test/<architecture>/Recipes/<name>.recipe.json`.
2. A Docker build recipe at
   `test/<architecture>/Recipes/<name>.Dockerfile`.
3. A lit test under `test/<architecture>/` that consumes the binary.

> [!NOTE]
> An exception to these three requirements may be made on a case-by-case basis.
> The pull request must explain why the exception is needed and receive approval
> from at least one BOLT maintainer before it is merged.

Use an existing manifest, Dockerfile, and test as a template. Generated
binaries and archives must not be committed to Git. Trusted post merge automation
builds the recipe and publishes the result as a GitHub Release after the change
is merged.

Changing an existing recipe Dockerfile also requests a new artifact build; a
new manifest identity is not required. After merge, automation tests that
candidate before replacing the existing release assets. If the build or test
fails, the existing public release remains in place. A change only to a lit test
runs against the current published release when it is available. If the release
is missing or draft, post-merge CI builds a candidate first.

Every new binary and test requires approval from at least one BOLT maintainer
before it is merged. Approval covers the value and maintenance cost of the
test; it does not replace license review or the automated safety checks.

### Acceptance requirements

The pull request description and files must make the following points clear.

#### Purpose

- Provide a justification in the pull request description and, when a manifest
  is included, its `justification` field.

#### Public source and redistribution

All binary artifacts must meet the [binary license policy]. State applicable
redistribution conditions and how they will be satisfied in the pull request
description.

- Build the input from publicly available source. The source must be reachable
  without credentials from the HTTPS URL recorded in `source_url`.
- Select an immutable, versioned source archive and record its lowercase
  SHA-256 digest in `source_sha256`. The Dockerfile must verify that digest
  before using the source.
- State the upstream source URL and license in the pull request. Link to the
  applicable license text and confirm that its terms permit LLVM to build and
  redistribute the resulting artifact.
- Preserve all third-party copyright, license, attribution, and notice files
  required when distributing the artifact. Arrange for them to be included in
  the final artifact where the upstream license requires it.
- Do not use private source, credentials, secret mounts, SSH mounts, local
  files outside the repository, or unreviewable prebuilt inputs.

Third-party source and binaries retain their upstream licenses; this
repository's LLVM license does not relicense them. If redistribution rights or
notice requirements are unclear, resolve the question before requesting
review.

#### Reproducible Docker recipe

- A Dockerfile is required. Other build description formats do not replace it.
- Put the Dockerfile under `test/<architecture>/Recipes/` and reference it with the
  manifest's `recipe` field.
- Use fully qualified external image names pinned to lowercase SHA-256 digests.
  Do not use floating image tags as the identity of a base image.
- Pin and checksum downloaded source inputs. Do not pipe downloaded content to
  a shell.
- Record the target platform, target triple, compiler and version, complete
  compiler options, and a concise compiler options description in the
  manifest. The name, version, target triple, compiler identity, and
  compiler options description form the release identity. Update the
  description when changing options so the release tag changes too.
- Make the last stage `FROM scratch AS artifact` and copy into it only the
  files required by the test, plus any legally required notices.
- Keep the build non interactive and free of credentials. The build must work
  on the repository's trusted artifact builder using Docker Buildx.
- Do not upload a locally built artifact for publication. LLVM automation must
  build, checksum, and publish release artifacts from the reviewed
  recipe.

#### Test behavior

- Reference the manifest's `test` file and `binary_path` accurately.
- Include `REQUIRES: release-artifacts` and prepare the input through
  `%release-prepare-helper%`.
- Use the exact derived artifact ID. Do not bypass checksum or
  extraction helpers.
- Make focused assertions about the BOLT behavior that justifies the artifact.
- Treat the artifact as test input for BOLT and LLVM inspection tools. Do not
  execute the contributed third-party binary as part of the test.
- Keep tests deterministic and independent of external network services.

## Validation

Before opening a PR, you can check your changes using the commands below:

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

For a new or changed recipe, also perform a local package build and run its lit
test, as described in the [README]. Building a recipe executes third-party build
instructions inside Docker; review the recipe before running it.

Pull request CI statically validates recipes but intentionally does not execute
untrusted recipe changes. After merge, trusted automation builds and verifies
selected candidate artifacts and runs their lit tests. It publishes a
candidate only after its test passes. A post merge failure must be fixed
promptly, but does not remove the previous public artifact.

## Pull request checklist

Before requesting review, confirm that:

- [ ] the change follows the LLVM Developer Policy and Code of Conduct;
- [ ] you have the right to contribute every repository file in the change;
- [ ] any substantial AI assistance is disclosed and complies with LLVM policy;
- [ ] a new binary has a justification;
- [ ] its source is public, versioned, HTTPS-hosted, and SHA-256 verified;
- [ ] its license permits binary redistribution and required notices are
      preserved;
- [ ] it has a Docker recipe, manifest, and focused lit test, or an exception
      is justified and approved by a BOLT maintainer;
- [ ] neither generated binaries nor release archives are committed to Git;
- [ ] the test processes but does not execute the third-party binary.

[AI Tool Use Policy]: https://llvm.org/docs/AIToolPolicy.html
[Apache-2.0 WITH LLVM-exception license]: LICENSE
[binary license policy]: docs/binary-license-policy.md
[BOLT category on LLVM Discourse]: https://discourse.llvm.org/c/subprojects/bolt/68
[Code of Conduct]: https://llvm.org/docs/CodeOfConduct.html
[Contributing to LLVM]: https://llvm.org/docs/Contributing.html
[Developer Policy]: https://llvm.org/docs/DeveloperPolicy.html
[LLVM Discord]: https://discord.gg/xS7Z362
[README]: README.md
