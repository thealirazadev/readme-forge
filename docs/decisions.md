# Design decisions

## 1. Send a bounded summary, never the repository

The model never sees source files. `scan_repo` collects paths, extensions, and sizes, and reads
file bodies only for recognized manifests (`package.json`, `pyproject.toml`, `go.mod`, and the
rest of `RECOGNIZED_MANIFESTS`). `build_summary` turns that into a `RepoSummary` and
`_enforce_size_cap` keeps its serialized JSON under `MAX_SUMMARY_BYTES` (20 KB), dropping the
least essential data first: scan notes, then top-level names, entry points, scripts, extra
manifests, and finally languages. Lists and strings have their own caps as well. This keeps the
prompt small and its cost predictable no matter how large the repository is, and it limits what
leaves the machine to structure and manifest fields.

## 2. Filter before reading, not after

Ignore rules are applied during the walk. Built-in directories (`.git`, `node_modules`,
virtualenvs, `dist`, `build`, caches) are pruned from `os.walk` so they are never descended into,
and every `.gitignore` in the tree is parsed with `pathspec` using gitwildmatch semantics
instead of hand-rolled globbing. As in git, each file's patterns are relative to its own
directory and a deeper file overrides a shallower one, so `web/.gitignore` can ignore `web/out/`
and a nested `!keep.log` can re-include what the root ignored. Directories are matched with a
trailing slash so patterns like `build/` prune whole subtrees. Secret names (`.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa`, `*.p12`, `credentials`,
`secrets.*`) and anything over 500 KB are rejected on their name and `stat` size alone, so their
contents are never opened. A file that cannot be stat'ed or read is recorded as a note and
skipped; one bad file never aborts the scan.

Files are classified with `lstat` before anything is opened. A symlink is followed only when it
resolves to a regular file inside the repository, so a cloned repository cannot point
`package.json` at `~/.aws/credentials` or another file elsewhere on disk and have it read into
the prompt. FIFOs, sockets, and device files are skipped: a FIFO would block the walk forever
and `/dev/zero` reports a size of 0 while streaming bytes without end. Manifest and `.gitignore`
reads go through `read_text_bounded`, which opens non-blocking, re-checks that the open
descriptor is a regular file, and reads at most `MAX_FILE_SIZE + 1` bytes, so a file that grows
between the stat and the read cannot blow past the size cap.

## 3. Top-level structure comes from scanned files only

The summary's `top_level` list was originally a raw listing of the root directory. That leaked
exactly the names the scanner had filtered out: `node_modules`, `dist`, `build`, `.env`, and
skipped binaries all reached the prompt. `_detect_top_level` now derives the list from the first
path component of files that survived the scan, and a test asserts that ignored, secret, and
oversized paths never appear there.

## 4. Same tree in, same summary out

The walk sorts directory and file names, languages are sorted by weight then name, manifests by
path, and `to_json` uses `sort_keys=True`. A deterministic summary makes the prompt reproducible,
makes tests stable, and means two runs on an unchanged repository send the same request.

## 5. Parse the common manifests, tolerate bad ones

`package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`, `composer.json`, `pubspec.yaml`,
`Gemfile`, `requirements.txt`, and `setup.cfg` have parsers. `pyproject.toml` reads `[project]`
first and falls back to `[tool.poetry]`, so Poetry projects get their name, dependencies, and
scripts too. `requirements.txt` keeps only project names: option lines and URLs are skipped,
since they can carry index credentials. `setup.cfg` is read with `configparser` with
interpolation off, and `attr:`/`file:` directives are dropped rather than passed on as values.
`setup.py`, `build.gradle`, and `pom.xml` are listed as manifests with no fields, so the model
knows the build tool without any of them being executed or parsed. JSON manifests use `json`,
`pubspec.yaml` uses PyYAML's `safe_load`, and the `Gemfile` is read with a line parser that picks
up `gem "name"` declarations without evaluating any Ruby. Each manifest's `license` field is kept
when it is a short identifier (`MIT`, `MIT OR Apache-2.0`, `{text = "MIT"}`); a full text or a
`{file = ...}` reference is dropped. The license file itself (`LICENSE`, `LICENCE`, `COPYING`,
and the `.txt`/`.md` variants) is identified from the wording of its first few kilobytes and
reported as the summary's `license` SPDX id, so the license section and badge are not guessed.
The file is opened without following symlinks and must be a regular file. A malformed manifest
(bad JSON, TOML, or YAML, or a document whose top level is not a mapping) is skipped with a note
rather than failing the run, and fields of the wrong type are dropped instead of raising. TOML is read with the stdlib
`tomllib` on Python 3.11+ and the `tomli` backport on 3.10, which is pinned with an environment
marker so 3.11+ installs do not pull it in.

## 6. The write gate is a pure decision function

`decide_write_action(exists, overwrite, dry_run)` returns `WRITE`, `PROMPT`, or `SKIP`, and the
CLI acts on the result. Keeping the decision separate from I/O makes every row of the table
testable without a terminal. `--dry-run` wins over `--overwrite`. An existing file without
`--overwrite` prompts with a default of No, and declining exits 0 having written nothing. When a
prompt is needed but stdin is not a TTY, the CLI refuses with exit code 4 and tells the user to
pass `--overwrite` instead of hanging on input that will never arrive. A consequence is that
piping `n` into the prompt also exits 4, because piped stdin is never interactive; the
interactive decline path is covered by tests.

## 7. Write atomically, create the directory, never follow a link

`--output docs/README.md` into a folder that did not exist used to fail with an `OSError` and
exit 1. `write_readme` now calls `mkdir(parents=True, exist_ok=True)` on the output's parent right
before writing, after the write gate has approved the write, so a refused or dry run still
creates nothing.

The draft is written to a temporary file in the same directory, flushed with `fsync`, and moved
over the target with `os.replace`, so a write that fails or is interrupted leaves the previous
README untouched rather than truncated, and no temporary file is left behind. An existing file
keeps its permission bits; a new one gets the usual umask-based mode rather than the 0600 of a
temporary file. If the output path is a symlink the write is refused (exit 1), whether or not
its target exists: a cloned repository could ship `README.md` as a link to `~/.bashrc` or to a
missing `~/.ssh/authorized_keys`, and writing through it would overwrite or create that file.

## 8. Typed errors map to exit codes and one-line messages

Every expected failure is a `ReadmeForgeError` subclass carrying its own `exit_code`: 2 for usage
errors and non-directory paths, 3 for API errors, 4 for a refused overwrite, 1 for write
failures. Anthropic SDK exceptions are translated by `map_anthropic_error` so an invalid key
(401), a rate limit (429), a connection or timeout failure, and other HTTP errors each produce a
distinct actionable message. A last-resort `except Exception` around the whole run turns a
genuine bug into exit 1 with a friendly line. Tracebacks are printed only with `--verbose`.

## 9. Key handling and ordering of checks

The API key is read from `ANTHROPIC_API_KEY`, with a `.env` found from the current working
directory upward read through `python-dotenv`, and there is no fallback value. Only
`ANTHROPIC_API_KEY` and `README_FORGE_MODEL` are taken from that file, and never over a
variable that is already set: the working directory is often the repository being documented,
which may not be trusted, and a `.env` there that set `ANTHROPIC_BASE_URL` (which the SDK
reads) or a proxy variable would send the key to another host. The file is read before the
model id is resolved, so `README_FORGE_MODEL` in it counts. The search starts at the working directory on purpose: a
bare `load_dotenv()` searches from the calling module's file, which for an installed copy is
`site-packages`, so a `.env` next to the user would never be found. It is passed straight to the SDK client and never printed. The key is
looked up only after scanning, so `--summary-json` and the empty-repository path (which exits 0
with a message instead of calling the API with nothing useful) work without a key. The model id
resolves as `--model`, then `README_FORGE_MODEL`, then the built-in default.

## 10. Logging is scoped to the package logger

`configure_logging` sets the level on the `readme_forge` logger only and disables propagation.
An earlier version used `logging.basicConfig`, which configures the root logger; under
`--verbose` that switched on DEBUG output from third-party libraries (markdown-it internals)
and buried the tool's own messages. User-facing output goes through rich consoles and is kept
separate from logs.

## 11. Color is optional and never carries meaning alone

`resolve_color` disables color whenever `NO_COLOR` is set to any value, and otherwise enables it
only when stdout is a TTY, so redirected output contains no ANSI codes. Errors are printed through
a dedicated stderr rich `Console`, which gives the red `Error:` prefix under color and the plain
prefix without it, with no hand-written escape codes. Every state also has a text form:
`Error:`, `OK:`, `(exists)`, `(new file)`.

## 12. Reproducible installs

Runtime and dev dependencies are pinned with `==` in `pyproject.toml`, and `requirements.lock`
pins the full transitive set. CI installs the lockfile first and then the package with its dev
extras, on Python 3.10 and 3.12, so the lowest supported version is always exercised. Coverage
is part of every `pytest` run through `addopts`, with `fail_under = 90` in the coverage config.

## 13. Redact credentials in manifest values

Secret files are never opened, but manifests are, and their values reach the prompt verbatim.
Real manifests carry credentials more often than they should: `"deploy": "NPM_TOKEN=... npm
publish"`, a pip dependency installed from `git+https://bot:token@github.com/...`, or a curl
script with an `Authorization: Bearer` header. `redact.py` masks these with `REDACTED` while
keeping the surrounding command, so the model can still say what `deploy` does. It matches
vendor token prefixes, private key blocks, URL passwords, `Authorization` headers, `NAME=value`
where the name contains token, secret, password, api key, access key, or credential, and the
value of flags with such names. References such as `$TOKEN`, `${TOKEN}`, or `{{ secrets.X }}`
are left alone because they are not secrets themselves. To keep false positives on prose low,
`name: value` counts only without a space after the colon, `==` pins are skipped, and a flag
value given after a space is masked only when it looks like a token (eight or more characters
mixing letters and digits). Redaction runs before truncation so a token cut at the length limit
is still recognized, and the summary gains a note naming each manifest that had a value masked.

A later review found common shapes that still passed: `curl -u user:password`, `MYSQL_PWD=`,
`mysql -ppassword`, `docker login -p password`, a secret header such as `-H 'X-Api-Key: ...'`,
Slack and Discord webhook URLs (the URL is the credential), and SendGrid keys. They are masked
now. `-u` and `-p` mean a user, a port or a project name in most other tools, so those two are
matched only after the command that makes them a password (`-p` case-sensitively, since
`mysql -P` is the port), and header-shaped text counts only inside `-H`/`--header`.

Each manifest's own scripts are capped at the same 30 entries as the merged map, script names
and dependency strings are truncated like every other string, and the size cap can trim the last
remaining manifest's scripts and dependencies. Before this, one `package.json` with a thousand
scripts produced a 425 KB summary against the 20 KB cap.
