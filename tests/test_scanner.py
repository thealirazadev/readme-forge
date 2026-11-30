from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

import pytest

from readme_forge.scanner import (
    MAX_FILE_SIZE,
    FileTooLargeError,
    GitignoreRules,
    read_text_bounded,
    scan_repo,
)


def test_python_repo_files_collected(fixtures_dir: Path) -> None:
    result = scan_repo(fixtures_dir / "python_repo")
    relative_paths = {f.relative_path for f in result.files}
    assert "pyproject.toml" in relative_paths
    assert "src/samplepy/main.py" in relative_paths
    assert "pyproject.toml" in result.manifest_contents


def test_gitignore_excludes_matched_paths(fixtures_dir: Path) -> None:
    result = scan_repo(fixtures_dir / "mixed_repo")
    relative_paths = {f.relative_path for f in result.files}
    assert "ignored_dir/should_not_appear.py" not in relative_paths
    assert "app.py" in relative_paths
    assert "app.js" in relative_paths


def test_secret_file_skipped_and_noted(fixtures_dir: Path) -> None:
    result = scan_repo(fixtures_dir / "mixed_repo")
    relative_paths = {f.relative_path for f in result.files}
    assert "credentials" not in relative_paths
    assert any("credentials" in note for note in result.notes)


def test_large_file_skipped_and_noted(tmp_path: Path) -> None:
    big_file = tmp_path / "big.bin"
    big_file.write_bytes(b"0" * (MAX_FILE_SIZE + 1))
    result = scan_repo(tmp_path)
    relative_paths = {f.relative_path for f in result.files}
    assert "big.bin" not in relative_paths
    assert any("large file" in note for note in result.notes)


def test_unreadable_file_skipped_and_noted(tmp_path: Path) -> None:
    (tmp_path / "readable.py").write_text("x = 1\n")
    real_stat = Path.stat

    def flaky_stat(self: Path, *args: object, **kwargs: object):
        if self.name == "readable.py":
            raise OSError("permission denied")
        return real_stat(self, *args, **kwargs)

    with mock.patch("pathlib.Path.stat", flaky_stat):
        result = scan_repo(tmp_path)
    assert result.files == []
    assert any("unreadable file" in note for note in result.notes)


def test_empty_directory_yields_no_files(tmp_path: Path) -> None:
    result = scan_repo(tmp_path)
    assert result.files == []
    assert result.manifest_contents == {}


needs_symlinks = pytest.mark.skipif(
    not hasattr(os, "symlink") or sys.platform == "win32", reason="requires POSIX symlinks"
)


@needs_symlinks
def test_symlink_outside_repo_is_skipped_and_never_read(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.json").write_text('{"name": "leaked-secret"}')
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").symlink_to(outside / "private.json")

    result = scan_repo(repo)

    assert result.files == []
    assert result.manifest_contents == {}
    assert any("outside the repository" in note for note in result.notes)


@needs_symlinks
def test_symlink_inside_repo_is_followed(tmp_path: Path) -> None:
    (tmp_path / "real.json").write_text('{"name": "inside"}')
    (tmp_path / "package.json").symlink_to(tmp_path / "real.json")

    result = scan_repo(tmp_path)

    assert result.manifest_contents["package.json"] == '{"name": "inside"}'


@needs_symlinks
def test_symlink_to_secret_inside_repo_is_skipped(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("TOKEN=abc\n")
    (tmp_path / "Gemfile").symlink_to(tmp_path / ".env")

    result = scan_repo(tmp_path)

    assert "Gemfile" not in result.manifest_contents
    assert any("secret file: Gemfile" in note for note in result.notes)


@needs_symlinks
def test_broken_symlink_is_skipped_and_noted(tmp_path: Path) -> None:
    (tmp_path / "package.json").symlink_to(tmp_path / "missing.json")

    result = scan_repo(tmp_path)

    assert result.files == []
    assert any("broken symlink" in note for note in result.notes)


@needs_symlinks
def test_manifest_symlinked_to_device_is_skipped(tmp_path: Path) -> None:
    # /dev/zero reports size 0 but never ends; reading it would exhaust memory.
    (tmp_path / "package.json").symlink_to("/dev/zero")
    (tmp_path / "app.py").write_text("x = 1\n")

    result = scan_repo(tmp_path)

    assert [f.relative_path for f in result.files] == ["app.py"]
    assert any("package.json" in note for note in result.notes)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires FIFOs")
def test_fifo_manifest_is_skipped_without_blocking(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "package.json")

    result = scan_repo(tmp_path)

    assert result.files == []
    assert any("non-regular file: package.json" in note for note in result.notes)


def test_read_text_bounded_rejects_file_over_limit(tmp_path: Path) -> None:
    target = tmp_path / "package.json"
    target.write_bytes(b"x" * 11)
    assert read_text_bounded(target, limit=11) == "x" * 11
    with pytest.raises(FileTooLargeError):
        read_text_bounded(target, limit=10)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires FIFOs")
def test_read_text_bounded_rejects_fifo(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(OSError, match="not a regular file"):
        read_text_bounded(fifo)


def test_manifest_that_grows_past_cap_is_noted(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{}")
    with mock.patch(
        "readme_forge.scanner.read_text_bounded", side_effect=FileTooLargeError("grew")
    ):
        result = scan_repo(tmp_path)
    assert "package.json" not in result.manifest_contents
    assert any("grew past the size cap" in note for note in result.notes)


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_nested_gitignore_applies_relative_to_its_directory(tmp_path: Path) -> None:
    _write(tmp_path / "web" / ".gitignore", "out/\n*.gen.js\n")
    _write(tmp_path / "web" / "out" / "bundle.js")
    _write(tmp_path / "web" / "src" / "api.gen.js")
    _write(tmp_path / "web" / "src" / "app.js")
    _write(tmp_path / "out" / "keep.js")  # sibling of web/, not covered by web/.gitignore
    _write(tmp_path / "api.gen.js")

    paths = {f.relative_path for f in scan_repo(tmp_path).files}

    assert "web/out/bundle.js" not in paths
    assert "web/src/api.gen.js" not in paths
    assert {"web/src/app.js", "out/keep.js", "api.gen.js"} <= paths


def test_nested_gitignore_negation_overrides_root(tmp_path: Path) -> None:
    _write(tmp_path / ".gitignore", "*.log\n")
    _write(tmp_path / "logs" / ".gitignore", "!keep.log\n")
    _write(tmp_path / "logs" / "keep.log")
    _write(tmp_path / "logs" / "drop.log")
    _write(tmp_path / "root.log")

    paths = {f.relative_path for f in scan_repo(tmp_path).files}

    assert "logs/keep.log" in paths
    assert "logs/drop.log" not in paths
    assert "root.log" not in paths


def test_anchored_pattern_in_nested_gitignore(tmp_path: Path) -> None:
    _write(tmp_path / "pkg" / ".gitignore", "/generated.py\n")
    _write(tmp_path / "pkg" / "generated.py")
    _write(tmp_path / "pkg" / "sub" / "generated.py")

    paths = {f.relative_path for f in scan_repo(tmp_path).files}

    assert "pkg/generated.py" not in paths
    assert "pkg/sub/generated.py" in paths


def test_gitignore_rules_ignore_nothing_without_files() -> None:
    assert GitignoreRules().is_ignored("anything/at/all.py") is False
