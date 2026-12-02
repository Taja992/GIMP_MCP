import json
from pathlib import Path

import pytest
from mcp import Client
from mock_bridge import MockBridge, free_port

from gimp_mcp.activity import MAX_TEXT_LENGTH, SCHEMA_VERSION, default_log_path, outcome
from gimp_mcp.server import server

pytestmark = pytest.mark.anyio


def read_events(path: Path) -> list[dict]:
    """Every event in the activity log, oldest first."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


async def call(tool: str, arguments: dict) -> None:
    """Call one tool on a fresh in-memory server (which writes the log, then closes it)."""
    async with Client(server, raise_exceptions=True) as client:
        await client.call_tool(tool, arguments)


@pytest.fixture
def with_bridge(bridge: MockBridge, monkeypatch: pytest.MonkeyPatch) -> MockBridge:
    """Point the server at the mock bridge."""
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))
    return bridge


async def test_successful_call_is_logged(with_bridge: MockBridge, activity_log: Path):
    await call("ping_gimp", {})

    [event] = read_events(activity_log)  # exactly one line: listing tools etc. isn't logged
    assert event["schema"] == SCHEMA_VERSION
    assert event["event"] == "tool_call"
    assert event["tool"] == "ping_gimp"
    assert event["args"] == {}
    assert event["ok"] is True
    assert event["error_type"] is None
    assert isinstance(event["duration_ms"], int)
    assert "time" in event
    assert "pid" in event


async def test_bridge_error_is_logged(monkeypatch: pytest.MonkeyPatch, activity_log: Path):
    monkeypatch.setenv("GIMP_MCP_PORT", str(free_port()))  # no GIMP listening
    await call("ping_gimp", {})

    [event] = read_events(activity_log)
    assert event["ok"] is False
    assert event["error_type"] == "BridgeNotConnectedError"


async def test_refused_call_is_logged(
    with_bridge: MockBridge, monkeypatch: pytest.MonkeyPatch, activity_log: Path
):
    monkeypatch.setenv("GIMP_MCP_ALLOW_PYTHON", "0")
    await call("execute_python", {"code": "print(1)"})

    [event] = read_events(activity_log)
    assert event["error_type"] == "PythonDisabled"  # never reached GIMP, still logged


async def test_bad_arguments_are_logged(with_bridge: MockBridge, activity_log: Path):
    await call("execute_python", {"code": "x = 1", "timeout_seconds": 0})

    [event] = read_events(activity_log)
    assert event["ok"] is False
    assert event["error_type"] == "ToolError"  # the SDK rejected it before our code ran


async def test_long_text_arguments_are_shortened(with_bridge: MockBridge, activity_log: Path):
    code = "x = 1\n" * 100  # 600 characters
    await call("execute_python", {"code": code})

    [event] = read_events(activity_log)
    logged = event["args"]["code"]
    assert logged.startswith(code[:MAX_TEXT_LENGTH])
    assert logged.endswith(f"(+{len(code) - MAX_TEXT_LENGTH} chars)")


async def test_log_can_be_turned_off(
    with_bridge: MockBridge, monkeypatch: pytest.MonkeyPatch, activity_log: Path
):
    monkeypatch.setenv("GIMP_MCP_ACTIVITY_LOG", "off")
    await call("ping_gimp", {})

    assert not activity_log.exists()


def test_outcome_reads_errors_from_text_content():
    # Tools that return images can't use structured content; their errors arrive as JSON text.
    error = {"ok": False, "error": {"type": "NoImage", "message": "...", "hint": "..."}}
    result = {"content": [{"type": "text", "text": json.dumps(error)}], "isError": False}

    assert outcome(result) == (False, "NoImage")


def test_outcome_treats_plain_text_and_images_as_ok():
    result = {"content": [{"type": "image", "data": "..."}, {"type": "text", "text": "hello"}]}

    assert outcome(result) == (True, None)


def test_default_log_path_is_in_a_gimp_mcp_folder():
    path = default_log_path()

    assert path.name == "activity.jsonl"
    assert path.parent.name == "gimp-mcp"
