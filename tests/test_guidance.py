import re

import pytest
from mcp import Client

from gimp_mcp.app import MAX_ROUNDS
from gimp_mcp.guidance import CHECKS, auto_preview_text, checklist_text, instructions_text

pytestmark = pytest.mark.anyio

# A snake_case word not right after a dot: "get_preview" or "layer_id", but not the
# GIMP method in "image.undo_group_start()".
SNAKE_CASE_WORD = re.compile(r"(?<![.\w])[a-z]+(?:_[a-z]+)+\b")


# --- the texts (the GIMP_MCP_MAX_ROUNDS setting itself: test_config.py) ---


@pytest.mark.parametrize("text_for", [checklist_text, instructions_text])
def test_texts_name_every_check_and_the_round_limit(text_for):
    text = text_for(7)

    assert "round 7" in text
    for name, meaning in CHECKS:
        assert f"{name} ({meaning})" in text


async def test_server_sends_the_routine_as_instructions(mcp_client: Client):
    assert mcp_client.instructions == instructions_text(MAX_ROUNDS)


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

    texts = [instructions_text(3), checklist_text(3)]
    texts += [auto_preview_text(1, 3, newest=newest) for newest in (True, False)]
    for text in texts:
        unknown = set(SNAKE_CASE_WORD.findall(text)) - known
        assert not unknown, f"guidance mentions names no tool has: {sorted(unknown)}"


def test_picture_text_says_when_the_image_was_guessed():
    guessed = auto_preview_text(4, 3, newest=True)  # execute_python: the newest image
    known = auto_preview_text(4, 3, newest=False)  # draw_shape: the image it drew on

    assert "image 4" in guessed
    assert "image 4" in known
    assert "newest" in guessed
    assert "newest" not in known
    assert checklist_text(3) in guessed
    assert checklist_text(3) in known
