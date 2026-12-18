#!/usr/bin/env python3

from pathlib import Path
import re
import unittest


UPLOAD = "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a"
DOWNLOAD = "actions/download-artifact@3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c"


class ReleaseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent.parent / ".github/workflows"
        cls.workflows = [root / "release-artifact.yml", root / "post-merge-release-checks.yml"]

    def test_artifact_actions_are_sha_pinned(self):
        for path in self.workflows:
            text = path.read_text(encoding="utf-8")
            self.assertIn(UPLOAD, text)
            self.assertIn(DOWNLOAD, text)
            for action in re.findall(r"actions/(?:upload|download)-artifact@([^\s]+)", text):
                self.assertRegex(action, r"^[0-9a-f]{40}$")

    def test_publication_boundary_is_present(self):
        for path in self.workflows:
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count("contents: write"), 1)
            self.assertNotIn("github.repository ==", text)
            self.assertIn('--repository "${{ github.repository }}"', text)
            self.assertIn("github.ref == 'refs/heads/main'", text)
            self.assertIn("group: bolt-test-suite-release-publication", text)
            self.assertIn("cancel-in-progress: false", text)

    def test_handoff_id_and_digest_are_verified(self):
        for path in self.workflows:
            text = path.read_text(encoding="utf-8")
            self.assertIn("artifact-ids:", text)
            self.assertIn("artifact-digest", text)
            self.assertIn("--expected-digest", text)
            self.assertIn("digest-mismatch: error", text)
            self.assertIn("archive: false", text)

    def test_post_merge_candidates_are_tested_before_publication(self):
        path = self.workflows[1]
        text = path.read_text(encoding="utf-8")
        self.assertIn(
            "needs: [select-recipes, build-releases, run-lit-tests]",
            text,
        )
        self.assertIn("needs.run-lit-tests.result == 'success'", text)
        self.assertIn("--release-root \"$RELEASE_ROOT\"", text)
        self.assertIn("verified-candidate-handoff", text)
        self.assertIn("published-recipes.txt", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
