import logging
import re

import pytest
from mcp import Client

from gimp_mcp import server as server_module
from gimp_mcp.guidance import (
    CHECKS,
    DEFAULT_ROUNDS,
    ROUNDS_SETTING,
    auto_preview_text,
    checklist_text,
    instructions_text,
    max_rounds_from_env,
)
from gimp_mcp.server import server

pytestmark = pytest.mark.anyio

# A snake_case word not right after a dot: "get_preview" or "layer_id", but not the
# GIMP method in "image.undo_group_start()".
SNAKE_CASE_WORD = re.compile(r"(?<![.\w])[a-z]+(?:_[a-z]+)+\b")


@pytest.fixture
async def mcp_client():
    async with Client(server, raise_exceptions=True) as client:
        yield client


# --- the GIMP_MCP_MAX_ROUNDS setting ---


def test_rounds_default_to_three(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(ROUNDS_SETTING, raising=False)

    assert max_rounds_from_env() == DEFAULT_ROUNDS == 3


@pytest.mark.parametrize(("value", "expected"), [("5", 5), (" 10 ", 10), ("1", 1), ("5.0", 5)])
def test_rounds_can_be_set(monkeypatch: pytest.MonkeyPatch, value: str, expected: int):
    monkeypatch.setenv(ROUNDS_SETTING, value)

    assert max_rounds_from_env() == expected


@pytest.mark.parametrize("value", ["0", "11", "-2", "2.5", "three"])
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


# --- the texts ---


@pytest.mark.parametrize("text_for", [checklist_text, instructions_text])
def test_texts_name_every_check_and_the_round_limit(text_for):
    text = text_for(7)

    assert "round 7" in text
    for name, meaning in CHECKS:
        assert f"{name} ({meaning})" in text


async def test_server_sends_the_routine_as_instructions(mcp_client: Client):
    assert mcp_client.instructions == instructions_text(server_module.MAX_ROUNDS)


async def test_no_menu_prompts_are_needed(mcp_client: Client):
    # The loop must work on any request; MCP prompts only run when the user picks them.
    assert (await mcp_client.list_prompts()).prompts == []


async def test_texts_name_only_real_tools_and_parameters(mcp_client: Client):
    """Guard: renaming a tool or parameter must not leave these texts pointing at nothing.

    Every snake_case word must be a tool on this server or one of their parameters.
    (GIMP calls like image.undo_group_start() follow a dot and are skipped.)
    """
    tools = (await mcp_client.list_tools()).tools
    known = {tool.name for tool in tools}
    for tool in tools:
        known.update(tool.input_schema.get("properties", {}))

    for text in (instructions_text(3), checklist_text(3), auto_preview_text(1, 3)):
        unknown = set(SNAKE_CASE_WORD.findall(text)) - known
        assert not unknown, f"guidance mentions names no tool has: {sorted(unknown)}"
