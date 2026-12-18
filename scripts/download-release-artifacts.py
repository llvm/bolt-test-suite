#!/usr/bin/env python3

import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Dict, Iterable, List


EXPECTED_ASSETS = (
    "archive_filename",
    "checksum_filename",
    "metadata_filename",
)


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
            "Download published GitHub Release assets for release recipe manifests "
            "and materialize the local release-root layout consumed by lit."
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
        help="Local release root to populate with releases/<tag>/ assets.",
    )
    parser.add_argument(
        "--repo",
        help=(
            "GitHub repository to download from, in OWNER/REPO form. Defaults "
            "to the current gh repository context."
        ),
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Delete each destination release directory before downloading.",
    )
    return parser.parse_args()


def default_recipe_paths(repo_root: Path) -> List[Path]:
    return sorted(repo_root.glob("test/**/Recipes/*.recipe.json"))


def resolve_recipe_paths(repo_root: Path, recipes: Iterable[str]) -> List[Path]:
    if not recipes:
        return default_recipe_paths(repo_root)

    return [repo_root / recipe for recipe in recipes]


def load_metadata(metadata_path: Path) -> Dict[str, Any]:
    with metadata_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def download_assets(derived: Dict[str, Any], repo: str, overwrite: bool) -> None:
    release_dir = Path(derived["local_release_dir"])
    expected_filenames = [derived[field] for field in EXPECTED_ASSETS]

    if overwrite and release_dir.exists():
        shutil.rmtree(release_dir)

    release_dir.mkdir(parents=True, exist_ok=True)

    existing = [release_dir / filename for filename in expected_filenames]
    if any(path.exists() for path in existing) and not overwrite:
        raise FileExistsError(
            f"release directory already contains expected assets: {release_dir}"
        )

    command = [
        "gh",
        "release",
        "download",
        derived["release_tag"],
        "--dir",
        str(release_dir),
    ]
    if repo:
        command.extend(["--repo", repo])
    for filename in expected_filenames:
        command.extend(["--pattern", filename])

    repo_root = Path(__file__).resolve().parent.parent
    subprocess.run(command, cwd=repo_root, check=True)

    missing = [
        filename for filename in expected_filenames if not (release_dir / filename).is_file()
    ]
    if missing:
        raise FileNotFoundError(
            "downloaded release is missing expected asset(s): " + ", ".join(missing)
        )

    metadata = load_metadata(release_dir / derived["metadata_filename"])
    if metadata.get("archive_filename") != derived["archive_filename"]:
        raise ValueError(
            "artifact metadata archive_filename does not match recipe-derived "
            f"name: {metadata.get('archive_filename')} != {derived['archive_filename']}"
        )
    if metadata.get("checksum_filename") != derived["checksum_filename"]:
        raise ValueError(
            "artifact metadata checksum_filename does not match recipe-derived "
            f"name: {metadata.get('checksum_filename')} != {derived['checksum_filename']}"
        )
    if metadata.get("binary_path") != derived["binary_path"]:
        raise ValueError(
            "artifact metadata binary_path does not match recipe-derived path: "
            f"{metadata.get('binary_path')} != {derived['binary_path']}"
        )


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    args = parse_args()
    release_root = Path(args.release_root)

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
            print(
                f"downloading {derived['release_tag']} into "
                f"{derived['local_release_dir']}",
                file=sys.stderr,
            )
            download_assets(derived, args.repo, args.overwrite)

        print(f"downloaded {len(recipe_paths)} release artifact(s)", file=sys.stderr)
    except (
        FileExistsError,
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
