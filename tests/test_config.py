"""The server's settings (gimp_mcp/config.py), plus guards that keep settings in one place."""

import ast
import logging
import re
from pathlib import Path

import pytest

from gimp_mcp.config import (
    ACTIVITY_LOG_SETTING,
    ALLOW_PYTHON_SETTING,
    DEFAULT_PORT,
    DEFAULT_PREVIEW_SIZE,
    DEFAULT_ROUNDS,
    DEFAULT_TIMEOUT,
    FULL,
    LITE,
    LITE_PREVIEW_SIZE,
    PORT_SETTING,
    PREVIEW_SIZE_LIMITS,
    PREVIEW_SIZE_SETTING,
    PROFILE_SETTING,
    ROUNDS_LIMIT,
    ROUNDS_SETTING,
    TIMEOUT_LIMITS,
    TIMEOUT_SETTING,
    allow_python_from_env,
    default_log_path,
    flag_from_env,
    log_path_from_env,
    max_rounds_from_env,
    port_from_env,
    preview_size_from_env,
    profile_from_env,
    timeout_from_env,
)

ROOT = Path(__file__).parent.parent
# The only files that may read the environment or name a setting.
SETTINGS_MODULES = {
    ROOT / "src" / "gimp_mcp" / "config.py",
    ROOT / "src" / "gimp_agent" / "settings.py",
}
SETTING_NAME = re.compile(r"GIMP_(?:MCP|AGENT)_[A-Z_]+")


def set_or_clear(monkeypatch: pytest.MonkeyPatch, name: str, value: str | None) -> None:
    """Set the variable, or remove it when `value` is None."""
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)


# --- guards ---


def code_files() -> list[Path]:
    """Our Python code outside the settings modules. Not tests: they set variables by
    name to point servers at mocks. Not the plug-in: it runs in GIMP and has no settings."""
    files = [path for folder in ("src", "experiments") for path in (ROOT / folder).rglob("*.py")]
    return [path for path in files if path not in SETTINGS_MODULES]


def reads_environment(tree: ast.AST) -> bool:
    """True if the code uses os.environ / os.getenv, or imports them from os."""
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr in {"environ", "getenv"}
        ):
            return True
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "os"
            and {alias.name for alias in node.names} & {"environ", "getenv"}
        ):
            return True
    return False


def test_only_the_settings_modules_read_the_environment():
    # Settings were read in 7 places with 3 different on/off rules, and two files each
    # parsed GIMP_MCP_PORT by hand (one crashed on an empty value). Rule: only
    # gimp_mcp/config.py and gimp_agent/settings.py read environment variables.
    offenders = [
        str(path.relative_to(ROOT))
        for path in code_files()
        if reads_environment(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == [], "read settings through gimp_mcp.config / gimp_agent.settings"


def test_setting_names_and_the_port_live_only_in_the_settings_modules():
    # ping_bridge.py once hard-coded 10008 and ignored GIMP_MCP_PORT, so "stop the test
    # bridge on 10009" stopped the user's real bridge. Code elsewhere uses the constants
    # (PORT_SETTING, ...) and readers instead. Exact literals only: a docstring or
    # message that mentions a setting is a longer string, so it doesn't count.
    offenders = []
    for path in code_files():
        text = path.read_text(encoding="utf-8")
        literals = [
            node.value for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Constant)
        ]
        named = [v for v in literals if isinstance(v, str) and SETTING_NAME.fullmatch(v)]
        if named or 10008 in literals or "DEFAULT_PORT" in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], "use the setting constants and readers from the settings modules"


def test_the_guards_see_the_mistakes_they_guard_against():
    # A guard that can never fail guards nothing: feed it the old ping_bridge.py lines.
    old = 'import os\nPORT = int(os.environ.get("GIMP_MCP_PORT", 10008))\n'
    assert reads_environment(ast.parse(old))
    assert reads_environment(ast.parse("from os import getenv\n"))
    assert not reads_environment(ast.parse("import os\nos.getpid()\n"))


def uses_default_log_path(tree: ast.AST) -> bool:
    """True if the code names default_log_path (a call or an import)."""
    return any(
        (isinstance(node, ast.Name) and node.id == "default_log_path")
        or (isinstance(node, ast.alias) and node.name == "default_log_path")
        for node in ast.walk(tree)
    )


def test_the_log_path_comes_from_the_setting_reader():
    # watch_activity.py once watched default_log_path() and ignored GIMP_MCP_ACTIVITY_LOG,
    # so with the log moved it showed nothing. default_log_path is the reader's fallback:
    # code elsewhere asks log_path_from_env(), which also knows "off".
    offenders = [
        str(path.relative_to(ROOT))
        for path in code_files()
        if uses_default_log_path(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == [], "use gimp_mcp.config.log_path_from_env()"


def test_log_path_guard_fires():
    old = "from gimp_mcp.config import default_log_path\npath = default_log_path()\n"
    assert uses_default_log_path(ast.parse(old))
    assert not uses_default_log_path(ast.parse("path = log_path_from_env()\n"))


# --- on/off switches ---


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, True), ("", True), ("1", True), (" Yes ", True), ("ON", True), ("0", False),
     ("false", False), ("No", False), (" off ", False)],
)  # fmt: skip
def test_flag_words(monkeypatch: pytest.MonkeyPatch, value: str | None, expected: bool):
    set_or_clear(monkeypatch, ALLOW_PYTHON_SETTING, value)
    assert flag_from_env(ALLOW_PYTHON_SETTING, default=True) is expected


def test_empty_flag_means_its_own_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIMP_TEST_FLAG", "")
    assert flag_from_env("GIMP_TEST_FLAG", default=False) is False
    assert flag_from_env("GIMP_TEST_FLAG", default=True) is True


@pytest.mark.parametrize("value", ["flase", "2", "enabled"])
def test_unknown_flag_word_stops_with_a_clear_error(monkeypatch: pytest.MonkeyPatch, value: str):
    # Owner's choice: before, "flase" left Python ON in the server (anything not "off"
    # meant on). A typo mustn't quietly do the opposite of what was meant.
    monkeypatch.setenv(ALLOW_PYTHON_SETTING, value)
    with pytest.raises(ValueError, match=ALLOW_PYTHON_SETTING):
        allow_python_from_env()


def test_python_is_allowed_by_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(ALLOW_PYTHON_SETTING, raising=False)
    assert allow_python_from_env() is True


# --- GIMP_MCP_PORT ---


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, DEFAULT_PORT), ("", DEFAULT_PORT), ("  ", DEFAULT_PORT), (" 10009 ", 10009)],
)
def test_port_setting(monkeypatch: pytest.MonkeyPatch, value: str | None, expected: int):
    # An empty value once crashed the server at start: int("") from an empty .env line.
    set_or_clear(monkeypatch, PORT_SETTING, value)
    assert port_from_env() == expected


@pytest.mark.parametrize("value", ["abc", "0", "65536", "-1", "10008.0", "²"])
def test_bad_port_stops_with_a_clear_error(monkeypatch: pytest.MonkeyPatch, value: str):
    # No quiet fallback to 10008: that could reach the real GIMP instead of a test bridge.
    monkeypatch.setenv(PORT_SETTING, value)
    with pytest.raises(ValueError, match=PORT_SETTING):
        port_from_env()


# --- GIMP_MCP_PROFILE ---


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, FULL), ("", FULL), ("full", FULL), (" Lite ", LITE), ("LITE", LITE)],
)
def test_profile_setting(monkeypatch: pytest.MonkeyPatch, value: str | None, expected: str):
    set_or_clear(monkeypatch, PROFILE_SETTING, value)
    assert profile_from_env() == expected


@pytest.mark.parametrize("value", ["lte", "small", "1"])
def test_unknown_profile_stops_with_a_clear_error(monkeypatch: pytest.MonkeyPatch, value: str):
    # A quiet fallback to full would hand a small model every tool after a typo.
    monkeypatch.setenv(PROFILE_SETTING, value)
    with pytest.raises(ValueError, match=PROFILE_SETTING):
        profile_from_env()


# --- GIMP_MCP_ACTIVITY_LOG ---


def test_default_log_path_is_in_a_gimp_mcp_folder():
    path = default_log_path()
    assert path.name == "activity.jsonl"
    assert path.parent.name == "gimp-mcp"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, default_log_path()), ("", default_log_path()), ("off", None), ("NO", None),
     ("C:/logs/mine.jsonl", Path("C:/logs/mine.jsonl"))],
)  # fmt: skip
def test_log_path_setting(monkeypatch: pytest.MonkeyPatch, value: str | None, expected):
    set_or_clear(monkeypatch, ACTIVITY_LOG_SETTING, value)
    assert log_path_from_env() == expected


# --- GIMP_MCP_MAX_ROUNDS ---


def test_rounds_default_to_three(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(ROUNDS_SETTING, raising=False)
    assert max_rounds_from_env() == DEFAULT_ROUNDS == 3


@pytest.mark.parametrize(("value", "expected"), [("5", 5), (" 10 ", 10), ("1", 1), ("5.0", 5)])
def test_rounds_can_be_set(monkeypatch: pytest.MonkeyPatch, value: str, expected: int):
    monkeypatch.setenv(ROUNDS_SETTING, value)
    assert max_rounds_from_env() == expected


@pytest.mark.parametrize("value", ["0", str(ROUNDS_LIMIT + 1), "-2", "2.5", "three"])
def test_bad_rounds_fall_back_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, value: str
):
    monkeypatch.setenv(ROUNDS_SETTING, value)
    with caplog.at_level(logging.WARNING):
        assert max_rounds_from_env() == DEFAULT_ROUNDS
    assert ROUNDS_SETTING in caplog.text


def test_empty_rounds_setting_means_default_without_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setenv(ROUNDS_SETTING, "")  # e.g. an app passing an unset field
    with caplog.at_level(logging.WARNING):
        assert max_rounds_from_env() == DEFAULT_ROUNDS
    assert not caplog.text


# --- GIMP_MCP_PREVIEW_SIZE and GIMP_MCP_TIMEOUT (same rules as the rounds) ---


def full_preview_size() -> int:
    return preview_size_from_env(FULL)


NUMBER_SETTINGS = [
    (PREVIEW_SIZE_SETTING, full_preview_size, DEFAULT_PREVIEW_SIZE, PREVIEW_SIZE_LIMITS),
    (TIMEOUT_SETTING, timeout_from_env, DEFAULT_TIMEOUT, TIMEOUT_LIMITS),
]


@pytest.mark.parametrize(("name", "read", "default", "limits"), NUMBER_SETTINGS)
def test_number_settings_default_and_limits(
    monkeypatch: pytest.MonkeyPatch, name, read, default, limits
):
    monkeypatch.delenv(name, raising=False)
    assert read() == default
    for edge in limits:  # both ends are allowed
        monkeypatch.setenv(name, str(edge))
        assert read() == edge


@pytest.mark.parametrize(("name", "read", "default", "limits"), NUMBER_SETTINGS)
def test_bad_number_settings_fall_back_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, name, read, default, limits
):
    low, high = limits
    for value in [str(low - 1), str(high + 1), "12.5", "big"]:
        monkeypatch.setenv(name, value)
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            assert read() == default
        assert name in caplog.text


def test_defaults_match_the_sizes_before_the_settings():
    assert (DEFAULT_PREVIEW_SIZE, DEFAULT_TIMEOUT) == (768, 30)


def test_lite_previews_are_smaller_unless_the_size_is_set(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(PREVIEW_SIZE_SETTING, raising=False)
    assert preview_size_from_env(LITE) == LITE_PREVIEW_SIZE == 512  # owner's choice
    monkeypatch.setenv(PREVIEW_SIZE_SETTING, "900")
    assert preview_size_from_env(LITE) == 900  # a size set by the user wins
