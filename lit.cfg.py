# -*- Python -*-

import os
import shlex
import subprocess
import tempfile

import lit.formats

from lit.llvm import llvm_config
from lit.llvm.subst import ToolSubst

# Configuration file for the 'lit' test runner.

# name: The name of this test suite.
config.name = 'bolt-test-suite'

# testFormat: The test format to use to interpret tests.
#
config.test_format = lit.formats.ShTest(False)

# suffixes: A list of file extensions to treat as test files.
config.suffixes = ['.test']

# test_source_root: The root path where tests are located.
config.test_source_root = os.path.join(config.bolt_test_suite_src_root, "test")

# test_exec_root: The root path where tests should be run.
config.test_exec_root = config.bolt_test_suite_obj_root

tools = [
    ToolSubst('FileCheck', unresolved='fatal'),
    ToolSubst('llvm-bolt', unresolved='fatal'),
]
llvm_config.add_tool_substitutions(tools, [config.llvm_tools_dir])

# Propagate path to symbolizer for ASan/MSan.
llvm_config.with_system_environment(
    ['ASAN_SYMBOLIZER_PATH', 'MSAN_SYMBOLIZER_PATH'])

config.substitutions.append(('%PYTHON3%', shlex.quote(config.python3_executable)))

release_prepare_helper = os.path.join(
    config.bolt_test_suite_src_root, 'scripts', 'prepare-release-artifact.py')
if not os.path.isfile(release_prepare_helper):
    lit_config.fatal(
        "missing release prepare helper: {}".format(release_prepare_helper))
config.substitutions.append(
    ('%release-prepare-helper%', shlex.quote(release_prepare_helper)))

release_artifacts_root = (
    lit_config.params.get('release_artifacts_root') or
    os.environ.get('BOLT_TEST_SUITE_RELEASE_ARTIFACTS_ROOT'))
release_artifacts_root_is_explicit = bool(release_artifacts_root)
if not release_artifacts_root:
    release_artifacts_root = os.path.join(
        tempfile.gettempdir(), 'bolt-test-suite-release-root')

release_download_helper = os.path.join(
    config.bolt_test_suite_src_root, 'scripts', 'download-release-artifacts.py')
if not os.path.isfile(release_download_helper):
    lit_config.fatal(
        "missing release download helper: {}".format(release_download_helper))

release_artifacts_recipes = (
    lit_config.params.get('release_artifacts_recipes') or
    os.environ.get('BOLT_TEST_SUITE_RELEASE_ARTIFACTS_RECIPES'))

release_artifacts_root = os.path.abspath(release_artifacts_root)
if not release_artifacts_root_is_explicit:
    download_command = [
        config.python3_executable,
        release_download_helper,
        '--release-root',
        release_artifacts_root,
        '--overwrite',
    ]
    release_artifacts_repo = (
        lit_config.params.get('release_artifacts_repo') or
        os.environ.get('BOLT_TEST_SUITE_RELEASE_ARTIFACTS_REPO') or
        os.environ.get('GITHUB_REPOSITORY'))
    if release_artifacts_repo:
        download_command.extend(['--repo', release_artifacts_repo])
    if release_artifacts_recipes:
        download_command.extend(shlex.split(release_artifacts_recipes))
    try:
        subprocess.run(download_command, check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        lit_config.fatal(
            "failed to download release artifacts into {}: {}".format(
                release_artifacts_root, error))

if not os.path.isdir(release_artifacts_root):
    lit_config.fatal(
        "release_artifacts_root does not exist: {}".format(
            release_artifacts_root))
config.available_features.add('release-artifacts')
config.substitutions.append(
    ('%release-artifacts-root%', shlex.quote(release_artifacts_root)))

config.targets = frozenset(config.targets_to_build.split())
