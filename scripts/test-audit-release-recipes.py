#!/usr/bin/env python3

import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
from typing import Callable, Dict


REAL_REPO_ROOT = Path(__file__).resolve().parent.parent
AUDIT_PATH = REAL_REPO_ROOT / "scripts" / "audit-release-recipes.py"
SHA256 = "a" * 64
DOCKER_DIGEST = "b" * 64
BASE_IMAGE = f"docker.io/library/ubuntu:24.04@sha256:{DOCKER_DIGEST}"
ARTIFACT_ID = "good-1.0_aarch64-linux-gnu_clang-18_g-emit-relocs"


def load_audit_module():
    spec = importlib.util.spec_from_file_location("audit_release_recipes", AUDIT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load audit module: {AUDIT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_fixture(repo_root: Path) -> Path:
    scripts_dir = repo_root / "scripts"
    recipes_dir = repo_root / "test" / "AArch64" / "Recipes"
    test_dir = repo_root / "test" / "AArch64"
    scripts_dir.mkdir(parents=True)
    recipes_dir.mkdir(parents=True)
    test_dir.mkdir(parents=True, exist_ok=True)

    for helper in ("derive-release-artifact.py", "validate-release-recipes.py"):
        shutil.copy2(REAL_REPO_ROOT / "scripts" / helper, scripts_dir / helper)

    dockerfile = recipes_dir / "good-aarch64.Dockerfile"
    dockerfile.write_text(
        f"""# syntax=docker/dockerfile:1.7

ARG TARGETPLATFORM=linux/arm64
FROM --platform=${{TARGETPLATFORM}} {BASE_IMAGE} AS builder

RUN curl -fsSLO https://example.com/good-1.0.tar.gz \\
    && echo \"{SHA256}  good-1.0.tar.gz\" | sha256sum -c - \\
    && mkdir -p /opt/good/bin \\
    && touch /opt/good/bin/good

FROM scratch AS artifact
COPY --from=builder /opt/good/ /
""",
        encoding="utf-8",
    )

    test_file = test_dir / "good.test"
    test_file.write_text(
        f"""# Check that llvm-bolt can process good binary for aarch64.
REQUIRES: release-artifacts

RUN: %PYTHON3% %release-prepare-helper% \\
RUN:   --release-root %release-artifacts-root% \\
RUN:   --artifact-id {ARTIFACT_ID} \\
RUN:   --output-dir %t.release > %t.binary-path && \\
RUN: llvm-bolt %t.release/bin/good -o %t 2>&1 | FileCheck %s

CHECK: BOLT-INFO: Target architecture: aarch64
CHECK-NOT: BOLT-ERROR
""",
        encoding="utf-8",
    )

    manifest: Dict[str, object] = {
        "name": "good",
        "platform": "linux/arm64",
        "version": "1.0",
        "target_triple": "aarch64-linux-gnu",
        "compiler": "clang",
        "compiler_version": "18",
        "compiler_options": ["-g", "-Wl,--emit-relocs"],
        "compiler_options_description": "g-emit-relocs",
        "recipe": "test/AArch64/Recipes/good-aarch64.Dockerfile",
        "source_url": "https://example.com/good-1.0.tar.gz",
        "source_sha256": SHA256,
        "binary_path": "bin/good",
        "test": "test/AArch64/good.test",
        "justification": "Static audit test fixture.",
    }
    manifest_path = recipes_dir / "good-aarch64.recipe.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def run_case(name: str, mutate: Callable[[Path, Path], None], expected_error: str) -> None:
    audit = load_audit_module()
    with tempfile.TemporaryDirectory() as temp_dir:
        repo_root = Path(temp_dir)
        manifest_path = write_fixture(repo_root)
        mutate(repo_root, manifest_path)
        try:
            audit.audit_recipe(repo_root, manifest_path, repo_root / "artifacts")
        except ValueError as error:
            if expected_error not in str(error):
                raise AssertionError(
                    f"{name}: expected error containing {expected_error!r}, got {error!r}"
                ) from error
            return

        raise AssertionError(f"{name}: expected audit failure containing {expected_error!r}")


def replace_text(path: Path, old: str, new: str) -> None:
    contents = path.read_text(encoding="utf-8")
    if old not in contents:
        raise AssertionError(f"test fixture text not found: {old}")
    path.write_text(contents.replace(old, new), encoding="utf-8")


def test_valid_fixture() -> None:
    audit = load_audit_module()
    with tempfile.TemporaryDirectory() as temp_dir:
        repo_root = Path(temp_dir)
        manifest_path = write_fixture(repo_root)
        audit.audit_recipe(repo_root, manifest_path, repo_root / "artifacts")


def test_digest_without_tag() -> None:
    audit = load_audit_module()
    with tempfile.TemporaryDirectory() as temp_dir:
        repo_root = Path(temp_dir)
        manifest_path = write_fixture(repo_root)
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, BASE_IMAGE, f"docker.io/library/ubuntu@sha256:{DOCKER_DIGEST}")
        audit.audit_recipe(repo_root, manifest_path, repo_root / "artifacts")


def test_named_stage_reference() -> None:
    audit = load_audit_module()
    with tempfile.TemporaryDirectory() as temp_dir:
        repo_root = Path(temp_dir)
        manifest_path = write_fixture(repo_root)
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(
            dockerfile,
            "FROM scratch AS artifact",
            "FROM builder AS packaging\n\nFROM scratch AS artifact",
        )
        audit.audit_recipe(repo_root, manifest_path, repo_root / "artifacts")


def test_unpinned_base_image() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, BASE_IMAGE, "docker.io/library/ubuntu:24.04")

    run_case("unpinned base image", mutate, "must be pinned by SHA-256 digest")


def test_unqualified_base_image() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, BASE_IMAGE, f"ubuntu:24.04@sha256:{DOCKER_DIGEST}")

    run_case("unqualified base image", mutate, "fully qualified registry name")


def test_variable_base_image() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, BASE_IMAGE, "${UBUNTU_IMAGE}")

    run_case("variable base image", mutate, "must not use variable expansion")


def test_short_image_digest() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, DOCKER_DIGEST, "b" * 63)

    run_case("short image digest", mutate, "lowercase 64-character SHA-256 digest")


def test_uppercase_image_digest() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, DOCKER_DIGEST, "B" * 64)

    run_case("uppercase image digest", mutate, "lowercase 64-character SHA-256 digest")


def test_non_sha256_image_digest() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, "@sha256:", "@sha512:")

    run_case("non-SHA-256 image digest", mutate, "lowercase 64-character SHA-256 digest")


def test_unpinned_intermediate_stage() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(
            dockerfile,
            "FROM scratch AS artifact",
            "FROM docker.io/library/alpine:3.22 AS packaging\n\nFROM scratch AS artifact",
        )

    run_case("unpinned intermediate stage", mutate, "must be pinned by SHA-256 digest")


def test_missing_sha_check() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(dockerfile, " | sha256sum -c - \\", " && true \\")

    run_case("missing sha check", mutate, "sha256sum -c -")


def test_mismatched_artifact_id() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        test_file = repo_root / "test" / "AArch64" / "good.test"
        replace_text(test_file, ARTIFACT_ID, "wrong-artifact-id")

    run_case("mismatched artifact id", mutate, "derived artifact id")


def test_escaping_binary_path() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["binary_path"] = "../bin/good"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    run_case("escaping binary path", mutate, "binary_path must stay inside")


def test_pipe_to_shell() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        with dockerfile.open("a", encoding="utf-8") as handle:
            handle.write("RUN curl -fsSL https://example.com/install.sh | sh\n")

    run_case("pipe to shell", mutate, "pipes downloaded content to a shell")


def test_secret_mount() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        with dockerfile.open("a", encoding="utf-8") as handle:
            handle.write("RUN --mount=type=secret,id=token cat /run/secrets/token\n")

    run_case("secret mount", mutate, "forbidden secret/ssh mount")


def test_copy_source_escape() -> None:
    def mutate(repo_root: Path, manifest_path: Path) -> None:
        dockerfile = repo_root / "test" / "AArch64" / "Recipes" / "good-aarch64.Dockerfile"
        replace_text(
            dockerfile,
            f"FROM --platform=${{TARGETPLATFORM}} {BASE_IMAGE} AS builder",
            f'FROM --platform=${{TARGETPLATFORM}} {BASE_IMAGE} AS builder\nCOPY ["../outside", "/tmp/outside"]',
        )

    run_case("copy source escape", mutate, "source must stay inside the build context")


def main() -> int:
    tests = [
        test_valid_fixture,
        test_digest_without_tag,
        test_named_stage_reference,
        test_unpinned_base_image,
        test_unqualified_base_image,
        test_variable_base_image,
        test_short_image_digest,
        test_uppercase_image_digest,
        test_non_sha256_image_digest,
        test_unpinned_intermediate_stage,
        test_missing_sha_check,
        test_mismatched_artifact_id,
        test_escaping_binary_path,
        test_pipe_to_shell,
        test_secret_mount,
        test_copy_source_escape,
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
