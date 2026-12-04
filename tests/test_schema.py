"""The shorter tool schemas the model reads (gimp_mcp/schema.py)."""

import json

import pytest
from helpers import ToolCaller
from mcp import Client

from gimp_mcp.schema import NULL, compact_schema

pytestmark = pytest.mark.anyio


def test_titles_and_null_options_are_dropped():
    optional_width = {  # what pydantic writes for `width: int | None = Field(None, ge=1)`
        "anyOf": [{"type": "integer", "minimum": 1}, {"type": "null"}],
        "default": None,
        "description": "Box width.",
        "title": "Width",
    }

    assert compact_schema(optional_width) == {
        "type": "integer",
        "minimum": 1,  # the limits move up with the type
        "description": "Box width.",
    }


def test_real_defaults_and_real_choices_stay():
    schema = {
        "title": "Args",
        "properties": {
            "stroke_width": {"default": 2, "title": "Stroke Width", "type": "integer"},
            "filter": {"anyOf": [{"enum": ["blur"]}, {"enum": ["plasma"]}], "title": "F"},
        },
    }

    assert compact_schema(schema) == {
        "properties": {
            "stroke_width": {"default": 2, "type": "integer"},  # a default the model needs
            "filter": {"anyOf": [{"enum": ["blur"]}, {"enum": ["plasma"]}]},  # no null in it
        },
    }


def test_a_choice_with_null_keeps_the_choice_without_null():
    # add_text's x: a number, the word "center", or left out.
    x = {"anyOf": [{"type": "integer"}, {"const": "center", "type": "string"}, NULL]}

    assert compact_schema(x) == {
        "anyOf": [{"type": "integer"}, {"const": "center", "type": "string"}]
    }


async def test_clients_get_no_filler_in_any_tool(mcp_client: Client):
    # Guard: an SDK update that stops running the middleware would quietly bring back
    # ~2,300 tokens per request (measured when schema.py was added).
    for tool in (await mcp_client.list_tools()).tools:
        text = json.dumps(tool.input_schema)
        assert '"title"' not in text, tool.name
        assert '{"type": "null"}' not in text, tool.name
        assert '"default": null' not in text, tool.name


async def test_descriptions_dont_spell_out_the_reply_json(mcp_client: Client):
    # Every reply's JSON shape was written out in the docstrings (~1,000 tokens per
    # request); the model reads the real reply anyway. One short "Replies with" line
    # naming what the next call needs is enough.
    for tool in (await mcp_client.list_tools()).tools:
        assert '{"ok"' not in (tool.description or ""), tool.name


async def test_arguments_are_still_checked_in_full(call_tool: ToolCaller):
    # Only the advertised schema is shorter: pydantic still refuses bad values...
    too_wide, requests = await call_tool("draw_shape", {"shape": "rectangle", "width": 0})
    assert too_wide.is_error
    assert requests == []  # refused before GIMP
    # ...and a model that sends null for an optional argument still gets through.
    result, _ = await call_tool("get_image_state", {"image_id": None})
    assert not result.is_error
