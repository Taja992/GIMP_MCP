"""Shared test setup. pytest loads this file automatically."""

from collections.abc import AsyncIterator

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
