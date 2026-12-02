"""Shared test setup. pytest loads this file automatically."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mock_bridge import MockBridge

from gimp_mcp.bridge_client import BridgeClient


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on asyncio, the same event loop the real server uses.

    anyio's pytest plugin (installed with mcp) reads this fixture. Test files opt in
    with `pytestmark = pytest.mark.anyio`.
    """
    return "asyncio"


@pytest.fixture(autouse=True)  # autouse: applies to every test without being asked for
def activity_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Send the server's activity log to a temp file, never the user's real log folder."""
    path = tmp_path / "activity.jsonl"
    monkeypatch.setenv("GIMP_MCP_ACTIVITY_LOG", str(path))
    return path


@pytest.fixture
async def bridge() -> AsyncIterator[MockBridge]:
    """A running mock bridge with standard replies, stopped after the test."""
    mock = MockBridge()
    await mock.start()
    yield mock
    await mock.stop()


@pytest.fixture
def client(bridge: MockBridge) -> BridgeClient:
    """A client pointed at the mock bridge."""
    return BridgeClient(port=bridge.port)
