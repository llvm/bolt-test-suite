#!/usr/bin/env python3

import argparse
import importlib.util
import json
from pathlib import Path
import re
import shlex
import sys
from typing import Any, Dict, Iterable, List, Sequence
from urllib.parse import urlparse


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DOCKER_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
FROM_SCRATCH_ARTIFACT_RE = re.compile(
    r"^\s*FROM\s+scratch\s+AS\s+artifact\s*(?:#.*)?$", re.IGNORECASE
)
PIPE_TO_INTERPRETER_RE = re.compile(
    r"\|\s*(?:/usr/bin/env\s+)?(?:/bin/|/usr/bin/)?(?:ba|da|z|k)?sh\b",
    re.IGNORECASE,
)
DANGEROUS_MOUNT_RE = re.compile(r"--mount\s*=\s*type\s*=\s*(?:secret|ssh)\b", re.IGNORECASE)


def load_module(repo_root: Path, relative_path: str, module_name: str):
    module_path = repo_root / relative_path
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load helper: {module_path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Statically audit release recipe manifests, Dockerfiles, and tests."
    )
    parser.add_argument(
        "recipes",
        nargs="*",
        help=(
            "Recipe manifest paths. Defaults to all "
            "test/**/Recipes/*.recipe.json files."
        ),
    )
    parser.add_argument(
        "--artifact-root",
        default="/tmp/bolt-test-suite-ci-artifacts",
        help="Artifact root to use when deriving release identities.",
    )
    return parser.parse_args()


def default_recipe_paths(repo_root: Path) -> List[Path]:
    return sorted(repo_root.glob("test/**/Recipes/*.recipe.json"))


def resolve_recipe_paths(repo_root: Path, recipes: Iterable[str]) -> List[Path]:
    if not recipes:
        return default_recipe_paths(repo_root)

    return [repo_root / recipe for recipe in recipes]


def fail(recipe_path: Path, message: str) -> ValueError:
    return ValueError(f"{recipe_path.as_posix()}: {message}")


def require_relative_repo_path(recipe_path: Path, value: str, field: str) -> None:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise fail(recipe_path, f"{field} must be a repository-relative path: {value}")


def audit_manifest(repo_root: Path, recipe_path: Path, manifest: Dict[str, Any]) -> None:
    require_relative_repo_path(recipe_path, manifest["recipe"], "recipe")
    require_relative_repo_path(recipe_path, manifest["test"], "test")

    source_url = manifest.get("source_url", "")
    parsed_source_url = urlparse(source_url)
    if parsed_source_url.scheme != "https" or not parsed_source_url.netloc:
        raise fail(recipe_path, f"source_url must be an HTTPS URL: {source_url}")

    source_sha256 = manifest.get("source_sha256", "")
    if not isinstance(source_sha256, str) or not SHA256_RE.fullmatch(source_sha256):
        raise fail(recipe_path, "source_sha256 must be a lowercase 64-character SHA-256")

    recipe_file = repo_root / manifest["recipe"]
    if not recipe_file.match("test/**/Recipes/*.Dockerfile"):
        raise fail(
            recipe_path,
            "recipe must point to a Dockerfile under test/**/Recipes/",
        )

    test_file = repo_root / manifest["test"]
    if test_file.suffix != ".test" or "test" not in test_file.parts:
        raise fail(recipe_path, "test must point to a repository .test file under test/")


def logical_dockerfile_lines(contents: str) -> List[str]:
    lines: List[str] = []
    current = ""
    for raw_line in contents.splitlines():
        stripped = raw_line.rstrip()
        if current:
            current += " " + stripped.lstrip()
        else:
            current = stripped

        if current.endswith("\\"):
            current = current[:-1].rstrip()
            continue

        lines.append(current)
        current = ""

    if current:
        lines.append(current)

    return lines


def split_docker_instruction(line: str) -> Sequence[str]:
    try:
        return shlex.split(line, comments=True)
    except ValueError:
        return ()


def docker_from_image(tokens: Sequence[str]) -> str:
    index = 1
    while index < len(tokens) and tokens[index].startswith("--"):
        option = tokens[index]
        index += 1
        if "=" not in option and index < len(tokens):
            index += 1

    if index >= len(tokens):
        return ""
    return tokens[index]


def docker_stage_alias(tokens: Sequence[str]) -> str:
    for index, token in enumerate(tokens[:-1]):
        if token.upper() == "AS":
            return tokens[index + 1]
    return ""


def audit_external_docker_image(recipe_path: Path, image: str, line_number: int) -> None:
    if "$" in image:
        raise fail(
            recipe_path,
            f"Dockerfile FROM image must not use variable expansion on line {line_number}: {image}",
        )

    if image.count("@") != 1:
        raise fail(
            recipe_path,
            f"Dockerfile FROM image must be pinned by SHA-256 digest on line {line_number}: {image}",
        )

    image_name, digest = image.rsplit("@", 1)
    if not DOCKER_DIGEST_RE.fullmatch(digest):
        raise fail(
            recipe_path,
            f"Dockerfile FROM image must use a lowercase 64-character SHA-256 digest on line {line_number}: {image}",
        )

    if "/" not in image_name:
        raise fail(
            recipe_path,
            f"Dockerfile FROM image must use a fully qualified registry name on line {line_number}: {image}",
        )

    registry, repository = image_name.split("/", 1)
    registry_is_qualified = "." in registry or ":" in registry or registry == "localhost"
    if not registry_is_qualified or not repository:
        raise fail(
            recipe_path,
            f"Dockerfile FROM image must use a fully qualified registry name on line {line_number}: {image}",
        )


def audit_docker_from_instructions(recipe_path: Path, lines: Sequence[str]) -> None:
    stages = set()
    for line_number, line in enumerate(lines, start=1):
        tokens = split_docker_instruction(line)
        if not tokens or tokens[0].upper() != "FROM":
            continue

        image = docker_from_image(tokens)
        if not image:
            raise fail(recipe_path, f"Dockerfile has a malformed FROM instruction on line {line_number}")

        normalized_image = image.lower()
        if normalized_image != "scratch" and normalized_image not in stages:
            audit_external_docker_image(recipe_path, image, line_number)

        alias = docker_stage_alias(tokens)
        if alias:
            stages.add(alias.lower())


def copy_sources(line: str, tokens: Sequence[str]) -> Sequence[str]:
    if len(tokens) < 3:
        return ()
    if any(token == "--from" or token.startswith("--from=") for token in tokens[1:]):
        return ()

    json_start = line.find("[")
    if json_start != -1:
        try:
            values = json.loads(line[json_start:])
        except json.JSONDecodeError:
            values = []
        if len(values) >= 2 and all(isinstance(value, str) for value in values):
            return values[:-1]

    non_options = [token for token in tokens[1:] if not token.startswith("--")]
    if len(non_options) < 2:
        return ()
    return non_options[:-1]


def audit_dockerfile(repo_root: Path, recipe_path: Path, manifest: Dict[str, Any]) -> None:
    dockerfile_path = repo_root / manifest["recipe"]
    contents = dockerfile_path.read_text(encoding="utf-8")
    lines = logical_dockerfile_lines(contents)

    from_lines = [line for line in lines if line.lstrip().upper().startswith("FROM ")]
    if not from_lines or not FROM_SCRATCH_ARTIFACT_RE.match(from_lines[-1]):
        raise fail(
            recipe_path,
            "Dockerfile final stage must be named 'artifact' and use scratch",
        )

    audit_docker_from_instructions(recipe_path, lines)

    if manifest["source_sha256"] not in contents:
        raise fail(recipe_path, "Dockerfile must contain the manifest source_sha256 value")

    if "sha256sum -c -" not in contents:
        raise fail(recipe_path, "Dockerfile must verify source input with 'sha256sum -c -'")

    for line_number, line in enumerate(lines, start=1):
        if DANGEROUS_MOUNT_RE.search(line):
            raise fail(recipe_path, f"Dockerfile uses a forbidden secret/ssh mount on line {line_number}")
        if PIPE_TO_INTERPRETER_RE.search(line):
            raise fail(recipe_path, f"Dockerfile pipes downloaded content to a shell on line {line_number}")

        tokens = split_docker_instruction(line)
        if not tokens:
            continue
        instruction = tokens[0].upper()
        if instruction not in {"COPY", "ADD"}:
            continue
        for source in copy_sources(line, tokens):
            if source.startswith(("http://", "https://")):
                continue
            source_path = Path(source)
            if source_path.is_absolute() or ".." in source_path.parts:
                raise fail(
                    recipe_path,
                    f"Dockerfile {instruction} source must stay inside the build context on line {line_number}: {source}",
                )


def audit_test(repo_root: Path, recipe_path: Path, manifest: Dict[str, Any], derived: Dict[str, Any]) -> None:
    test_path = repo_root / manifest["test"]
    contents = test_path.read_text(encoding="utf-8")

    if "REQUIRES: release-artifacts" not in contents:
        raise fail(recipe_path, "test must require the release-artifacts feature")
    if "%release-prepare-helper%" not in contents:
        raise fail(recipe_path, "test must call %release-prepare-helper%")
    if f"--artifact-id {derived['artifact_id']}" not in contents:
        raise fail(recipe_path, f"test must use derived artifact id {derived['artifact_id']}")
    if f"%t.release/{manifest['binary_path']}" not in contents:
        raise fail(recipe_path, f"test must run against %t.release/{manifest['binary_path']}")


def audit_recipe(repo_root: Path, recipe_path: Path, artifact_root: Path) -> None:
    derive_module = load_module(repo_root, "scripts/derive-release-artifact.py", "derive_release_artifact")
    validate_module = load_module(repo_root, "scripts/validate-release-recipes.py", "validate_release_recipes")

    if not recipe_path.is_file():
        raise fail(recipe_path, "recipe manifest does not exist")

    manifest = derive_module.load_manifest(recipe_path)
    validate_module.validate_manifest_shape(repo_root, manifest)
    derived = derive_module.derive_release_data(manifest, recipe_path, artifact_root)

    audit_manifest(repo_root, recipe_path, manifest)
    audit_dockerfile(repo_root, recipe_path, manifest)
    audit_test(repo_root, recipe_path, manifest, derived)


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    args = parse_args()
    artifact_root = Path(args.artifact_root)

    try:
        recipe_paths = resolve_recipe_paths(repo_root, args.recipes)
        if not recipe_paths:
            raise ValueError("no release recipe manifests found")

        for recipe_path in recipe_paths:
            audit_recipe(repo_root, recipe_path, artifact_root)

        print(f"audited {len(recipe_paths)} release recipe(s)", file=sys.stderr)
    except (OSError, json.JSONDecodeError, RuntimeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
