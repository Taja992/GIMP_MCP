import re

import pytest
from helpers import SNAKE_CASE_WORD
from mcp import Client

from gimp_mcp.app import MAX_ROUNDS, PROFILE
from gimp_mcp.config import FULL, LITE
from gimp_mcp.guidance import (
    CHECKS,
    auto_preview_text,
    checklist_text,
    instructions_text,
    map_set_text,
    placement_text,
    texture_check_text,
)
from gimp_mcp.profiles import LITE_TOOLS

pytestmark = pytest.mark.anyio

# --- the texts (the GIMP_MCP_MAX_ROUNDS setting itself: test_config.py) ---


@pytest.mark.parametrize(
    "text",
    [checklist_text(7), instructions_text(7, FULL), instructions_text(7, LITE)],
    ids=["checklist", "full instructions", "lite instructions"],
)
def test_texts_name_every_check_and_the_round_limit(text: str):
    assert "round 7" in text
    for name, meaning in CHECKS:
        assert f"{name} ({meaning})" in text


async def test_server_sends_the_routine_as_instructions(mcp_client: Client):
    assert mcp_client.instructions == instructions_text(MAX_ROUNDS, PROFILE)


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

    texts = [instructions_text(3, FULL), instructions_text(3, LITE), checklist_text(3)]
    texts += [auto_preview_text(1, 3, newest=newest) for newest in (True, False)]
    texts.append(texture_check_text(600, 300))  # with the size suggestion
    texts.append(placement_text({"x": 1, "y": 2, "width": 3, "height": 4}, 10, 10))
    texts.append(map_set_text({"albedo": 1, "height": 2, "normal": 3, "roughness": 4}))
    for text in texts:
        unknown = set(SNAKE_CASE_WORD.findall(text)) - known
        assert not unknown, f"guidance mentions names no tool has: {sorted(unknown)}"


def tools_not_named(text: str, tools: list[str]) -> list[str]:
    """The tools `text` never names as a whole word (not after a dot: GIMP methods)."""
    return [tool for tool in tools if not re.search(rf"(?<![.\w]){tool}\b", text)]


async def test_instructions_name_every_tool(mcp_client: Client):
    # The instructions fell behind once: checkpoints, procedures, palettes, variants and
    # tiles/compare were missing for 15 steps. A model that only reads them (or an app
    # that shows only them) wouldn't know those tools exist.
    tools = [tool.name for tool in (await mcp_client.list_tools()).tools]

    assert tools_not_named(instructions_text(3, FULL), tools) == []


async def test_lite_instructions_name_exactly_the_lite_tools(mcp_client: Client):
    # A model told about a tool the lite profile removed would try to call it.
    tools = [tool.name for tool in (await mcp_client.list_tools()).tools]
    lite_text = instructions_text(3, LITE)
    removed = [tool for tool in tools if tool not in LITE_TOOLS]

    assert tools_not_named(lite_text, sorted(LITE_TOOLS)) == []
    assert tools_not_named(lite_text, removed) == removed  # none of them is named


def test_tool_naming_guard_fires():
    text = "Call ping_gimp first, then get_preview(tiles=2) and layer.fill()."

    named = ["ping_gimp", "get_preview", "restore", "fill"]
    assert tools_not_named(text, named) == ["restore", "fill"]  # .fill() is GIMP's, not ours


def test_picture_text_says_when_the_image_was_guessed():
    guessed = auto_preview_text(4, 3, newest=True)  # execute_python: the newest image
    known = auto_preview_text(4, 3, newest=False)  # draw_shape: the image it drew on

    assert "image 4" in guessed
    assert "image 4" in known
    assert "newest" in guessed
    assert "newest" not in known
    assert checklist_text(3) in guessed
    assert checklist_text(3) in known


def test_placement_puts_the_part_next_to_the_canvas_center():
    # The lite trial's banner: the model gave the center as the text's top-left corner.
    title = {"x": 350, "y": 150, "width": 370, "height": 87}

    text = placement_text(title, 800, 400)

    assert "x 350-720, y 150-237 (center 535, 193)" in text
    assert "800x400 canvas (center 400, 200)" in text
    assert "top-left corner, not the center" in text


def test_placement_comes_before_the_checklist():
    placed = placement_text({"x": 0, "y": 0, "width": 10, "height": 10}, 100, 100)

    text = auto_preview_text(4, 3, newest=False, placed=placed)

    assert text.index(placed) < text.index(checklist_text(3))  # read before judging


def test_texture_check_suggests_a_power_of_two_only_when_needed():
    assert "tiles=2" in texture_check_text(512, 1024)
    assert "power of two" not in texture_check_text(512, 1024)
    odd = texture_check_text(600, 300)
    assert "power of two" in odd
    assert "512x256" in odd  # the nearest sizes
