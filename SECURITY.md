# Security policy

## Supported versions

Only the latest release (0.1.0, the version in `pyproject.toml`) on `main` receives security
fixes.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting
(Security tab, "Report a vulnerability") or email thealirazadev@gmail.com with the
steps to reproduce. You should get a reply within 72 hours.

## How readme-forge protects your code and key

- The Anthropic API key is read from `ANTHROPIC_API_KEY` (or a local `.env`) and is not written
  to the output.
- Files matching secret patterns (`.env`, `*.pem`, `id_rsa`, `secrets.*`, and similar) are
  skipped during the scan.
- Ignored paths from `.gitignore` and large binaries are left out of the summary sent to the
  model.
- Manifest values that look like credentials (inline tokens in scripts, passwords in URLs and
  in `curl -u`, `mysql -p`, `docker login -p`, `twine -p`, `sshpass -p` or `redis-cli -a`,
  values set with `npm config set` and similar, `Authorization` and other secret headers,
  Slack and Discord webhook URLs, and vendor-prefixed keys such as `ghp_`, `sk-ant-`, `AKIA`,
  `npm_`, `SG.`) are replaced with `REDACTED` before the summary is built. This is pattern
  matching, not a guarantee: a secret with no recognizable shape can still get through, so keep
  credentials out of committed manifests.
- The draft is model output written from that untrusted summary, so terminal escape sequences,
  other control characters and bidirectional overrides are removed from it before it is
  previewed or written.
- A structured summary of the repository is sent to the Claude API to draft the README, so do
  not run it on private code you are not allowed to share with that service.
- The draft is shown as a preview. Nothing is written to disk without confirmation, and an
  existing README is replaced only with `--overwrite`.
