"""gimp-agent's settings: every GIMP_AGENT_* setting is read here, plus the `.env` file.

The agent's half of gimp_mcp/config.py: the rest of gimp-agent asks these functions
instead of reading environment variables (a guard test, tests/test_config.py, checks
that). The server's own GIMP_MCP_* settings are read by gimp_mcp/config.py.

The `.env` file in the repo folder, one `NAME=value` line per setting:
- `.env` is required and must list every setting in SETTINGS; `--setup` makes it
  from `.env.example` (committed, with the defaults) if it's missing.
- A value already set in the terminal wins for that run, the usual rule (like .NET's
  environment variables over appsettings.json).
- Settings go into this process's environment, which the readers below use; the MCP
  server the agent starts gets a copy (server_environment), so GIMP_MCP_* reach it.

Only gimp-agent reads `.env`. When a chat app starts the server, the app passes the
settings from its own config, so they never live in two places.

This file must import without the `agent` extra: cli.py uses the readers before it
knows the extra is installed. So python-dotenv is imported inside load_settings().
"""

import os
import shutil
from collections.abc import Mapping, MutableMapping
from pathlib import Path

from gimp_mcp.config import (
    ACTIVITY_LOG_SETTING,
    ALLOW_PYTHON_SETTING,
    FULL,
    PORT_SETTING,
    PREVIEW_SIZE_SETTING,
    PROFILE_SETTING,
    ROUNDS_SETTING,
    TIMEOUT_SETTING,
    Profile,
    flag_from_env,
    port_from_env,
    text_from_env,
)

MODEL_SETTING = "GIMP_AGENT_MODEL"
DEFAULT_MODEL = "qwen3-vl:8b-instruct"  # sees pictures, calls tools, answers without thinking
JUDGE_MODEL_SETTING = "GIMP_AGENT_JUDGE_MODEL"  # empty: the drawing model judges too
URL_SETTING = "GIMP_AGENT_OLLAMA_URL"
DEFAULT_URL = "http://localhost:11434"  # Ollama's own address, without /v1
THINKING_SETTING = "GIMP_AGENT_THINKING"

SETUP_COMMAND = "uv run --extra agent gimp-agent --setup"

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
    TIMEOUT_SETTING,
    PREVIEW_SIZE_SETTING,
    ACTIVITY_LOG_SETTING,
)


# ---------------------------------------------------------------- readers


# Each reader looks in this process's environment, or in `environ` when given one
# (the live page passes fresh_settings(), so an edited .env shows without a restart).


def model_from_env(environ: Mapping[str, str] | None = None) -> str:
    """The Ollama model that draws: GIMP_AGENT_MODEL, default qwen3-vl:8b-instruct."""
    return text_from_env(MODEL_SETTING, environ) or DEFAULT_MODEL


def judge_model_from_env(environ: Mapping[str, str] | None = None) -> str:
    """The Ollama model that judges: GIMP_AGENT_JUDGE_MODEL, default the drawing model."""
    return text_from_env(JUDGE_MODEL_SETTING, environ) or model_from_env(environ)


def ollama_url_from_env(environ: Mapping[str, str] | None = None) -> str:
    """Ollama's address: GIMP_AGENT_OLLAMA_URL, default http://localhost:11434."""
    return (text_from_env(URL_SETTING, environ) or DEFAULT_URL).rstrip("/")


def thinking_from_env() -> bool:
    """GIMP_AGENT_THINKING: let the models think before drawing and judging. Off by default.

    Off: in a test the verdicts were the same, but thinking took 3-10x longer.

    Raises:
        ValueError: The value is neither an on nor an off word.
    """
    return flag_from_env(THINKING_SETTING, default=False)


def server_environment(*, profile: Profile = FULL) -> dict[str, str]:
    """The environment for the MCP server gimp-agent starts: a copy of this one.

    The copy carries the GIMP_MCP_* settings across. Python in GIMP is always allowed:
    the agent draws with execute_python, so "off" would only break it. The profile is
    full unless asked: the agent picks its own tools (draw.DRAW_TOOLS), and lite would
    remove some of them. experiments/lite_trial.py asks for lite.
    """
    return {**os.environ, ALLOW_PYTHON_SETTING: "1", PROFILE_SETTING: profile}


def page_run_environment(log_path: Path) -> dict[str, str]:
    """The environment for a gimp-agent run the live page starts: a copy of this one.

    Its activity log is the one the page follows, whatever .env says; it prints each
    line at once, in UTF-8 (Windows would pick its old code page for a file).
    """
    return {
        **os.environ,
        ACTIVITY_LOG_SETTING: str(log_path),
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    }


# ---------------------------------------------------------------- the .env file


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
    # Here, not at the top: python-dotenv comes with the `agent` extra (see module docstring).
    from dotenv import dotenv_values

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


class SettingsError(Exception):
    """The .env file is missing or incomplete; the message says how to fix it."""


def fresh_settings(env_file: Path | None = None) -> dict[str, str]:
    """This environment plus .env's settings, read now, as a copy (nothing is changed).

    For the live page: it reads .env again each time, so an edited file shows at once,
    and its own environment stays clean for the gimp-agent runs it starts (they read
    .env themselves, and a value already in their environment would win).

    Raises:
        SettingsError: No .env, or a setting is missing from it.
    """
    environ = dict(os.environ)
    if problem := load_settings(env_file, environ):
        raise SettingsError(problem)
    return environ


def settings_problem() -> str | None:
    """Read every setting that can be refused once, up front; the first problem, or None.

    Run after load_settings(), so a typo in .env shows as one clear line before
    anything starts, not as a crash halfway through a run (or inside the child server).
    """
    try:
        thinking_from_env()
        port_from_env()
    except ValueError as error:
        return str(error)
    return None
