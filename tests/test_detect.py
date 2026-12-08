from __future__ import annotations

from pathlib import Path

from readme_forge.detect import (
    detect_languages,
    parse_manifests,
)
from readme_forge.scanner import ScannedFile


def test_detect_languages_weights_and_order() -> None:
    files = [
        ScannedFile("a.py", ".py", 10),
        ScannedFile("b.py", ".py", 10),
        ScannedFile("c.py", ".py", 10),
        ScannedFile("d.js", ".js", 10),
        ScannedFile("README.md", ".md", 10),
    ]
    stats = detect_languages(files)
    assert stats[0].name == "Python"
    assert stats[0].file_count == 3
    assert stats[0].weight == 0.75
    assert stats[1].name == "JavaScript"
    assert stats[1].weight == 0.25


def test_detect_languages_empty_when_no_recognized_extensions() -> None:
    files = [ScannedFile("README.md", ".md", 10), ScannedFile("LICENSE", "", 5)]
    assert detect_languages(files) == []


def test_parse_package_json_valid() -> None:
    notes: list[str] = []
    content = (
        '{"name": "x", "description": "d", "version": "1.0.0", '
        '"scripts": {"build": "tsc"}, "dependencies": {"react": "^18"}, '
        '"devDependencies": {"jest": "^29"}}'
    )
    manifests = parse_manifests({"package.json": content}, notes)
    assert len(manifests) == 1
    m = manifests[0]
    assert m.kind == "package.json"
    assert m.name == "x"
    assert m.scripts == {"build": "tsc"}
    assert set(m.dependencies) == {"react", "jest"}
    assert notes == []


def test_parse_package_json_malformed_is_noted_not_raised() -> None:
    notes: list[str] = []
    manifests = parse_manifests({"package.json": "{not valid json"}, notes)
    assert manifests == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_pyproject_toml_valid() -> None:
    notes: list[str] = []
    content = (
        "[project]\n"
        'name = "pkg"\n'
        'description = "desc"\n'
        'version = "0.1.0"\n'
        'dependencies = ["click"]\n'
        "\n"
        "[project.scripts]\n"
        'pkg = "pkg.cli:main"\n'
    )
    manifests = parse_manifests({"pyproject.toml": content}, notes)
    assert len(manifests) == 1
    m = manifests[0]
    assert m.name == "pkg"
    assert m.dependencies == ["click"]
    assert m.scripts == {"pkg": "pkg.cli:main"}


def test_parse_pyproject_toml_malformed_is_noted_not_raised() -> None:
    notes: list[str] = []
    manifests = parse_manifests({"pyproject.toml": "not = [valid toml"}, notes)
    assert manifests == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_pyproject_keeps_only_dependency_names() -> None:
    notes: list[str] = []
    content = (
        '[project]\nname = "pinned"\n'
        "dependencies = [\n"
        '  "click==8.4.2",\n'
        "  \"tomli==2.4.1; python_version < '3.11'\",\n"
        '  "private-lib @ git+https://bot:secret@example.com/lib.git",\n'
        '  "rich[jupyter]>=13",\n'
        '  "",\n'
        "]\n"
        "[tool.poetry.dependencies]\nclick = '*'\nhttpx = '*'\n"
    )
    manifests = parse_manifests({"pyproject.toml": content}, notes)
    assert manifests[0].dependencies == ["click", "tomli", "private-lib", "rich", "httpx"]


def test_parse_go_mod_valid() -> None:
    notes: list[str] = []
    content = "module example.com/foo\n\nrequire (\n\tgithub.com/x/y v1.0.0\n)\n"
    manifests = parse_manifests({"go.mod": content}, notes)
    assert len(manifests) == 1
    m = manifests[0]
    assert m.name == "example.com/foo"
    assert m.dependencies == ["github.com/x/y"]


def test_parse_go_mod_ignores_comments_and_unquotes_the_module_path() -> None:
    notes: list[str] = []
    content = (
        "// Service module.\n"
        'module "example.com/foo" // import path\n'
        "\n"
        "require (\n"
        "\t// direct dependencies\n"
        "\tgithub.com/x/y v1.0.0\n"
        "\n"
        "\tgithub.com/z/w v0.2.0 // indirect\n"
        ")\n"
        "\n"
        "require github.com/a/b v1.1.0 // indirect\n"
    )
    manifests = parse_manifests({"go.mod": content}, notes)
    assert len(manifests) == 1
    m = manifests[0]
    assert m.name == "example.com/foo"
    assert m.dependencies == ["github.com/x/y", "github.com/z/w", "github.com/a/b"]
    assert notes == []


def test_parse_go_mod_missing_module_line_is_noted() -> None:
    notes: list[str] = []
    manifests = parse_manifests({"go.mod": "require github.com/x/y v1.0.0\n"}, notes)
    assert manifests == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_manifests_skips_unrecognized_filenames() -> None:
    notes: list[str] = []
    manifests = parse_manifests({"random.txt": "hello"}, notes)
    assert manifests == []
    assert notes == []


def test_parse_package_json_non_object_is_noted_not_raised() -> None:
    notes: list[str] = []
    manifests = parse_manifests({"package.json": "[1, 2, 3]"}, notes)
    assert manifests == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_pyproject_toml_non_table_project_does_not_raise() -> None:
    notes: list[str] = []
    manifests = parse_manifests({"pyproject.toml": 'project = "oops"\n'}, notes)
    assert len(manifests) == 1
    assert manifests[0].name is None
    assert manifests[0].dependencies == []


def _parse_fixture(fixtures_dir: Path, repo: str, filename: str) -> list:
    notes: list[str] = []
    content = (fixtures_dir / repo / filename).read_text(encoding="utf-8")
    manifests = parse_manifests({filename: content}, notes)
    assert notes == []
    return manifests


def test_parse_cargo_toml_fixture(fixtures_dir: Path) -> None:
    [m] = _parse_fixture(fixtures_dir, "rust_repo", "Cargo.toml")
    assert m.kind == "Cargo.toml"
    assert m.name == "samplers"
    assert m.version == "0.2.0"
    assert m.description == "A sample Rust crate"
    assert m.dependencies == ["serde", "clap", "assert_cmd"]
    assert m.scripts == {}


def test_parse_cargo_toml_workspace_without_package() -> None:
    notes: list[str] = []
    content = '[workspace]\nmembers = ["a", "b"]\n'
    [m] = parse_manifests({"Cargo.toml": content}, notes)
    assert m.name is None
    assert m.dependencies == []


def test_parse_cargo_toml_malformed_is_noted_not_raised() -> None:
    notes: list[str] = []
    assert parse_manifests({"Cargo.toml": "[package\nname = "}, notes) == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_composer_json_fixture(fixtures_dir: Path) -> None:
    [m] = _parse_fixture(fixtures_dir, "php_repo", "composer.json")
    assert m.kind == "composer.json"
    assert m.name == "acme/samplephp"
    assert m.version == "1.4.0"
    assert m.description == "A sample PHP package"
    assert m.dependencies == ["php", "guzzlehttp/guzzle", "phpunit/phpunit"]
    assert m.scripts == {"test": "phpunit", "check": "@lint && @test"}


def test_parse_composer_json_malformed_is_noted_not_raised() -> None:
    notes: list[str] = []
    assert parse_manifests({"composer.json": '{"name": '}, notes) == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_pubspec_yaml_fixture(fixtures_dir: Path) -> None:
    [m] = _parse_fixture(fixtures_dir, "dart_repo", "pubspec.yaml")
    assert m.kind == "pubspec.yaml"
    assert m.name == "sampledart"
    assert m.version == "1.0.0+3"
    assert m.description == "A sample Dart package."
    assert m.dependencies == ["http", "path", "test"]


def test_parse_pubspec_yaml_unquoted_numeric_version_is_a_string() -> None:
    notes: list[str] = []
    [m] = parse_manifests({"pubspec.yaml": "name: x\nversion: 1.0\n"}, notes)
    assert m.version == "1.0"


def test_parse_pubspec_yaml_malformed_is_noted_not_raised() -> None:
    notes: list[str] = []
    assert parse_manifests({"pubspec.yaml": "name: [unclosed\n"}, notes) == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_pubspec_yaml_non_mapping_is_noted_not_raised() -> None:
    notes: list[str] = []
    assert parse_manifests({"pubspec.yaml": "- just\n- a list\n"}, notes) == []
    assert any("malformed manifest" in n for n in notes)


def test_parse_gemfile_fixture(fixtures_dir: Path) -> None:
    [m] = _parse_fixture(fixtures_dir, "ruby_repo", "Gemfile")
    assert m.kind == "Gemfile"
    assert m.name is None
    assert m.dependencies == ["rails", "puma", "rspec-rails"]


def test_parse_manifests_finds_nested_manifest_by_filename() -> None:
    notes: list[str] = []
    [m] = parse_manifests({"crates/core/Cargo.toml": '[package]\nname = "core"\n'}, notes)
    assert m.path == "crates/core/Cargo.toml"
    assert m.name == "core"


def test_manifest_license_fields() -> None:
    notes: list[str] = []
    manifests = parse_manifests(
        {
            "a/package.json": '{"name": "a", "license": "MIT"}',
            "b/package.json": '{"name": "b", "license": {"type": "ISC"}}',
            "c/composer.json": '{"name": "c/c", "license": ["MIT", "GPL-3.0-or-later"]}',
            "d/Cargo.toml": '[package]\nname = "d"\nlicense = "MIT OR Apache-2.0"\n',
            "e/pyproject.toml": '[project]\nname = "e"\nlicense = {text = "BSD-3-Clause"}\n',
            "f/pyproject.toml": '[project]\nname = "f"\nlicense = {file = "LICENSE"}\n',
            "g/package.json": '{"name": "g", "license": "' + "x" * 200 + '"}',
        },
        notes,
    )
    assert [(m.path, m.license) for m in manifests] == [
        ("a/package.json", "MIT"),
        ("b/package.json", "ISC"),
        ("c/composer.json", "MIT OR GPL-3.0-or-later"),
        ("d/Cargo.toml", "MIT OR Apache-2.0"),
        ("e/pyproject.toml", "BSD-3-Clause"),
        ("f/pyproject.toml", None),
        ("g/package.json", None),
    ]


def test_parse_poetry_pyproject() -> None:
    notes: list[str] = []
    content = (
        "[tool.poetry]\n"
        'name = "poetic"\n'
        'version = "1.2.0"\n'
        'description = "A Poetry project"\n'
        'license = "Apache-2.0"\n'
        "[tool.poetry.dependencies]\n"
        'python = "^3.10"\n'
        'httpx = "^0.27"\n'
        "[tool.poetry.group.dev.dependencies]\n"
        'pytest = "^8"\n'
        "[tool.poetry.dev-dependencies]\n"
        'black = "*"\n'
        "[tool.poetry.scripts]\n"
        'poetic = "poetic.cli:main"\n'
        'plugin = { reference = "x", type = "file" }\n'
    )
    [m] = parse_manifests({"pyproject.toml": content}, notes)
    assert (m.name, m.version, m.description, m.license) == (
        "poetic",
        "1.2.0",
        "A Poetry project",
        "Apache-2.0",
    )
    assert m.dependencies == ["httpx", "black", "pytest"]
    assert m.scripts == {"poetic": "poetic.cli:main"}


def test_pep621_fields_take_precedence_over_poetry() -> None:
    notes: list[str] = []
    content = (
        '[project]\nname = "new"\ndependencies = ["click"]\n'
        '[project.scripts]\nnew = "new:main"\n'
        '[tool.poetry]\nname = "old"\n'
        '[tool.poetry.scripts]\nnew = "old:main"\nextra = "new.extra:main"\n'
        "[tool.poetry.group.test.dependencies]\npytest = '*'\n"
    )
    [m] = parse_manifests({"pyproject.toml": content}, notes)
    assert m.name == "new"
    assert m.dependencies == ["click", "pytest"]
    assert m.scripts == {"new": "new:main", "extra": "new.extra:main"}


def test_parse_requirements_txt_keeps_names_only() -> None:
    notes: list[str] = []
    content = (
        "# runtime\n"
        "requests[socks]>=2.31  # http\n"
        "Django==5.0; python_version >= '3.10'\n"
        "-r base.txt\n"
        "--index-url https://user:secret@pypi.example.com/simple\n"
        "-e git+https://github.com/x/y.git#egg=y\n"
        "git+https://token@github.com/x/private.git\n"
        "mylib @ https://example.com/mylib-1.0.tar.gz\n"
        "requests\n"
    )
    [m] = parse_manifests({"requirements.txt": content}, notes)
    assert m.kind == "requirements.txt"
    assert m.dependencies == ["requests", "Django", "mylib"]
    assert "secret" not in repr(m) and "token" not in repr(m)


def test_parse_setup_cfg() -> None:
    notes: list[str] = []
    content = (
        "[metadata]\n"
        "name = cfgpkg\n"
        "version = attr: cfgpkg.__version__\n"
        "description = Configured with setup.cfg\n"
        "license = MIT\n"
        "[options]\n"
        "install_requires =\n"
        "    click>=8\n"
        "    # a comment\n"
        "    rich\n"
        "[options.entry_points]\n"
        "console_scripts =\n"
        "    cfgpkg = cfgpkg.cli:main\n"
        "    cfgpkg-admin = cfgpkg.admin:run\n"
        "[tool:pytest]\n"
        "addopts = --cov=%(here)s\n"
    )
    [m] = parse_manifests({"setup.cfg": content}, notes)
    assert (m.name, m.version, m.description, m.license) == (
        "cfgpkg",
        None,
        "Configured with setup.cfg",
        "MIT",
    )
    assert m.dependencies == ["click", "rich"]
    assert m.scripts == {"cfgpkg": "cfgpkg.cli:main", "cfgpkg-admin": "cfgpkg.admin:run"}
    assert notes == []


def test_parse_setup_cfg_malformed_is_noted() -> None:
    notes: list[str] = []
    assert parse_manifests({"setup.cfg": "name = no section header\n"}, notes) == []
    assert notes == ["skipped malformed manifest: setup.cfg"]


def test_unparsed_build_files_are_still_listed() -> None:
    notes: list[str] = []
    contents = {"setup.py": "import os; os.system('x')", "app/build.gradle": "", "pom.xml": "<"}
    manifests = parse_manifests(contents, notes)
    assert [(m.kind, m.path, m.name) for m in manifests] == [
        ("build.gradle", "app/build.gradle", None),
        ("pom.xml", "pom.xml", None),
        ("setup.py", "setup.py", None),
    ]
    assert notes == []


def test_a_manifest_nested_too_deeply_to_parse_is_skipped_not_fatal() -> None:
    # The parsers recurse per nesting level, so a manifest from the repository nested a few
    # thousand levels deep raised RecursionError, which no parser caught: the whole run ended
    # with "unexpected error" instead of skipping that one file like any malformed manifest.
    notes: list[str] = []
    contents = {
        "a/package.json": "[" * 100_000 + "]" * 100_000,
        "b/composer.json": '{"a":' * 50_000 + "1" + "}" * 50_000,
        "c/pubspec.yaml": "a: " + "[" * 20_000 + "]" * 20_000 + "\n",
        "d/pyproject.toml": "a = " + "[" * 20_000 + "]" * 20_000 + "\n",
        "e/Cargo.toml": '[package]\nname = "fine"\n',
    }

    manifests = parse_manifests(contents, notes)

    assert [m.path for m in manifests] == ["e/Cargo.toml"]
    for path in ("a/package.json", "b/composer.json", "c/pubspec.yaml", "d/pyproject.toml"):
        assert f"skipped malformed manifest: {path}" in notes
