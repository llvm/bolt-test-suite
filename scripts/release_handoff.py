#!/usr/bin/env python3

import hashlib
import importlib.util
import json
from pathlib import Path
import re
from typing import Any, Dict, List


SCHEMA_VERSION = 1
PAYLOAD_FILENAMES = ("artifact.json", "SHA256SUMS")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_commit(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("source commit must be 40 lowercase hexadecimal characters")
    return value


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def load_recipe_list(path: Path) -> List[str]:
    recipes = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    recipes = [recipe for recipe in recipes if recipe]
    if not recipes:
        raise ValueError("recipe list is empty")
    if len(recipes) != len(set(recipes)):
        raise ValueError("recipe list contains duplicates")
    return recipes


def load_deriver(repo_root: Path):
    path = repo_root / "scripts" / "derive-release-artifact.py"
    spec = importlib.util.spec_from_file_location("derive_release_artifact", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load release derivation module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def derive_recipe(repo_root: Path, recipe: str, artifact_root: Path) -> Dict[str, Any]:
    recipe_path = repo_root / recipe
    deriver = load_deriver(repo_root)
    manifest = deriver.load_manifest(recipe_path)
    return deriver.derive_release_data(manifest, recipe_path, artifact_root)


def expected_portable_metadata(derived: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: value
        for key, value in derived.items()
        if key not in {"manifest_path", "archive_path"} and not key.startswith("local_")
    }


def parse_checksum(contents: str, archive_filename: str) -> str:
    entries = []
    for line in contents.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError("malformed SHA256SUMS entry")
        digest, filename = parts
        filename = filename.strip().lstrip("*")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("SHA256SUMS contains an invalid digest")
        entries.append((digest, filename))
    matches = [digest for digest, filename in entries if filename == archive_filename]
    if len(entries) != 1 or len(matches) != 1:
        raise ValueError("SHA256SUMS must contain exactly the release archive")
    return matches[0]
