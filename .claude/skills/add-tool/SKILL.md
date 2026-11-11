---
name: add-tool
description: Add a new MCP tool end-to-end (bridge handler, server tool, mock-bridge test, docs). Use whenever adding or changing a GIMP MCP tool.
---

# Adding a GIMP MCP tool

1. **Check it should be a tool.** Is it a common operation for textures / photo editing / logos? If it's long-tail, it belongs behind `call_procedure` or `execute_python` instead. Keep the total tool count ~25.
2. **Verify the GIMP 3.2 API** you'll use (docs, GIR introspection, or `search_procedures`/`describe_procedure` against a live GIMP). No `gimpfu`, no GIMP 2.10 names.
3. **Bridge handler** in `gimp_plugin/gimp_mcp_bridge/gimp_mcp_bridge.py`:
   - `def handle_<cmd>(args) -> dict`, registered in `HANDLERS`.
   - Validate args; raise the bridge's typed errors (`InvalidArgument`, `NotFound`, …) with a `hint`.
   - Mutating → undo group + `Gimp.displays_flush()`.
   - stdlib + `gi` only.
4. **Server tool** in the matching `src/gimp_mcp/tools/<area>.py`:
   - verb_noun name, typed params with defaults, `image_id: int | None = None`.
   - Docstring for the LLM: one-line purpose, units/coordinates, ranges, a short example. Keep it tight — it costs tokens on every request.
   - Return compact JSON; images via the shared `imaging` helpers.
5. **Test** in `tests/` using the mock bridge: success path + one error path. `uv run pytest`.
6. **Docs:** tick/add the item in `docs/PLAN.md`; if behavior is surprising, add a line to `docs/DECISIONS.md`.
7. **Manual check** (if GIMP available): restart GIMP (it loads the plug-in straight from the repo), exercise via `uv run mcp dev src/gimp_mcp/server.py`.
