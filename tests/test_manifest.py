"""Check manifest.json, the Claude Desktop extension file, against what we know.

These are our own checks based on the MCP Bundle spec (manifest_version 0.4);
they don't replace the official `mcpb validate` tool.
"""

import json
import tomllib
from pathlib import Path

from gimp_mcp.config import (
    ALLOW_PYTHON_SETTING,
    PORT_SETTING,
    PREVIEW_SIZE_SETTING,
    ROUNDS_SETTING,
    TIMEOUT_SETTING,
)

ROOT = Path(__file__).parent.parent
MANIFEST = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

# Settings the chat app may pass (read by gimp_mcp/config.py). The activity log is left
# to its default in the extension, so it isn't offered there.
SERVER_SETTINGS = {
    ALLOW_PYTHON_SETTING,
    PORT_SETTING,
    ROUNDS_SETTING,
    TIMEOUT_SETTING,
    PREVIEW_SIZE_SETTING,
}


def test_has_required_fields():
    for field in ("manifest_version", "name", "version", "description", "author", "server"):
        assert field in MANIFEST, f"manifest.json is missing {field!r}"
    assert MANIFEST["author"]["name"]


def test_is_a_uv_server_next_to_pyproject():
    server = MANIFEST["server"]

    assert MANIFEST["manifest_version"] == "0.4"  # first version with the "uv" type
    assert server["type"] == "uv"
    assert (ROOT / server["entry_point"]).is_file()


def test_starts_the_same_command_as_pyproject():
    config = MANIFEST["server"]["mcp_config"]
    script_name = config["args"][-1]

    assert config["command"] == "uv"
    assert config["args"][:3] == ["run", "--directory", "${__dirname}"]
    assert script_name in PYPROJECT["project"]["scripts"]


def test_only_passes_settings_the_server_reads():
    env = MANIFEST["server"]["mcp_config"]["env"]
    user_config = MANIFEST["user_config"]

    assert set(env) <= SERVER_SETTINGS
    for value in env.values():  # every "${user_config.X}" must name a declared setting
        if value.startswith("${user_config."):
            assert value.removeprefix("${user_config.").removesuffix("}") in user_config
