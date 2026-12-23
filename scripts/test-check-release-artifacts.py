#!/usr/bin/env python3

import importlib.util
from pathlib import Path
import subprocess
import tempfile
from typing import Dict, List


REPO_ROOT = Path(__file__).resolve().parent.parent
CHECK_PATH = REPO_ROOT / "scripts" / "check-release-artifacts.py"
RECIPE = "test/AArch64/Recipes/good-aarch64.recipe.json"
RELEASE_TAG = "binary/good-1.0_aarch64-linux-gnu_clang-18_g-emit-relocs"


def load_check_module():
    spec = importlib.util.spec_from_file_location("check_release_artifacts", CHECK_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load check module: {CHECK_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeDeriveModule:
    @staticmethod
    def load_manifest(path: Path) -> Dict[str, object]:
        return {}

    @staticmethod
    def derive_release_data(manifest: Dict[str, object], recipe_path: Path, artifact_root: Path) -> Dict[str, object]:
        return {
            "release_tag": RELEASE_TAG,
            "archive_filename": "good.tar.zst",
            "checksum_filename": "SHA256SUMS",
            "metadata_filename": "artifact.json",
        }


class FakeAuditModule:
    def __init__(self, error=None):
        self.error = error
        self.calls: List[str] = []

    def audit_recipe(self, repo_root: Path, recipe_path: Path, artifact_root: Path) -> None:
        self.calls.append(recipe_path.relative_to(repo_root).as_posix())
        if self.error is not None:
            raise self.error


class GhMock:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.calls = 0

    def __call__(self, command, check=False, text=True, capture_output=True):
        self.calls += 1
        return subprocess.CompletedProcess(
            command,
            self.returncode,
            stdout=self.stdout,
            stderr=self.stderr,
        )


def with_repo(callback):
    with tempfile.TemporaryDirectory() as temp_dir:
        repo_root = Path(temp_dir)
        recipe_path = repo_root / RECIPE
        recipe_path.parent.mkdir(parents=True)
        recipe_path.write_text("{}\n", encoding="utf-8")
        callback(repo_root)


def complete_release_json(extra: str = "") -> str:
    assets = [
        {"name": "good.tar.zst"},
        {"name": "SHA256SUMS"},
        {"name": "artifact.json"},
    ]
    return (
        '{"isDraft": false, "isPrerelease": false, "assets": '
        + repr(assets).replace("'", '"')
        + extra
        + "}"
    )


def run_check(check, repo_root: Path, audit, selected=None, allow=True):
    return check.check_recipe(
        audit,
        FakeDeriveModule,
        repo_root,
        repo_root / "artifacts",
        RECIPE,
        set(selected or []),
        "owner/repo",
        allow,
    )


def test_selected_for_build_skips_release_lookup() -> None:
    def case(repo_root: Path) -> None:
        check = load_check_module()
        original_run = check.subprocess.run
        gh = GhMock(1, stderr="release not found")
        check.subprocess.run = gh
        try:
            status, message = check.check_recipe(
                FakeAuditModule(),
                FakeDeriveModule,
                repo_root,
                repo_root / "artifacts",
                RECIPE,
                {RECIPE},
                "owner/repo",
                True,
            )
        finally:
            check.subprocess.run = original_run
        assert status == "satisfied"
        assert "will be built" in message
        assert gh.calls == 0

    with_repo(case)


def test_existing_release_is_available() -> None:
    def case(repo_root: Path) -> None:
        check = load_check_module()
        original_run = check.subprocess.run
        check.subprocess.run = GhMock(0, stdout=complete_release_json())
        try:
            status, message = run_check(check, repo_root, FakeAuditModule())
        finally:
            check.subprocess.run = original_run
        assert status == "available"
        assert "published with expected assets" in message

    with_repo(case)


def test_missing_release_adds_buildable_recipe() -> None:
    def case(repo_root: Path) -> None:
        check = load_check_module()
        original_run = check.subprocess.run
        audit = FakeAuditModule()
        check.subprocess.run = GhMock(1, stderr="release not found")
        try:
            status, message = run_check(check, repo_root, audit)
        finally:
            check.subprocess.run = original_run
        assert status == "build"
        assert "will be built" in message
        assert audit.calls == [RECIPE]

    with_repo(case)


def test_missing_release_fails_when_recipe_is_not_buildable() -> None:
    def case(repo_root: Path) -> None:
        check = load_check_module()
        original_run = check.subprocess.run
        check.subprocess.run = GhMock(1, stderr="release not found")
        try:
            try:
                run_check(check, repo_root, FakeAuditModule(ValueError("bad recipe")))
            except ValueError as error:
                assert "recipe is not buildable" in str(error)
                assert "bad recipe" in str(error)
            else:
                raise AssertionError("expected missing unbuildable release to fail")
        finally:
            check.subprocess.run = original_run

    with_repo(case)


def test_draft_release_adds_buildable_recipe() -> None:
    def case(repo_root: Path) -> None:
        check = load_check_module()
        original_run = check.subprocess.run
        audit = FakeAuditModule()
        check.subprocess.run = GhMock(
            0,
            stdout='{"isDraft": true, "isPrerelease": false, "assets": []}',
        )
        try:
            status, message = run_check(check, repo_root, audit)
        finally:
            check.subprocess.run = original_run
        assert status == "build"
        assert "draft" in message
        assert audit.calls == [RECIPE]

    with_repo(case)


def test_prerelease_fails() -> None:
    def case(repo_root: Path) -> None:
        check = load_check_module()
        original_run = check.subprocess.run
        check.subprocess.run = GhMock(
            0,
            stdout='{"isDraft": false, "isPrerelease": true, "assets": []}',
        )
        try:
            try:
                run_check(check, repo_root, FakeAuditModule())
            except ValueError as error:
                assert "prerelease" in str(error)
            else:
                raise AssertionError("expected prerelease to fail")
        finally:
            check.subprocess.run = original_run

    with_repo(case)


def test_missing_assets_fail() -> None:
    def case(repo_root: Path) -> None:
        check = load_check_module()
        original_run = check.subprocess.run
        check.subprocess.run = GhMock(
            0,
            stdout='{"isDraft": false, "isPrerelease": false, "assets": [{"name": "artifact.json"}]}',
        )
        try:
            try:
                run_check(check, repo_root, FakeAuditModule())
            except FileNotFoundError as error:
                assert "missing expected asset" in str(error)
                assert "good.tar.zst" in str(error)
            else:
                raise AssertionError("expected missing assets to fail")
        finally:
            check.subprocess.run = original_run

    with_repo(case)


def main() -> int:
    tests = [
        test_selected_for_build_skips_release_lookup,
        test_existing_release_is_available,
        test_missing_release_adds_buildable_recipe,
        test_missing_release_fails_when_recipe_is_not_buildable,
        test_draft_release_adds_buildable_recipe,
        test_prerelease_fails,
        test_missing_assets_fail,
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
