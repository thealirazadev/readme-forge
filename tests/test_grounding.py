"""Tests for checking a drafted README against the repository."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest import mock

import pytest
from click.testing import CliRunner

from readme_forge import api
from readme_forge.cli import main
from readme_forge.detect import Manifest
from readme_forge.grounding import (
    MAX_WARNINGS,
    Remote,
    check_draft,
    parse_remote_url,
    read_make_targets,
    read_origin_remote,
    split_code,
)
from readme_forge.summary import RepoSummary


def _summary(root_name: str = "widget", manifests: list[Manifest] | None = None) -> RepoSummary:
    return RepoSummary(root_name=root_name, file_count=1, manifests=manifests or [])


def _package_json(**scripts: str) -> Manifest:
    return Manifest(kind="package.json", path="package.json", scripts=dict(scripts))


def _set_origin(root: Path, url: str) -> None:
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text(
        '[core]\n\tbare = false\n[remote "upstream"]\n\turl = https://github.com/other/x.git\n'
        f'[remote "origin"]\n\turl = {url}\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n'
    )


def _check(markdown: str, root: Path, summary: RepoSummary | None = None) -> list[str]:
    return check_draft(markdown, summary or _summary(root.name), root, root / "README.md")


def test_split_code_separates_fences_and_inline_spans() -> None:
    code, prose = split_code("Run `npm test`.\n\n```sh\nmake build\n```\n\nSee [x](a.md).\n")
    assert code == ["npm test", "make build\n"]
    assert "npm test" not in prose and "make build" not in prose
    assert "[x](a.md)" in prose


def test_undeclared_npm_script_is_flagged(tmp_path: Path) -> None:
    summary = _summary(manifests=[_package_json(build="tsc", test="jest")])
    draft = "```sh\nnpm run build\nnpm run lint\nnpm test\npnpm run-script typecheck\n```\n"
    warnings = _check(draft, tmp_path, summary)
    assert warnings == [
        "`npm run lint`: no `lint` script in package.json",
        "`pnpm run-script typecheck`: no `typecheck` script in package.json",
    ]


def test_npm_command_without_package_json_is_flagged(tmp_path: Path) -> None:
    warnings = _check("Install with `npm start`.", tmp_path)
    assert warnings == ["`npm start`: the repository has no package.json"]


def test_npm_start_with_server_js_fallback_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "server.js").write_text("")
    summary = _summary(manifests=[_package_json(build="tsc")])
    assert _check("`npm start`", tmp_path, summary) == []


def test_commands_in_prose_are_not_checked(tmp_path: Path) -> None:
    assert _check("Make sure you run npm run lint first.\n", tmp_path) == []


def test_composer_script_is_checked(tmp_path: Path) -> None:
    composer = Manifest(kind="composer.json", path="composer.json", scripts={"test": "phpunit"})
    draft = "```\ncomposer run-script test\ncomposer run analyse\n```"
    warnings = _check(draft, tmp_path, _summary(manifests=[composer]))
    assert warnings == ["`composer run analyse`: no `analyse` script in composer.json"]


def test_make_targets_are_checked_against_the_makefile(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text(
        ".PHONY: test lint\ntest lint: deps\n\tpytest\nbuild::\n\tpython -m build\nVAR := 1\n"
    )
    draft = "```sh\n# make sure the venv is active\nmake test\nmake -j4 build docs V=1\n```\n"
    assert _check(draft, tmp_path) == ["`make docs`: no `docs` target in the Makefile"]


def test_a_target_is_read_from_its_own_line_only(tmp_path: Path) -> None:
    # The target name could run across newlines up to the next colon, so a directive line
    # such as "export FOO" became targets "export" and "FOO", and `make FOO` passed unchecked.
    (tmp_path / "Makefile").write_text("export FOO\nunexport BAR\nbuild: deps\n\tgo build\n")
    assert read_make_targets(tmp_path) == {"build"}


def test_make_targets_are_read_in_linear_time(tmp_path: Path) -> None:
    # Lines without a colon made every line start scan to the next colon, and a long run of
    # spaces backtracked quadratically: a repository Makefile of 20,000 such lines took minutes.
    lines = "".join(f"VARIABLE_{index}\n" for index in range(20_000))
    (tmp_path / "Makefile").write_text(lines + "x" + " " * 100_000 + "\nall: build\n")
    started = time.perf_counter()
    assert read_make_targets(tmp_path) == {"all"}
    assert time.perf_counter() - started < 2


def test_make_without_makefile_is_flagged(tmp_path: Path) -> None:
    assert _check("`make install`", tmp_path) == ["`make install`: the repository has no Makefile"]


def test_make_targets_unknown_when_makefile_includes_others(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("include common.mk\nlocal:\n\techo\n")
    assert read_make_targets(tmp_path) == {"*"}
    assert _check("`make anything`", tmp_path) == []


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symlinks unavailable")
def test_symlinked_makefile_is_not_read(tmp_path: Path) -> None:
    outside = tmp_path / "outside.mk"
    outside.write_text("secret-target:\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Makefile").symlink_to(outside)
    assert read_make_targets(repo) == {"*"}


def test_missing_relative_links_and_images_are_flagged(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "usage.md").write_text("")
    (tmp_path / "LICENSE").write_text("")
    draft = (
        "See [usage](docs/usage.md#flags), [license](./LICENSE) and [top](#install).\n"
        'Read [CONTRIBUTING](CONTRIBUTING.md) and ![shot](docs/screenshot.png "Screenshot").\n'
        '<img src="assets/logo.svg" width="80">\n\n'
        "[changelog]: CHANGELOG.md\n"
        "Escape: [x](../secrets.txt)\n"
    )
    assert _check(draft, tmp_path) == [
        "link `CONTRIBUTING.md`: no such file in the repository",
        "link `docs/screenshot.png`: no such file in the repository",
        "link `assets/logo.svg`: no such file in the repository",
        "link `CHANGELOG.md`: no such file in the repository",
        "link `../secrets.txt` points outside the repository",
    ]


def test_links_inside_code_are_not_checked(tmp_path: Path) -> None:
    assert _check("```md\n[x](missing.md)\n```\nAnd `[y](gone.md)`.", tmp_path) == []


def test_links_resolve_against_the_readme_directory(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("")
    (tmp_path / "pyproject.toml").write_text("")
    draft = "[guide](guide.md) [root](/pyproject.toml) [up](../pyproject.toml)"
    warnings = check_draft(draft, _summary(), tmp_path, tmp_path / "docs" / "README.md")
    assert warnings == []


def test_output_outside_the_repo_resolves_links_from_the_repo_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "LICENSE").write_text("")
    warnings = check_draft("[l](LICENSE)", _summary(), repo, tmp_path / "out" / "README.md")
    assert warnings == []


def test_badges_and_links_with_a_guessed_owner_are_flagged(tmp_path: Path) -> None:
    _set_origin(tmp_path, "git@github.com:Real-Owner/Widget.git")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("")
    good = "https://github.com/real-owner/widget/actions/workflows/ci.yml/badge.svg"
    draft = (
        f"[![CI]({good})](https://github.com/real-owner/widget/actions)\n"
        "![Release](https://github.com/real-owner/widget/actions/workflows/release.yml/badge.svg)\n"
        "![License](https://img.shields.io/github/license/your-username/widget)\n"
        "Built on [click](https://github.com/pallets/click).\n"
    )
    assert _check(draft, tmp_path) == [
        "badge `https://github.com/real-owner/widget/actions/workflows/release.yml/badge.svg`: "
        "no workflow .github/workflows/release.yml",
        "`https://img.shields.io/github/license/your-username/widget` does not match the "
        "origin remote `real-owner/widget`",
    ]


def test_repo_url_without_origin_remote_is_flagged(tmp_path: Path) -> None:
    repo = tmp_path / "widget"
    repo.mkdir()
    warnings = _check("[Issues](https://github.com/someone/widget/issues)", repo)
    assert warnings == [
        "`https://github.com/someone/widget/issues`: no origin remote to confirm the owner "
        "`someone`"
    ]


def test_clone_url_must_match_origin(tmp_path: Path) -> None:
    _set_origin(tmp_path, "https://ci-bot:ghp_secret@github.com/real-owner/widget.git")
    draft = (
        "```sh\ngit clone git@github.com:real-owner/widget.git\n"
        "git clone --depth 1 https://github.com/johndoe/widget\n"
        "git clone <your-fork-url>\n```\n"
    )
    warnings = _check(draft, tmp_path)
    assert warnings == [
        "`git clone https://github.com/johndoe/widget` does not match the origin remote "
        "`github.com/real-owner/widget`"
    ]
    assert "ghp_secret" not in " ".join(warnings)


def test_clone_url_without_origin_is_flagged(tmp_path: Path) -> None:
    warnings = _check("`git clone https://github.com/a/b.git`", tmp_path)
    assert warnings == ["`git clone https://github.com/a/b.git`: no origin remote to confirm it"]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/Owner/Repo.git", Remote("github.com", "owner/repo")),
        ("git@github.com:owner/repo.git", Remote("github.com", "owner/repo")),
        ("ssh://git@gitlab.com:2222/group/sub/repo/", Remote("gitlab.com", "group/sub/repo")),
        ("https://user:tok@example.org/a/b", Remote("example.org", "a/b")),
        ("/srv/git/repo.git", None),
        ("../repo", None),
    ],
)
def test_parse_remote_url(url: str, expected: Remote | None) -> None:
    assert parse_remote_url(url) == expected


def test_read_origin_remote_ignores_other_remotes(tmp_path: Path) -> None:
    _set_origin(tmp_path, "https://github.com/me/widget")
    remote = read_origin_remote(tmp_path)
    assert remote == Remote("github.com", "me/widget")
    assert (remote.owner, remote.name) == ("me", "widget")
    assert read_origin_remote(tmp_path / "missing") is None


def test_warnings_are_deduplicated_and_capped(tmp_path: Path) -> None:
    links = " ".join(f"[f{i}](missing{i}.md) [again](missing{i}.md)" for i in range(30))
    warnings = _check(links, tmp_path)
    assert len(warnings) == MAX_WARNINGS + 1
    assert warnings[0] == "link `missing0.md`: no such file in the repository"
    assert warnings[-1] == "... and 10 more"


def test_snippets_drop_control_characters_and_are_bounded(tmp_path: Path) -> None:
    warnings = _check(f"[x](\x1b[31m{'a' * 200}.md)", tmp_path)
    assert len(warnings) == 1
    assert "\x1b" not in warnings[0]
    assert "..." in warnings[0]


def _draft(text: str) -> object:
    """Build what draft_readme returns: a Draft when the api module defines one, else str."""
    draft_type = getattr(api, "Draft", None)
    return draft_type(text=text) if draft_type is not None else text


def test_cli_prints_warnings_before_the_write_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / "README.md").write_text("old\n")
    draft = _draft("# App\n\nRun `make test` and read [docs](docs/index.md).\n")
    with mock.patch("readme_forge.cli.draft_readme", return_value=draft):
        result = CliRunner().invoke(main, [str(tmp_path)])
    assert result.exit_code == 4  # non-interactive overwrite refusal still applies
    output = result.output
    assert "Warning: `make test`: the repository has no Makefile\n" in output
    assert "Warning: link `docs/index.md`: no such file in the repository\n" in output
    assert output.index("Warning:") < output.index("--overwrite")


def test_cli_prints_no_warnings_for_a_grounded_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    with mock.patch("readme_forge.cli.draft_readme", return_value=_draft("# App\n\n[a](app.py)\n")):
        result = CliRunner().invoke(main, [str(tmp_path), "--dry-run"])
    assert result.exit_code == 0
    assert "Warning:" not in result.output
