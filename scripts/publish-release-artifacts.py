#!/usr/bin/env python3

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from release_handoff import parse_checksum, sha256_file, validate_commit


CANONICAL_REF = "refs/heads/main"
VIEW_FIELDS = "isDraft,isPrerelease,name,body,assets"
ERRORS = (OSError, KeyError, ValueError, json.JSONDecodeError, subprocess.CalledProcessError)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publish a verified release handoff.")
    parser.add_argument("--handoff-root", required=True)
    parser.add_argument("--mode", required=True, choices=("post-merge", "manual"))
    parser.add_argument("--repository", required=True)
    parser.add_argument("--ref", required=True)
    parser.add_argument("--draft", choices=("true", "false"), default="false")
    parser.add_argument("--overwrite", choices=("true", "false"), default="false")
    parser.add_argument("--publish-confirm", default="")
    parser.add_argument("--gh", default="gh")
    return parser.parse_args()


def run(gh: str, args, check=True) -> subprocess.CompletedProcess:
    return subprocess.run([gh, *args], check=check, text=True, capture_output=True)


def release(gh: str, repo: str, args, check=True) -> subprocess.CompletedProcess:
    return run(gh, ["release", *args, "--repo", repo], check=check)


def is_missing(result: subprocess.CompletedProcess) -> bool:
    message = f"{result.stderr}\n{result.stdout}".lower()
    return any(word in message for word in ("not found", "http 404", "could not resolve to a release"))


def view_release(gh: str, repo: str, tag: str):
    result = release(gh, repo, ["view", tag, "--json", VIEW_FIELDS], check=False)
    if result.returncode == 0:
        return json.loads(result.stdout)
    if is_missing(result):
        return None
    raise ValueError(f"failed to inspect release {tag}: {result.stderr.strip() or result.stdout.strip()}")


def ref_path(repo: str, tag: str) -> str:
    return f"repos/{repo}/git/refs/tags/{tag}"


def view_ref(gh: str, repo: str, tag: str):
    result = run(gh, ["api", ref_path(repo, tag)], check=False)
    if result.returncode == 0:
        obj = json.loads(result.stdout)["object"]
        if obj["type"] not in ("commit", "tag") or not isinstance(obj["sha"], str):
            raise ValueError(f"unsupported tag reference: {tag}")
        return validate_commit(obj["sha"])
    if is_missing(result):
        return None
    raise ValueError(f"failed to inspect tag {tag}: {result.stderr.strip() or result.stdout.strip()}")


def bundle_hashes(directory: Path, archive: str, checksum: str) -> dict:
    paths = (directory / archive, directory / checksum, directory / "artifact.json")
    if any(not path.is_file() for path in paths):
        raise ValueError("release bundle is missing an expected asset")
    metadata = json.loads(paths[2].read_text(encoding="utf-8"))
    if metadata.get("archive_filename") != archive or metadata.get("checksum_filename") != checksum:
        raise ValueError("release metadata names do not match the expected assets")
    archive_hash = sha256_file(paths[0])
    if parse_checksum(paths[1].read_text(encoding="utf-8"), archive) != archive_hash:
        raise ValueError("release archive checksum does not match")
    if metadata.get("asset_sha256") is not None and metadata["asset_sha256"] != archive_hash:
        raise ValueError("release metadata archive digest does not match")
    return {path.name: sha256_file(path) for path in paths}


def download(gh: str, repo: str, tag: str, state: dict, directory: Path,
             archive: str, checksum: str) -> dict:
    listed = state.get("assets")
    if not isinstance(listed, list) or not listed:
        raise ValueError(f"release {tag} has no assets")
    names = [item["name"] for item in listed]
    if (len(names) != len(set(names)) or
            any(not isinstance(name, str) or Path(name).name != name for name in names)):
        raise ValueError(f"release {tag} has invalid asset names")
    directory.mkdir()
    release(gh, repo, ["download", tag, "--dir", str(directory)])
    actual = {path.name for path in directory.iterdir() if path.is_file()}
    if actual != set(names):
        raise ValueError(f"downloaded assets differ from release listing: {tag}")
    hashes = {name: sha256_file(directory / name) for name in names}
    for item in listed:
        digest = item.get("digest")
        if digest and digest != f"sha256:{hashes[item['name']]}":
            raise ValueError(f"release asset digest mismatch: {item['name']}")
    bundle_hashes(directory, archive, checksum)
    return hashes


def delete_release_and_tag(gh: str, repo: str, tag: str) -> None:
    release(gh, repo, ["delete", tag, "--yes"])
    result = run(gh, ["api", "--method", "DELETE", ref_path(repo, tag)], check=False)
    if result.returncode != 0 and view_ref(gh, repo, tag) is not None:
        raise ValueError(f"failed to delete release tag: {tag}")


def same_release(left: dict, right: dict) -> bool:
    return all(left.get(key) == right.get(key) for key in
               ("isDraft", "isPrerelease", "name", "body"))


def restore(gh: str, repo: str, tag: str, old: dict, old_ref: str,
            old_hashes: dict, old_dir: Path, archive: str, checksum: str,
            work: Path) -> None:
    current = view_release(gh, repo, tag)
    current_ref = view_ref(gh, repo, tag)
    if current is not None and current_ref == old_ref and same_release(current, old):
        try:
            if download(gh, repo, tag, current, work / "unchanged", archive, checksum) == old_hashes:
                return
        except (KeyError, ValueError, json.JSONDecodeError):
            pass
    if current is not None:
        release(gh, repo, ["delete", tag, "--yes"])
    if current_ref is not None and current_ref != old_ref:
        run(gh, ["api", "--method", "DELETE", ref_path(repo, tag)])
    if view_ref(gh, repo, tag) is None:
        run(gh, ["api", "--method", "POST", f"repos/{repo}/git/refs",
                 "-f", f"ref=refs/tags/{tag}", "-f", f"sha={old_ref}"])
    if view_release(gh, repo, tag) is None:
        files = [str(old_dir / name) for name in old_hashes]
        command = ["create", tag, *files, "--verify-tag",
                   "--title", old["name"], "--notes", old["body"]]
        if old["isDraft"]:
            command.append("--draft")
        if old["isPrerelease"]:
            command.append("--prerelease")
        release(gh, repo, command)
    restored = view_release(gh, repo, tag)
    if restored is None or view_ref(gh, repo, tag) != old_ref or not same_release(restored, old):
        raise ValueError("restored release or tag state differs from the original")
    if download(gh, repo, tag, restored, work / "restored", archive, checksum) != old_hashes:
        raise ValueError("restored release assets differ from the original")


def replace(gh: str, repo: str, tag: str, create: list, archive: str,
            checksum: str, source_commit: str, candidate_hashes: dict,
            draft: bool) -> None:
    with tempfile.TemporaryDirectory(prefix="release-recovery-") as temp:
        work = Path(temp)
        old = view_release(gh, repo, tag)
        old_ref = view_ref(gh, repo, tag)
        if old is None or old_ref is None:
            raise ValueError(f"existing release or tag disappeared before replacement: {tag}")
        if (not isinstance(old.get("name"), str) or not isinstance(old.get("body"), str) or
                not isinstance(old.get("isDraft"), bool) or
                not isinstance(old.get("isPrerelease"), bool)):
            raise ValueError(f"existing release metadata cannot be restored: {tag}")
        old_dir = work / "old"
        old_hashes = download(gh, repo, tag, old, old_dir, archive, checksum)
        try:
            delete_release_and_tag(gh, repo, tag)
            release(gh, repo, create)
            current = view_release(gh, repo, tag)
            if current is None or current.get("isDraft") is not draft or current.get("isPrerelease"):
                raise ValueError("replacement release has the wrong publication state")
            if not draft and view_ref(gh, repo, tag) != source_commit:
                raise ValueError("replacement tag points to the wrong commit")
            if download(gh, repo, tag, current, work / "new", archive, checksum) != candidate_hashes:
                raise ValueError("replacement assets differ from verified handoff")
        except ERRORS as error:
            try:
                restore(gh, repo, tag, old, old_ref, old_hashes, old_dir,
                        archive, checksum, work)
            except ERRORS as recovery:
                raise ValueError(f"replacement failed: {error}; restoration failed: {recovery}") from recovery
            raise ValueError(f"replacement failed; previous release restored: {error}") from error


def main() -> int:
    args = parse_args()
    try:
        if args.ref != CANONICAL_REF:
            raise ValueError("publishing is restricted to refs/heads/main")
        if not os.environ.get("GH_TOKEN"):
            raise ValueError("GH_TOKEN is required")
        if args.mode == "post-merge" and (args.draft != "false" or args.overwrite != "false"):
            raise ValueError("post-merge publication cannot draft or overwrite releases")
        if args.mode == "manual" and args.draft == "false" and args.publish_confirm != "publish":
            raise ValueError("public manual publication requires --publish-confirm=publish")

        root = Path(args.handoff_root)
        manifest = json.loads((root / "handoff-manifest.json").read_text(encoding="utf-8"))
        source_commit = validate_commit(manifest["source_commit"])
        for entry in manifest["artifacts"]:
            artifact_dir = root / "artifacts" / entry["artifact_id"]
            metadata = json.loads((artifact_dir / "artifact.json").read_text(encoding="utf-8"))
            archive = metadata["archive_filename"]
            checksum = metadata["checksum_filename"]
            candidate_hashes = bundle_hashes(artifact_dir, archive, checksum)
            assets = [str(artifact_dir / name) for name in
                      (archive, checksum, "artifact.json")]
            tag = entry["release_tag"]
            title = entry["release_name"]
            notes = f"Release-backed bolt-test-suite artifact for {metadata['name']} v{metadata['version']}."
            state = view_release(args.gh, args.repository, tag)
            create = ["create", tag, *assets, "--target", source_commit,
                      "--title", title, "--notes", notes]
            if args.draft == "true":
                create.append("--draft")

            if state is not None and (args.mode == "post-merge" or args.overwrite == "true" or
                                      (args.draft == "false" and state.get("isPrerelease") is True)):
                replace(args.gh, args.repository, tag, create, archive, checksum,
                        source_commit, candidate_hashes, args.draft == "true")
            elif state is not None and args.draft == "false" and state.get("isDraft") is True:
                release(args.gh, args.repository, ["upload", tag, *assets, "--clobber"])
                release(args.gh, args.repository, ["edit", tag, "--draft=false", "--prerelease=false",
                                                  "--title", title, "--notes", notes])
            elif state is not None:
                raise ValueError(f"release already exists (use overwrite=true to replace it): {tag}")
            else:
                release(args.gh, args.repository, create)
    except ERRORS as error:
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr, end="")
        else:
            print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
