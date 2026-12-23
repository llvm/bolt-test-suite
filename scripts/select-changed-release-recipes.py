#!/usr/bin/env python3

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple


ZERO_SHA = "0" * 40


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
            "Select release recipe manifests affected by a merged change. "
            "Added or identity-changing manifests and changed Dockerfiles are "
            "selected for release; affected manifests are selected for lit testing."
        )
    )
    parser.add_argument("--base", required=True, help="Base commit before the merge.")
    parser.add_argument("--head", required=True, help="Head commit after the merge.")
    parser.add_argument("--release-output", required=True, help="File for recipes to build and publish.")
    parser.add_argument("--test-output", required=True, help="File for recipes whose tests should run.")
    return parser.parse_args()


def run_git(repo_root: Path, args: Sequence[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        check=check,
        text=True,
        capture_output=True,
    )


def resolve_base(repo_root: Path, base: str, head: str) -> str:
    if not base or base == ZERO_SHA:
        return run_git(repo_root, ["rev-parse", f"{head}^"]).stdout.strip()

    exists = run_git(repo_root, ["cat-file", "-e", f"{base}^{{commit}}"], check=False)
    if exists.returncode == 0:
        return base

    return run_git(repo_root, ["rev-parse", f"{head}^"]).stdout.strip()


def changed_paths(repo_root: Path, base: str, head: str) -> List[Tuple[str, str]]:
    result = run_git(repo_root, ["diff", "--name-status", "--diff-filter=ACMRT", base, head])
    changes: List[Tuple[str, str]] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        path = parts[-1]
        changes.append((status, path))
    return changes


def default_recipe_paths(repo_root: Path) -> List[Path]:
    return sorted(repo_root.glob("test/**/Recipes/*.recipe.json"))


def load_manifest(path: Path) -> Dict[str, object]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_manifest_at(repo_root: Path, commit: str, recipe_path: str) -> Optional[Dict[str, object]]:
    result = run_git(repo_root, ["show", f"{commit}:{recipe_path}"], check=False)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)


def artifact_id_for_manifest(derive_module, manifest: Dict[str, object], recipe_path: Path) -> str:
    derived = derive_module.derive_release_data(
        manifest,
        recipe_path,
        Path("/tmp/bolt-test-suite-ci-artifacts"),
    )
    return derived["artifact_id"]


def write_recipe_list(path: Path, recipes: Iterable[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{recipe}\n" for recipe in sorted(set(recipes))), encoding="utf-8")


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    args = parse_args()
    release_output = Path(args.release_output)
    test_output = Path(args.test_output)

    try:
        derive_module = load_derive_module(repo_root)
        base = resolve_base(repo_root, args.base, args.head)
        changes = changed_paths(repo_root, base, args.head)
        current_recipes = default_recipe_paths(repo_root)

        manifests_by_path: Dict[str, Dict[str, object]] = {}
        manifest_for_recipe_file: Dict[str, str] = {}
        manifests_for_test: Dict[str, List[str]] = {}
        for recipe_path in current_recipes:
            recipe_rel = recipe_path.relative_to(repo_root).as_posix()
            manifest = load_manifest(recipe_path)
            manifests_by_path[recipe_rel] = manifest
            manifest_for_recipe_file[str(manifest["recipe"])] = recipe_rel
            manifests_for_test.setdefault(str(manifest["test"]), []).append(recipe_rel)

        release_recipes: Set[str] = set()
        test_recipes: Set[str] = set()

        for status, changed_path in changes:
            if changed_path in manifests_by_path:
                current_manifest = manifests_by_path[changed_path]
                previous_manifest = load_manifest_at(repo_root, base, changed_path)
                current_artifact_id = artifact_id_for_manifest(
                    derive_module,
                    current_manifest,
                    repo_root / changed_path,
                )
                previous_artifact_id = None
                if previous_manifest is not None:
                    previous_artifact_id = artifact_id_for_manifest(
                        derive_module,
                        previous_manifest,
                        repo_root / changed_path,
                    )

                test_recipes.add(changed_path)
                if previous_artifact_id != current_artifact_id:
                    release_recipes.add(changed_path)
                continue

            owner = manifest_for_recipe_file.get(changed_path)
            if owner is not None:
                test_recipes.add(owner)
                release_recipes.add(owner)
                continue

            for owner in manifests_for_test.get(changed_path, []):
                test_recipes.add(owner)

        test_recipes.update(release_recipes)
        write_recipe_list(release_output, release_recipes)
        write_recipe_list(test_output, test_recipes)

        print(f"base={base}")
        print(f"head={args.head}")
        print(f"release_recipe_count={len(release_recipes)}")
        print(f"test_recipe_count={len(test_recipes)}")
        for recipe in sorted(release_recipes):
            print(f"release_recipe={recipe}")
        for recipe in sorted(test_recipes):
            print(f"test_recipe={recipe}")
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
