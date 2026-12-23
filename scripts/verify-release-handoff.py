#!/usr/bin/env python3

import argparse
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile

from release_handoff import SCHEMA_VERSION, derive_recipe, expected_portable_metadata, load_json, load_recipe_list, parse_checksum, sha256_file, validate_commit


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify and unpack a release publisher handoff.")
    parser.add_argument("--handoff", required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument("--expected-source-commit", required=True)
    parser.add_argument("--recipes-file", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--release-root",
        help="Materialize verified assets into a release root for candidate testing.",
    )
    return parser.parse_args()


def normalized_digest(value: str) -> str:
    if value.startswith("sha256:"):
        value = value[len("sha256:"):]
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("expected artifact digest is not a SHA-256 digest")
    return value


def validate_members(archive: tarfile.TarFile) -> dict:
    members = archive.getmembers()
    names = [member.name for member in members]
    if len(names) != len(set(names)):
        raise ValueError("handoff contains duplicate paths")
    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or member.name != path.as_posix():
            raise ValueError(f"unsafe handoff path: {member.name}")
        if not member.isfile():
            raise ValueError(f"handoff contains a non-regular file: {member.name}")
    if names.count("handoff-manifest.json") != 1:
        raise ValueError("handoff must contain exactly one manifest")
    handle = archive.extractfile("handoff-manifest.json")
    if handle is None:
        raise ValueError("cannot read handoff manifest")
    manifest = json.load(handle)
    if not isinstance(manifest, dict):
        raise ValueError("handoff manifest must be an object")
    return manifest


def materialize_release_root(repo_root: Path, recipes, manifest, output: Path, release_root: Path) -> None:
    for recipe, entry in zip(recipes, manifest["artifacts"]):
        derived = derive_recipe(repo_root, recipe, release_root)
        release_dir = Path(derived["local_release_dir"])
        if release_dir.exists():
            raise FileExistsError(f"candidate release directory already exists: {release_dir}")
        release_dir.mkdir(parents=True)
        artifact_dir = output / "artifacts" / entry["artifact_id"]
        for filename in (
            derived["archive_filename"],
            derived["checksum_filename"],
            derived["metadata_filename"],
        ):
            shutil.copy2(artifact_dir / filename, release_dir / filename)


def main() -> int:
    args = parse_args()
    repo_root = Path(__file__).resolve().parent.parent
    handoff = Path(args.handoff)
    output = Path(args.output_dir)
    try:
        source_commit = validate_commit(args.expected_source_commit)
        if sha256_file(handoff) != normalized_digest(args.expected_digest):
            raise ValueError("downloaded handoff digest does not match upload output")
        recipes = load_recipe_list(Path(args.recipes_file))
        if output.exists():
            raise FileExistsError(f"output directory already exists: {output}")
        output.mkdir(parents=True)

        with tarfile.open(handoff, "r:") as archive:
            manifest = validate_members(archive)
            if set(manifest) != {"schema_version", "source_commit", "artifacts"}:
                raise ValueError("handoff manifest contains unexpected fields")
            if manifest.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("unsupported handoff schema version")
            if manifest.get("source_commit") != source_commit:
                raise ValueError("handoff source commit does not match workflow commit")
            entries = manifest.get("artifacts")
            if not isinstance(entries, list):
                raise ValueError("handoff artifacts must be an array")
            if [entry.get("recipe") for entry in entries if isinstance(entry, dict)] != recipes:
                raise ValueError("handoff recipe selection does not match expected recipes")

            expected_paths = {"handoff-manifest.json"}
            for entry in entries:
                if not isinstance(entry, dict) or set(entry) != {
                    "recipe", "artifact_id", "release_tag", "release_name", "files"
                }:
                    raise ValueError("invalid handoff artifact entry")
                files = entry.get("files")
                if not isinstance(files, list) or len(files) != 3:
                    raise ValueError("each artifact must contain exactly three files")
                for file_entry in files:
                    if not isinstance(file_entry, dict) or set(file_entry) != {
                        "path", "sha256"
                    }:
                        raise ValueError("invalid handoff file entry")
                    path = file_entry.get("path")
                    digest = file_entry.get("sha256")
                    if not isinstance(path, str) or not re.fullmatch(r"[0-9a-f]{64}", str(digest)):
                        raise ValueError("invalid handoff file entry")
                    expected_paths.add(path)
            if {member.name for member in archive.getmembers()} != expected_paths:
                raise ValueError("handoff contains missing or unexpected files")

            (output / "handoff-manifest.json").write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

            for member in archive.getmembers():
                if member.name == "handoff-manifest.json":
                    continue
                destination = output / member.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError(f"cannot read handoff member: {member.name}")
                with destination.open("wb") as target:
                    shutil.copyfileobj(source, target)

        artifact_root = Path("/__publisher_artifact_root__")
        for recipe, entry in zip(recipes, manifest["artifacts"]):
            derived = derive_recipe(repo_root, recipe, artifact_root)
            if entry.get("artifact_id") != derived["artifact_id"] or entry.get("release_tag") != derived["release_tag"] or entry.get("release_name") != derived["release_name"]:
                raise ValueError(f"handoff release identity mismatch for {recipe}")
            artifact_dir = output / "artifacts" / derived["artifact_id"]
            by_path = {item["path"]: item["sha256"] for item in entry["files"]}
            for path_string, digest in by_path.items():
                if sha256_file(output / path_string) != digest:
                    raise ValueError(f"handoff payload digest mismatch: {path_string}")
            metadata_path = artifact_dir / derived["metadata_filename"]
            metadata = load_json(metadata_path)
            expected = expected_portable_metadata(derived)
            actual_identity = {key: metadata.get(key) for key in expected}
            if actual_identity != expected:
                raise ValueError(f"artifact metadata identity mismatch for {recipe}")
            allowed = set(expected) | {"schema_version", "source_commit", "asset_sha256"}
            if set(metadata) != allowed or metadata.get("schema_version") != SCHEMA_VERSION or metadata.get("source_commit") != source_commit:
                raise ValueError(f"artifact metadata schema or source commit mismatch for {recipe}")
            archive_path = artifact_dir / derived["archive_filename"]
            archive_digest = sha256_file(archive_path)
            checksum_digest = parse_checksum((artifact_dir / derived["checksum_filename"]).read_text(encoding="utf-8"), derived["archive_filename"])
            if metadata.get("asset_sha256") != archive_digest or checksum_digest != archive_digest:
                raise ValueError(f"release archive checksums disagree for {recipe}")
            subprocess.run([
                sys.executable,
                str(repo_root / "scripts" / "prepare-release-artifact.py"),
                "--artifact-metadata", str(metadata_path),
                "--output-dir", str(output / "verified" / derived["artifact_id"]),
            ], check=True)
        if args.release_root:
            materialize_release_root(
                repo_root,
                recipes,
                manifest,
                output,
                Path(args.release_root),
            )
    except (OSError, ValueError, json.JSONDecodeError, tarfile.TarError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
