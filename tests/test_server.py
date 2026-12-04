import ast
from pathlib import Path
from types import ModuleType

import pytest
from helpers import ToolCaller, json_text_of, point_server_at
from mcp import Client
from mock_bridge import PING_RESULT, JsonDict, MockBridge, free_port, ok_reply

from gimp_mcp.config import ALLOW_PYTHON_SETTING
from gimp_mcp.server import TOOL_MODULES, server

pytestmark = pytest.mark.anyio  # run every async test in this file with anyio


async def test_ping_gimp_is_listed_with_a_description(mcp_client: Client):
    tools = (await mcp_client.list_tools()).tools
    ping = next(tool for tool in tools if tool.name == "ping_gimp")

    assert ping.description is not None
    assert "Call this first" in ping.description
    assert ping.input_schema["properties"] == {}  # ctx is injected, not a model-facing argument


async def test_ping_gimp_returns_bridge_result(mcp_client: Client):
    result = await mcp_client.call_tool("ping_gimp", {})

    assert result.structured_content == {"ok": True, "result": PING_RESULT}  # no warning/note


async def test_ping_gimp_without_bridge_returns_error_with_hint(monkeypatch: pytest.MonkeyPatch):
    point_server_at(monkeypatch, free_port())  # nothing listening there
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool("ping_gimp", {})

    assert result.structured_content is not None
    assert result.structured_content["ok"] is False
    error = result.structured_content["error"]
    assert error["type"] == "BridgeNotConnectedError"
    assert "Start Bridge" in error["hint"]


async def test_execute_python_forwards_code_and_returns_result(
    bridge: MockBridge, mcp_client: Client
):
    result = await mcp_client.call_tool("execute_python", {"code": "print('hi')\nresult = 42"})

    info = json_text_of(result)  # execute_python replies as text, since it can carry a picture
    assert info["ok"] is True
    assert info["result"] == {"output": "hi\n", "result": 42}
    assert bridge.requests[0]["cmd"] == "execute_python"  # then export_preview (test_auto_preview)
    assert bridge.requests[0]["args"] == {"code": "print('hi')\nresult = 42"}


async def test_execute_python_rejects_out_of_range_timeout(mcp_client: Client):
    result = await mcp_client.call_tool("execute_python", {"code": "x = 1", "timeout_seconds": 0})

    assert result.is_error  # rejected by the SDK's argument check before our code runs


@pytest.mark.parametrize("value", ["0", "false", "No", "off"])
async def test_execute_python_can_be_turned_off(
    call_tool: ToolCaller, monkeypatch: pytest.MonkeyPatch, value: str
):
    monkeypatch.setenv(ALLOW_PYTHON_SETTING, value)
    result, requests = await call_tool("execute_python", {"code": "print('hi')"})

    info = json_text_of(result)
    assert info["ok"] is False
    assert info["error"]["type"] == "PythonDisabled"
    assert ALLOW_PYTHON_SETTING in info["error"]["hint"]
    assert requests == []  # nothing reached GIMP


async def ping_against_plugin(call_tool: ToolCaller, ping_result: JsonDict) -> JsonDict:
    """ping_gimp's reply when the plug-in answers ping with `ping_result`."""

    async def plugin(request: JsonDict) -> bytes:
        return ok_reply(request, ping_result)

    result, _ = await call_tool("ping_gimp", {}, reply=plugin)
    assert result.structured_content is not None
    return result.structured_content


async def test_ping_gimp_warns_when_plugin_protocol_is_older(call_tool: ToolCaller):
    reply = await ping_against_plugin(call_tool, {**PING_RESULT, "protocol_version": 0})

    assert reply["ok"] is True
    assert "GIMP plug-in is outdated" in reply["warning"]
    assert "note" not in reply


async def test_ping_gimp_warns_when_plugin_sends_no_protocol(call_tool: ToolCaller):
    reply = await ping_against_plugin(call_tool, {"pong": True})  # a plug-in from before this

    assert "GIMP plug-in is outdated" in reply["warning"]


async def test_ping_gimp_warns_when_server_protocol_is_older(call_tool: ToolCaller):
    reply = await ping_against_plugin(call_tool, {**PING_RESULT, "protocol_version": 999})

    assert "MCP server is outdated" in reply["warning"]


async def test_ping_gimp_notes_when_only_version_differs(call_tool: ToolCaller):
    reply = await ping_against_plugin(call_tool, {**PING_RESULT, "bridge_version": "0.0.9"})

    assert "0.0.9" in reply["note"]
    assert "warning" not in reply


# --- guards: how the tools get registered ---

PACKAGE = Path(__file__).parent.parent / "src" / "gimp_mcp"


def unlisted_tool_files(tools_folder: Path, listed: tuple[ModuleType, ...]) -> list[str]:
    """Names of the tool files in `tools_folder` that aren't in `listed`."""
    listed_names = {module.__name__.rsplit(".", 1)[-1] for module in listed}
    files = {path.stem for path in tools_folder.glob("*.py") if path.stem != "__init__"}
    return sorted(files - listed_names)


def test_every_tool_file_is_registered():
    # A tool only exists once its file is imported (@server.tool() runs at import).
    # A new tools/<area>.py missing from TOOL_MODULES would quietly have no tools.
    assert unlisted_tool_files(PACKAGE / "tools", TOOL_MODULES) == []


def test_the_registration_guard_catches_a_forgotten_file(tmp_path: Path):
    for name in (
        "__init__",
        "adjust",
        "core",
        "draw",
        "image",
        "layers",
        "look",
        "select",
        "forgotten",
    ):
        (tmp_path / f"{name}.py").write_text("", encoding="utf-8")

    assert unlisted_tool_files(tmp_path, TOOL_MODULES) == ["forgotten"]


def imports_the_entry_point(tree: ast.AST) -> bool:
    """True if the code imports gimp_mcp.server (in any of the usual spellings)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            alias.name == "gimp_mcp.server" for alias in node.names
        ):
            return True
        if isinstance(node, ast.ImportFrom):
            names = {alias.name for alias in node.names}
            if node.module == "gimp_mcp.server" or (
                node.module == "gimp_mcp" and "server" in names
            ):
                return True
    return False


def test_nothing_in_the_package_imports_the_entry_point():
    # server.py also runs as a file (Claude Desktop), where Python names it __main__.
    # Importing gimp_mcp.server from inside the package would load it a second time,
    # with a second `server` object: tools would register there, not on the running one.
    # Shared parts belong in app.py.
    offenders = [
        str(path.relative_to(PACKAGE))
        for path in PACKAGE.rglob("*.py")
        if imports_the_entry_point(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == [], f"import from gimp_mcp.app instead: {offenders}"


@pytest.mark.parametrize(
    "code",
    [
        "from gimp_mcp.server import server",
        "from gimp_mcp import server",
        "import gimp_mcp.server",
    ],
)
def test_the_entry_point_guard_catches_each_spelling(code: str):
    assert imports_the_entry_point(ast.parse(code))
    assert not imports_the_entry_point(ast.parse("from gimp_mcp.app import server"))


ROOT = PACKAGE.parent.parent
JSON_DICT_HOME = PACKAGE / "bridge_client.py"


def assigned_names(node: ast.AST) -> list[ast.expr]:
    """What `x = ...` or `x: T = ...` assigns to. (`type x = ...` is 3.12 syntax, which
    the code can't use: the server supports 3.11.)"""
    if isinstance(node, ast.Assign):
        return node.targets
    if isinstance(node, ast.AnnAssign):
        return [node.target]
    return []


def defines_json_dict(tree: ast.AST) -> bool:
    """True if the code assigns `JsonDict = ...` itself."""
    return any(
        isinstance(target, ast.Name) and target.id == "JsonDict"
        for node in ast.walk(tree)
        for target in assigned_names(node)
    )


def test_json_dict_is_defined_once():
    # It was defined five times (activity, app, bridge_client, mock_bridge, the viewer).
    # The bridge plug-in keeps its own: it runs in GIMP and can't import the server.
    offenders = [
        str(path.relative_to(ROOT))
        for folder in ("src", "tests", "experiments")
        for path in (ROOT / folder).rglob("*.py")
        if path != JSON_DICT_HOME and defines_json_dict(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == [], "import JsonDict from gimp_mcp.bridge_client"


def test_json_dict_guard_fires():
    assert defines_json_dict(ast.parse("JsonDict = dict[str, Any]\n"))
    assert defines_json_dict(ast.parse("JsonDict: TypeAlias = dict[str, Any]\n"))
    assert not defines_json_dict(ast.parse("from gimp_mcp.bridge_client import JsonDict\n"))
