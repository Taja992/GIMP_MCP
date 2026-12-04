"""gimp_client: the agent's only door to GIMP. The real server (child process), mock bridge."""

import ast
from pathlib import Path

import pytest
from helpers import AgentServerWith, point_server_at
from mock_bridge import JsonDict, MockBridge, error_reply, replying_to
from pydantic_ai import BinaryContent
from pydantic_ai.mcp import MCPToolset

from gimp_agent.gimp_client import (
    LayerListError,
    ToolFailedError,
    add_empty_layer,
    create_canvas,
    drop_next,
    export_png,
    gimp_server,
    image_layer_names,
    layer_names,
    open_image,
    open_image_ids,
    show_result,
)
from gimp_mcp.config import ALLOW_PYTHON_SETTING

pytestmark = pytest.mark.anyio

CODE = "image = Gimp.get_images()[0]"
AGENT_SOURCE = Path(__file__).parent.parent / "src" / "gimp_agent"


async def test_agents_server_always_allows_python(
    bridge: MockBridge, monkeypatch: pytest.MonkeyPatch
):
    # The agent draws with execute_python, so a terminal "off" mustn't reach its server.
    point_server_at(monkeypatch, bridge.port)
    monkeypatch.setenv(ALLOW_PYTHON_SETTING, "0")
    async with gimp_server() as server:
        await server.client.call_tool("execute_python", {"code": CODE}, raise_on_error=False)
    assert bridge.requests[0]["cmd"] == "execute_python"  # reached GIMP


def test_drop_next_leaves_other_parts_alone():
    picture = BinaryContent(data=b"png", media_type="image/png")
    result = drop_next([picture, {"ok": True, "next": "check it"}, "plain text"])
    assert result == [picture, {"ok": True}, "plain text"]


async def test_final_image_made_by_this_run_gets_a_window(
    agent_server: MCPToolset, bridge: MockBridge
):
    assert await open_image_ids(agent_server) == {1}  # what the mock's get_image_state lists
    await show_result(agent_server, image_id=5, before={1})

    [code] = [r["args"]["code"] for r in bridge.requests if r["cmd"] == "execute_python"]
    assert "Gimp.Image.get_by_id(5)" in code
    assert "Gimp.Display.new(image)" in code
    assert "image.is_valid()" in code  # get_by_id trap: closed ids still give an object


async def test_images_open_before_the_run_get_no_second_window(
    agent_server: MCPToolset, bridge: MockBridge
):
    assert await show_result(agent_server, image_id=1, before={1}) is False
    assert await show_result(agent_server, image_id=None, before=set()) is False  # nothing drawn
    assert not [r for r in bridge.requests if r["cmd"] == "execute_python"]


async def test_layer_names_lists_every_layer_of_every_image(agent_server: MCPToolset):
    # The mock image: a group (3) holding "Circle" (4), and a background (2).
    names = await layer_names(agent_server)
    assert names == {3: "Logo group", 4: "Circle", 2: "Background"}


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ({"type": "NoImage", "message": "no image is open in GIMP"}, {}),  # nothing to protect
        ({"type": "BridgeTimeout", "message": "GIMP didn't answer"}, LayerListError),
    ],
)
async def test_layer_names_never_mistakes_no_answer_for_no_layers(
    agent_server_with: AgentServerWith, error: JsonDict, expected: object
):
    async def fail(request: JsonDict) -> bytes:
        return error_reply(request, error)

    async with agent_server_with(replying_to("get_image_state", fail)) as server:
        if expected is LayerListError:
            with pytest.raises(LayerListError):
                await layer_names(server)
        else:
            assert await layer_names(server) == expected


async def test_image_layer_names_lists_one_images_layers(
    agent_server: MCPToolset, bridge: MockBridge
):
    assert await image_layer_names(agent_server, 1) == {
        3: "Logo group",
        4: "Circle",
        2: "Background",
    }
    assert bridge.requests[-1]["args"] == {"image_id": 1}


async def test_setup_and_export_calls_send_what_they_say(
    agent_server: MCPToolset, bridge: MockBridge, tmp_path: Path
):
    assert await open_image(agent_server, tmp_path / "photo.png") == 3  # the mock's new image
    assert await create_canvas(agent_server, 64, 32) == 1
    await add_empty_layer(agent_server, 1, "Signature")
    await export_png(agent_server, 1, tmp_path / "final.png")

    sent = {r["cmd"]: r["args"] for r in bridge.requests}
    assert sent["open_image"] == {"path": str(tmp_path / "photo.png")}
    assert sent["create_canvas"]["width"] == 64 and sent["create_canvas"]["height"] == 32
    assert sent["add_layer"]["name"] == "Signature"
    assert sent["export_image"]["path"] == str(tmp_path / "final.png")
    assert sent["export_image"]["image_id"] == 1


async def test_a_refused_call_raises_with_gimps_message_and_hint(
    agent_server_with: AgentServerWith,
):
    async def refuse(request: JsonDict) -> bytes:
        error = {"type": "BadSize", "message": "too big", "hint": "use at most 8192"}
        return error_reply(request, error)

    async with agent_server_with(replying_to("create_canvas", refuse)) as server:
        with pytest.raises(ToolFailedError, match="create_canvas failed: too big use at most 8192"):
            await create_canvas(server, 64, 64)


def calls_tools_directly(source: str) -> bool:
    """True if the code calls a server tool itself: `<something>.client.call_tool(...)`."""
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "call_tool"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "client"
        for node in ast.walk(ast.parse(source))
    )


def test_only_gimp_client_calls_server_tools_itself():
    """Guard: the loop, the judge and the drawer go through gimp_client, never MCP directly.

    The drawing model's own tool calls go through PydanticAI and don't count.
    """
    offenders = [
        path.name
        for path in AGENT_SOURCE.glob("*.py")
        if path.name != "gimp_client.py" and calls_tools_directly(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"call GIMP through gimp_agent/gimp_client.py, not here: {offenders}"


def test_the_guard_sees_a_direct_call():
    assert calls_tools_directly('await server.client.call_tool("get_preview", {})')
    assert not calls_tools_directly('await call_json(server, "get_preview", {})')
