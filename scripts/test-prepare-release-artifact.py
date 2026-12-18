#!/usr/bin/env python3

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


HELPER = Path(__file__).resolve().parent / "prepare-release-artifact.py"


class PrepareReleaseArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.release = self.root / "release"
        self.release.mkdir()
        self.output = self.root / "extracted"
        self.binary = self.output / "bin" / "program"
        self.archive = self.release / "program.tar.zst"
        self.metadata = self.release / "artifact.json"

    def write_archive(self, binary_contents: bytes):
        source = self.root / "source"
        (source / "bin").mkdir(parents=True, exist_ok=True)
        (source / "bin" / "program").write_bytes(binary_contents)
        subprocess.run(
            ["tar", "--zstd", "-cf", str(self.archive), "-C", str(source), "."],
            check=True,
            capture_output=True,
        )
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        (self.release / "SHA256SUMS").write_text(
            f"{digest}  {self.archive.name}\n", encoding="utf-8"
        )
        self.metadata.write_text(
            json.dumps({
                "archive_filename": self.archive.name,
                "asset_sha256": digest,
                "binary_path": "bin/program",
                "checksum_filename": "SHA256SUMS",
            }) + "\n",
            encoding="utf-8",
        )

    def prepare(self, env=None):
        return subprocess.run(
            [
                sys.executable,
                str(HELPER),
                "--artifact-metadata",
                str(self.metadata),
                "--output-dir",
                str(self.output),
            ],
            text=True,
            capture_output=True,
            env=env,
        )

    def assert_prepared(self, expected: bytes):
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.binary))
        self.assertEqual(self.binary.read_bytes(), expected)
        self.assertEqual(list(self.root.glob(".extracted.prepare-*")), [])

    def test_replaced_archive_with_same_identity_replaces_binary(self):
        self.write_archive(b"version A\n")
        self.assert_prepared(b"version A\n")

        self.write_archive(b"version B\n")
        self.assert_prepared(b"version B\n")

    def test_modified_extracted_binary_is_restored(self):
        self.write_archive(b"archive binary\n")
        self.assert_prepared(b"archive binary\n")
        self.binary.write_bytes(b"locally modified\n")
        self.assert_prepared(b"archive binary\n")

    def test_failed_extraction_preserves_previous_binary(self):
        self.write_archive(b"version A\n")
        self.assert_prepared(b"version A\n")
        self.write_archive(b"version B\n")

        fake_bin = self.root / "fake-bin"
        fake_bin.mkdir()
        fake_tar = fake_bin / "tar"
        fake_tar.write_text(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "import sys\n"
            "output = Path(sys.argv[sys.argv.index('-C') + 1])\n"
            "partial = output / 'bin' / 'program'\n"
            "partial.parent.mkdir(parents=True)\n"
            "partial.write_bytes(b'partial extraction')\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        fake_tar.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")

        result = self.prepare(env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.binary.read_bytes(), b"version A\n")
        self.assertEqual(list(self.root.glob(".extracted.prepare-*")), [])

    def test_failed_replacement_restores_previous_binary(self):
        self.write_archive(b"version A\n")
        self.assert_prepared(b"version A\n")
        self.write_archive(b"version B\n")

        spec = importlib.util.spec_from_file_location("prepare_release_artifact", HELPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        real_replace = os.replace

        def fail_promotion(source, destination):
            if Path(source).name == "extracted":
                raise OSError("simulated promotion failure")
            return real_replace(source, destination)

        with mock.patch.object(module.os, "replace", side_effect=fail_promotion):
            with self.assertRaisesRegex(OSError, "simulated promotion failure"):
                module.prepare_archive(self.archive, self.output, "bin/program")

        self.assertEqual(self.binary.read_bytes(), b"version A\n")
        self.assertEqual(list(self.root.glob(".extracted.prepare-*")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
