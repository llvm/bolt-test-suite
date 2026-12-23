#!/usr/bin/env python3

import argparse
import io
import json
from pathlib import Path
import sys
import tarfile

from release_handoff import SCHEMA_VERSION, derive_recipe, load_json, load_recipe_list, sha256_file, validate_commit


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Package verified release assets for a publisher job.")
    parser.add_argument("--artifact-root", required=True)
    parser.add_argument("--recipes-file", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--output", required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    repo_root = Path(__file__).resolve().parent.parent
    try:
        source_commit = validate_commit(args.source_commit)
        artifact_root = Path(args.artifact_root)
        recipes = load_recipe_list(Path(args.recipes_file))
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        entries = []
        payloads = []

        for recipe in recipes:
            derived = derive_recipe(repo_root, recipe, artifact_root)
            release_dir = Path(derived["local_release_dir"])
            filenames = (
                derived["archive_filename"],
                derived["checksum_filename"],
                derived["metadata_filename"],
            )
            metadata = load_json(release_dir / derived["metadata_filename"])
            if metadata.get("source_commit") != source_commit:
                raise ValueError(f"metadata source commit mismatch for {recipe}")
            files = []
            for filename in filenames:
                path = release_dir / filename
                if not path.is_file():
                    raise FileNotFoundError(f"release payload does not exist: {path}")
                arcname = f"artifacts/{derived['artifact_id']}/{filename}"
                files.append({"path": arcname, "sha256": sha256_file(path)})
                payloads.append((path, arcname))
            entries.append({
                "recipe": recipe,
                "artifact_id": derived["artifact_id"],
                "release_tag": derived["release_tag"],
                "release_name": derived["release_name"],
                "files": files,
            })

        manifest = {
            "schema_version": SCHEMA_VERSION,
            "source_commit": source_commit,
            "artifacts": entries,
        }
        manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        with tarfile.open(output, "w", format=tarfile.PAX_FORMAT) as archive:
            info = tarfile.TarInfo("handoff-manifest.json")
            info.size = len(manifest_bytes)
            info.mode = 0o644
            info.mtime = 0
            archive.addfile(info, io.BytesIO(manifest_bytes))
            for path, arcname in payloads:
                info = archive.gettarinfo(str(path), arcname=arcname)
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mtime = 0
                with path.open("rb") as handle:
                    archive.addfile(info, handle)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
