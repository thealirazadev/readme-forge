"""Directory walk with .gitignore-aware ignoring and secret/large-file skipping."""

from __future__ import annotations

import fnmatch
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

import pathspec

# Files above this size are never read; this also covers large binaries.
MAX_FILE_SIZE = 500_000

BUILTIN_IGNORE_DIRS = {
    ".git",
    "node_modules",
    "venv",
    ".venv",
    "env",
    "ENV",
    "dist",
    "build",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".tox",
    ".idea",
    ".vscode",
}

SECRET_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa",
    "*.p12",
    "credentials",
    "secrets.*",
)

RECOGNIZED_MANIFESTS = {
    "package.json",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "composer.json",
    "pubspec.yaml",
    "go.mod",
    "Cargo.toml",
    "Gemfile",
    "build.gradle",
    "pom.xml",
}


@dataclass
class ScannedFile:
    relative_path: str
    extension: str
    size: int


@dataclass
class ScanResult:
    root: Path
    files: list[ScannedFile] = field(default_factory=list)
    manifest_contents: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _is_secret(filename: str) -> bool:
    return any(fnmatch.fnmatch(filename, pattern) for pattern in SECRET_PATTERNS)


class FileTooLargeError(OSError):
    """A file exceeded MAX_FILE_SIZE while it was being read (it grew after the stat)."""


def read_text_bounded(path: Path, limit: int = MAX_FILE_SIZE) -> str:
    """Read a regular file as UTF-8 text, refusing anything that is not a regular file.

    The stat taken during the walk can be stale, and a path can point at a FIFO or a device
    such as /dev/zero. Opening non-blocking and checking the open descriptor means a FIFO
    never blocks the scan and a device never streams unbounded data into memory, and reading
    at most ``limit + 1`` bytes caps memory even if the file grows between stat and read.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(f"not a regular file: {path}")
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise FileTooLargeError(f"file larger than {limit} bytes: {path}")
    return data.decode("utf-8", errors="replace")


def _load_gitignore_spec(directory: Path) -> pathspec.PathSpec | None:
    try:
        lines = read_text_bounded(directory / ".gitignore").splitlines()
    except OSError:  # missing, unreadable, oversized, or not a regular file
        return None
    return pathspec.PathSpec.from_lines("gitignore", lines)


class GitignoreRules:
    """Patterns from every ``.gitignore`` in the tree, applied the way git applies them.

    Each file's patterns are relative to the directory that holds it, and a deeper file
    overrides a shallower one, so ``!keep.log`` in a subdirectory re-includes a path that the
    root ignored, and ``dist/`` in ``web/.gitignore`` ignores ``web/dist`` but not ``dist``.
    """

    def __init__(self) -> None:
        self._specs: dict[str, pathspec.PathSpec] = {}

    def load(self, directory: Path, rel_dir: str) -> None:
        """Load ``directory/.gitignore`` (if any) as the rules for repo-relative rel_dir."""
        spec = _load_gitignore_spec(directory)
        if spec is not None:
            self._specs[rel_dir] = spec

    def is_ignored(self, rel_path: str, is_dir: bool = False) -> bool:
        """Return True if repo-relative rel_path (POSIX separators) is ignored."""
        parts = rel_path.split("/")
        decision: bool | None = None
        for depth in range(len(parts)):
            spec = self._specs.get("/".join(parts[:depth]))
            if spec is None:
                continue
            sub_path = "/".join(parts[depth:]) + ("/" if is_dir else "")
            include = spec.check_file(sub_path).include
            if include is not None:
                decision = include
        return bool(decision)


def _resolve_regular_file(
    full_path: Path, root_resolved: Path, rel_str: str, notes: list[str]
) -> os.stat_result | None:
    """Return the stat of the regular file behind full_path, or None (with a note) to skip it.

    Symlinks are followed only when their target stays inside the repository, so a link such
    as ``package.json -> ~/.aws/credentials`` can never pull a file from elsewhere on disk into
    the summary. FIFOs, sockets, and device files are skipped outright.
    """
    try:
        st = full_path.stat(follow_symlinks=False)
    except OSError:
        notes.append(f"skipped unreadable file: {rel_str}")
        return None

    if stat.S_ISLNK(st.st_mode):
        try:
            target = full_path.resolve(strict=True)
            st = target.stat()
        except (OSError, RuntimeError):
            notes.append(f"skipped broken symlink: {rel_str}")
            return None
        if not target.is_relative_to(root_resolved):
            notes.append(f"skipped symlink pointing outside the repository: {rel_str}")
            return None
        if _is_secret(target.name):
            notes.append(f"skipped secret file: {rel_str}")
            return None

    if not stat.S_ISREG(st.st_mode):
        notes.append(f"skipped non-regular file: {rel_str}")
        return None
    return st


def scan_repo(root: Path) -> ScanResult:
    """Walk root, applying ignore/secret/size rules, collecting file metadata.

    Only the contents of recognized manifest files are read; every other file
    body is skipped. Unreadable files, symlinks leaving the repository, and anything
    that is not a regular file are noted and skipped, never fatal.
    """
    result = ScanResult(root=root)
    root_resolved = root.resolve()
    rules = GitignoreRules()

    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        rel_dir_str = "" if str(rel_dir) == "." else rel_dir.as_posix()
        rules.load(Path(dirpath), rel_dir_str)

        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in BUILTIN_IGNORE_DIRS
            and not rules.is_ignored((rel_dir / d).as_posix(), is_dir=True)
        )

        for filename in sorted(filenames):
            rel_path = rel_dir / filename if rel_dir_str else Path(filename)
            rel_str = rel_path.as_posix()

            if rules.is_ignored(rel_str):
                continue

            if _is_secret(filename):
                result.notes.append(f"skipped secret file: {rel_str}")
                continue

            full_path = root / rel_path
            st = _resolve_regular_file(full_path, root_resolved, rel_str, result.notes)
            if st is None:
                continue
            size = st.st_size

            if size > MAX_FILE_SIZE:
                result.notes.append(f"skipped large file ({size} bytes): {rel_str}")
                continue

            result.files.append(
                ScannedFile(relative_path=rel_str, extension=full_path.suffix, size=size)
            )

            if filename in RECOGNIZED_MANIFESTS:
                try:
                    result.manifest_contents[rel_str] = read_text_bounded(full_path)
                except FileTooLargeError:
                    result.notes.append(f"skipped manifest that grew past the size cap: {rel_str}")
                except OSError:
                    result.notes.append(f"skipped unreadable manifest: {rel_str}")

    return result
