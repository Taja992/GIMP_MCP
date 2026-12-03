"""gimp-agent's settings file: `.env` in the repo folder, one `NAME=value` line per setting.

- `.env` is required and must list every setting in SETTINGS; `--setup` makes it
  from `.env.example` (committed, with the defaults) if it's missing.
- A value already set in the terminal wins for that run, the usual rule (like .NET's
  environment variables over appsettings.json).
- Settings go into this process's environment, which the rest of the code already
  reads; the MCP server the agent starts gets a copy, so GIMP_MCP_* settings reach it.

Only gimp-agent reads `.env`. When a chat app starts the server, the app passes the
settings from its own config, so they never live in two places.
"""

import os
import shutil
from collections.abc import MutableMapping
from pathlib import Path

from dotenv import dotenv_values

from gimp_agent.model_check import (
    JUDGE_MODEL_SETTING,
    MODEL_SETTING,
    SETUP_COMMAND,
    THINKING_SETTING,
    URL_SETTING,
)
from gimp_mcp.bridge_client import PORT_SETTING
from gimp_mcp.guidance import ROUNDS_SETTING

ROOT = Path(__file__).resolve().parents[2]  # the repo folder, next to pyproject.toml
ENV_FILE = ROOT / ".env"
EXAMPLE_FILE = ROOT / ".env.example"

# Every setting gimp-agent uses; each must have a line in .env.
SETTINGS = (
    MODEL_SETTING,
    JUDGE_MODEL_SETTING,
    URL_SETTING,
    THINKING_SETTING,
    ROUNDS_SETTING,
    PORT_SETTING,
    "GIMP_MCP_ACTIVITY_LOG",
)


def make_env_file(env_file: Path | None = None, example: Path | None = None) -> bool:
    """Copy .env.example to .env if there's no .env yet; True if it made one."""
    env_file, example = env_file or ENV_FILE, example or EXAMPLE_FILE
    if env_file.exists():
        return False
    shutil.copyfile(example, env_file)
    return True


def load_settings(
    env_file: Path | None = None, environ: MutableMapping[str, str] | None = None
) -> str | None:
    """Put .env's settings into the environment; returns a problem to show, or None if fine.

    Args:
        env_file: The file to read; None means the repo's .env.
        environ: Where settings go; None means this process's environment (tests pass a dict).
    """
    env_file = env_file or ENV_FILE
    environ = os.environ if environ is None else environ
    if not env_file.exists():
        return f"No .env settings file yet. Run `{SETUP_COMMAND}`: it makes one from .env.example."

    # A line without "=" reads as None: treat it like a missing line.
    values = {name: value for name, value in dotenv_values(env_file).items() if value is not None}
    missing = [name for name in SETTINGS if name not in values]
    if missing:
        return f"Add {', '.join(missing)} to .env (.env.example shows each one with its default)."

    for name in SETTINGS:
        environ.setdefault(name, values[name])  # a terminal value is kept: it wins
    return None
