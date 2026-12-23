#!/usr/bin/env python3

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from typing import Dict, Iterable, List, Sequence, Set, Tuple


EXPECTED_ASSETS = (
    "archive_filename",
    "checksum_filename",
    "metadata_filename",
)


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
        description=(
            "Check that release-backed test recipes have usable GitHub Release "
            "assets, or report which buildable recipes need to be built first."
        )
    )
    parser.add_argument(
        "recipes",
        nargs="*",
        help="Recipe manifest paths to check.",
    )
    parser.add_argument(
        "--recipes-file",
        action="append",
        default=[],
        help="File containing recipe manifest paths, one per line.",
    )
    parser.add_argument(
        "--build-recipes-file",
        help="File containing recipes already selected for build.",
    )
    parser.add_argument(
        "--repo",
        help=(
            "GitHub repository to inspect, in OWNER/REPO form. Defaults to the "
            "current gh repository context."
        ),
    )
    parser.add_argument(
        "--artifact-root",
        default="/tmp/bolt-test-suite-ci-artifacts",
        help="Artifact root to use when deriving release identities.",
    )
    parser.add_argument(
        "--allow-buildable-missing",
        action="store_true",
        help="Write buildable missing/draft releases to --build-output instead of failing.",
    )
    parser.add_argument(
        "--build-output",
        help="Optional file for additional recipes that must be built.",
    )
    parser.add_argument(
        "--report-output",
        help="Optional file for a human-readable availability report.",
    )
    return parser.parse_args()


def read_recipe_list(path: Path) -> List[str]:
    if not path.exists():
        return []
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def collect_recipes(args: argparse.Namespace) -> List[str]:
    recipes: List[str] = list(args.recipes)
    for recipe_file in args.recipes_file:
        recipes.extend(read_recipe_list(Path(recipe_file)))
    return sorted(set(recipes))


def write_recipe_list(path: Path, recipes: Iterable[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{recipe}\n" for recipe in sorted(set(recipes))), encoding="utf-8")


def write_report(path: Path, lines: Iterable[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def resolve_recipe_path(repo_root: Path, recipe: str) -> Path:
    path = Path(recipe)
    if path.is_absolute():
        raise ValueError(f"recipe path must be repository-relative: {recipe}")
    if ".." in path.parts:
        raise ValueError(f"recipe path must stay inside the repository: {recipe}")
    return repo_root / path


def derive_release(derive_module, repo_root: Path, artifact_root: Path, recipe: str) -> Dict[str, object]:
    recipe_path = resolve_recipe_path(repo_root, recipe)
    if not recipe_path.is_file():
        raise FileNotFoundError(f"recipe manifest does not exist: {recipe}")
    manifest = derive_module.load_manifest(recipe_path)
    return derive_module.derive_release_data(manifest, recipe_path, artifact_root)


def release_view_command(release_tag: str, repo: str) -> List[str]:
    command = [
        "gh",
        "release",
        "view",
        release_tag,
        "--json",
        "isDraft,isPrerelease,assets",
    ]
    if repo:
        command.extend(["--repo", repo])
    return command


def view_release(release_tag: str, repo: str) -> Tuple[str, Dict[str, object]]:
    result = subprocess.run(
        release_view_command(release_tag, repo),
        check=False,
        text=True,
        capture_output=True,
    )
    if result.returncode == 0:
        return "found", json.loads(result.stdout)

    error_text = f"{result.stderr}\n{result.stdout}".lower()
    if "not found" in error_text or "could not resolve to a release" in error_text:
        return "missing", {}

    raise RuntimeError(
        f"failed to inspect release {release_tag}: "
        f"{result.stderr.strip() or result.stdout.strip()}"
    )


def asset_names(release: Dict[str, object]) -> Set[str]:
    assets = release.get("assets", [])
    if not isinstance(assets, list):
        return set()
    return {
        str(asset.get("name"))
        for asset in assets
        if isinstance(asset, dict) and asset.get("name")
    }


def ensure_buildable(audit_module, repo_root: Path, artifact_root: Path, recipe: str, reason: str) -> None:
    try:
        audit_module.audit_recipe(repo_root, resolve_recipe_path(repo_root, recipe), artifact_root)
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError(
            f"{reason}; recipe is not buildable: {recipe}: {error}"
        ) from error


def check_recipe(
    audit_module,
    derive_module,
    repo_root: Path,
    artifact_root: Path,
    recipe: str,
    selected_for_build: Set[str],
    repo: str,
    allow_buildable_missing: bool,
) -> Tuple[str, str]:
    derived = derive_release(derive_module, repo_root, artifact_root, recipe)
    release_tag = str(derived["release_tag"])
    expected_assets = {str(derived[field]) for field in EXPECTED_ASSETS}

    if recipe in selected_for_build:
        return "satisfied", f"{recipe}: {release_tag} will be built in this workflow"

    status, release = view_release(release_tag, repo)
    if status == "missing":
        reason = f"missing release {release_tag}"
        if allow_buildable_missing:
            ensure_buildable(audit_module, repo_root, artifact_root, recipe, reason)
            return "build", f"{recipe}: {reason}; recipe exists and will be built"
        raise FileNotFoundError(f"{reason}; recipe is not selected for build")

    if release.get("isDraft"):
        reason = f"release {release_tag} is a draft"
        if allow_buildable_missing:
            ensure_buildable(audit_module, repo_root, artifact_root, recipe, reason)
            return "build", f"{recipe}: {reason}; recipe will be completed by the build"
        raise ValueError(f"{reason}; recipe is not selected for build")

    if release.get("isPrerelease"):
        raise ValueError(f"release {release_tag} is marked prerelease")

    missing_assets = sorted(expected_assets - asset_names(release))
    if missing_assets:
        raise FileNotFoundError(
            f"release {release_tag} is missing expected asset(s): "
            + ", ".join(missing_assets)
        )

    return "available", f"{recipe}: {release_tag} is published with expected assets"


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    args = parse_args()
    artifact_root = Path(args.artifact_root)

    try:
        audit_module = load_module(repo_root, "scripts/audit-release-recipes.py", "audit_release_recipes")
        derive_module = load_module(repo_root, "scripts/derive-release-artifact.py", "derive_release_artifact")
        recipes = collect_recipes(args)
        selected_for_build = (
            set(read_recipe_list(Path(args.build_recipes_file)))
            if args.build_recipes_file
            else set()
        )

        additional_builds: Set[str] = set()
        report_lines: List[str] = []
        for recipe in recipes:
            status, message = check_recipe(
                audit_module,
                derive_module,
                repo_root,
                artifact_root,
                recipe,
                selected_for_build | additional_builds,
                args.repo,
                args.allow_buildable_missing,
            )
            report_lines.append(message)
            print(message, file=sys.stderr)
            if status == "build":
                additional_builds.add(recipe)

        if args.build_output:
            write_recipe_list(Path(args.build_output), additional_builds)
        if args.report_output:
            write_report(Path(args.report_output), report_lines)

        print(f"checked {len(recipes)} release artifact requirement(s)", file=sys.stderr)
    except (
        FileNotFoundError,
        OSError,
        RuntimeError,
        ValueError,
        json.JSONDecodeError,
        subprocess.CalledProcessError,
    ) as error:
        if args.build_output:
            write_recipe_list(Path(args.build_output), [])
        if args.report_output:
            write_report(Path(args.report_output), [f"error: {error}"])
        print(f"error: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
