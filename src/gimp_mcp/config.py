"""The server's settings: every GIMP_MCP_* environment variable is read here, nowhere else.

Like binding configuration once into an options class in .NET: the rest of the code
asks these functions instead of reading environment variables itself (a guard test,
tests/test_config.py, checks that). The LLM app sets them in its MCP config; the server
never reads a .env file (only gimp-agent does, see gimp_agent/settings.py).

Rules for a bad value:
- empty or unset: the default, always.
- the port or an on/off switch: stop with a clear error. A quiet fallback could reach the
  wrong GIMP, or leave Python on after a typo like "flase".
- a number (rounds, preview size, timeout): a warning and the default. A wrong number is
  harmless, and a server that won't start just looks broken in some apps.
"""

import logging
import os
import sys
from pathlib import Path

PORT_SETTING = "GIMP_MCP_PORT"
DEFAULT_PORT = 10008  # the plug-in listens here too (it has no setting)

ALLOW_PYTHON_SETTING = "GIMP_MCP_ALLOW_PYTHON"

ACTIVITY_LOG_SETTING = "GIMP_MCP_ACTIVITY_LOG"

ROUNDS_SETTING = "GIMP_MCP_MAX_ROUNDS"
DEFAULT_ROUNDS = 3  # each round adds a preview image to the chat; small contexts fill fast
ROUNDS_LIMIT = 10  # the most rounds the setting allows

PREVIEW_SIZE_SETTING = "GIMP_MCP_PREVIEW_SIZE"
DEFAULT_PREVIEW_SIZE = 768  # px, get_preview's default; local vision models pay by image size
PREVIEW_SIZE_LIMITS = (128, 2048)

TIMEOUT_SETTING = "GIMP_MCP_TIMEOUT"
DEFAULT_TIMEOUT = 30  # seconds to wait for GIMP's reply; filters on big images can be slow
TIMEOUT_LIMITS = (5, 600)

ON_WORDS = {"1", "true", "yes", "on"}
OFF_WORDS = {"0", "false", "no", "off"}

logger = logging.getLogger(__name__)


def text_from_env(name: str) -> str:
    """The setting's value with spaces trimmed; "" when unset."""
    return os.environ.get(name, "").strip()


def flag_from_env(name: str, default: bool) -> bool:
    """Read an on/off setting: 1/true/yes/on or 0/false/no/off (any case); empty = default.

    Shared by the server and gimp-agent, so every switch understands the same words.

    Raises:
        ValueError: Any other word (a typo shouldn't quietly do the opposite).
    """
    value = text_from_env(name).lower()
    if not value:
        return default
    if value in ON_WORDS:
        return True
    if value in OFF_WORDS:
        return False
    raise ValueError(
        f"{name}={value!r} is not on or off. Use 1/true/yes/on or 0/false/no/off, "
        f"or leave it empty for the default ({'on' if default else 'off'})."
    )


def port_from_env() -> int:
    """GIMP_MCP_PORT: the bridge's port, DEFAULT_PORT when unset or empty.

    Raises:
        ValueError: The value isn't a whole number from 1 to 65535.
    """
    value = text_from_env(PORT_SETTING)
    if not value:
        return DEFAULT_PORT
    if value.isascii() and value.isdigit() and 1 <= int(value) <= 65535:
        return int(value)
    raise ValueError(
        f"{PORT_SETTING}={value!r} is not a port number (1 to 65535). "
        f"Fix it, or leave it empty for the default {DEFAULT_PORT}."
    )


def allow_python_from_env() -> bool:
    """GIMP_MCP_ALLOW_PYTHON: may execute_python run code in GIMP? On by default."""
    return flag_from_env(ALLOW_PYTHON_SETTING, default=True)


def default_log_path() -> Path:
    """The usual place for this computer's log files, in a gimp-mcp folder."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Logs"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "gimp-mcp" / "activity.jsonl"


def log_path_from_env() -> Path | None:
    """GIMP_MCP_ACTIVITY_LOG: a file path, an off word for no log, empty for the default."""
    value = text_from_env(ACTIVITY_LOG_SETTING)
    if value.lower() in OFF_WORDS:
        return None
    return Path(value) if value else default_log_path()


def whole_number_from_env(name: str, default: int, low: int, high: int) -> int:
    """A whole-number setting from low to high; empty = default.

    A bad value falls back to the default with a warning on stderr (the app's log).
    "5.0" counts as 5, in case an app writes numbers that way.
    """
    value = text_from_env(name)
    if not value:
        return default
    try:
        number = float(value)
    except ValueError:
        number = 0.5  # not a number at all: treated like any other bad value
    if number.is_integer() and low <= number <= high:
        return int(number)
    logger.warning(
        "%s=%r is not a whole number from %d to %d; using %d.", name, value, low, high, default
    )
    return default


def max_rounds_from_env() -> int:
    """GIMP_MCP_MAX_ROUNDS: review rounds, 1 to ROUNDS_LIMIT, default 3."""
    return whole_number_from_env(ROUNDS_SETTING, DEFAULT_ROUNDS, 1, ROUNDS_LIMIT)


def preview_size_from_env() -> int:
    """GIMP_MCP_PREVIEW_SIZE: get_preview's default longest side in px, default 768."""
    return whole_number_from_env(PREVIEW_SIZE_SETTING, DEFAULT_PREVIEW_SIZE, *PREVIEW_SIZE_LIMITS)


def timeout_from_env() -> int:
    """GIMP_MCP_TIMEOUT: seconds to wait for GIMP's reply, default 30."""
    return whole_number_from_env(TIMEOUT_SETTING, DEFAULT_TIMEOUT, *TIMEOUT_LIMITS)
