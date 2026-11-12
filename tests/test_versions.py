"""Keep the version numbers in sync: plug-in, server, pyproject.toml, manifest.json.

The plug-in runs inside GIMP and can't be imported here (it needs GIMP's `gi`),
so these tests read its constants straight from the source file.
"""

import ast
import json
import tomllib
from pathlib import Path

from gimp_mcp.bridge_client import PROTOCOL_VERSION

ROOT = Path(__file__).parent.parent
BRIDGE_FILE = ROOT / "gimp_plugin" / "gimp_mcp_bridge" / "gimp_mcp_bridge.py"


def bridge_constant(name: str) -> object:
    """Find `NAME = <literal>` at the top level of the plug-in file and return the value."""
    tree = ast.parse(BRIDGE_FILE.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {BRIDGE_FILE.name}")


def pyproject_version() -> str:
    """The project version from pyproject.toml (the source of truth)."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return pyproject["project"]["version"]


def test_plugin_version_matches_pyproject():
    assert bridge_constant("BRIDGE_VERSION") == pyproject_version()


def test_claude_extension_version_matches_pyproject():
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["version"] == pyproject_version()


def test_plugin_protocol_matches_server():
    assert bridge_constant("PROTOCOL_VERSION") == PROTOCOL_VERSION
