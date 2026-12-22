"""Tests for recognizing license texts and reading the license file safely."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from readme_forge.detect import detect_languages, parse_manifests
from readme_forge.licenses import identify_license, identify_license_file
from readme_forge.scanner import scan_repo
from readme_forge.summary import build_summary

MIT = """MIT License

Copyright (c) 2026 Someone

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
"""

APACHE = """
                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/
"""

GPL3 = """                    GNU GENERAL PUBLIC LICENSE
                       Version 3, 29 June 2007
"""

LGPL3 = """                   GNU LESSER GENERAL PUBLIC LICENSE
                       Version 3, 29 June 2007
  This version of the GNU Lesser General Public License incorporates
the terms and conditions of version 3 of the GNU General Public License
"""

AGPL3 = """                    GNU AFFERO GENERAL PUBLIC LICENSE
                       Version 3, 19 November 2007
"""

BSD_PREFIX = """Copyright (c) 2026, Someone
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:
1. Redistributions of source code must retain the above copyright notice.
2. Redistributions in binary form must reproduce the above copyright notice.
"""

BSD3 = BSD_PREFIX + "3. Neither the name of the copyright holder nor the names of its\n"

ISC = """ISC License
Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.
"""

UNLICENSE = "This is free and unencumbered software released into the public domain.\n"

# The MPL and EPL texts name GNU licenses in their opening definitions; read naively, they
# matched the AGPL and GPL signatures first.
MPL2 = """Mozilla Public License Version 2.0
==================================
1.12. "Secondary License"
    means either the GNU General Public License, Version 2.0, the GNU Lesser
    General Public License, Version 2.1, the GNU Affero General Public
    License, Version 3.0, or any later versions of those licenses.
"""

EPL2 = """Eclipse Public License - v 2.0
THE ACCOMPANYING PROGRAM IS PROVIDED UNDER THE TERMS OF THIS ECLIPSE PUBLIC LICENSE
"Secondary License" means either the GNU General Public License, Version 2.0, or any later
versions of that license.
"""

LGPL2 = """                  GNU LIBRARY GENERAL PUBLIC LICENSE
                       Version 2, June 1991
  This license, the Library General Public License, applies to some specially designated
Free Software Foundation software. Most GNU software uses the GNU General Public License.
"""


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (MIT, "MIT"),
        (APACHE, "Apache-2.0"),
        (GPL3, "GPL-3.0"),
        (LGPL3, "LGPL-3.0"),
        (AGPL3, "AGPL-3.0"),
        (BSD3, "BSD-3-Clause"),
        (BSD_PREFIX, "BSD-2-Clause"),
        (ISC, "ISC"),
        (UNLICENSE, "Unlicense"),
        ("Mozilla Public License Version 2.0\n==================================\n", "MPL-2.0"),
        (MPL2, "MPL-2.0"),
        (EPL2, "EPL-2.0"),
        (LGPL2, "LGPL-2.0"),
        ("All rights reserved. Proprietary and confidential.\n", None),
        ("", None),
    ],
)
def test_identify_license(text: str, expected: str | None) -> None:
    assert identify_license(text) == expected


def test_identify_license_ignores_line_wrapping_and_case() -> None:
    text = "PERMISSION IS HEREBY\n   granted,   free of\tcharge ... without\nrestriction"
    assert identify_license(text) == "MIT"


def test_identify_license_file(tmp_path: Path) -> None:
    (tmp_path / "LICENSE").write_text(MIT)
    assert identify_license_file(tmp_path / "LICENSE") == "MIT"
    assert identify_license_file(tmp_path / "missing") is None
    assert identify_license_file(tmp_path) is None  # a directory is not read


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symlinks unavailable")
def test_identify_license_file_does_not_follow_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text(MIT)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "LICENSE").symlink_to(outside)
    assert identify_license_file(repo / "LICENSE") is None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs unavailable")
def test_identify_license_file_does_not_block_on_a_fifo(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "LICENSE")
    assert identify_license_file(tmp_path / "LICENSE") is None


def _summarize(root: Path):
    result = scan_repo(root)
    languages = detect_languages(result.files)
    manifests = parse_manifests(result.manifest_contents, result.notes)
    return build_summary(root, result.files, languages, manifests, result.notes)


def test_summary_identifies_the_license_file(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / "COPYING").write_text(GPL3, encoding="utf-8")
    summary = _summarize(tmp_path)
    assert summary.license_hint == "COPYING"
    assert summary.license == "GPL-3.0"
    assert '"license": "GPL-3.0"' in summary.to_json()


def test_summary_license_is_none_for_unrecognized_text(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / "LICENSE").write_text("All rights reserved.\n")
    summary = _summarize(tmp_path)
    assert summary.license_hint == "LICENSE"
    assert summary.license is None


def test_summary_license_is_none_without_a_license_file(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    assert _summarize(tmp_path).license is None
