from __future__ import annotations

import json
from pathlib import Path

from readme_forge.detect import detect_languages, parse_manifests
from readme_forge.scanner import scan_repo
from readme_forge.summary import MAX_SCRIPTS, MAX_STRING_LEN, MAX_SUMMARY_BYTES, build_summary


def _summarize(root: Path):
    result = scan_repo(root)
    languages = detect_languages(result.files)
    manifests = parse_manifests(result.manifest_contents, result.notes)
    return build_summary(root, result.files, languages, manifests, result.notes)


def test_python_repo_summary(fixtures_dir: Path) -> None:
    summary = _summarize(fixtures_dir / "python_repo")
    assert summary.languages[0].name == "Python"
    assert any(m.kind == "pyproject.toml" for m in summary.manifests)
    assert summary.has_tests is True


def test_node_repo_summary(fixtures_dir: Path) -> None:
    summary = _summarize(fixtures_dir / "node_repo")
    assert summary.languages[0].name == "JavaScript"
    assert "build" in summary.scripts
    assert "test" in summary.scripts


def test_go_repo_summary(fixtures_dir: Path) -> None:
    summary = _summarize(fixtures_dir / "go_repo")
    assert summary.languages[0].name == "Go"
    assert any(m.kind == "go.mod" for m in summary.manifests)


def test_empty_repo_summary_is_clearly_empty(tmp_path: Path) -> None:
    summary = _summarize(tmp_path)
    assert summary.file_count == 0
    assert summary.languages == []
    assert summary.manifests == []


def test_summary_is_deterministic(fixtures_dir: Path) -> None:
    first = _summarize(fixtures_dir / "mixed_repo")
    second = _summarize(fixtures_dir / "mixed_repo")
    assert first.to_dict() == second.to_dict()


def test_summary_size_cap_enforced(tmp_path: Path) -> None:
    result = scan_repo(tmp_path)
    huge_notes = [f"note number {i} with some extra padding text" for i in range(2000)]
    summary = build_summary(tmp_path, result.files, [], [], huge_notes)
    assert len(summary.to_json().encode("utf-8")) <= MAX_SUMMARY_BYTES


def test_top_level_never_names_ignored_secret_or_skipped_paths(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / ".gitignore").write_text("build/\nnode_modules/\n")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "out.py").write_text("x = 1\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "lib.js").write_text("module.exports = 1\n")
    (tmp_path / ".env").write_text("SECRET=abc123\n")
    (tmp_path / "model.bin").write_bytes(b"\0" * 3_000_000)

    summary = _summarize(tmp_path)

    assert summary.top_level == [".gitignore", "app.py"]


def test_has_ci_detects_directory_markers(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / ".circleci").mkdir()
    (tmp_path / ".circleci" / "config.yml").write_text("version: 2.1\n")
    assert _summarize(tmp_path).has_ci is True


def test_has_ci_detects_file_markers(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    (tmp_path / ".gitlab-ci.yml").write_text("test:\n  script: pytest\n")
    assert _summarize(tmp_path).has_ci is True


def test_has_ci_false_without_markers(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    assert _summarize(tmp_path).has_ci is False


def test_rust_repo_summary(fixtures_dir: Path) -> None:
    summary = _summarize(fixtures_dir / "rust_repo")
    assert summary.languages[0].name == "Rust"
    assert [m.kind for m in summary.manifests] == ["Cargo.toml"]
    assert summary.manifests[0].name == "samplers"


def test_php_repo_summary_merges_composer_scripts(fixtures_dir: Path) -> None:
    summary = _summarize(fixtures_dir / "php_repo")
    assert summary.languages[0].name == "PHP"
    assert summary.scripts == {"test": "phpunit", "check": "@lint && @test"}


def test_long_manifest_description_is_truncated(tmp_path: Path) -> None:
    long_text = "x" * (MAX_STRING_LEN * 3)
    (tmp_path / "package.json").write_text(
        '{"name": "pkg", "description": "' + long_text + '"}', encoding="utf-8"
    )
    summary = _summarize(tmp_path)
    description = summary.manifests[0].description
    assert description is not None
    assert len(description) == MAX_STRING_LEN
    assert description.endswith("…")


def test_entry_points_are_sorted_and_found_in_subdirectories(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text("print('hi')\n")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__main__.py").write_text("print('hi')\n")
    (tmp_path / "pkg" / "helpers.py").write_text("x = 1\n")
    assert _summarize(tmp_path).entry_points == ["main.py", "pkg/__main__.py"]


def test_license_hint_names_the_license_file(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n")
    assert _summarize(tmp_path).license_hint is None
    (tmp_path / "LICENSE.md").write_text("MIT License\n")
    assert _summarize(tmp_path).license_hint == "LICENSE.md"


def test_size_cap_holds_for_a_single_manifest_with_many_scripts(tmp_path: Path) -> None:
    scripts = {f"task-{i}": "echo " + "x" * 400 for i in range(1000)}
    (tmp_path / "package.json").write_text(json.dumps({"name": "big", "scripts": scripts}))

    summary = _summarize(tmp_path)

    assert len(summary.to_json().encode("utf-8")) <= MAX_SUMMARY_BYTES
    assert summary.manifests[0].name == "big"
    assert len(summary.manifests[0].scripts) <= MAX_SCRIPTS


def test_size_cap_trims_dependencies_of_the_last_manifest(tmp_path: Path) -> None:
    deps = [f"package-{i} @ https://example.invalid/{'p' * 1500}" for i in range(30)]
    content = '[project]\nname = "deps"\ndependencies = ' + json.dumps(deps) + "\n"
    (tmp_path / "pyproject.toml").write_text(content)

    summary = _summarize(tmp_path)

    assert len(summary.to_json().encode("utf-8")) <= MAX_SUMMARY_BYTES
    assert all(len(dep) <= MAX_STRING_LEN for dep in summary.manifests[0].dependencies)
    assert summary.manifests[0].name == "deps"


def test_script_names_and_dependency_strings_are_truncated(tmp_path: Path) -> None:
    long_key = "k" * (MAX_STRING_LEN * 2)
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {long_key: "run"}, "dependencies": {"d" * 2000: "1.0"}})
    )

    manifest = _summarize(tmp_path).manifests[0]

    assert all(len(key) == MAX_STRING_LEN for key in manifest.scripts)
    assert len(manifest.dependencies[0]) == MAX_STRING_LEN


def _one_at_a_time(summary) -> None:
    """The original trim loop: drop one item per serialization, in the documented order."""
    while len(summary.to_json().encode("utf-8")) > MAX_SUMMARY_BYTES:
        if summary.notes:
            summary.notes.pop()
        elif summary.top_level:
            summary.top_level.pop()
        elif summary.entry_points:
            summary.entry_points.pop()
        elif summary.scripts:
            summary.scripts.pop(next(iter(summary.scripts)))
        elif len(summary.manifests) > 1:
            summary.manifests.pop()
        elif summary.manifests and summary.manifests[0].scripts:
            summary.manifests[0].scripts.popitem()
        elif summary.manifests and summary.manifests[0].dependencies:
            summary.manifests[0].dependencies.pop()
        elif summary.languages:
            summary.languages.pop()
        else:
            break


def _oversized_inputs(count: int):
    from readme_forge.detect import LanguageStat, Manifest
    from readme_forge.scanner import ScannedFile

    files = [ScannedFile(f"pkg{i % 60}/main.py", ".py", 10) for i in range(count)]
    languages = [LanguageStat(name=f"Lang{i}", file_count=1, weight=0.1) for i in range(40)]
    manifests = [
        Manifest(
            kind="package.json",
            path=f"pkg{i}/package.json",
            scripts={f"s{j}": f"run {j} " + "y" * 80 for j in range(20)},
            dependencies=[f"dep-{i}-{j}" for j in range(count)],
        )
        for i in range(3)
    ]
    notes = [f"skipped large file (900000 bytes): assets/photo_{i:06d}.png" for i in range(count)]
    return files, languages, manifests, notes


def test_size_cap_trims_like_the_one_at_a_time_loop(tmp_path: Path) -> None:
    from readme_forge import summary as summary_module

    for count in (0, 50, 400):
        files, languages, manifests, notes = _oversized_inputs(count)
        trimmed = build_summary(tmp_path, files, languages, manifests, notes)

        files, languages, manifests, notes = _oversized_inputs(count)
        original_cap = summary_module._enforce_size_cap
        summary_module._enforce_size_cap = _one_at_a_time
        try:
            expected = build_summary(tmp_path, files, languages, manifests, notes)
        finally:
            summary_module._enforce_size_cap = original_cap

        assert trimmed.to_dict() == expected.to_dict(), count
        assert len(trimmed.to_json().encode("utf-8")) <= MAX_SUMMARY_BYTES


def test_size_cap_does_not_reserialize_once_per_dropped_item(tmp_path: Path, monkeypatch) -> None:
    # A repository with thousands of skipped assets produced thousands of notes, and the cap
    # serialized the whole summary again after each one it dropped: 4,000 notes took about
    # 6 s, and 4,000 notes with 4,000 dependencies about 20 s, before any API call.
    from readme_forge.summary import RepoSummary

    calls = 0
    real_to_json = RepoSummary.to_json

    def counting_to_json(self):
        nonlocal calls
        calls += 1
        return real_to_json(self)

    monkeypatch.setattr(RepoSummary, "to_json", counting_to_json)
    files, languages, manifests, notes = _oversized_inputs(5000)

    summary = build_summary(tmp_path, files, languages, manifests, notes)

    assert len(real_to_json(summary).encode("utf-8")) <= MAX_SUMMARY_BYTES
    assert calls < 300, calls
