"""Keep the version numbers in sync: plug-in, server, pyproject.toml, manifest.json.

The plug-in runs inside GIMP and can't be imported here (it needs GIMP's `gi`),
so these tests read its constants straight from the source file.
"""

import json
import tomllib
from pathlib import Path

from helpers import bridge_constant

from gimp_mcp.bridge_client import PROTOCOL_VERSION

ROOT = Path(__file__).parent.parent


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
