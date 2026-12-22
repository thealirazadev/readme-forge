# Changelog

## Unreleased

### Changed
- A new README is no longer written without asking in a terminal: after the preview,
  `Write README.md? [Y/n]` asks first (Enter writes it), as the README always said.
  Scripts and CI (stdin not a terminal) still get the new file written without a prompt, and
  `--overwrite` now skips this prompt too.

### Added
- Exit codes and error formatting, plus complete help text and usage examples.
- `--quiet` and `--verbose` output levels, and color is disabled by `NO_COLOR` and when output is
  not a terminal.
- Pinned lockfile for reproducible installs.
- CI runs lint, the format check, and tests on every push and pull request, with a 90 percent
  coverage gate.
- Fields are extracted from `Cargo.toml`, `composer.json`, `pubspec.yaml`, and `Gemfile`, as
  the README already listed.

### Fixed
- Only `ANTHROPIC_API_KEY` and `README_FORGE_MODEL` are read from `.env`. Every name in it was
  loaded, so a `.env` committed to the repository being documented could set
  `ANTHROPIC_BASE_URL` or a proxy and send the API key to another host. `README_FORGE_MODEL`
  in `.env` also counts now; it was read only after the model had been chosen.
- Terminal escape sequences, other control characters and bidirectional overrides in the
  drafted README are removed before it is previewed or written. A manifest value that steered
  the model could otherwise have cleared the screen or hidden a link target in the file.
- A long manifest value that names `curl`, `mysql` or another command with a password option
  many times took seconds to redact; the search after each command word is now bounded.
- Passwords given to `twine -p`, `sshpass -p` and `redis-cli -a`, and secrets set with
  `npm config set`, `yarn config set` or `aws configure set` (the value after the key, with no
  `=`), are masked before the summary is sent; before, they reached the prompt as written.
- Upgraded certifi, docutils, and urllib3 in `requirements.lock` to resolve security
  advisories; CI installs from that file.
- An MPL-2.0 license file was reported as AGPL-3.0, an EPL-2.0 one as GPL-2.0, and the old
  LGPL-2.0 as GPL-2.0, because those texts name GNU licenses near the top. Each is now
  recognized as itself, so the drafted license section and badge are right.
- Redacting a long manifest value (a minified script of tens of kilobytes) took minutes,
  because several credential patterns re-scanned the rest of the value from every position.
  It is now linear in the value's length.
- A path or error message holding square brackets, such as `docs[/]`, is printed as written.
  Rich read it as markup, so the error for such a path crashed with a traceback and an
  `--output` path with `[red]` in it lost those characters from the preview.
- `--verbose` prints the scan notes (skipped secret, large, ignored-by-symlink and malformed
  files) as `--help` and the README promised; they were collected but never shown.
- A manifest nested thousands of levels deep is skipped with a note like any malformed
  manifest, instead of ending the whole run with "unexpected error: maximum recursion depth".
- Makefile targets are read one line at a time: a directive such as `export FOO` was taken as
  targets `export` and `FOO`, and a Makefile with many colon-less lines or a long run of
  spaces made the draft check take minutes.
- Credentials in `curl -u user:password`, `MYSQL_PWD=`, `mysql -ppassword`, `docker login -p`,
  secret headers such as `-H 'X-Api-Key: ...'`, Slack and Discord webhook URLs, and SendGrid keys
  are now redacted before the summary is sent to the API.
- The summary size cap no longer re-serializes the summary once per dropped item: a
  repository with 4,000 skipped large files took about 6 s to summarize (about 20 s with 4,000
  dependencies as well), and now takes well under a second with the same result.
- `pyproject.toml` `[project]` dependencies are reported by name, like every other manifest,
  instead of as full requirement strings with pins, markers, and direct URLs.
- A comment in `go.mod` is no longer read as a dependency or as part of the module name.
- An unknown model id says to check `--model` or `README_FORGE_MODEL` instead of only
  reporting HTTP 404.
- The README installed `readme-forge` from PyPI, where it is not published. It now installs
  from this repository.
- A `.env` in the working directory is now found when the tool is installed (it was searched
  for relative to the installed package).
- CircleCI (`.circleci/`) is detected as CI.
- A manifest whose top level is not an object, or whose fields have the wrong type, is skipped
  or trimmed instead of aborting the run.
- `--output` creates missing parent directories.
- The summary lists only scanned top-level paths, so ignored paths never reach the prompt.
- Upgraded black, setuptools, and wheel to resolve security advisories.

## 0.1.0

Scans a repository, drafts a `README.md` with the Claude API, and shows a preview that you
confirm before anything is written, with `--output`, `--overwrite`, `--dry-run`, and `--sections`.
