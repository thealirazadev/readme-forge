"""Tests for writing the README: atomic replacement and refusing to follow symlinks."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from unittest import mock

import pytest

from readme_forge.errors import WriteError
from readme_forge.writer import write_readme

needs_posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks and modes")


def test_write_creates_file_and_missing_parents(tmp_path: Path) -> None:
    target = tmp_path / "docs" / "guide" / "README.md"
    write_readme(target, "# New\n")
    assert target.read_text(encoding="utf-8") == "# New\n"


def test_write_replaces_existing_file_and_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "README.md"
    target.write_text("old\n")
    write_readme(target, "# New\n")
    assert target.read_text() == "# New\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["README.md"]


def test_failed_write_keeps_previous_readme_intact(tmp_path: Path) -> None:
    target = tmp_path / "README.md"
    target.write_text("previous content\n")

    with mock.patch("readme_forge.writer.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            write_readme(target, "# New\n")

    assert target.read_text() == "previous content\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["README.md"]


def test_interrupted_write_removes_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "README.md"
    with mock.patch("readme_forge.writer.os.fsync", side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            write_readme(target, "# New\n")
    assert list(tmp_path.iterdir()) == []


@needs_posix
def test_existing_file_keeps_its_permissions(tmp_path: Path) -> None:
    target = tmp_path / "README.md"
    target.write_text("old\n")
    target.chmod(0o640)
    write_readme(target, "# New\n")
    assert stat.S_IMODE(target.stat().st_mode) == 0o640


@needs_posix
def test_new_file_gets_umask_permissions_not_tempfile_0600(tmp_path: Path) -> None:
    old_mask = os.umask(0o022)
    try:
        write_readme(tmp_path / "README.md", "# New\n")
    finally:
        os.umask(old_mask)
    assert stat.S_IMODE((tmp_path / "README.md").stat().st_mode) == 0o644


@needs_posix
def test_symlink_to_file_outside_repo_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "home" / ".bashrc"
    outside.parent.mkdir()
    outside.write_text("export PATH=...\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").symlink_to(outside)

    with pytest.raises(WriteError, match="symlink"):
        write_readme(repo / "README.md", "# New\n")

    assert outside.read_text() == "export PATH=...\n"
    assert (repo / "README.md").is_symlink()


@needs_posix
def test_dangling_symlink_is_refused_and_target_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "ssh" / "authorized_keys"
    (tmp_path / "README.md").symlink_to(missing)

    with pytest.raises(WriteError):
        write_readme(tmp_path / "README.md", "# New\n")
    assert not missing.exists()


def test_writing_to_a_directory_fails_without_leftovers(tmp_path: Path) -> None:
    (tmp_path / "README.md").mkdir()
    with pytest.raises(OSError):
        write_readme(tmp_path / "README.md", "# New\n")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["README.md"]
