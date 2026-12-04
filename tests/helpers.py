"""Small helpers many test files use. Plain functions, so tests import them by name.

(Fixtures live in conftest.py instead: pytest hands those to tests by parameter name,
and conftest.py isn't meant to be imported directly.)
"""

import ast
import importlib.util
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

import pytest
from mcp.types import CallToolResult, TextContent
from mock_bridge import JsonDict, ReplyFunction
from PIL import Image, ImageDraw

from gimp_mcp.config import PORT_SETTING

if TYPE_CHECKING:  # for type hints only: the server tests must run without PydanticAI
    from pydantic_ai.mcp import MCPToolset

# The type of conftest's call_tool fixture, for test signatures:
# (tool, arguments, reply=...) -> (the tool's result, the requests the mock bridge got)
ToolCaller = Callable[..., Awaitable[tuple[CallToolResult, list[JsonDict]]]]

# The type of conftest's agent_server_with fixture: `async with agent_server_with(reply) as
# server:` gives gimp-agent's server (a child process) on a mock bridge answering with `reply`.
AgentServerWith = Callable[[ReplyFunction], AbstractAsyncContextManager["MCPToolset"]]

# The bridge plug-in's source, for guard tests that read it (it runs only inside GIMP):
# the file GIMP runs, plus its mcp_bridge package (one module per area).
BRIDGE_FOLDER = Path(__file__).parent.parent / "gimp_plugin" / "gimp_mcp_bridge"
BRIDGE_FILE = BRIDGE_FOLDER / "gimp_mcp_bridge.py"
BRIDGE_PACKAGE = BRIDGE_FOLDER / "mcp_bridge"
BRIDGE_FILES = [BRIDGE_FILE, *sorted(BRIDGE_PACKAGE.glob("*.py"))]

EXPERIMENTS = Path(__file__).parent.parent / "experiments"


def load_experiment(name: str) -> ModuleType:
    """Import experiments/<name>.py from its file (experiments/ is scripts, not a package).

    Its `if __name__ == "__main__":` part doesn't run, so nothing starts.
    """
    spec = importlib.util.spec_from_file_location(name, EXPERIMENTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bridge_source() -> str:
    """All the bridge's code as one text, so a guard scans every module at once.

    Each file is a whole module, so the joined text still parses; top-level names
    keep their own (unique) names, so "who calls X" checks work across files.
    """
    return "\n\n".join(path.read_text(encoding="utf-8") for path in BRIDGE_FILES)


# A snake_case word not right after a dot: "get_preview" or "layer_id", but not the
# GIMP method in "image.undo_group_start()". Guards use it to find tool names in texts.
SNAKE_CASE_WORD = re.compile(r"(?<![.\w])[a-z]+(?:_[a-z]+)+\b")


def bridge_assignment(name: str) -> ast.expr:
    """The value expression of `NAME = ...` (or `NAME: type = ...`) in any bridge module."""
    tree = ast.parse(bridge_source())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return node.value
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            return node.value
    raise AssertionError(f"{name} not found in the bridge")


def bridge_constant(name: str) -> object:
    """Find `NAME = <literal>` at the top level of the plug-in file and return the value."""
    return ast.literal_eval(bridge_assignment(name))


def bridge_dict_keys(name: str) -> tuple[str, ...]:
    """The keys of `NAME = {"key": Gimp.Something, ...}` in the plug-in file.

    For name -> GIMP enum tables (JUSTIFY, CHANNEL_OPS): their values only exist
    inside GIMP, but their keys are the names a tool accepts.
    """
    value = bridge_assignment(name)
    assert isinstance(value, ast.Dict), f"{name} is not a {{...}} table"
    return tuple(ast.literal_eval(key) for key in value.keys if key is not None)


def point_server_at(monkeypatch: pytest.MonkeyPatch, port: int) -> None:
    """Make servers started in this test talk to the bridge on `port` (undone afterwards)."""
    monkeypatch.setenv(PORT_SETTING, str(port))


def json_text_of(result: CallToolResult) -> JsonDict:
    """The JSON text block of a tool result (tools that can send a picture reply as text)."""
    [text] = [block for block in result.content if isinstance(block, TextContent)]
    return json.loads(text.text)


def read_events(path: Path, kind: str | None = None) -> list[JsonDict]:
    """Every event in an activity log file (or only those of `kind`), oldest first."""
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [event for event in events if kind is None or event["event"] == kind]


def red_circle(offset: int = 0) -> Image.Image:
    """A white 512 x 512 picture with a 200 px red circle: the eval's circle case done right.

    `offset` moves the circle right and down by that many pixels (an off-center answer).
    """
    picture = Image.new("RGBA", (512, 512), "#ffffff")
    start = 156 + offset
    ImageDraw.Draw(picture).ellipse((start, start, start + 199, start + 199), fill="#ff0000")
    return picture


def protect_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set every gimp-agent setting to .env.example's value through monkeypatch.

    So values that code under test loads into the environment are undone after the test,
    and settings in the terminal that runs the tests can't leak in.
    """
    from dotenv import dotenv_values  # the agent extra's package: only where it's needed

    from gimp_agent.settings import EXAMPLE_FILE

    for name, value in dotenv_values(EXAMPLE_FILE).items():
        monkeypatch.setenv(name, value or "")
