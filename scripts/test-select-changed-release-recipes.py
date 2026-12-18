#!/usr/bin/env python3

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
RECIPE = "test/AArch64/Recipes/example-aarch64.recipe.json"
DOCKERFILE = "test/AArch64/Recipes/example-aarch64.Dockerfile"
TEST = "test/AArch64/example.test"


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        for name in ("derive-release-artifact.py", "select-changed-release-recipes.py"):
            shutil.copy2(REPO_ROOT / "scripts" / name, self.root / "scripts" / name)
        (self.root / DOCKERFILE).parent.mkdir(parents=True)
        (self.root / DOCKERFILE).write_text("FROM scratch AS artifact\n", encoding="utf-8")
        (self.root / TEST).write_text("CHECK-NOT: BOLT-ERROR\n", encoding="utf-8")
        self.write_manifest(DOCKERFILE)
        self.git("init", "-q")
        self.git("add", ".")
        self.commit("initial")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            check=True,
            text=True,
            capture_output=True,
        )

    def commit(self, message):
        subprocess.run(
            [
                "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "-q", "-m", message,
            ],
            cwd=self.root,
            check=True,
        )

    def write_manifest(self, dockerfile):
        manifest = {
            "name": "example",
            "platform": "linux/arm64",
            "version": "1.0",
            "target_triple": "aarch64-linux-gnu",
            "compiler": "clang",
            "compiler_version": "18",
            "compiler_options": ["-g"],
            "compiler_options_description": "g",
            "recipe": dockerfile,
            "source_url": "https://example.invalid/example.tar.gz",
            "source_sha256": "0" * 64,
            "binary_path": "bin/example",
            "test": TEST,
            "justification": "Selection test fixture.",
        }
        path = self.root / RECIPE
        path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")

    def select(self):
        head = self.git("rev-parse", "HEAD").stdout.strip()
        release_output = self.root / "release.txt"
        test_output = self.root / "test.txt"
        result = subprocess.run(
            [
                sys.executable,
                str(self.root / "scripts/select-changed-release-recipes.py"),
                "--base", self.base,
                "--head", head,
                "--release-output", str(release_output),
                "--test-output", str(test_output),
            ],
            cwd=self.root,
            check=True,
            text=True,
            capture_output=True,
        )
        return (
            release_output.read_text(encoding="utf-8").splitlines(),
            test_output.read_text(encoding="utf-8").splitlines(),
            result.stdout,
        )

    def test_modified_dockerfile_builds_and_tests(self):
        (self.root / DOCKERFILE).write_text(
            "FROM scratch AS artifact\n# changed\n", encoding="utf-8"
        )
        self.git("add", DOCKERFILE)
        self.commit("change recipe")
        releases, tests, _ = self.select()
        self.assertEqual(releases, [RECIPE])
        self.assertEqual(tests, [RECIPE])

    def test_test_only_change_does_not_build(self):
        (self.root / TEST).write_text("CHECK: changed\n", encoding="utf-8")
        self.git("add", TEST)
        self.commit("change test")
        releases, tests, _ = self.select()
        self.assertEqual(releases, [])
        self.assertEqual(tests, [RECIPE])

    def test_renamed_dockerfile_builds_and_tests(self):
        renamed = "test/AArch64/Recipes/example-renamed-aarch64.Dockerfile"
        self.git("mv", DOCKERFILE, renamed)
        self.write_manifest(renamed)
        self.git("add", RECIPE)
        self.commit("rename recipe")
        releases, tests, _ = self.select()
        self.assertEqual(releases, [RECIPE])
        self.assertEqual(tests, [RECIPE])


if __name__ == "__main__":
    unittest.main(verbosity=2)
