import re

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp_types import TextContent

from gimp_mcp.prompts import DEFAULT_ROUNDS
from gimp_mcp.server import server

pytestmark = pytest.mark.anyio

# A snake_case word not right after a dot: "get_preview" or "layer_id", but not the
# GIMP method in "image.undo_group_start()".
SNAKE_CASE_WORD = re.compile(r"(?<![.\w])[a-z]+(?:_[a-z]+)+\b")


@pytest.fixture
async def mcp_client():
    async with Client(server, raise_exceptions=True) as client:
        yield client


async def prompt_text(client: Client, arguments: dict[str, str]) -> str:
    result = await client.get_prompt("create_and_refine", arguments)
    [message] = result.messages
    assert message.role == "user"
    assert isinstance(message.content, TextContent)
    return message.content.text


async def test_prompt_is_listed_with_its_arguments(mcp_client: Client):
    listing = await mcp_client.list_prompts()

    [prompt] = [p for p in listing.prompts if p.name == "create_and_refine"]
    arguments = {argument.name: argument.required for argument in prompt.arguments or []}
    assert arguments == {"brief": True, "max_rounds": False}


async def test_brief_and_default_rounds_are_filled_in(mcp_client: Client):
    text = await prompt_text(mcp_client, {"brief": "  a red dot  "})

    assert text.startswith("Make this in GIMP: a red dot\n")
    assert f"at most {DEFAULT_ROUNDS} rounds" in text
    assert "{" not in text.replace('("#ff8800")', "")  # no blank left unfilled


async def test_rounds_can_be_chosen(mcp_client: Client):
    # Clients send prompt arguments as strings; the SDK turns "5" into 5.
    text = await prompt_text(mcp_client, {"brief": "a red dot", "max_rounds": "5"})

    assert "at most 5 rounds" in text
    assert "After round 5," in text


@pytest.mark.parametrize("rounds", ["0", "11", "three"])
async def test_rounds_outside_the_range_are_refused(mcp_client: Client, rounds: str):
    with pytest.raises(MCPError, match="create_and_refine"):
        await prompt_text(mcp_client, {"brief": "a red dot", "max_rounds": rounds})


async def test_prompt_names_only_real_tools_and_parameters(mcp_client: Client):
    """Guard: renaming a tool or parameter must not leave the prompt pointing at nothing.

    Every snake_case word in the text must be a tool on this server or one of
    their parameters. (GIMP calls like image.undo_group_start() follow a dot and
    are skipped.)
    """
    tools = (await mcp_client.list_tools()).tools
    known = {tool.name for tool in tools}
    for tool in tools:
        known.update(tool.input_schema.get("properties", {}))

    text = await prompt_text(mcp_client, {"brief": "a red dot"})

    unknown = set(SNAKE_CASE_WORD.findall(text)) - known
    assert not unknown, f"create_and_refine mentions names no tool has: {sorted(unknown)}"
