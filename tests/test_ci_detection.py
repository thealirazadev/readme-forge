"""CI detection: only workflows a hosted CI service would run, and only committed ones in git."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from readme_forge import summary as summary_module
from readme_forge.detect import detect_languages, parse_manifests
from readme_forge.scanner import scan_repo
from readme_forge.summary import build_summary

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _has_ci(root: Path) -> bool:
    result = scan_repo(root)
    languages = detect_languages(result.files)
    manifests = parse_manifests(result.manifest_contents, result.notes)
    return build_summary(root, result.files, languages, manifests, result.notes).has_ci


def _write(path: Path, text: str = "on: push\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _git(root: Path, *args: str) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.com",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.com",
    )
    subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)


def _git_repo(root: Path) -> Path:
    _write(root / "app.py", "print('hi')\n")
    _git(root, "init", "-q")
    return root


# Outside a git work tree the scanned files decide.


def test_workflow_file_counts(tmp_path: Path) -> None:
    _write(tmp_path / ".github" / "workflows" / "ci.yaml")
    assert _has_ci(tmp_path) is True


def test_empty_workflows_directory_is_not_ci(tmp_path: Path) -> None:
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    _write(tmp_path / "app.py", "print('hi')\n")
    assert _has_ci(tmp_path) is False


def test_non_workflow_files_in_workflows_directory_are_not_ci(tmp_path: Path) -> None:
    _write(tmp_path / ".github" / "workflows" / "README.md", "# notes\n")
    _write(tmp_path / ".github" / "workflows" / "shared" / "setup.yml")
    assert _has_ci(tmp_path) is False


def test_gitignored_workflows_are_not_ci(tmp_path: Path) -> None:
    _write(tmp_path / ".gitignore", ".github/\n")
    _write(tmp_path / ".github" / "workflows" / "local.yml")
    _write(tmp_path / "app.py", "print('hi')\n")
    assert _has_ci(tmp_path) is False


def test_other_providers_still_count(tmp_path: Path) -> None:
    _write(tmp_path / ".gitlab-ci.yml", "test:\n  script: pytest\n")
    assert _has_ci(tmp_path) is True


def test_falls_back_to_scanned_files_when_git_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    _write(tmp_path / ".github" / "workflows" / "ci.yml")

    def missing_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(summary_module.subprocess, "run", missing_git)
    assert _has_ci(tmp_path) is True


def test_falls_back_to_scanned_files_when_git_fails(tmp_path: Path) -> None:
    # A .git that is not a repository makes git exit non-zero.
    (tmp_path / ".git").mkdir()
    _write(tmp_path / ".github" / "workflows" / "ci.yml")
    assert _has_ci(tmp_path) is True


# Inside a git work tree only tracked files count.


@requires_git
def test_untracked_workflow_is_not_ci(tmp_path: Path) -> None:
    root = _git_repo(tmp_path)
    _git(root, "add", "app.py")
    _write(root / ".github" / "workflows" / "draft.yml")
    assert _has_ci(root) is False


@requires_git
def test_tracked_workflow_is_ci(tmp_path: Path) -> None:
    root = _git_repo(tmp_path)
    _write(root / ".github" / "workflows" / "ci.yml")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    assert _has_ci(root) is True


@requires_git
def test_force_added_workflow_counts_even_when_gitignored(tmp_path: Path) -> None:
    root = _git_repo(tmp_path)
    _write(root / ".gitignore", ".github/\n")
    _write(root / ".github" / "workflows" / "ci.yml")
    _git(root, "add", "-A")
    _git(root, "add", "-f", ".github/workflows/ci.yml")
    assert _has_ci(root) is True


@requires_git
def test_workflow_deleted_from_index_is_not_ci(tmp_path: Path) -> None:
    root = _git_repo(tmp_path)
    _write(root / ".github" / "workflows" / "ci.yml")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    _git(root, "rm", "-q", "--cached", ".github/workflows/ci.yml")
    assert _has_ci(root) is False


@requires_git
def test_subdirectory_of_a_repository_uses_its_own_files(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    project = tmp_path / "vendored"
    _write(project / ".github" / "workflows" / "ci.yml")
    # Untracked in the enclosing repository, but the scanned project does define CI.
    assert _has_ci(project) is True


@requires_git
def test_repository_fsmonitor_hook_is_not_run(tmp_path: Path) -> None:
    root = _git_repo(tmp_path)
    marker = tmp_path.parent / f"{tmp_path.name}-fsmonitor-ran"
    hook = root / "hook.sh"
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    hook.chmod(0o755)
    _git(root, "config", "core.fsmonitor", str(hook))
    _write(root / ".github" / "workflows" / "ci.yml")
    _git(root, "-c", "core.fsmonitor=false", "add", "-A")

    assert _has_ci(root) is True
    assert not marker.exists()
