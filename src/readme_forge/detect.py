"""Language weighting by file extension and recognized manifest parsing."""

from __future__ import annotations

import configparser
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

import yaml

from readme_forge.scanner import ScannedFile

MAX_LANGUAGES = 8
MAX_DEPENDENCIES = 30
MAX_LICENSE_LEN = 100

EXTENSION_LANGUAGES = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".rb": "Ruby",
    ".php": "PHP",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++",
    ".cs": "C#",
    ".swift": "Swift",
    ".dart": "Dart",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sh": "Shell",
    ".bash": "Shell",
    ".sql": "SQL",
}


@dataclass
class LanguageStat:
    name: str
    file_count: int
    weight: float


def detect_languages(files: list[ScannedFile]) -> list[LanguageStat]:
    """Weight languages by their share of recognized code files."""
    counts: dict[str, int] = {}
    for scanned in files:
        language = EXTENSION_LANGUAGES.get(scanned.extension.lower())
        if language:
            counts[language] = counts.get(language, 0) + 1

    total = sum(counts.values())
    if total == 0:
        return []

    stats = [
        LanguageStat(name=name, file_count=count, weight=round(count / total, 4))
        for name, count in counts.items()
    ]
    stats.sort(key=lambda s: (-s.weight, s.name))
    return stats[:MAX_LANGUAGES]


@dataclass
class Manifest:
    kind: str
    path: str
    name: str | None = None
    description: str | None = None
    version: str | None = None
    scripts: dict[str, str] = field(default_factory=dict)
    dependencies: list[str] = field(default_factory=list)
    license: str | None = None


def _table(value: Any) -> dict:
    """Return value if it is a mapping, else an empty dict (manifests are user-controlled)."""
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    """Return value if it is a string, else None."""
    return value if isinstance(value, str) else None


def _license(value: Any) -> str | None:
    """Return a short license identifier from a manifest's license field, or None.

    Accepts an SPDX string ("MIT"), a list of them (composer.json: "MIT OR Apache-2.0"), and
    the table forms {text = "MIT"} (pyproject.toml) and {"type": "MIT"} (old package.json).
    A full license text or a {file = ...} reference is not an identifier and gives None.
    """
    if isinstance(value, dict):
        value = value.get("text", value.get("type"))
    if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
        value = " OR ".join(v.strip() for v in value)
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or "\n" in value or len(value) > MAX_LICENSE_LEN:
        return None
    return value


def _dependency_names(*tables: Any) -> list[str]:
    """Collect dependency names (the keys) from one or more dependency tables, in order."""
    names: list[str] = []
    for table in tables:
        for name in _table(table):
            if isinstance(name, str) and name not in names:
                names.append(name)
    return names[:MAX_DEPENDENCIES]


def _parse_package_json(path: str, content: str, notes: list[str]) -> Manifest | None:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        notes.append(f"skipped malformed manifest: {path}")
        return None
    scripts = {k: v for k, v in _table(data.get("scripts")).items() if isinstance(v, str)}
    return Manifest(
        kind="package.json",
        path=path,
        name=_text(data.get("name")),
        description=_text(data.get("description")),
        version=_text(data.get("version")),
        scripts=scripts,
        dependencies=_dependency_names(data.get("dependencies"), data.get("devDependencies")),
        license=_license(data.get("license")),
    )


def _parse_pyproject_toml(path: str, content: str, notes: list[str]) -> Manifest | None:
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError:
        notes.append(f"skipped malformed manifest: {path}")
        return None
    project = _table(data.get("project"))
    # Poetry before 2.0 keeps all metadata under [tool.poetry]; Poetry 2 and PEP 621 projects
    # use [project] and may keep scripts or dependency groups under [tool.poetry]. Fields come
    # from [project] first and fall back to [tool.poetry].
    poetry = _table(_table(data.get("tool")).get("poetry"))

    # [project] dependencies are full requirement strings ("click==8.4.2; python_version <
    # '3.11'", "lib @ git+https://..."); only the project name is kept, as for every other
    # manifest, so a pin or a direct URL never reaches the summary and Poetry duplicates match.
    raw_deps = project.get("dependencies")
    deps: list[str] = []
    for requirement in raw_deps if isinstance(raw_deps, list) else []:
        match = (
            _REQUIREMENT_NAME.match(requirement.strip()) if isinstance(requirement, str) else None
        )
        if match and match.group(1) not in deps:
            deps.append(match.group(1))
    groups = _table(poetry.get("group"))
    poetry_deps = _dependency_names(
        poetry.get("dependencies"),
        poetry.get("dev-dependencies"),
        *(_table(group).get("dependencies") for group in groups.values()),
    )
    for name in poetry_deps:
        if name != "python" and name not in deps:
            deps.append(name)

    scripts = {k: v for k, v in _table(poetry.get("scripts")).items() if isinstance(v, str)}
    scripts.update({k: v for k, v in _table(project.get("scripts")).items() if isinstance(v, str)})

    def field_value(key: str) -> str | None:
        return _text(project.get(key)) or _text(poetry.get(key))

    return Manifest(
        kind="pyproject.toml",
        path=path,
        name=field_value("name"),
        description=field_value("description"),
        version=field_value("version"),
        scripts=scripts,
        dependencies=deps[:MAX_DEPENDENCIES],
        license=_license(project.get("license")) or _license(poetry.get("license")),
    )


_REQUIREMENT_NAME = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")


def _parse_requirements_txt(path: str, content: str, notes: list[str]) -> Manifest | None:
    """Collect the project names of a pip requirements file.

    Only names are kept. Option lines (-r, -e, --index-url) and bare URLs are skipped, since
    they can carry index credentials and say nothing about what the project depends on.
    """
    deps: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", "-")) or "://" in line.split("@", 1)[0]:
            continue
        match = _REQUIREMENT_NAME.match(line)
        if match and match.group(1) not in deps:
            deps.append(match.group(1))
    return Manifest(kind="requirements.txt", path=path, dependencies=deps[:MAX_DEPENDENCIES])


def _cfg_list(value: str | None) -> list[str]:
    """Split a setup.cfg list value (one item per line, or comma separated on one line)."""
    if not value:
        return []
    items = value.splitlines() if "\n" in value.strip() else value.split(",")
    return [item.strip() for item in items if item.strip() and not item.strip().startswith("#")]


def _parse_setup_cfg(path: str, content: str, notes: list[str]) -> Manifest | None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(content, source=path)
    except configparser.Error:
        notes.append(f"skipped malformed manifest: {path}")
        return None

    def get(section: str, key: str) -> str | None:
        value = parser.get(section, key, fallback=None)
        value = value.strip() if value else None
        # "attr: pkg.__version__" and "file: VERSION" are directives, not values.
        if not value or value.startswith(("attr:", "file:")):
            return None
        return value

    deps: list[str] = []
    for requirement in _cfg_list(get("options", "install_requires")):
        match = _REQUIREMENT_NAME.match(requirement)
        if match and match.group(1) not in deps:
            deps.append(match.group(1))

    scripts: dict[str, str] = {}
    for entry in _cfg_list(get("options.entry_points", "console_scripts")):
        name, sep, target = entry.partition("=")
        if sep and name.strip() and target.strip():
            scripts[name.strip()] = target.strip()

    return Manifest(
        kind="setup.cfg",
        path=path,
        name=get("metadata", "name"),
        description=get("metadata", "description"),
        version=get("metadata", "version"),
        scripts=scripts,
        dependencies=deps[:MAX_DEPENDENCIES],
        license=_license(get("metadata", "license")),
    )


def _presence_only(path: str, content: str, notes: list[str]) -> Manifest | None:
    """Record a manifest whose fields are not extracted, so its build tool is still known.

    setup.py is Python and is never executed; build.gradle and pom.xml are not parsed.
    """
    return Manifest(kind=path.rsplit("/", 1)[-1], path=path)


def _parse_cargo_toml(path: str, content: str, notes: list[str]) -> Manifest | None:
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError:
        notes.append(f"skipped malformed manifest: {path}")
        return None
    package = _table(data.get("package"))
    return Manifest(
        kind="Cargo.toml",
        path=path,
        name=_text(package.get("name")),
        description=_text(package.get("description")),
        version=_text(package.get("version")),
        dependencies=_dependency_names(
            data.get("dependencies"), data.get("dev-dependencies"), data.get("build-dependencies")
        ),
        license=_license(package.get("license")),
    )


def _parse_composer_json(path: str, content: str, notes: list[str]) -> Manifest | None:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        notes.append(f"skipped malformed manifest: {path}")
        return None
    scripts: dict[str, str] = {}
    for key, value in _table(data.get("scripts")).items():
        if isinstance(value, str):
            scripts[key] = value
        elif isinstance(value, list) and value and all(isinstance(v, str) for v in value):
            # Composer runs a list of commands in order and stops at the first failure.
            scripts[key] = " && ".join(value)
    return Manifest(
        kind="composer.json",
        path=path,
        name=_text(data.get("name")),
        description=_text(data.get("description")),
        version=_text(data.get("version")),
        scripts=scripts,
        dependencies=_dependency_names(data.get("require"), data.get("require-dev")),
        license=_license(data.get("license")),
    )


def _parse_pubspec_yaml(path: str, content: str, notes: list[str]) -> Manifest | None:
    try:
        data = yaml.safe_load(content)
    except yaml.YAMLError:
        data = None
    if not isinstance(data, dict):
        notes.append(f"skipped malformed manifest: {path}")
        return None
    version = data.get("version")
    return Manifest(
        kind="pubspec.yaml",
        path=path,
        name=_text(data.get("name")),
        description=_text(data.get("description")),
        # An unquoted version such as 1.0 is loaded by YAML as a float.
        version=(
            str(version)
            if isinstance(version, (str, int, float)) and not isinstance(version, bool)
            else None
        ),
        dependencies=_dependency_names(data.get("dependencies"), data.get("dev_dependencies")),
    )


_GEM_LINE = re.compile(r"""^\s*gem\s*\(?\s*["']([^"']+)["']""")


def _parse_gemfile(path: str, content: str, notes: list[str]) -> Manifest | None:
    deps: list[str] = []
    for line in content.splitlines():
        match = _GEM_LINE.match(line)
        if match and match.group(1) not in deps:
            deps.append(match.group(1))
    return Manifest(kind="Gemfile", path=path, dependencies=deps[:MAX_DEPENDENCIES])


def _parse_go_mod(path: str, content: str, notes: list[str]) -> Manifest | None:
    name = None
    deps: list[str] = []
    in_require_block = False
    for line in content.splitlines():
        # go.mod comments are // to the end of the line, on their own line or after a
        # directive; left in, they became the module name or a dependency named "//".
        stripped = line.split("//", 1)[0].strip()
        if stripped.startswith("module "):
            # The module path may be quoted: module "example.com/foo".
            name = stripped[len("module ") :].strip().strip('"') or None
        elif stripped.startswith("require ("):
            in_require_block = True
        elif in_require_block and stripped == ")":
            in_require_block = False
        elif in_require_block and stripped:
            deps.append(stripped.split()[0])
        elif stripped.startswith("require ") and not in_require_block:
            parts = stripped[len("require ") :].split()
            if parts:
                deps.append(parts[0])

    if name is None:
        notes.append(f"skipped malformed manifest: {path}")
        return None
    return Manifest(kind="go.mod", path=path, name=name, dependencies=deps[:MAX_DEPENDENCIES])


_PARSERS = {
    "package.json": _parse_package_json,
    "pyproject.toml": _parse_pyproject_toml,
    "go.mod": _parse_go_mod,
    "Cargo.toml": _parse_cargo_toml,
    "composer.json": _parse_composer_json,
    "pubspec.yaml": _parse_pubspec_yaml,
    "Gemfile": _parse_gemfile,
    "requirements.txt": _parse_requirements_txt,
    "setup.cfg": _parse_setup_cfg,
    "setup.py": _presence_only,
    "build.gradle": _presence_only,
    "pom.xml": _presence_only,
}


def parse_manifests(manifest_contents: dict[str, str], notes: list[str]) -> list[Manifest]:
    """Parse recognized manifest contents into Manifest objects; malformed ones are skipped."""
    manifests: list[Manifest] = []
    for path, content in manifest_contents.items():
        filename = path.rsplit("/", 1)[-1]
        parser = _PARSERS.get(filename)
        if parser is None:
            continue
        try:
            manifest = parser(path, content, notes)
        except RecursionError:
            # json, tomllib and yaml all recurse per nesting level, so a manifest nested a few
            # thousand levels deep cannot be parsed; it is malformed for our purposes.
            notes.append(f"skipped malformed manifest: {path}")
            continue
        if manifest is not None:
            manifests.append(manifest)
    manifests.sort(key=lambda m: m.path)
    return manifests
