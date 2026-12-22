"""Mask credentials in manifest values before they are sent to the API.

Secret files are never read, but manifests are, and their values are copied verbatim into
the prompt: a ``deploy`` script with an inline token, a pip dependency installed from
``https://user:token@host/...``, or an ``Authorization`` header in a curl command would all
leave the machine. Each rule below keeps the surrounding text so the model still sees what
the command does, and replaces only the secret with ``REDACTED``.
"""

from __future__ import annotations

import re

REDACTED = "REDACTED"

# Tokens with a recognizable vendor prefix. Matched anywhere in a value.
_TOKEN_PATTERNS = (
    r"sk-ant-[A-Za-z0-9_-]{16,}",  # Anthropic
    r"sk-(?:proj-)?[A-Za-z0-9_-]{32,}",  # OpenAI
    r"gh[pousr]_[A-Za-z0-9]{30,}",  # GitHub
    r"github_pat_[A-Za-z0-9_]{30,}",  # GitHub fine-grained
    r"glpat-[A-Za-z0-9_-]{20,}",  # GitLab
    r"xox[abposr]-[A-Za-z0-9-]{10,}",  # Slack
    r"(?:AKIA|ASIA)[0-9A-Z]{16}",  # AWS access key id
    r"AIza[0-9A-Za-z_-]{35}",  # Google API key
    r"npm_[A-Za-z0-9]{36}",  # npm
    r"pypi-[A-Za-z0-9_-]{50,}",  # PyPI
    r"(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}",  # Stripe
    r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",  # JWT
    r"SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}",  # SendGrid
)
_TOKEN = re.compile(r"\b(?:" + "|".join(_TOKEN_PATTERNS) + r")")

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)

# scheme://user:password@host -> scheme://user:REDACTED@host (and scheme://token@host).
# The scheme is bounded, like every name part below: unbounded, each position of a long dotted
# or dashed run (a minified script) re-scanned the rest of the value, which is quadratic.
_URL_USERINFO = re.compile(
    r"(?P<prefix>\b[a-z][a-z0-9+.-]{0,31}://)(?P<userinfo>[^\s/@'\"]+)@", re.I
)

# Authorization: Bearer <token>, including inside curl -H "..."
_AUTH_HEADER = re.compile(
    r"(?P<prefix>\bauthorization\s*[:=]\s*(?:bearer|basic|token|digest)?\s*)(?P<value>[^\s'\"]+)",
    re.I,
)

_SECRET_WORD = (
    r"(?:token|secret|passw(?:or)?d|pwd|api[_-]?key|access[_-]?key|private[_-]?key|credentials?)"
)
_NAME_PART = r"[A-Za-z0-9_.-]{0,64}"
_SECRET_NAME = _NAME_PART + _SECRET_WORD + _NAME_PART

# Webhook URLs are themselves the credential: anyone holding one can post to the channel.
_WEBHOOK_URL = re.compile(
    r"(?P<prefix>https://(?:hooks\.slack\.com/(?:services|workflows|triggers)/"
    r"|(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/))(?P<value>[A-Za-z0-9/_-]+)",
    re.I,
)

# X-Api-Key: value inside curl -H/--header. Header-shaped text elsewhere is left alone, so prose
# such as "Password: reset flows" is not touched.
_SECRET_HEADER = re.compile(
    r"(?P<prefix>(?<![A-Za-z0-9_-])(?:-H|--header)(?:\s+|=)?['\"]?" + _SECRET_NAME + r"\s*:\s*)"
    r"(?P<value>[^\s'\"]+)",
    re.I,
)

# Options whose meaning depends on the command: curl -u/--user user:password, docker or podman
# login -p password, mysql -ppassword (attached; a bare -p prompts instead), twine and sshpass
# -p password, and redis-cli -a password. Elsewhere -u is a user or user:group, -p a port or
# project name and -a anything at all, so they are matched only after the command that gives
# them that meaning. The gap between the command and its option is bounded: unbounded, every
# occurrence of the command word re-scanned the rest of the value, so a long script naming it
# often (a minified bundle, a chain of mysql calls) took seconds.
_COMMAND_PASSWORD = re.compile(
    r"(?P<prefix>\bcurl\b[^;&|\n]{0,512}?\s(?:-u|--user)(?:\s+|=)['\"]?[^\s:'\"]+:)"
    r"(?P<value>[^\s'\"]+)"
    r"|(?P<login>\b(?:docker|podman)\s+login\b[^;&|\n]{0,512}?\s(?-i:-p)\s+['\"]?)(?P<lvalue>[^\s'\"]+)"
    r"|(?P<mysql>\b(?:mysql|mysqldump|mysqladmin|mariadb)\b[^;&|\n]{0,512}?\s(?-i:-p))(?P<mvalue>[^\s'\"]+)"
    r"|(?P<short>\b(?:twine|sshpass)\b[^;&|\n]{0,512}?\s(?-i:-p)\s+['\"]?)(?P<svalue>[^\s'\"]+)"
    r"|(?P<redis>\bredis-cli\b[^;&|\n]{0,512}?\s(?-i:-a)\s+['\"]?)(?P<rvalue>[^\s'\"]+)",
    re.I,
)

# `npm config set //registry.npmjs.org/:_authToken VALUE`, `yarn config set npmAuthToken VALUE`,
# `aws configure set aws_secret_access_key VALUE`: the value follows the key after a space, so
# no assignment rule sees it. Masked only when the key names a secret.
_CONFIG_SET = re.compile(
    r"(?P<prefix>\b(?:config|configure)\s+set\s+['\"]?(?P<key>[^\s'\"=]{1,128})['\"]?\s+['\"]?)"
    r"(?P<value>[^\s'\"]+)",
    re.I,
)
_SECRET_KEY_NAME = re.compile(_SECRET_WORD, re.I)

# NAME=value (NPM_TOKEN=abc, password=hunter2) where NAME looks like a secret. "==" is skipped so
# a pinned dependency such as token-utils==1.0 is left alone, and ":" counts only when the value
# follows directly, so prose like "Password: reset flows" is not touched.
# The match starts at the secret word, so the rest of a long name stays outside it unchanged.
_ASSIGNMENT = re.compile(
    r"(?P<prefix>" + _SECRET_WORD + _NAME_PART + r"(?:\s*=(?!=)\s*|:(?=[^\s/]))(?P<quote>['\"]?))"
    r"(?P<value>[^\s'\"]+)",
    re.I,
)

# --token=value, --password "value". A value after a space is masked only when it looks like a
# secret, because flags such as --password-stdin or --no-token take no value at all.
_FLAG = re.compile(
    r"(?P<prefix>(?<![A-Za-z0-9_-])--?(?P<name>" + _SECRET_NAME + r")(?P<sep>=|\s+)"
    r"(?P<quote>['\"]?))(?P<value>[^\s'\"]+)",
    re.I,
)

# A value that only refers to a secret held elsewhere is kept: $TOKEN, ${TOKEN}, %TOKEN%,
# $(cat file), {{ secrets.X }}, <token>.
_REFERENCE = re.compile(r"^(?:\$|%[A-Za-z_]|\{\{|<|\()")

# A lone userinfo (https://<token>@host) is masked only when it is long enough to be a token,
# so ssh://git@host and https://user@host keep their user name.
_MIN_LONE_TOKEN_LEN = 16


def _looks_like_secret(value: str) -> bool:
    return (
        len(value) >= 8
        and not value.startswith(("-", "/", "."))
        and any(c.isalpha() for c in value)
        and any(c.isdigit() for c in value)
    )


def _mask_userinfo(match: re.Match[str]) -> str:
    userinfo = match.group("userinfo")
    user, sep, password = userinfo.partition(":")
    if sep:
        if _REFERENCE.match(password) or password == REDACTED:
            return match.group(0)
        return f"{match.group('prefix')}{user}:{REDACTED}@"
    if _REFERENCE.match(userinfo) or len(userinfo) < _MIN_LONE_TOKEN_LEN:
        return match.group(0)
    return f"{match.group('prefix')}{REDACTED}@"


def _mask_value(match: re.Match[str]) -> str:
    value = match.group("value")
    if _REFERENCE.match(value) or value == REDACTED:
        return match.group(0)
    return f"{match.group('prefix')}{REDACTED}"


def _mask_flag(match: re.Match[str]) -> str:
    if match.group("sep") != "=" and not match.group("quote"):
        if not _looks_like_secret(match.group("value")):
            return match.group(0)
    return _mask_value(match)


def _mask_config_set(match: re.Match[str]) -> str:
    if not _SECRET_KEY_NAME.search(match.group("key")):
        return match.group(0)
    return _mask_value(match)


def _mask_command_password(match: re.Match[str]) -> str:
    for prefix, value in (
        ("prefix", "value"),
        ("login", "lvalue"),
        ("mysql", "mvalue"),
        ("short", "svalue"),
        ("redis", "rvalue"),
    ):
        secret = match.group(value)
        if secret is None:
            continue
        if _REFERENCE.match(secret) or secret == REDACTED:
            return match.group(0)
        return f"{match.group(prefix)}{REDACTED}"
    return match.group(0)


def redact(value: str) -> str:
    """Return value with anything that looks like a credential replaced by REDACTED."""
    value = _PRIVATE_KEY.sub(REDACTED, value)
    value = _TOKEN.sub(REDACTED, value)
    value = _WEBHOOK_URL.sub(_mask_value, value)
    value = _URL_USERINFO.sub(_mask_userinfo, value)
    value = _COMMAND_PASSWORD.sub(_mask_command_password, value)
    value = _CONFIG_SET.sub(_mask_config_set, value)
    value = _SECRET_HEADER.sub(_mask_value, value)
    value = _AUTH_HEADER.sub(_mask_value, value)
    value = _ASSIGNMENT.sub(_mask_value, value)
    value = _FLAG.sub(_mask_flag, value)
    return value
