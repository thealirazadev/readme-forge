"""Build a bounded, deterministic RepoSummary from scan and detection results."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from readme_forge import licenses
from readme_forge.detect import LanguageStat, Manifest
from readme_forge.redact import redact
from readme_forge.scanner import ScannedFile

MAX_TOP_LEVEL = 40
MAX_ENTRY_POINTS = 20
MAX_SCRIPTS = 30
MAX_STRING_LEN = 500
MAX_SUMMARY_BYTES = 20_000

ENTRY_POINT_NAMES = {
    "main.py",
    "__main__.py",
    "app.py",
    "manage.py",
    "index.js",
    "index.ts",
    "server.js",
    "main.go",
}

CI_MARKER_PATHS = (".github/workflows", ".gitlab-ci.yml", ".circleci")

LICENSE_FILENAMES = ("LICENSE", "LICENSE.txt", "LICENSE.md", "LICENCE", "COPYING")


@dataclass
class RepoSummary:
    root_name: str
    file_count: int
    languages: list[LanguageStat] = field(default_factory=list)
    manifests: list[Manifest] = field(default_factory=list)
    scripts: dict[str, str] = field(default_factory=dict)
    entry_points: list[str] = field(default_factory=list)
    top_level: list[str] = field(default_factory=list)
    has_tests: bool = False
    has_ci: bool = False
    license_hint: str | None = None
    # SPDX identifier recognized in the license file's text, so the model does not guess one.
    license: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)


def _truncate(value: str) -> str:
    if len(value) <= MAX_STRING_LEN:
        return value
    return value[: MAX_STRING_LEN - 1] + "…"


def _detect_entry_points(files: list[ScannedFile]) -> list[str]:
    found = {f.relative_path for f in files if Path(f.relative_path).name in ENTRY_POINT_NAMES}
    return sorted(found)[:MAX_ENTRY_POINTS]


def _detect_top_level(files: list[ScannedFile]) -> list[str]:
    """Top-level names taken from scanned files only.

    Listing the directory directly would leak gitignored paths (node_modules, build output),
    secret files, and skipped binaries into the prompt; the scanner already filtered those.
    """
    entries = sorted({Path(f.relative_path).parts[0] for f in files if f.relative_path})
    return entries[:MAX_TOP_LEVEL]


def _detect_has_tests(files: list[ScannedFile]) -> bool:
    for f in files:
        p = Path(f.relative_path)
        if "tests" in p.parts or "test" in p.parts:
            return True
        if p.stem.startswith("test_") or p.stem.endswith("_test"):
            return True
    return False


def _is_ci_config(path: str) -> bool:
    """Whether a repo-relative path is a configuration file a hosted CI service would run."""
    if path == ".gitlab-ci.yml" or path.startswith(".circleci/"):
        return True
    # GitHub Actions only runs .yml/.yaml files placed directly in .github/workflows; a README
    # or a subdirectory there defines no workflow.
    directory, _, filename = path.rpartition("/")
    return directory == ".github/workflows" and filename.endswith((".yml", ".yaml"))


# git ls-files on a local index is fast; this only guards against a hung git.
GIT_TIMEOUT_SECONDS = 10


def _git_tracked_ci_paths(root: Path) -> set[str] | None:
    """Tracked paths under the CI markers, or None when git cannot answer for root.

    Only a root that is the top of a work tree (it has its own .git) is asked, so a project
    unpacked inside some unrelated repository is judged by its files, not by that repository.
    The repository may be untrusted, so its fsmonitor hook is disabled and inherited GIT_*
    variables, which could point git at another repository, are dropped.
    """
    if not (root / ".git").exists():
        return None
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        completed = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "ls-files", "-z", "--", *CI_MARKER_PATHS],
            cwd=root,
            env=env,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    output = completed.stdout.decode("utf-8", errors="replace")
    return {path for path in output.split("\0") if path}


def _detect_has_ci(root: Path, files: list[ScannedFile]) -> bool:
    """Whether the repository defines CI, judged by what is committed when git can tell.

    Checking the directory on disk counted a gitignored, untracked or empty .github/workflows
    as CI. In a git work tree only tracked files count; otherwise the scanned files do, which
    already exclude gitignored paths.
    """
    tracked = _git_tracked_ci_paths(root)
    candidates = tracked if tracked is not None else {f.relative_path for f in files}
    return any(_is_ci_config(path) for path in candidates)


def _identify_license(root: Path) -> str | None:
    hint = _detect_license_hint(root)
    return licenses.identify_license_file(root / hint) if hint is not None else None


def _detect_license_hint(root: Path) -> str | None:
    for filename in LICENSE_FILENAMES:
        if (root / filename).is_file():
            return filename
    return None


def _bound_manifest(manifest: Manifest) -> bool:
    """Redact and truncate every string a manifest carries and cap its script count.

    Returns True if a credential-like value was masked. The merged ``scripts`` map was capped,
    but each manifest's own copy was not, so a package.json with a thousand scripts produced a
    summary of several hundred kilobytes that the size cap could not trim once only that
    manifest was left.
    """
    redacted = False

    def clean(value: str) -> str:
        nonlocal redacted
        masked = redact(value)
        redacted = redacted or masked != value
        # Redact before truncating so a token cut at the length limit is still recognized.
        return _truncate(masked)

    def clean_optional(value: str | None) -> str | None:
        return None if value is None else clean(value)

    manifest.name = clean_optional(manifest.name)
    manifest.description = clean_optional(manifest.description)
    manifest.version = clean_optional(manifest.version)
    manifest.scripts = {
        _truncate(key): clean(value) for key, value in list(manifest.scripts.items())[:MAX_SCRIPTS]
    }
    manifest.dependencies = [clean(dep) for dep in manifest.dependencies]
    return redacted


def _merge_scripts(manifests: list[Manifest]) -> dict[str, str]:
    merged: dict[str, str] = {}
    for manifest in manifests:
        for key, value in manifest.scripts.items():
            if key not in merged:
                merged[key] = value
    return dict(list(merged.items())[:MAX_SCRIPTS])


def build_summary(
    root: Path,
    files: list[ScannedFile],
    languages: list[LanguageStat],
    manifests: list[Manifest],
    notes: list[str],
) -> RepoSummary:
    """Assemble a deterministic, size-bounded RepoSummary from scan results."""
    notes = list(notes)
    for manifest in manifests:
        if _bound_manifest(manifest):
            notes.append(f"redacted credential-like values in {manifest.path}")
    summary = RepoSummary(
        root_name=root.resolve().name or str(root),
        file_count=len(files),
        languages=languages,
        manifests=manifests,
        scripts=_merge_scripts(manifests),
        entry_points=_detect_entry_points(files),
        top_level=_detect_top_level(files),
        has_tests=_detect_has_tests(files),
        has_ci=_detect_has_ci(root, files),
        license_hint=_detect_license_hint(root),
        license=_identify_license(root),
        notes=list(notes),
    )
    _enforce_size_cap(summary)
    return summary


def _fits(summary: RepoSummary) -> bool:
    return len(summary.to_json().encode("utf-8")) <= MAX_SUMMARY_BYTES


def _shrink(
    summary: RepoSummary, count: int, keep: Callable[[int], None], minimum: int = 0
) -> bool:
    """Keep the most items of one field that fit, searching instead of dropping one at a time.

    ``keep(k)`` sets the field to ``k`` of its ``count`` original items, choosing the same
    items the one-at-a-time trim would have left. The serialized size only grows with ``k``,
    so the largest ``k`` that fits is found by bisection: a few dozen serializations however
    long the field, where dropping one item per serialization was quadratic and took seconds
    on a repository with thousands of skipped files. Returns whether the summary now fits;
    when no ``k`` does, the field is left at ``minimum`` for the next field to continue.
    """
    if _fits(summary):
        return True
    low, high, best = minimum, count - 1, None
    while low <= high:
        middle = (low + high) // 2
        keep(middle)
        if _fits(summary):
            best, low = middle, middle + 1
        else:
            high = middle - 1
    keep(minimum if best is None else best)
    return best is not None


def _enforce_size_cap(summary: RepoSummary) -> None:
    """Trim least-essential fields until the serialized summary fits MAX_SUMMARY_BYTES.

    Fields are trimmed in this order, each only once the one before it is exhausted: notes,
    top-level names, entry points, merged scripts (oldest first), every manifest but the
    first, that manifest's scripts, its dependencies, and finally languages.
    """

    def prefix(owner: object, name: str) -> tuple[int, Callable[[int], None]]:
        items = list(getattr(owner, name))
        return len(items), lambda k: setattr(owner, name, items[:k])

    def dict_slice(owner: object, name: str, from_end: bool) -> tuple[int, Callable[[int], None]]:
        items = list(getattr(owner, name).items())

        def keep(k: int) -> None:
            setattr(owner, name, dict(items[len(items) - k :] if from_end else items[:k]))

        return len(items), keep

    for name in ("notes", "top_level", "entry_points"):
        if _shrink(summary, *prefix(summary, name)):
            return
    if _shrink(summary, *dict_slice(summary, "scripts", from_end=True)):
        return
    if summary.manifests:
        if _shrink(summary, *prefix(summary, "manifests"), minimum=1):
            return
        first = summary.manifests[0]
        if _shrink(summary, *dict_slice(first, "scripts", from_end=False)):
            return
        if _shrink(summary, *prefix(first, "dependencies")):
            return
    _shrink(summary, *prefix(summary, "languages"))
