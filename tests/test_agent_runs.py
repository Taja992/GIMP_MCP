"""Guard: one bad model answer must never stop a whole gimp-agent run.

A real eval run crashed after 8 of 12 cases: the drawer answered with nothing, twice,
PydanticAI raised UnexpectedModelBehavior, and draw() only caught its narrower
cases. So every model call (`<something>_agent.run(...)`) in gimp_agent must sit in
a try that catches UnexpectedModelBehavior itself (which covers empty answers,
answers that never fit the output type, and cut-off answers).
"""

import ast
from pathlib import Path

AGENT_SOURCE = Path(__file__).parent.parent / "src" / "gimp_agent"
RUN_METHODS = {"run", "run_sync", "run_stream"}
CAUGHT = "UnexpectedModelBehavior"


def is_model_call(node: ast.AST) -> bool:
    """True for `draw_agent.run(...)`, `judge_agent.run_sync(...)` and the like."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in RUN_METHODS
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id.endswith("_agent")
    )


def catches_bad_answers(handler: ast.ExceptHandler) -> bool:
    """True if this except names UnexpectedModelBehavior (alone or in a tuple)."""
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(kind, ast.Name) and kind.id == CAUGHT for kind in kinds)


def unguarded_model_calls(source: str) -> list[int]:
    """Line numbers of model calls that no surrounding try protects."""
    lines: list[int] = []

    def visit(node: ast.AST, guarded: bool) -> None:
        if isinstance(node, ast.Call) and is_model_call(node) and not guarded:
            lines.append(node.lineno)
        if isinstance(node, ast.Try):
            protects = any(catches_bad_answers(handler) for handler in node.handlers)
            for child in node.body:  # only the try body is protected, not the excepts
                visit(child, guarded or protects)
            for child in [*node.handlers, *node.orelse, *node.finalbody]:
                visit(child, guarded)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, guarded)

    visit(ast.parse(source), guarded=False)
    return lines


def test_every_model_call_survives_a_bad_answer():
    offenders = [
        f"{path.name}:{line}"
        for path in sorted(AGENT_SOURCE.glob("*.py"))
        for line in unguarded_model_calls(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], (
        f"wrap these model calls in try/except {CAUGHT} (turn it into a note or a "
        f"failed round, as draw.py and judge.py do): {offenders}"
    )


def test_the_guard_finds_the_model_calls_it_checks():
    # If the agents were renamed, the guard would pass by finding nothing.
    sources = {path.name: path.read_text(encoding="utf-8") for path in AGENT_SOURCE.glob("*.py")}
    found = {
        name
        for name, source in sources.items()
        for node in ast.walk(ast.parse(source))
        if is_model_call(node)
    }
    assert found == {"draw.py", "judge.py"}


def test_the_guard_fires_on_an_unprotected_call():
    bare = "async def f():\n    return await draw_agent.run('x')\n"
    narrow = (
        "async def f():\n"
        "    try:\n"
        "        return await judge_agent.run('x')\n"
        "    except OutputTokenLimitExceeded:\n"
        "        return None\n"
    )
    assert unguarded_model_calls(bare) == [2]
    assert unguarded_model_calls(narrow) == [3]  # the crash: only the narrower case caught


def test_the_guard_accepts_a_protected_call():
    protected = (
        "async def f():\n"
        "    try:\n"
        "        return await draw_agent.run('x')\n"
        "    except (UsageLimitExceeded, UnexpectedModelBehavior):\n"
        "        return None\n"
    )
    assert unguarded_model_calls(protected) == []
