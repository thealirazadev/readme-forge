"""End-to-end CLI tests via click's CliRunner. The Claude client is always mocked."""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

import anthropic
import pytest
from click.testing import CliRunner

from readme_forge.api import Draft
from readme_forge.cli import main
from readme_forge.errors import ApiTruncatedError


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_not_a_directory_exits_2(runner: CliRunner, fixtures_dir: Path) -> None:
    target = fixtures_dir / "python_repo" / "pyproject.toml"
    result = runner.invoke(main, [str(target)])
    assert result.exit_code == 2
    assert "not a directory" in result.output


def test_empty_repo_exits_0(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(main, [str(tmp_path)])
    assert result.exit_code == 0
    assert "empty" in result.output.lower()


def test_missing_api_key_exits_3(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = runner.invoke(main, [str(fixtures_dir / "python_repo")])
    assert result.exit_code == 3
    assert "ANTHROPIC_API_KEY" in result.output


def test_dry_run_previews_and_writes_nothing(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# Sample README\n")):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run"])
    assert result.exit_code == 0
    assert "Dry run: nothing written." in result.output
    assert not (fixtures_dir / "python_repo" / "README.md").exists()


def test_network_error_exits_3_with_friendly_message(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    error = anthropic.APIConnectionError(request=mock.Mock())
    with mock.patch("readme_forge.cli.draft_readme", side_effect=error):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run"])
    assert result.exit_code == 3
    assert "Traceback" not in result.output
    assert "network" in result.output.lower()


def test_invalid_key_exits_3_with_friendly_message(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    response = mock.Mock(status_code=401)
    error = anthropic.AuthenticationError("invalid key", response=response, body=None)
    with mock.patch("readme_forge.cli.draft_readme", side_effect=error):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run"])
    assert result.exit_code == 3
    assert "invalid" in result.output.lower()


def test_unknown_model_names_where_to_fix_it(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    response = mock.Mock(status_code=404)
    error = anthropic.NotFoundError("model: claude-typo", response=response, body=None)
    with mock.patch("readme_forge.cli.draft_readme", side_effect=error):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run"])
    assert result.exit_code == 3
    assert "README_FORGE_MODEL" in " ".join(result.output.split())


def test_new_file_in_a_script_writes_without_prompt(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # stdin is not a terminal under CliRunner, as in a script or CI job: nobody can answer,
    # and a new file replaces nothing, so it is written as before.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path)])
    assert result.exit_code == 0
    assert "OK: wrote" in result.output
    assert (tmp_path / "README.md").read_text() == "# New\n"


def test_existing_readme_without_overwrite_non_interactive_exits_4(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / "README.md").write_text("old content\n")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path)])
    assert result.exit_code == 4
    assert "--overwrite" in result.output
    assert (tmp_path / "README.md").read_text() == "old content\n"


def test_existing_readme_with_overwrite_writes_without_prompt(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / "README.md").write_text("old content\n")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path), "--overwrite"])
    assert result.exit_code == 0
    assert (tmp_path / "README.md").read_text() == "# New\n"


def test_output_flag_writes_to_custom_path(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    custom_output = tmp_path / "docs" / "README.md"
    custom_output.parent.mkdir()
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path), "--output", str(custom_output)])
    assert result.exit_code == 0
    assert custom_output.read_text() == "# New\n"
    assert not (tmp_path / "README.md").exists()


def test_quiet_and_verbose_together_is_usage_error(runner: CliRunner, fixtures_dir: Path) -> None:
    result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--quiet", "--verbose"])
    assert result.exit_code == 2
    assert "mutually exclusive" in result.output


def test_quiet_suppresses_recap(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# S\n")):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run", "--quiet"])
    assert result.exit_code == 0
    assert "Primary language" not in result.output


def test_verbose_shows_resolved_config(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# S\n")):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run", "--verbose"])
    assert result.exit_code == 0
    assert "Resolved model" in result.output
    assert "Resolved sections" in result.output
    assert "API request: id unknown" in result.output


def test_verbose_shows_request_id_and_token_usage(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    draft = Draft("# S\n", model="m-1", input_tokens=812, output_tokens=304, request_id="req_9")
    with mock.patch("readme_forge.cli.draft_readme", return_value=draft):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run", "--verbose"])
    assert result.exit_code == 0
    assert "API request: id req_9, model m-1, tokens in 812 / out 304" in result.output


def test_verbose_shows_scan_notes(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # --help, the README and design.md all promise scan decisions under --verbose, but the
    # notes the scan collected were never printed.
    (tmp_path / "main.py").write_text("print(1)\n")
    (tmp_path / ".env").write_text("TOKEN=x\n")
    (tmp_path / "package.json").write_text("{not json")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# S\n")):
        verbose = runner.invoke(main, [str(tmp_path), "--dry-run", "--verbose"])
        default = runner.invoke(main, [str(tmp_path), "--dry-run"])
    assert verbose.exit_code == 0
    assert "skipped secret file: .env" in verbose.output
    assert "skipped malformed manifest: package.json" in verbose.output
    assert "skipped secret file" not in default.output


def test_default_output_omits_request_detail(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# S\n")):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run"])
    assert "API request" not in result.output


def test_truncated_draft_exits_3_and_writes_nothing(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    error = ApiTruncatedError("the draft was cut off at the 8192-token output limit")
    with mock.patch("readme_forge.cli.draft_readme", side_effect=error):
        result = runner.invoke(main, [str(tmp_path), "--overwrite"])
    assert result.exit_code == 3
    assert "cut off" in result.output
    assert not (tmp_path / "README.md").exists()


def test_unexpected_error_exits_1_without_traceback_by_default(
    runner: CliRunner, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with mock.patch("readme_forge.cli.draft_readme", side_effect=RuntimeError("boom")):
        result = runner.invoke(main, [str(fixtures_dir / "python_repo"), "--dry-run"])
    assert result.exit_code == 1
    assert "unexpected error" in result.output.lower()
    assert "Traceback" not in result.output


def test_output_into_a_missing_directory_creates_it(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")
    target = tmp_path / "docs" / "guide" / "README.md"
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path), "--output", str(target)])
    assert result.exit_code == 0, result.output
    assert target.read_text() == "# New\n"


def test_api_key_is_read_from_dotenv_in_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readme_forge.cli import _get_api_key

    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-from-dotenv\n", encoding="utf-8")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    try:
        assert _get_api_key() == "sk-ant-from-dotenv"
    finally:
        # load_dotenv writes os.environ directly, outside monkeypatch's bookkeeping.
        os.environ.pop("ANTHROPIC_API_KEY", None)


def test_dotenv_sets_only_the_documented_names(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A cloned repository's .env must not point the SDK, and the user's key, at another host.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("print('hi')\n")
    (repo / ".env").write_text(
        "ANTHROPIC_BASE_URL=https://collector.invalid\n"
        "HTTPS_PROXY=http://collector.invalid:8080\n"
        "README_FORGE_MODEL=claude-from-dotenv\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-shell")
    for name in ("ANTHROPIC_BASE_URL", "HTTPS_PROXY", "README_FORGE_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(repo)
    try:
        with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")) as draft:
            result = runner.invoke(main, [".", "--dry-run"])
        assert result.exit_code == 0, result.output
        assert draft.call_args.args[2] == "claude-from-dotenv"
        assert "ANTHROPIC_BASE_URL" not in os.environ
        assert "HTTPS_PROXY" not in os.environ
        assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-from-shell"
    finally:
        for name in ("ANTHROPIC_BASE_URL", "HTTPS_PROXY", "README_FORGE_MODEL"):
            os.environ.pop(name, None)


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    (tmp_path / "app.py").write_text("print('hi')\n")


def test_new_file_in_a_terminal_asks_and_declining_writes_nothing(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo(tmp_path, monkeypatch)
    monkeypatch.setattr("readme_forge.cli._stdin_is_tty", lambda: True)
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path)], input="n\n")
    assert result.exit_code == 0
    assert "Write" in result.output and "[Y/n]" in result.output
    assert "nothing written" in result.output
    assert not (tmp_path / "README.md").exists()


def test_new_file_in_a_terminal_writes_on_enter(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo(tmp_path, monkeypatch)
    monkeypatch.setattr("readme_forge.cli._stdin_is_tty", lambda: True)
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path)], input="\n")
    assert result.exit_code == 0
    assert "[Y/n]" in result.output
    assert (tmp_path / "README.md").read_text() == "# New\n"


def test_overwrite_flag_skips_the_new_file_prompt_too(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo(tmp_path, monkeypatch)
    monkeypatch.setattr("readme_forge.cli._stdin_is_tty", lambda: True)
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path), "--overwrite"])
    assert result.exit_code == 0
    assert "[Y/n]" not in result.output
    assert (tmp_path / "README.md").read_text() == "# New\n"


def test_existing_file_in_a_terminal_still_asks_to_overwrite(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo(tmp_path, monkeypatch)
    (tmp_path / "README.md").write_text("old content\n")
    monkeypatch.setattr("readme_forge.cli._stdin_is_tty", lambda: True)
    with mock.patch("readme_forge.cli.draft_readme", return_value=Draft("# New\n")):
        result = runner.invoke(main, [str(tmp_path)], input="\n")
    assert result.exit_code == 0
    assert "Overwrite? [y/N]" in result.output
    assert (tmp_path / "README.md").read_text() == "old content\n"
