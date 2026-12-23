#!/usr/bin/env python3

import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Iterable, List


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
        description=(
            "Verify downloaded release assets for release recipe manifests by "
            "checking checksums, extracting each archive, and confirming the "
            "expected binary path exists."
        )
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
        "--release-root",
        required=True,
        help="Local release root containing releases/<tag>/ assets.",
    )
    parser.add_argument(
        "--output-root",
        required=True,
        help="Directory where release archives should be extracted for verification.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Delete each verification output directory before extracting.",
    )
    return parser.parse_args()


def default_recipe_paths(repo_root: Path) -> List[Path]:
    return sorted(repo_root.glob("test/**/Recipes/*.recipe.json"))


def resolve_recipe_paths(repo_root: Path, recipes: Iterable[str]) -> List[Path]:
    if not recipes:
        return default_recipe_paths(repo_root)

    return [repo_root / recipe for recipe in recipes]


def verify_artifact(repo_root: Path, derived: dict, output_root: Path, overwrite: bool) -> None:
    prepare_helper = repo_root / "scripts" / "prepare-release-artifact.py"
    output_dir = output_root / derived["asset_basename"]
    expected_binary_path = output_dir / derived["binary_path"]

    if overwrite and output_dir.exists():
        shutil.rmtree(output_dir)

    command = [
        sys.executable,
        str(prepare_helper),
        "--artifact-metadata",
        derived["local_metadata_path"],
        "--output-dir",
        str(output_dir),
    ]
    result = subprocess.run(command, check=True, text=True, capture_output=True)
    actual_binary_path = Path(result.stdout.strip())

    if actual_binary_path != expected_binary_path:
        raise ValueError(
            "prepared binary path does not match recipe-derived path: "
            f"{actual_binary_path} != {expected_binary_path}"
        )
    if not actual_binary_path.is_file():
        raise FileNotFoundError(f"prepared binary does not exist: {actual_binary_path}")

    print(f"verified {derived['release_tag']}: {actual_binary_path}", file=sys.stderr)


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    args = parse_args()
    release_root = Path(args.release_root)
    output_root = Path(args.output_root)

    try:
        derive_module = load_derive_module(repo_root)
        recipe_paths = resolve_recipe_paths(repo_root, args.recipes)

        if not recipe_paths:
            raise ValueError("no release recipe manifests found")

        for recipe_path in recipe_paths:
            if not recipe_path.is_file():
                raise ValueError(f"recipe manifest does not exist: {recipe_path}")

            manifest = derive_module.load_manifest(recipe_path)
            derived = derive_module.derive_release_data(
                manifest, recipe_path, release_root
            )
            verify_artifact(repo_root, derived, output_root, args.overwrite)

        print(f"verified {len(recipe_paths)} release artifact(s)", file=sys.stderr)
    except (
        FileNotFoundError,
        OSError,
        json.JSONDecodeError,
        RuntimeError,
        subprocess.CalledProcessError,
        ValueError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
