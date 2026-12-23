#!/usr/bin/env python3

import argparse
import importlib.util
import json
from pathlib import Path
import sys
from typing import Any, Dict, Iterable, List


def load_derive_module(repo_root: Path):
    module_path = repo_root / "scripts" / "derive-release-artifact.py"
    spec = importlib.util.spec_from_file_location("derive_release_artifact", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load derive helper: {module_path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate release recipe manifests and derived release identities."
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
        help="Artifact root to use when deriving local release paths.",
    )
    parser.add_argument(
        "--write-derived-dir",
        help="Optional directory where derived JSON files should be written.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print one derived JSON path per line after validation.",
    )
    return parser.parse_args()


def default_recipe_paths(repo_root: Path) -> List[Path]:
    return sorted(repo_root.glob("test/**/Recipes/*.recipe.json"))


def resolve_recipe_paths(repo_root: Path, recipes: Iterable[str]) -> List[Path]:
    if not recipes:
        return default_recipe_paths(repo_root)

    return [repo_root / recipe for recipe in recipes]


def require_relative_existing_file(repo_root: Path, value: str, field: str) -> None:
    path = Path(value)
    if path.is_absolute():
        raise ValueError(f"{field} must be repository-relative: {value}")

    resolved = repo_root / path
    if not resolved.is_file():
        raise ValueError(f"{field} does not exist: {value}")


def validate_manifest_shape(repo_root: Path, manifest: Dict[str, Any]) -> None:
    string_fields = (
        "name",
        "platform",
        "version",
        "target_triple",
        "compiler",
        "compiler_version",
        "compiler_options_description",
        "binary_path",
    )
    for field in string_fields:
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")

    compiler_options = manifest.get("compiler_options")
    if (
        not isinstance(compiler_options, list)
        or not compiler_options
        or any(
            not isinstance(option, str) or not option.strip()
            for option in compiler_options
        )
    ):
        raise ValueError("compiler_options must be a non-empty list of strings")

    binary_path = Path(manifest["binary_path"])
    if binary_path.is_absolute() or ".." in binary_path.parts:
        raise ValueError(
            f"binary_path must stay inside the artifact root: {manifest['binary_path']}"
        )

    require_relative_existing_file(repo_root, manifest["recipe"], "recipe")
    require_relative_existing_file(repo_root, manifest["test"], "test")


def write_derived_json(derived_dir: Path, derived: Dict[str, Any]) -> Path:
    output_path = derived_dir / Path(derived["local_derived_path"]).name
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(derived, handle, indent=2)
        handle.write("\n")
    return output_path


def check_unique(seen: Dict[str, Path], key: str, value: str, recipe_path: Path) -> None:
    previous = seen.get(value)
    if previous is not None:
        raise ValueError(
            f"duplicate {key} {value!r}: {previous.as_posix()} and "
            f"{recipe_path.as_posix()}"
        )

    seen[value] = recipe_path


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    args = parse_args()
    artifact_root = Path(args.artifact_root)
    derived_dir = Path(args.write_derived_dir) if args.write_derived_dir else None

    try:
        derive_module = load_derive_module(repo_root)
        recipe_paths = resolve_recipe_paths(repo_root, args.recipes)

        if not recipe_paths:
            raise ValueError("no release recipe manifests found")

        seen_release_tags: Dict[str, Path] = {}
        seen_archive_names: Dict[str, Path] = {}
        seen_asset_names: Dict[str, Path] = {}
        written_paths: List[Path] = []

        for recipe_path in recipe_paths:
            if not recipe_path.is_file():
                raise ValueError(f"recipe manifest does not exist: {recipe_path}")

            manifest = derive_module.load_manifest(recipe_path)
            validate_manifest_shape(repo_root, manifest)
            derived = derive_module.derive_release_data(manifest, recipe_path, artifact_root)

            check_unique(seen_release_tags, "release tag", derived["release_tag"], recipe_path)
            check_unique(
                seen_archive_names,
                "archive filename",
                derived["archive_filename"],
                recipe_path,
            )
            check_unique(
                seen_asset_names,
                "asset basename",
                derived["asset_basename"],
                recipe_path,
            )

            if derived_dir is not None:
                written_paths.append(write_derived_json(derived_dir, derived))

        if args.list:
            for path in written_paths:
                print(path.as_posix())

        print(f"validated {len(recipe_paths)} release recipe(s)", file=sys.stderr)
    except (OSError, json.JSONDecodeError, RuntimeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
