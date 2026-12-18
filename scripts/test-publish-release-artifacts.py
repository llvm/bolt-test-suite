#!/usr/bin/env python3

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


FAKE_GH = r'''#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import sys

state_path = Path(os.environ["MOCK_GH_STATE"])
log_path = Path(os.environ["MOCK_GH_LOG"])
state = json.loads(state_path.read_text())
args = sys.argv[1:]
with log_path.open("a") as log:
    log.write(json.dumps(args) + "\n")

def save():
    state_path.write_text(json.dumps(state))

def fail(message):
    save()
    print(message, file=sys.stderr)
    sys.exit(1)

def option(name, default=""):
    if name in args:
        return args[args.index(name) + 1]
    return default

def asset_files():
    files = []
    for value in args[3:]:
        if value.startswith("--"):
            break
        files.append(Path(value))
    return {path.name: path.read_bytes().decode("latin1") for path in files}

if args[:2] == ["release", "view"]:
    if state["release"] is None:
        fail("release not found")
    result = dict(state["release"])
    result["assets"] = [
        {"name": name, "digest": "sha256:" + hashlib.sha256(data.encode("latin1")).hexdigest()}
        for name, data in result.pop("files").items()
    ]
    print(json.dumps(result))
elif args[:2] == ["release", "download"]:
    if state["release"] is None:
        fail("release not found")
    directory = Path(option("--dir"))
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in state["release"]["files"].items():
        (directory / name).write_bytes(data.encode("latin1"))
elif args[:2] == ["release", "delete"]:
    if state["failure"] == "delete_before" and not state["failed"]:
        state["failed"] = True
        fail("simulated release delete failure")
    state["release"] = None
    if state["failure"] == "delete_after" and not state["failed"]:
        state["failed"] = True
        fail("simulated release delete timeout")
elif args[:2] == ["release", "create"]:
    restoring = "--verify-tag" in args
    if restoring and state["failure"] == "restore_create":
        fail("simulated restoration failure")
    if not restoring and state["failure"] in ("create", "partial_upload", "incomplete_success", "wrong_tag", "restore_create") and not state["failed"]:
        state["failed"] = True
        if state["failure"] == "create" or state["failure"] == "restore_create":
            fail("simulated create failure")
    files = asset_files()
    state["release"] = {
        "isDraft": "--draft" in args,
        "isPrerelease": "--prerelease" in args,
        "name": option("--title"),
        "body": option("--notes"),
        "files": files,
    }
    if not restoring:
        state["tag"] = option("--target")
    if state["failure"] == "wrong_tag" and not restoring and state["failed"]:
        state["tag"] = "c" * 40
    if state["failure"] == "partial_upload" and not restoring and state["failed"]:
        state["release"]["files"] = dict(list(files.items())[:1])
        fail("simulated upload failure")
    if state["failure"] == "partial_same_ref" and not restoring and not state["failed"]:
        state["failed"] = True
        state["release"]["files"] = dict(list(files.items())[:1])
        fail("simulated upload failure at unchanged commit")
    if state["failure"] == "incomplete_success" and not restoring and state["failed"]:
        state["release"]["files"] = dict(list(files.items())[:1])
elif args[:2] == ["release", "upload"]:
    state["release"]["files"].update(asset_files())
elif args[:2] == ["release", "edit"]:
    state["release"].update({
        "isDraft": False, "isPrerelease": False,
        "name": option("--title"), "body": option("--notes"),
    })
elif args[0] == "api":
    if args[1:3] == ["--method", "DELETE"]:
        if state["failure"] == "delete_tag" and not state["failed"]:
            state["failed"] = True
            fail("simulated tag delete failure")
        state["tag"] = None
    elif args[1:3] == ["--method", "POST"]:
        state["tag"] = option("-f", "").split("=", 1)[-1]
        fields = [args[i + 1] for i, value in enumerate(args[:-1]) if value == "-f"]
        state["tag"] = next(value.split("=", 1)[1] for value in fields if value.startswith("sha="))
    elif state["tag"] is None:
        fail("tag not found")
    else:
        print(json.dumps({"object": {"type": "commit", "sha": state["tag"]}}))
else:
    fail("unexpected fake gh command: " + " ".join(args))
save()
'''


def bundle(archive: bytes) -> dict:
    digest = hashlib.sha256(archive).hexdigest()
    metadata = {
        "name": "example", "version": "1", "archive_filename": "example.tar.zst",
        "checksum_filename": "SHA256SUMS", "metadata_filename": "artifact.json",
        "asset_sha256": digest,
    }
    return {
        "example.tar.zst": archive.decode("latin1"),
        "SHA256SUMS": f"{digest}  example.tar.zst\n",
        "artifact.json": json.dumps(metadata),
    }


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        artifact = self.root / "handoff/artifacts/example"
        artifact.mkdir(parents=True)
        for name, content in bundle(b"candidate archive").items():
            (artifact / name).write_bytes(content.encode("latin1"))
        manifest = {
            "source_commit": "a" * 40,
            "artifacts": [{
                "artifact_id": "example",
                "release_tag": "binary/example",
                "release_name": "Example 1",
            }],
        }
        (self.root / "handoff/handoff-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.log = self.root / "gh.log"
        self.state_path = self.root / "state.json"
        self.set_state({"release": None, "tag": None, "failure": "", "failed": False})
        self.gh = self.root / "gh"
        self.gh.write_text(FAKE_GH, encoding="utf-8")
        self.gh.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def set_state(self, state):
        self.state_path.write_text(json.dumps(state), encoding="utf-8")

    def state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def existing(self, *, draft=False, failure=""):
        old = {
            "isDraft": draft, "isPrerelease": False,
            "name": "Old example", "body": "Old release notes",
            "files": bundle(b"old archive"),
        }
        self.set_state({"release": old, "tag": "b" * 40, "failure": failure, "failed": False})
        return old

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def run_publish(self, *extra, repository="example/bolt-test-suite",
                    ref="refs/heads/main", mode="manual"):
        env = dict(os.environ, GH_TOKEN="token", MOCK_GH_LOG=str(self.log),
                   MOCK_GH_STATE=str(self.state_path))
        return subprocess.run([
            sys.executable, str(Path(__file__).with_name("publish-release-artifacts.py")),
            "--handoff-root", str(self.root / "handoff"), "--mode", mode,
            "--repository", repository, "--ref", ref, "--gh", str(self.gh), *extra,
        ], env=env, text=True, capture_output=True)

    def assert_old_available(self, old):
        self.assertEqual(self.state()["tag"], "b" * 40)
        self.assertEqual(self.state()["release"], old)

    def test_creates_draft_release(self):
        result = self.run_publish("--draft", "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.state()["release"]["isDraft"])

    def test_accepts_supplied_repository(self):
        result = self.run_publish("--draft", "true", repository="fork/bolt-test-suite")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all(call[-2:] == ["--repo", "fork/bolt-test-suite"]
                            for call in self.calls() if call[0] == "release"))

    def test_rejects_noncanonical_ref(self):
        result = self.run_publish("--draft", "true", ref="refs/heads/feature")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_public_release_requires_confirmation(self):
        result = self.run_publish("--draft", "false")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires --publish-confirm=publish", result.stderr)

    def test_promotes_existing_draft(self):
        self.existing(draft=True)
        result = self.run_publish("--publish-confirm", "publish")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state()["release"]["isDraft"])
        self.assertEqual(self.state()["release"]["files"], bundle(b"candidate archive"))

    def test_existing_public_release_requires_overwrite(self):
        old = self.existing()
        result = self.run_publish("--draft", "true")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("use overwrite=true", result.stderr)
        self.assert_old_available(old)

    def test_post_merge_replaces_existing_release(self):
        self.existing()
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state()["tag"], "a" * 40)
        self.assertEqual(self.state()["release"]["files"], bundle(b"candidate archive"))
        operations = [call[:2] for call in self.calls() if call[0] == "release"]
        self.assertLess(operations.index(["release", "download"]),
                        operations.index(["release", "delete"]))

    def test_failed_create_restores_previous_release(self):
        old = self.existing(failure="create")
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 1)
        self.assertIn("previous release restored", result.stderr)
        self.assert_old_available(old)

    def test_partial_upload_restores_previous_release(self):
        old = self.existing(failure="partial_upload")
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 1)
        self.assert_old_available(old)

    def test_partial_upload_at_same_commit_restores_previous_assets(self):
        old = self.existing(failure="partial_same_ref")
        old["name"] = "Example 1"
        old["body"] = "Release-backed bolt-test-suite artifact for example v1."
        self.set_state({"release": old, "tag": "a" * 40,
                        "failure": "partial_same_ref", "failed": False})
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(self.state()["tag"], "a" * 40)
        self.assertEqual(self.state()["release"], old)

    def test_incomplete_success_restores_previous_release(self):
        old = self.existing(failure="incomplete_success")
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 1)
        self.assert_old_available(old)

    def test_release_deletion_failure_preserves_or_restores(self):
        for failure in ("delete_before", "delete_after", "delete_tag"):
            with self.subTest(failure=failure):
                self.log.unlink(missing_ok=True)
                old = self.existing(failure=failure)
                result = self.run_publish(mode="post-merge")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assert_old_available(old)

    def test_wrong_replacement_tag_restores_previous_release(self):
        old = self.existing(failure="wrong_tag")
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 1)
        self.assert_old_available(old)

    def test_restoration_failure_is_reported(self):
        self.existing(failure="restore_create")
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 1)
        self.assertIn("restoration failed", result.stderr)

    def test_manual_draft_overwrite(self):
        self.existing(draft=True)
        result = self.run_publish("--draft", "true", "--overwrite", "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.state()["release"]["isDraft"])
        self.assertEqual(self.state()["release"]["files"], bundle(b"candidate archive"))

    def test_invalid_candidate_stops_before_deletion(self):
        old = self.existing()
        (self.root / "handoff/artifacts/example/example.tar.zst").write_bytes(b"tampered")
        result = self.run_publish(mode="post-merge")
        self.assertEqual(result.returncode, 1)
        self.assert_old_available(old)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
