# Decisions

Short log of non-obvious choices. Newest at bottom. Format: date — decision — why.

- 2026-11-11 — Two-process design (FastMCP server + in-GIMP socket bridge) — plug-ins can't host an MCP stdio server cleanly and lack pip packages; live GUI lets the user watch.
- 2026-11-11 — Hybrid tool surface (~25 curated tools + PDB discovery + `execute_python`) — exposing the whole PDB floods context; curated tools are reliable, escape hatches cover the long tail.
- 2026-11-11 — Previews passed via temp file path, not over the socket — same machine; avoids base64 framing and size limits.
- 2026-11-11 — Model-agnostic, with a planned "lite" profile — must run on local VLMs via LM Studio/Ollama with smaller context and weaker tool calling.
- 2026-11-11 — Target GIMP 3.2 API only — GIMP 2.10 is also installed but its Python 2 / gimpfu API is incompatible.
- 2026-11-12 — Ruff (format + curated lint set) and Pyright — Ruff is one tool for formatting and linting with auto-fix; Pyright matches VS Code's Pylance so editor and checks agree. mypy's plugin advantage isn't needed here.
- 2026-11-12 — Install the plug-in the standard GIMP way (no custom installer) — GIMP docs and popular plug-ins (e.g. Batcher) use "put the folder in plug-ins, restart"; dev adds the repo folder via Preferences → Folders → Plug-ins; public gets a release zip.
- 2026-11-12 — Pyright relaxed for `gimp_plugin/` (missing imports off) — GIMP's API ships only as a binary typelib, no type info; Ruff still lints it fully, real proof is running it in GIMP.
- 2026-11-12 — Verify GIMP APIs with a re-runnable headless script (`experiments/verify_gimp_api.py`) and record results in `docs/GIMP_API.md` — models (and people) mix up GIMP 2/3 APIs; a script proves it and catches breakage after GIMP updates.
- 2026-11-12 — Bridge waits with a blocking `select()` loop in the run function, not a GLib main loop or timer — copies GIMP's own Script-Fu Server; wakes instantly, no idle CPU, one thread so GIMP calls are safe; `GLib.io_add_watch` is unreliable for sockets on Windows. Replaces the earlier "GLib.io_add_watch" plan.
- 2026-11-12 — Bridge has a `stop` command — restart the bridge without restarting GIMP.
- 2026-11-12 — Export via `Gimp.file_save` by default; use `file-png-export` only when PNG options are needed — simplest call, format follows the extension.
- 2026-11-12 — Bridge client is async (asyncio) — FastMCP is async; a slow GIMP command must not freeze the server.
- 2026-11-12 — New TCP connection per bridge command, no retries — nothing goes stale after a GIMP restart, so "reconnect" is automatic; never retrying means a command can't run twice. Localhost connect cost is negligible.
- 2026-11-12 — Bridge client raises exceptions for connection problems but returns `ok: false` replies as data — a failing GIMP command is a normal answer; only a broken link is exceptional. The server layer turns exceptions into structured errors.
- 2026-11-12 — Use mcp 2.x (`MCPServer`, FastMCP's new name), pinned `<3` — current line gets fixes and features; most tutorials still show 1.x `FastMCP`, so expect small renames.
- 2026-11-12 — Tools reach the `BridgeClient` through a lifespan + `ctx: Context[AppContext]` — the SDK's documented way to share startup resources; `ctx` is hidden from the model's schema. The lifespan reads `GIMP_MCP_PORT`, which is also how tests point the server at the mock bridge.
- 2026-11-12 — Async tests use anyio's pytest plugin (`pytestmark = pytest.mark.anyio`), not pytest-asyncio — the MCP SDK is built on anyio and documents this; pytest-asyncio runs fixture setup/teardown in different tasks, which crashes anyio's `async with` blocks.
- 2026-11-12 — Pyright `reportDeprecated = "warning"` — Pylance shows deprecations only as editor hints, so the CLI/check skill missed one (`AsyncIterator` with `@asynccontextmanager`); warnings make them visible without failing the build.
- 2026-11-12 — `execute_python` returns printed text plus the code's `result` variable — models already use print(); `result` gives structured data. Non-JSON parts (e.g. `Gimp.Layer`) become their repr instead of failing.
- 2026-11-12 — Bridge handlers raise `CommandError(type, message, hint)` for expected failures — gives the model typed errors with advice; other exceptions still become generic error replies.
- 2026-11-12 — `execute_python` doesn't wrap undo groups automatically — the code may touch several images or none; the tool docstring tells the model to do it.
- 2026-11-12 — `GIMP_MCP_ALLOW_PYTHON` will gate the model, not the socket — any local program can reach 127.0.0.1:10008, but such a program already runs as the user; documented rather than locked down.
- 2026-11-12 — `.vscode/extensions.json` lists mypy and autopep8 as unwanted — they clash with Pyright/Ruff and cause confusing duplicate errors.
- 2026-11-12 — With `GIMP_MCP_ALLOW_PYTHON` off, `execute_python` stays listed but refuses with a `PythonDisabled` error and hint — testable via the lifespan; hiding it would need the switch read at import time and module reloads in tests.
- 2026-11-12 — `execute_python` takes `timeout_seconds` (1–300, default 30), validated by the SDK via pydantic `Field` — slow filters need longer; the range stops nonsense values. A timeout doesn't stop GIMP; the docstring warns the model.
- 2026-11-12 — `pydantic` declared as a direct dependency — `server.py` imports it; relying on it arriving via `mcp` would be fragile.
- 2026-11-12 — No `.env` / `.env.example`; settings live in the MCP client's config `"env"` block — that's how clients pass settings to servers they launch; a second place would repeat it and confuse when they disagree.
- 2026-11-12 — README stays plain prose; the ready-to-copy client config lives in `examples/mcp_config.json` — owner wants the README an easy read; Claude Desktop and LM Studio share the same config shape, so one example serves both.
- 2026-11-12 — Plug-in version check is a hybrid: protocol number differs → warning (tools will fail); only the version string differs → gentle note — exact-match-only would tell users to reinstall the plug-in on every release even when it didn't change; protocol-only would hide plug-in bug fixes. Tests keep `BRIDGE_VERSION` = pyproject version and both `PROTOCOL_VERSION`s equal.
- 2026-11-12 — No separate `get_version` bridge command; `ping` carries the versions — the model calls `ping_gimp` first anyway; one less command.
- 2026-11-12 — Install the plug-in by pointing GIMP at the repo's `gimp_plugin` folder; no release zip yet — users need the repo for the server anyway, and one `git pull` updates both sides; a zipped copy would drift. Zip returns when the server ships without the repo.
- 2026-11-12 — Plug-in file stored executable in git (`git update-index --chmod=+x`) — GIMP on Linux/macOS only runs executable plug-ins; Windows can't set the bit on disk, so it's set in the index.
- 2026-11-12 — Autostart is opt-in (off by default) with a menu toggle — GIMP always starts an installed no-argument `PERSISTENT` procedure, so the procedure checks a saved setting itself; off by default keeps `execute_python` unreachable unless the user wants the bridge running.
- 2026-11-12 — Autostart setting is a small JSON file (`gimp_mcp_bridge.json`) in GIMP's settings folder, not a GIMP parasite — plain text the user can inspect or delete; no unverified API.
- 2026-11-12 — Bridge menu items are usable with no image open (`set_sensitivity_mask` incl. `NO_IMAGE`) — the bridge doesn't need an image; by default GIMP greys plug-in menu items out without one.
