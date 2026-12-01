"""Write the README safely: never through a symlink, never as a half-written file."""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from pathlib import Path

from readme_forge.errors import WriteError


def _current_umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def write_readme(path: Path, text: str) -> None:
    """Write text to path atomically, creating missing parent directories.

    The draft goes to a temporary file in the same directory, is flushed to disk, and then
    renamed over the target, so an interrupted or failed write leaves the previous README
    intact instead of truncated. An existing file keeps its permission bits.

    A symlink at path is refused rather than followed, dangling or not: a cloned repository
    could ship ``README.md`` as a link to a file elsewhere on disk, and writing through it would
    overwrite that file, or create it if it did not exist yet.
    """
    if path.is_symlink():
        raise WriteError(
            f"{path} is a symlink; refusing to write through it "
            "(pass --output with the path of the real file)"
        )

    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)  # e.g. --output docs/README.md

    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = 0o666 & ~_current_umask()

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=directory)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise
