"""Guard: every error type the model can get is explained in docs/ARCHITECTURE.md.

The model reads the "type" of an error to decide what to do; the owner and other
developers read the table to know what each one means. This keeps the two in step.
"""

import ast
import re
from pathlib import Path

from helpers import BRIDGE_FILE

ROOT = Path(__file__).parent.parent
ARCHITECTURE = ROOT / "docs" / "ARCHITECTURE.md"
SERVER_FILES = sorted((ROOT / "src" / "gimp_mcp").rglob("*.py"))
# Calls that name an error type, and which argument holds it.
TYPE_ARGUMENT = {"CommandError": 0, "error_response": 1, "error_result": 0}


def error_types_in(source: str) -> set[str]:
    """Error types written as text in error calls, plus exception classes named *Error."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", None))
            position = TYPE_ARGUMENT.get(name or "")
            if position is not None and len(node.args) > position:
                argument = node.args[position]
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    found.add(argument.value)
        elif isinstance(node, ast.ClassDef) and node.name.endswith("Error"):
            found.add(node.name)
    return found


def documented_types() -> set[str]:
    """The `Type` names in the first column of ARCHITECTURE.md's error table."""
    section = ARCHITECTURE.read_text(encoding="utf-8").split("### Error types", 1)[1]
    section = section.split("\n## ", 1)[0]  # up to the next chapter
    rows = [line for line in section.splitlines() if line.startswith("| `")]
    return {name for row in rows for name in re.findall(r"`(\w+)`", row.split("|")[1])}


def test_every_error_type_is_explained():
    used = error_types_in(BRIDGE_FILE.read_text(encoding="utf-8"))
    for path in SERVER_FILES:
        used |= error_types_in(path.read_text(encoding="utf-8"))
    # Carriers, never a reply type: CommandError holds a type, BridgeError is the base of
    # the three Bridge*Error classes, PreviewError holds a finished error reply, and
    # ImageTooLargeError (imaging.py) becomes a PreviewFailed reply in look.in_worker.
    used -= {"CommandError", "BridgeError", "PreviewError", "ImageTooLargeError"}

    assert used - documented_types() == set()


def test_error_type_guard_fires():
    source = (
        'raise CommandError("DiskFull", "no room", "free some space")\n'
        'error_result("Grumpy", "message", "hint")\n'
        "class StrangeError(Exception): ...\n"
    )

    assert error_types_in(source) == {"DiskFull", "Grumpy", "StrangeError"}
