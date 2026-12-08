"""Check a drafted README against the repository it describes.

The model only sees the bounded summary, so it can still write a command, link, or badge that
the repository does not back up: `npm run lint` when package.json has no `lint` script, a link
to a CONTRIBUTING.md that does not exist, or a clone URL and CI badge under a guessed GitHub
owner. These checks find such references so they can be shown as warnings next to the preview,
before anything is written. They read only a few small files (the root Makefile and
.git/config) and never follow symlinks.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from readme_forge.summary import RepoSummary

MAX_WARNINGS = 20
MAX_READ_BYTES = 500_000
MAX_SNIPPET_LEN = 80

MAKEFILE_NAMES = ("GNUmakefile", "makefile", "Makefile")

# A fenced block (closed by the same fence, or running to the end) or an inline code span.
_CODE = re.compile(
    r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n(?P<fenced>.*?)(?:^[ \t]{0,3}(?P=fence)[ \t]*$|\Z)"
    r"|(?P<tick>`+)(?P<inline>[^`\n]+?)(?P=tick)",
    re.M | re.S,
)

# Script runners whose argument must be a script declared in package.json or composer.json.
_NODE_RUN = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+run(?:-script)?\s+([A-Za-z0-9][\w:.\-/]*)")
_NODE_SHORTHAND = re.compile(r"\b(?:npm|pnpm|yarn)\s+(test|start)\b")
_COMPOSER_RUN = re.compile(r"\bcomposer\s+run(?:-script)?\s+([A-Za-z0-9][\w:.\-/]*)")
_MAKE = re.compile(r"(?:^|[\s;&|(])make((?:[ \t]+[^\s;&|#)]+)+)", re.M)
_GIT_CLONE = re.compile(r"\bgit\s+clone\b([^\n;&|]*)")

_INLINE_DESTINATION = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'(][^)\n]*)?\)")
_REFERENCE_DEFINITION = re.compile(r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*<?([^\s>]+)>?", re.M)
_HTML_ATTRIBUTE = re.compile(r"""\b(?:src|href)\s*=\s*["']([^"']+)["']""", re.I)
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")

# One line only, and no lazy name next to a whitespace run: either let a Makefile from the
# repository make this quadratic. Trailing spaces in the name are dropped by split() later.
_MAKE_TARGET = re.compile(r"^([^\s:#=%][^:#=\n]*)::?(?!=)", re.M)
_MAKE_INCLUDE = re.compile(r"^[ \t]*-?s?include[ \t]", re.M)

_ORIGIN_SECTION = re.compile(r'^\[\s*remote\s+"origin"\s*\]$', re.I)
_REMOTE_URL = re.compile(
    r"^(?:[A-Za-z][A-Za-z0-9+.\-]*://)?(?:[^@/\s]+@)?([^/:\s]+)(?::\d+)?[:/](.+?)(?:\.git)?/?$"
)

_GITHUB_HOSTS = {"github.com", "www.github.com", "raw.githubusercontent.com"}
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Remote:
    """The origin remote, reduced to its host and repository path (no credentials)."""

    host: str
    path: str

    @property
    def owner(self) -> str:
        return self.path.rsplit("/", 1)[0] if "/" in self.path else ""

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


def _snippet(text: str) -> str:
    """Make draft text safe to echo on one terminal line: no control characters, bounded."""
    cleaned = _CONTROL_CHARS.sub(" ", text).strip()
    if len(cleaned) > MAX_SNIPPET_LEN:
        cleaned = cleaned[: MAX_SNIPPET_LEN - 3] + "..."
    return cleaned


def _read_small_file(path: Path) -> str | None:
    """Read a regular file without following symlinks or blocking; None if it cannot be read."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(MAX_READ_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd != -1:
            os.close(fd)
    if len(data) > MAX_READ_BYTES:
        return None
    return data.decode("utf-8", errors="replace")


def split_code(markdown: str) -> tuple[list[str], str]:
    """Return the code segments of a Markdown document and the prose with code removed.

    Commands are only looked for in code (fenced blocks and inline spans), which keeps prose
    such as "make sure" from being read as a make target. Links are only looked for outside
    code, so an example link inside a code block is not checked.
    """
    code: list[str] = []
    prose: list[str] = []
    position = 0
    for match in _CODE.finditer(markdown):
        prose.append(markdown[position : match.start()])
        prose.append("\n")
        code.append(
            match.group("fenced") if match.group("fenced") is not None else match.group("inline")
        )
        position = match.end()
    prose.append(markdown[position:])
    return code, "".join(prose)


def read_origin_remote(repo_root: Path) -> Remote | None:
    """Return the origin remote from .git/config, or None if there is none or it is unreadable.

    The URL may carry credentials (https://user:token@host/...); only the host and the
    repository path are kept.
    """
    text = _read_small_file(repo_root / ".git" / "config")
    if text is None:
        return None
    in_origin = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_origin = _ORIGIN_SECTION.match(stripped) is not None
            continue
        if not in_origin:
            continue
        key, sep, value = stripped.partition("=")
        if sep and key.strip().lower() == "url":
            return parse_remote_url(value.strip().strip('"'))
    return None


def parse_remote_url(url: str) -> Remote | None:
    """Parse https, ssh, and scp-style git URLs into a Remote."""
    match = _REMOTE_URL.match(url.strip())
    if match is None:
        return None
    path = match.group(2).strip("/")
    if "/" not in path:
        return None
    return Remote(host=match.group(1).lower(), path=path.lower())


def read_make_targets(repo_root: Path) -> set[str] | None:
    """Targets declared in the root Makefile.

    Returns None when there is no Makefile, and a set holding only the wildcard "*" when the
    targets cannot be listed: the Makefile includes other files, or it is a symlink, too large,
    or unreadable.
    """
    for name in MAKEFILE_NAMES:
        path = repo_root / name
        if not os.path.lexists(path):
            continue
        text = _read_small_file(path)
        if text is None:
            return {"*"}  # present but not a readable regular file: cannot verify targets
        if _MAKE_INCLUDE.search(text):
            return {"*"}
        targets: set[str] = set()
        for match in _MAKE_TARGET.finditer(text):
            targets.update(match.group(1).split())
        return targets
    return None


def _drop_comment_lines(segment: str) -> str:
    """Remove shell comment lines so "# make sure ..." is not read as a make command."""
    return "\n".join(
        line for line in segment.splitlines() if not line.lstrip().lstrip("$ ").startswith("#")
    )


def _declared_scripts(summary: RepoSummary, kind: str) -> set[str] | None:
    manifests = [m for m in summary.manifests if m.kind == kind]
    if not manifests:
        return None
    return {name for manifest in manifests for name in manifest.scripts}


def _check_commands(
    code: list[str], summary: RepoSummary, repo_root: Path, warnings: list[str]
) -> None:
    node_scripts = _declared_scripts(summary, "package.json")
    composer_scripts = _declared_scripts(summary, "composer.json")
    make_targets: set[str] | None = None
    make_loaded = False

    for segment in map(_drop_comment_lines, code):
        for match in _NODE_RUN.finditer(segment):
            _check_script(match.group(0), match.group(1), node_scripts, "package.json", warnings)
        for match in _NODE_SHORTHAND.finditer(segment):
            script = match.group(1)
            if script == "start" and (repo_root / "server.js").is_file():
                continue  # npm start falls back to `node server.js`
            _check_script(match.group(0), script, node_scripts, "package.json", warnings)
        for match in _COMPOSER_RUN.finditer(segment):
            _check_script(
                match.group(0), match.group(1), composer_scripts, "composer.json", warnings
            )
        for match in _MAKE.finditer(segment):
            if not make_loaded:
                make_targets = read_make_targets(repo_root)
                make_loaded = True
            _check_make(match.group(1), make_targets, warnings)


def _check_script(
    command: str, script: str, declared: set[str] | None, manifest: str, warnings: list[str]
) -> None:
    command = _snippet(" ".join(command.split()))
    if declared is None:
        warnings.append(f"`{command}`: the repository has no {manifest}")
    elif script not in declared:
        warnings.append(f"`{command}`: no `{_snippet(script)}` script in {manifest}")


def _check_make(arguments: str, targets: set[str] | None, warnings: list[str]) -> None:
    named = []
    for token in arguments.split():
        if token.startswith("-") or "=" in token:
            continue
        if not re.fullmatch(r"[\w.\-/]+", token):
            break
        named.append(token)
    if not named:
        return
    if targets is None:
        warnings.append(f"`make {_snippet(' '.join(named))}`: the repository has no Makefile")
        return
    if "*" in targets:
        return
    for target in named:
        if target not in targets:
            warnings.append(
                f"`make {_snippet(target)}`: no `{_snippet(target)}` target in the Makefile"
            )


def _readme_base(repo_root: Path, readme_path: Path) -> Path:
    """Directory that relative links resolve against: the README's own, if inside the repo."""
    root = Path(os.path.abspath(repo_root))
    parent = Path(os.path.abspath(readme_path)).parent
    if parent == root or root in parent.parents:
        return parent
    return root


def _check_relative_link(
    destination: str, repo_root: Path, base: Path, warnings: list[str]
) -> None:
    path = unquote(destination.split("#", 1)[0].split("?", 1)[0])
    if not path:
        return
    root = Path(os.path.abspath(repo_root))
    start = root if path.startswith("/") else base
    target = Path(os.path.normpath(start / path.lstrip("/")))
    if target != root and root not in target.parents:
        warnings.append(f"link `{_snippet(destination)}` points outside the repository")
    elif not os.path.lexists(target):
        warnings.append(f"link `{_snippet(destination)}`: no such file in the repository")


def _github_owner_for(url: str, repo_name: str) -> tuple[str, str] | None:
    """Find "owner/name" in a GitHub or shields.io URL whose repository is this one, by name."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    segments = [s for s in parts.path.split("/") if s]
    if host == "img.shields.io":
        if not segments or segments[0] != "github":
            return None
        segments = segments[1:]
    elif host not in _GITHUB_HOSTS:
        return None
    for index in range(len(segments) - 1):
        name = segments[index + 1].lower().removesuffix(".git")
        if name == repo_name:
            return segments[index].lower(), name
    return None


def _check_github_url(
    url: str,
    repo_root: Path,
    repo_name: str,
    origin: Remote | None,
    warnings: list[str],
) -> None:
    workflow = re.search(r"/actions/workflows/([^/?#]+)/badge\.svg", url)
    if workflow and urlsplit(url).hostname in _GITHUB_HOSTS:
        name = unquote(workflow.group(1))
        if not (repo_root / ".github" / "workflows" / name).is_file():
            warnings.append(f"badge `{_snippet(url)}`: no workflow .github/workflows/{name}")

    found = _github_owner_for(url, repo_name)
    if found is None:
        return
    owner, name = found
    if origin is None:
        warnings.append(f"`{_snippet(url)}`: no origin remote to confirm the owner `{owner}`")
    elif origin.host != "github.com" or (owner, name) != (origin.owner, origin.name):
        warnings.append(f"`{_snippet(url)}` does not match the origin remote `{origin.path}`")


def _clone_source(arguments: str) -> str | None:
    """The repository argument of `git clone`: the first token that parses as a remote URL.

    Options and their values (`--depth 1`, `-b main`) are skipped. An explicit placeholder
    such as `<your-fork-url>` ends the search, since it is meant to be filled in.
    """
    for token in arguments.split():
        if "<" in token or "{" in token:
            return None
        if not token.startswith("-") and parse_remote_url(token) is not None:
            return token
    return None


def _check_clone_urls(code: list[str], origin: Remote | None, warnings: list[str]) -> None:
    for segment in code:
        for match in _GIT_CLONE.finditer(segment):
            url = _clone_source(match.group(1))
            if url is None:
                continue
            remote = parse_remote_url(url)
            if origin is None:
                warnings.append(f"`git clone {_snippet(url)}`: no origin remote to confirm it")
            elif remote != origin:
                warnings.append(
                    f"`git clone {_snippet(url)}` does not match the origin remote "
                    f"`{origin.host}/{origin.path}`"
                )


def _destinations(prose: str) -> list[str]:
    found: list[tuple[int, str]] = []
    for pattern in (_INLINE_DESTINATION, _REFERENCE_DEFINITION, _HTML_ATTRIBUTE):
        found.extend((m.start(), m.group(1)) for m in pattern.finditer(prose))
    return [destination for _, destination in sorted(found)]


def check_draft(
    markdown: str, summary: RepoSummary, repo_root: Path, readme_path: Path
) -> list[str]:
    """Return one warning per reference in the draft that the repository does not support.

    Warnings are in document order, deduplicated, and capped at MAX_WARNINGS (with a final
    line counting the rest). An empty list means nothing suspicious was found, not that the
    draft is correct.
    """
    code, prose = split_code(markdown)
    origin = read_origin_remote(repo_root)
    repo_name = origin.name if origin is not None else summary.root_name.lower()
    base = _readme_base(repo_root, readme_path)

    warnings: list[str] = []
    _check_commands(code, summary, repo_root, warnings)
    _check_clone_urls(code, origin, warnings)
    for destination in _destinations(prose):
        if destination.startswith("#"):
            continue
        if destination.startswith("//"):
            destination = "https:" + destination
        if _SCHEME.match(destination):
            if destination.lower().startswith(("http://", "https://")):
                _check_github_url(destination, repo_root, repo_name, origin, warnings)
            continue
        _check_relative_link(destination, repo_root, base, warnings)

    unique = list(dict.fromkeys(warnings))
    if len(unique) > MAX_WARNINGS:
        hidden = len(unique) - MAX_WARNINGS
        unique = unique[:MAX_WARNINGS] + [f"... and {hidden} more"]
    return unique
