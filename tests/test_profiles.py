"""The tool profiles (gimp_mcp/profiles.py): which tools GIMP_MCP_PROFILE offers."""

import json
import os
import re
import sys

import pytest
from mcp import Client, StdioServerParameters

from gimp_mcp.app import MAX_ROUNDS
from gimp_mcp.config import FULL, LITE, PROFILE_SETTING
from gimp_mcp.guidance import instructions_text
from gimp_mcp.profiles import LITE_TOOLS, tools_to_remove

pytestmark = pytest.mark.anyio


async def test_every_lite_tool_is_a_real_tool(mcp_client: Client):
    # A renamed tool would otherwise quietly vanish from the lite profile.
    tools = {tool.name for tool in (await mcp_client.list_tools()).tools}

    assert sorted(LITE_TOOLS - tools) == []
    assert len(LITE_TOOLS) == 16  # owner's choice: "General 16"


def tools_mentioned(text: str, names: set[str]) -> list[str]:
    """The tool names from `names` that appear in `text` as whole words."""
    return sorted(name for name in names if re.search(rf"(?<![.\w]){name}\b", text))


async def test_lite_tools_never_mention_a_removed_tool(mcp_client: Client):
    # export_image and fill once pointed at generate_map_set, make_seamless and
    # select_by_color: a lite model would try to call tools it doesn't have.
    tools = (await mcp_client.list_tools()).tools
    removed = {tool.name for tool in tools} - LITE_TOOLS
    for tool in tools:
        if tool.name in LITE_TOOLS:
            text = json.dumps(tool.model_dump(exclude_none=True))
            assert tools_mentioned(text, removed) == [], tool.name


def test_mention_guard_fires():
    text = "then make_seamless afterwards; layer.fill() is GIMP's"
    assert tools_mentioned(text, {"make_seamless", "fill"}) == ["make_seamless"]


def test_full_keeps_every_tool_and_lite_removes_the_rest():
    registered = ["ping_gimp", "draw_shape", "make_seamless", "execute_python"]

    assert tools_to_remove(FULL, registered) == []
    assert tools_to_remove(LITE, registered) == ["execute_python", "make_seamless"]


async def test_a_lite_server_offers_only_the_lite_tools():
    # The real entry point in a child process, as a client starts it: server.main()
    # removes the tools, so the in-memory test server (always full) can't show this.
    child = StdioServerParameters(
        command=sys.executable,
        args=["-m", "gimp_mcp.server"],
        env={**os.environ, PROFILE_SETTING: LITE},  # carries the temp activity log along
    )
    async with Client(child) as lite:
        tools = {tool.name for tool in (await lite.list_tools()).tools}
        instructions = lite.instructions

    assert tools == LITE_TOOLS
    assert instructions == instructions_text(MAX_ROUNDS, LITE)
