---
name: add-tool
description: Add a new MCP tool end-to-end (bridge handler, server tool, mock-bridge test, docs). Use whenever adding or changing a GIMP MCP tool.
---

# Adding a GIMP MCP tool

1. **Check it should be a tool.** Is it a common operation for textures / photo editing / logos? If it's long-tail, it belongs behind `call_procedure` or `execute_python` instead. Keep the total tool count ~25.
2. **Verify the GIMP 3.2 API** you'll use (docs, GIR introspection, or `search_procedures`/`describe_procedure` against a live GIMP). No `gimpfu`, no GIMP 2.10 names.
3. **Bridge handler** in `gimp_plugin/gimp_mcp_bridge/mcp_bridge/<area>.py` (same area name as the server's tool file):
   - `def handle_<cmd>(args) -> dict`, registered in `HANDLERS` in `gimp_mcp_bridge.py` (the file GIMP runs).
   - Reuse `mcp_bridge/common.py` (`require_int`, `int_between`, `read_number`, `read_flag`, `optional_hex`, `read_name`, `require_choice`, `find_image`/`find_layer`, `one_undo_step`, `changed_layer`, `save_file` in image.py, `close_names`); never write the same check out by hand (guards in `test_gimp_traps.py`).
   - Validate args; raise the bridge's typed errors (`InvalidArgument`, `NotFound`, …) with a `hint`.
   - Mutating → undo group + `Gimp.displays_flush()`.
   - stdlib + `gi` only.
   - New command or changed arguments → bump `PROTOCOL_VERSION` in the bridge **and** `src/gimp_mcp/bridge_client.py` (`tests/test_versions.py` checks they match).
4. **Server tool** in `src/gimp_mcp/tools/<area>.py` (the area's file, e.g. `look.py` for tools that change nothing):
   - Import shared parts (`server`, `AppContext`, `JsonDict`, `call_bridge`, `error_result`, `MAX_ROUNDS`) from `gimp_mcp.app`, never from `gimp_mcp.server` (a guard test fails).
   - A new area file must be added to `TOOL_MODULES` in `server.py`, or its tools aren't registered (a guard test fails). Ask the owner before starting a new area.
   - verb_noun name, typed params with defaults, `image_id: int | None = None`.
   - Talk to GIMP with `call_bridge(ctx, cmd, args)`; it already turns connection problems into the standard error shape.
   - A helper that can fail raises a specific exception that the tool catches once (like `render_preview` → `PreviewError`); never return "a value or an error dict".
   - A new setting goes in `src/gimp_mcp/config.py` (name, default, reader) and nowhere else; add it to `manifest.json` / `examples/mcp_config.json` if users should see it.
   - Docstring for the LLM: one-line purpose, units/coordinates, ranges, a short example. Keep it tight — it costs tokens on every request.
   - Return compact JSON; images via the shared `imaging` helpers.
5. **Test** in `tests/test_<area>.py` with the shared fixtures, never a copied one: `mcp_client` for standard replies, `call_tool(tool, args, reply=...)` for custom ones, with `replying_to(cmd, reply)` / `ok_reply` / `error_reply` from `mock_bridge.py`. Success path + one error path. Add a standard reply for the new command to `mock_bridge.standard_reply`. `uv run pytest`.
6. **Docs:** tick/add the item in `docs/PLAN.md`; the command's wire format in `docs/ARCHITECTURE.md`; if behavior is surprising, add a line to `docs/DECISIONS.md`; a NOTES.md bullet if it's a new feature.
7. **Manual check** (if GIMP available): restart the bridge (`uv run python experiments/ping_bridge.py stop`, then Filters → Development → MCP → Start Bridge; GIMP rereads the plug-in file each run — only new procedures/menu items need a GIMP restart), exercise via `uv run mcp dev src/gimp_mcp/server.py`.
