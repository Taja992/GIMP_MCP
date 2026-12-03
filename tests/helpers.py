"""Small helpers many test files use. Plain functions, so tests import them by name.

(Fixtures live in conftest.py instead: pytest hands those to tests by parameter name,
and conftest.py isn't meant to be imported directly.)
"""

import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from mcp.types import CallToolResult, TextContent
from mock_bridge import JsonDict

from gimp_mcp.config import PORT_SETTING

# The type of conftest's call_tool fixture, for test signatures:
# (tool, arguments, reply=...) -> (the tool's result, the requests the mock bridge got)
ToolCaller = Callable[..., Awaitable[tuple[CallToolResult, list[JsonDict]]]]

# A snake_case word not right after a dot: "get_preview" or "layer_id", but not the
# GIMP method in "image.undo_group_start()". Guards use it to find tool names in texts.
SNAKE_CASE_WORD = re.compile(r"(?<![.\w])[a-z]+(?:_[a-z]+)+\b")


def point_server_at(monkeypatch: pytest.MonkeyPatch, port: int) -> None:
    """Make servers started in this test talk to the bridge on `port` (undone afterwards)."""
    monkeypatch.setenv(PORT_SETTING, str(port))


def json_text_of(result: CallToolResult) -> JsonDict:
    """The JSON text block of a tool result (tools that can send a picture reply as text)."""
    [text] = [block for block in result.content if isinstance(block, TextContent)]
    return json.loads(text.text)


def read_events(path: Path) -> list[JsonDict]:
    """Every event in an activity log file, oldest first."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
