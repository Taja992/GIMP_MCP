# GIMP MCP

An MCP server that lets an LLM drive a live GIMP 3.2 instance and visually review its own work:
**prompt → act in GIMP → preview image → model critiques → edit → repeat until satisfied.**

The MCP server only exposes tools; the *client* (Claude Desktop, LM Studio, etc.) runs the loop.

## How we work (read first)

The owner is **learning** while building this. Understanding matters as much as the code.

- **Talk before building.** Never write or change code without first saying what you'll do, which files change, and why — then wait for a go-ahead. Small, one-idea steps.
- **Explain in detail as we go:** what each part does, why it's built that way, the pattern or Python feature used (and what problem it solves), jargon explained the first time, and how to run/try it.
- **Relate examples to .NET / C#** — the owner knows C# best. Compare Python concepts to their C# counterparts (e.g. decorator ≈ attribute, `pyproject.toml` ≈ `.csproj`, `async def` ≈ `async Task`, Protocol ≈ interface, `ruff format` ≈ CSharpier) and say where the analogy breaks.
- **Ask real choices** with the AskUserQuestion menu in plain words, recommended option first. No lettered/numbered text lists of questions.
- The owner wants to be able to **explain this code to others later** — favor clear, conventional code over clever code.
- Leave changes uncommitted; suggest a commit message. The owner commits.
- Skills: `next-step` (guided build step), `check` (format/lint/types/tests), `explain` (walk through code), `add-tool`, `handoff` (wrap up and write a prompt for a fresh Claude instance).

## Current status

Phase 0 done. Bridge plug-in has "Start Bridge" (Filters → Development → MCP): socket on 127.0.0.1:10008, `ping` and `stop` commands, tested headless and in the GUI. Phase 1 in progress: `src/gimp_mcp` is an installable package (uv_build). `bridge_client.py` (async, fresh connection per command, connect/reply timeouts, `BridgeNotConnectedError`/`BridgeTimeoutError`/`BridgeReplyError` with hints). `server.py` uses **mcp 2.x `MCPServer`** (the renamed FastMCP) with a lifespan that creates the `BridgeClient` (port from `GIMP_MCP_PORT`); tools get it via `ctx: Context[AppContext]`. First tool `ping_gimp`; `uv run gimp-mcp` verified over stdio. Tests use anyio's pytest plugin + in-memory `Client(server)` against `tests/mock_bridge.py`. Bridge has `execute_python` (exec in fresh namespace, returns printed `output` + `result` variable; `CommandError(type, message, hint)` for typed errors), tested headless including drawing a red square. Server tool `execute_python(code, timeout_seconds=30)` done (refuses with `PythonDisabled` when `GIMP_MCP_ALLOW_PYTHON` is off), verified end to end over stdio against headless GIMP. Client setup documented: README (plain prose) says where each app's config is; full example in `examples/mcp_config.json` (verified launching as written). Settings live only in the client config's `"env"` block (no `.env`). Version check done: `ping` reports `bridge_version` + `protocol_version`; `ping_gimp` adds `warning` (protocol differs) or `note` (only version differs); no separate `get_version`. README has install steps (uv sync, point GIMP at the repo's `gimp_plugin` folder); release zip deferred to Later; plug-in file is mode 100755 in git. Autostart built: hidden no-argument `PERSISTENT` procedure (+ `persistent_ready()`) reads `gimp_mcp_bridge.json` in `Gimp.directory()`; menu "Toggle Bridge Autostart"; off by default; verified headless. Menu items usable with no image open. Claude Desktop 5.x has no Edit Config, so `manifest.json` (MCP Bundle 0.4, `uv` type, one setting "Allow Python in GIMP") makes the repo an extension installed via Install unpacked extension; launch simulated + tested (`tests/test_manifest.py`); official `mcpb validate` not run (needs owner's OK to run npx). Server stays client-agnostic; HTTP transport + remote access with auth planned (PLAN Phase 5). **Phase 1 done (2026-11-12):** the extension is installed in Claude Desktop 5.1231 and Claude drew in GIMP from a prompt. Still unknown: whether "Install unpacked extension" uses the repo folder in place or copies it (affects whether `git pull` updates it). Next: Phase 2 — `get_preview` (the model's eyes). Verified end to end in GUI GIMP: `ping_gimp` via MCP Inspector, red square via `execute_python` (incl. `Gimp.Display.new`). See [docs/PLAN.md](docs/PLAN.md).

## Links

- Roadmap & status: [docs/PLAN.md](docs/PLAN.md) — update checkboxes as work lands.
- Architecture & wire protocol: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Decisions log: [docs/DECISIONS.md](docs/DECISIONS.md) — append when making a non-obvious choice.

## Target use cases (drive tool priorities)

1. **Textures for Blender meshes** — seamless/tileable, power-of-two sizes, PBR-ish map sets (albedo, roughness, height/normal), tiled previews for review.
2. **Editing external images** — open, crop, color correct, retouch, resize, export.
3. **Logo / brand design** — text, shapes, paths, palettes, exporting size variants and transparent PNGs.

## Architecture (two processes)

```
LLM client ──stdio MCP──► src/gimp_mcp (MCPServer, mcp 2.x, normal Python 3.11+)
                               └──TCP 127.0.0.1:10008, newline-delimited JSON──►
                          gimp_plugin/gimp_mcp_bridge (runs INSIDE GIMP, GIMP's bundled Python)
```

- **Bridge** (`gimp_plugin/`): thin. Receives a command, runs it against the Gimp/PDB API on the main loop, returns JSON. No business logic, no MCP imports — it runs on GIMP's interpreter which has no third-party packages.
- **Server** (`src/gimp_mcp/`): all tool definitions, validation, image downscaling/grid overlays, prompts, resources. Must work with no GIMP running (returns a clear "bridge not connected" error).

## Environment

- Windows 11, GIMP **3.2.6** at `C:\Users\Taja\AppData\Local\Programs\GIMP 3\bin\gimp-3.exe`. Its bundled Python is **3.14.7** (`...\GIMP 3\bin\python.exe`) — the bridge runs on this.
- GIMP 2.10 is *also* installed (`C:\Program Files\GIMP 2`) — never target it.
- GIMP 3.2 user config: `%APPDATA%\GIMP\3.2\`. GIMP's own plug-in API folder is named `3.0` (API version) — don't confuse the two.
- Plug-in install (GIMP's standard way): the repo's `gimp_plugin\` folder is added in GIMP → Edit → Preferences → Folders → Plug-ins, so edits are live: GIMP rereads the `.py` on every run, so after a code edit just `stop` the bridge and Start Bridge again (verified). Only registration changes (new procedures/menu items, `do_create_procedure`) need a GIMP restart. Public users do the same with their copy of the repo (README → Install); a release zip comes later, once the server ships without the repo. Folder name MUST equal the `.py` file name.
- Server tooling: `uv` (installed). System Python 3.11.

## Commands

```
uv sync                                  # install deps
uv run gimp-mcp                          # run MCP server (stdio); bridge port: GIMP_MCP_PORT (default 10008)
uv run pytest                            # tests (use mock bridge; no GIMP needed)
uv run ruff format .                     # auto-format (like CSharpier)
uv run ruff check --fix .                # lint + auto-fix (rules + reasons in pyproject.toml)
uv run pyright                           # type check (same engine as VS Code Pylance)
uv run mcp dev src/gimp_mcp/server.py    # MCP Inspector for manual tool testing
# Verify GIMP API headless (command in experiments/verify_gimp_api.py docstring)
```

## GIMP 3 API rules (the model WILL get these wrong — check every time)

- Use GIMP 3 API: `gi.require_version('Gimp', '3.0'); from gi.repository import Gimp, GLib, Gegl`. **Never** `gimpfu`, `pdb.gimp_*` or GIMP 2.10 idioms.
- Plug-in = subclass of `Gimp.PlugIn` + `Gimp.main(...)`. File needs a shebang and must be executable-registered by GIMP.
- **All GIMP calls on the plug-in's one thread.** The bridge waits with a blocking `select()` loop inside the run function (like GIMP's Script-Fu Server) — no worker threads touching Gimp objects, no `GLib.io_add_watch` (unreliable for sockets on Windows).
- PDB calls: `Gimp.get_pdb().lookup_procedure(name)` → `create_config()` → `config.set_property(...)` → `proc.run(config)`. Prefer direct API objects (`Gimp.Image`, `Gimp.Layer`, `Gimp.Drawable`) when they exist.
- GEGL filters on drawables: `Gimp.DrawableFilter.new(drawable, "gegl:op", name)` → `get_config().set_property(...)` → `drawable.merge_filter(f)` (verified).
- **Verified patterns live in [docs/GIMP_API.md](docs/GIMP_API.md)** — check there first; add to it (and to `experiments/verify_gimp_api.py`) when verifying something new.
- Wrap each mutating command in `image.undo_group_start()` / `undo_group_end()` so one tool call = one undo step. Call `Gimp.displays_flush()` after edits.
- Colors are `Gegl.Color`, not tuples.
- When unsure of an API, verify (GIMP 3.2 Python API docs / `Gimp` GIR introspection / `search_procedures` tool) rather than guessing.

## Conventions

- Tools: verb_noun names (`create_canvas`, `get_preview`), typed params with defaults, docstrings written *for the LLM* (what it does, units, coordinate origin top-left, valid ranges, an example). Docstrings are the product — keep them precise and short.
- Errors returned as structured data (`{"ok": false, "error": {"type", "message", "hint"}}`) so the model can self-correct. Never let a bridge exception kill the bridge loop.
- Keep the tool count small (~25 high-level tools). Long-tail functionality goes through `search_procedures` / `call_procedure` / `execute_python`, not new tools.
- Images returned to the model are downscaled (default max 1024px) PNG/JPEG via MCP `ImageContent`. Token cost matters — local models especially.
- Model-agnostic: no Claude-specific behavior. Must work with LM Studio / Ollama-backed clients using tool-calling VLMs.
- New tool = bridge handler + server tool + mock-bridge test + PLAN.md checkbox. Use the `add-tool` skill.
- New or changed bridge command → bump `PROTOCOL_VERSION` in **both** the bridge and `bridge_client.py`. Release → bump `BRIDGE_VERSION` with `pyproject.toml`'s version. `tests/test_versions.py` enforces both.

## Security

- Bridge binds `127.0.0.1` only. `execute_python` is gated by config (`GIMP_MCP_ALLOW_PYTHON`, default on for local dev; document the risk).
