"""Config dataclass and resolution of model, sections, and color from flags/env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, find_dotenv

from readme_forge.api import DEFAULT_MODEL

# The only names read from a .env file.
ENV_FILE_KEYS = ("ANTHROPIC_API_KEY", "README_FORGE_MODEL")

DEFAULT_SECTIONS = [
    "overview",
    "features",
    "tech stack",
    "prerequisites",
    "installation",
    "usage",
    "project structure",
    "license",
]


@dataclass
class Config:
    target_path: Path
    output_path: Path
    overwrite: bool
    dry_run: bool
    model: str
    sections: list[str]
    quiet: bool
    verbose: bool
    color: bool


def load_env_file() -> list[str]:
    """Set ANTHROPIC_API_KEY and README_FORGE_MODEL from the nearest .env, where unset.

    The file is found from the working directory upward, which is often the repository being
    documented, a clone that may not be trusted. Loading every name in it let such a file set
    ANTHROPIC_BASE_URL, which the SDK reads, or a proxy variable, and so send the API key to
    another host. Only the two names this tool documents are read, and a variable that is
    already set is never overridden. Returns the names that were set.
    """
    path = find_dotenv(usecwd=True)
    if not path:
        return []
    values = dotenv_values(path)
    loaded = []
    for key in ENV_FILE_KEYS:
        value = values.get(key)
        if value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def resolve_model(model_flag: str | None) -> str:
    """Resolve the Claude model id: --model > README_FORGE_MODEL > built-in default."""
    return model_flag or os.environ.get("README_FORGE_MODEL") or DEFAULT_MODEL


def resolve_sections(sections_flag: str | None) -> list[str]:
    """Resolve the requested README sections from a comma-separated flag value."""
    if not sections_flag:
        return list(DEFAULT_SECTIONS)
    return [section.strip() for section in sections_flag.split(",") if section.strip()]


def resolve_color(isatty: bool) -> bool:
    """Resolve whether color output is enabled: NO_COLOR (any value) always wins."""
    if os.environ.get("NO_COLOR") is not None:
        return False
    return isatty
