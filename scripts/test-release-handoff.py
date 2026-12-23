#!/usr/bin/env python3

import io
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

from release_handoff import derive_recipe, expected_portable_metadata, sha256_file


COMMIT = "a" * 40


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = Path(__file__).resolve().parent.parent
        self.artifacts = self.root / "build"
        self.recipe = self.root / "target-independent.recipe.json"
        self.recipe.write_text(
            json.dumps(
                {
                    "name": "test-program",
                    "platform": "linux/test",
                    "version": "1.0",
                    "target_triple": "test-unknown-linux-gnu",
                    "compiler": "test-compiler",
                    "compiler_version": "1",
                    "compiler_options": "-g",
                    "compiler_options_description": "debug",
                    "recipe": "unused-target-independent.Dockerfile",
                    "source_url": "https://example.invalid/test-program.tar.gz",
                    "source_sha256": "0" * 64,
                    "binary_path": "opt/test/bin/test-program",
                    "test": "unused-target-independent.test",
                    "justification": "Synthetic fixture for release handoff tests.",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self.recipes = self.root / "recipes.txt"
        self.recipes.write_text(str(self.recipe) + "\n", encoding="utf-8")
        self.derived = derive_recipe(self.repo, str(self.recipe), self.artifacts)
        release = Path(self.derived["local_release_dir"])
        release.mkdir(parents=True)
        rootfs = self.root / "rootfs"
        binary = rootfs / self.derived["binary_path"]
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"test binary\n")
        self.archive = release / self.derived["archive_filename"]
        subprocess.run(["tar", "--zstd", "-cf", str(self.archive), "-C", str(rootfs), "."], check=True)
        digest = sha256_file(self.archive)
        (release / "SHA256SUMS").write_text(f"{digest}  {self.archive.name}\n", encoding="utf-8")
        metadata = expected_portable_metadata(self.derived)
        metadata.update(schema_version=1, source_commit=COMMIT, asset_sha256=digest)
        (release / "artifact.json").write_text(json.dumps(metadata) + "\n", encoding="utf-8")
        self.handoff = self.root / "handoff.tar"

    def tearDown(self):
        self.temp.cleanup()

    def package(self):
        subprocess.run([
            sys.executable, str(self.repo / "scripts/package-release-handoff.py"),
            "--artifact-root", str(self.artifacts), "--recipes-file", str(self.recipes),
            "--source-commit", COMMIT, "--output", str(self.handoff),
        ], check=True)

    def verify(self, digest=None, commit=COMMIT, release_root=None):
        command = [
            sys.executable, str(self.repo / "scripts/verify-release-handoff.py"),
            "--handoff", str(self.handoff), "--expected-digest", digest or sha256_file(self.handoff),
            "--expected-source-commit", commit, "--recipes-file", str(self.recipes),
            "--output-dir", str(self.root / "verified"),
        ]
        if release_root is not None:
            command.extend(["--release-root", str(release_root)])
        return subprocess.run(command, text=True, capture_output=True)

    def test_valid_handoff(self):
        self.package()
        self.assertEqual(self.verify().returncode, 0)

    def test_materializes_verified_release_root(self):
        self.package()
        release_root = self.root / "candidate-releases"
        result = self.verify(release_root=release_root)
        self.assertEqual(result.returncode, 0, result.stderr)
        release_dir = release_root / "releases" / self.derived["release_tag"]
        self.assertEqual(
            sorted(path.name for path in release_dir.iterdir()),
            sorted([
                self.derived["archive_filename"],
                self.derived["checksum_filename"],
                self.derived["metadata_filename"],
            ]),
        )

    def test_published_metadata_is_portable(self):
        script = self.repo / "scripts/package-release-artifact.py"
        spec = importlib.util.spec_from_file_location("package_release_artifact", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        metadata = module.portable_metadata(self.derived, COMMIT, "0" * 64)
        self.assertEqual(metadata["source_commit"], COMMIT)
        self.assertEqual(metadata["schema_version"], 1)
        self.assertNotIn("manifest_path", metadata)
        self.assertFalse(any(key.startswith("local_") for key in metadata))

    def test_outer_digest_mismatch(self):
        self.package()
        result = self.verify("0" * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("digest does not match", result.stderr)

    def test_source_commit_mismatch(self):
        self.package()
        result = self.verify(commit="b" * 40)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("source commit", result.stderr)

    def test_disagreeing_checksum_is_rejected(self):
        checksum = Path(self.derived["local_checksum_path"])
        checksum.write_text(f"{'0' * 64}  {self.archive.name}\n", encoding="utf-8")
        self.package()
        result = self.verify()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("checksums disagree", result.stderr)

    def test_unsafe_member_is_rejected(self):
        data = b"{}"
        with tarfile.open(self.handoff, "w") as archive:
            info = tarfile.TarInfo("../escape")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        result = self.verify()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsafe handoff path", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
