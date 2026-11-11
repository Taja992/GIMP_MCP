---
name: check
description: Run all code quality checks (formatting, lint, types, tests) and report the results in plain words. Use after changing code, before a commit, or when the owner asks "does it all pass?".
---

# Check

Runs every quality check from the repo root and explains the results simply.

1. `uv run ruff format --check .` checks the formatting
2. `uv run ruff check .` finds code smells and likely bugs
3. `uv run pyright` checks the type hints
4. `uv run pytest` runs the tests

Notes:
- Run all four even if one fails, so the owner sees the whole picture.
- pytest exit code 5 means "no tests found". That's fine before any tests exist, not a failure.
- Formatting and many lint issues fix themselves: `uv run ruff format .` and `uv run ruff check --fix .`. Say which fixes were automatic.
- Bridge code (`gimp_plugin/`) runs on GIMP's Python 3.14, not the venv. It can only be type-checked through the `gi` stubs; real behavior needs a manual test in GIMP.

## Report
Give a short table (check, pass or fail, one-line summary). For each failure:
- explain in plain words what's wrong and why it matters
- fix it if it's in code Claude wrote this session. If the owner wrote it, explain the fix and let them choose.
