"""Recognize common open-source licenses from the text of a license file.

The summary otherwise only says that a file named LICENSE exists, which leaves the model to
guess the license (usually "MIT") when it drafts the license section and badge.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

# Phrases that identify a license text, most specific first. The MPL and EPL texts name GNU
# licenses as compatible "Secondary Licenses" in their opening definitions, so they come
# before the GNU family; the LGPL and AGPL texts mention the GPL, and BSD-3-Clause contains
# the BSD-2-Clause wording. All must appear, compared case-insensitively with whitespace
# collapsed.
_LICENSE_SIGNATURES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("MPL-2.0", ("mozilla public license", "2.0")),
    ("EPL-2.0", ("eclipse public license", "2.0")),
    ("AGPL-3.0", ("gnu affero general public license", "version 3")),
    ("LGPL-3.0", ("gnu lesser general public license", "version 3")),
    ("LGPL-2.1", ("gnu lesser general public license", "version 2.1")),
    ("LGPL-2.0", ("gnu library general public license", "version 2")),
    ("GPL-3.0", ("gnu general public license", "version 3")),
    ("GPL-2.0", ("gnu general public license", "version 2")),
    ("Apache-2.0", ("apache license", "version 2.0")),
    ("BSL-1.0", ("boost software license",)),
    ("Unlicense", ("this is free and unencumbered software released into the public domain",)),
    ("CC0-1.0", ("cc0 1.0 universal",)),
    (
        "ISC",
        ("permission to use, copy, modify, and/or distribute this software for any purpose",),
    ),
    ("MIT", ("permission is hereby granted, free of charge", "without restriction")),
    ("BSD-3-Clause", ("redistribution and use in source and binary forms", "neither the name")),
    ("BSD-3-Clause", ("redistribution and use in source and binary forms", "the names of")),
    ("BSD-2-Clause", ("redistribution and use in source and binary forms",)),
)

# A license's identifying wording is in its first few kilobytes.
LICENSE_SCAN_CHARS = 4000


def identify_license(text: str) -> str | None:
    """Return the SPDX identifier of a common license text, or None if it is not recognized."""
    normalized = " ".join(text[:LICENSE_SCAN_CHARS].split()).lower()
    for spdx_id, phrases in _LICENSE_SIGNATURES:
        if all(phrase in normalized for phrase in phrases):
            return spdx_id
    return None


def identify_license_file(path: Path) -> str | None:
    """Identify the license of a license file from the start of its text.

    The file is opened without following symlinks and without blocking, must be a regular
    file, and only its first few kilobytes are read, so a link to a file outside the
    repository or to a device is never read.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, LICENSE_SCAN_CHARS * 4)
    except OSError:
        return None
    finally:
        os.close(fd)
    return identify_license(data.decode("utf-8", errors="replace"))
