"""Tests for masking credentials in manifest values before they reach the prompt."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from readme_forge.detect import parse_manifests
from readme_forge.redact import REDACTED, redact
from readme_forge.scanner import scan_repo
from readme_forge.summary import build_summary

# Assembled at runtime so this file never holds anything a secret scanner would flag.
NPM_UUID_TOKEN = "4f6b1c2e-8a3d-" + "4e9f-b1c2-3d4e5f6a7b8c"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("NPM_TOKEN=abc123def npm publish", "NPM_TOKEN=REDACTED npm publish"),
        ("export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE", "export AWS_ACCESS_KEY_ID=REDACTED"),
        ("password:hunter2", "password:REDACTED"),
        ("mysql -u root --password=hunter2 db", "mysql -u root --password=REDACTED db"),
        ("deploy --token abcd1234efgh", "deploy --token REDACTED"),
        ('deploy --api-key "plain words"', 'deploy --api-key "REDACTED words"'),
        (
            'curl -H "Authorization: Bearer abcdef123456" https://api.example.com',
            'curl -H "Authorization: Bearer REDACTED" https://api.example.com',
        ),
        (
            "pkg @ git+https://user:s3cr3t@github.com/org/repo",
            "pkg @ git+https://user:REDACTED@github.com/org/repo",
        ),
        ("postgres://app:pa55@localhost:5432/db", "postgres://app:REDACTED@localhost:5432/db"),
        (
            "git clone https://ghp_abcdefghijklmnopqrstuvwxyz0123456789@github.com/o/r",
            "git clone https://REDACTED@github.com/o/r",
        ),
        (
            "git clone https://0123456789abcdef0123@git.example.com/o/r",
            "git clone https://REDACTED@git.example.com/o/r",
        ),
        ("use sk-ant-api03-abcdefghijklmnopqrstuvwxyz here", "use REDACTED here"),
        ("xoxb-1234567890-abcdefghij", REDACTED),
        ("AIza" + "A" * 35, REDACTED),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlMTIz", REDACTED),
        (
            'echo "-----BEGIN RSA PRIVATE KEY-----\nMIIB\n-----END RSA PRIVATE KEY-----"',
            'echo "REDACTED"',
        ),
        # Shapes that used to pass through to the prompt unchanged.
        (
            "curl -u admin:hunter2pass https://api.example.com/deploy",
            "curl -u admin:REDACTED https://api.example.com/deploy",
        ),
        ("curl --user deploy:S3cr3tPass99 https://x", "curl --user deploy:REDACTED https://x"),
        ("curl --user=deploy:S3cr3tPass99 https://x", "curl --user=deploy:REDACTED https://x"),
        ("MYSQL_PWD=rootpass123 mysql -u root", "MYSQL_PWD=REDACTED mysql -u root"),
        (
            "docker login -p Hunter2Hunter2 registry.example.com",
            "docker login -p REDACTED registry.example.com",
        ),
        (
            "curl -H 'X-Api-Key: 0123456789abcdef0123' https://x",
            "curl -H 'X-Api-Key: REDACTED' https://x",
        ),
        (
            'curl --header "X-Auth-Token: abc123def456" https://x',
            'curl --header "X-Auth-Token: REDACTED" https://x',
        ),
        (
            "curl -d @m.json https://hooks.slack.com/services/T0123ABCD/B0456EFGH/abcdefghijklmn",
            "curl -d @m.json https://hooks.slack.com/services/REDACTED",
        ),
        (
            "curl https://discord.com/api/webhooks/123456789012345678/AbCdEfGh0123456789",
            "curl https://discord.com/api/webhooks/REDACTED",
        ),
        ("SG." + "a" * 22 + "." + "b" * 43, REDACTED),
        ("mysql -u root -proot123 db", "mysql -u root -pREDACTED db"),
        (
            "twine upload -u __token__ -p Hunter2Hunter2 dist/*",
            "twine upload -u __token__ -p REDACTED dist/*",
        ),
        ("sshpass -p Hunter2Hunter2 ssh host", "sshpass -p REDACTED ssh host"),
        ("redis-cli -h cache -a Hunter2Hunter2 ping", "redis-cli -h cache -a REDACTED ping"),
        (
            "npm config set //registry.npmjs.org/:_authToken " + NPM_UUID_TOKEN,
            "npm config set //registry.npmjs.org/:_authToken REDACTED",
        ),
        ("yarn config set npmAuthToken abc123def456", "yarn config set npmAuthToken REDACTED"),
        (
            "aws configure set aws_secret_access_key wJalrXUtnFEMIK7MDENGbPxRfiCY9Kq2",
            "aws configure set aws_secret_access_key REDACTED",
        ),
    ],
)
def test_redact_masks_credentials(value: str, expected: str) -> None:
    assert redact(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "API_KEY=$API_KEY node server.js",
        "TOKEN=${TOKEN} ./deploy.sh",
        "curl -H 'Authorization: Bearer $GITHUB_TOKEN' https://api.github.com",
        "deploy --token {{ secrets.DEPLOY }}",
        "git clone ssh://git@github.com/org/repo",
        "git clone https://user@github.com/org/repo",
        "docker login --password-stdin",
        "deploy --token-file ./secrets/token",
        "token-utils==1.0",
        "Password: reset flows for your users",
        "Manage API keys and tokens for your team",
        "jest --passWithNoTests",
        "webpack --mode production",
        "https://registry.npmjs.org/",
        "curl -u $USER:$TOKEN https://x",
        "mysql -u root -p mydb",
        "mysql -h db -P3306 -u root mydb",
        "docker run -u 1000:1000 -p 8080:80 img",
        "ssh -p 2222 host",
        "curl -H 'Accept: application/json' https://x",
        "curl -H 'X-Api-Key: $API_KEY' https://x",
        "https://hooks.slack.com/services/",
        "npm config set registry https://registry.example.com/",
        "aws configure set region eu-west-1",
        "npm config set //registry.npmjs.org/:_authToken $NPM_TOKEN",
        "tar -a -cf out.tar.gz src",
        "twine check dist/*",
    ],
)
def test_redact_leaves_ordinary_values_alone(value: str) -> None:
    assert redact(value) == value


def test_redact_is_idempotent() -> None:
    once = redact("NPM_TOKEN=abc123def https://u:p@h.example.com")
    assert redact(once) == once


def test_summary_redacts_manifest_values_and_notes_it(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps(
            {
                "name": "svc",
                "description": "Service. Set password=hunter2 to log in.",
                "scripts": {
                    "deploy": "NPM_TOKEN=npm_" + "a" * 36 + " npm publish",
                    "test": "jest",
                },
            }
        )
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "py"\n'
        'description = "Pull with GH_TOKEN=ghs_' + "c" * 36 + '"\n'
        'dependencies = ["lib @ git+https://bot:ghs_' + "b" * 36 + '@github.com/o/lib"]\n'
    )
    scan = scan_repo(tmp_path)
    manifests = parse_manifests(scan.manifest_contents, scan.notes)

    summary = build_summary(tmp_path, scan.files, [], manifests, scan.notes)
    payload = summary.to_json()

    assert "hunter2" not in payload
    assert "a" * 36 not in payload
    assert "b" * 36 not in payload
    assert "c" * 36 not in payload
    assert summary.scripts["deploy"] == "NPM_TOKEN=REDACTED npm publish"
    assert summary.scripts["test"] == "jest"
    assert "redacted credential-like values in package.json" in summary.notes
    assert "redacted credential-like values in pyproject.toml" in summary.notes


def test_summary_without_credentials_adds_no_note(fixtures_dir: Path) -> None:
    scan = scan_repo(fixtures_dir / "node_repo")
    manifests = parse_manifests(scan.manifest_contents, scan.notes)
    summary = build_summary(fixtures_dir / "node_repo", scan.files, [], manifests, scan.notes)
    assert not any("redacted" in note for note in summary.notes)


@pytest.mark.parametrize(
    "value",
    [
        "a." * 20_000,
        "token" * 8_000,
        "-Ha." * 10_000,
        "-a." * 13_000,
        "a+" * 20_000,
        "config set " * 4_000,
        "mysql " * 7_000,
        "curl " * 8_000,
    ],
    ids=[
        "dotted",
        "secret-word-run",
        "header-flags",
        "dashed",
        "scheme-like",
        "config-set",
        "command-words",
        "curl-words",
    ],
)
def test_long_values_are_redacted_in_linear_time(value: str) -> None:
    # A minified script can be tens of kilobytes; patterns that re-scanned the rest of the
    # value from every position took minutes on 40 KB.
    started = time.perf_counter()
    redact(value + " NPM_TOKEN=abc123def")
    assert time.perf_counter() - started < 2


def test_a_long_name_before_the_secret_word_is_still_redacted() -> None:
    name = "MY_" * 30 + "TOKEN"
    assert redact(f"{name}=abc123def") == f"{name}={REDACTED}"
