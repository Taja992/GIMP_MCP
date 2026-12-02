# Roadmap

Status legend: `[ ]` todo · `[~]` in progress · `[x]` done

## Phase 0 — Groundwork & API verification
- [x] Project docs, CLAUDE.md, `.claude/` setup
- [x] `pyproject.toml` with dev tools (ruff, pyright, pytest); runtime deps get added when first needed
- [x] `git init` (owner)
- [x] Locate GIMP 3.2 install + bundled Python version; record in CLAUDE.md
- [x] Lint/format tooling (ruff format + ruff check --fix, type checker, editor format-on-save)
- [x] Hello-world GIMP 3.2 Python plug-in registers and shows in menu (proves install path + API) — confirmed: GIMP 3.2.6, Python 3.14.7
- [x] Verify against 3.2: PDB config API, `Gimp.DrawableFilter`, export (`file-png-export`), needed GEGL ops — see [GIMP_API.md](GIMP_API.md)
- [x] Verify: plug-in stays running with a socket (blocking `select()` loop) — tested headless and in GUI: GIMP stays usable, quits cleanly

## Phase 1 — Connectivity (goal: Claude Desktop makes GIMP draw a red square) ✅
- [x] Bridge: persistent plug-in (menu item "Start Bridge"), TCP server with `select()` loop
- [x] Bridge: optional autostart when GIMP launches — no-argument `PERSISTENT` procedure checks `gimp_mcp_bridge.json` in GIMP's settings folder; off by default; menu "Toggle Bridge Autostart". Verified headless (off/on/busy/off); menu items now work with no image open
- [x] Wire protocol v1 (see ARCHITECTURE.md): `ping` (also reports versions; replaces a separate `get_version`), `stop`, `execute_python`
- [x] Server: `bridge_client.py` with connect/reconnect/timeout, `server.py` (mcp 2.x `MCPServer`) + `gimp-mcp` entry point
- [x] Tools: `ping_gimp` (verified in MCP Inspector against GUI GIMP), `execute_python` (verified end to end over stdio against headless GIMP; `GIMP_MCP_ALLOW_PYTHON` switch)
- [x] Mock bridge for tests (`tests/mock_bridge.py`, real TCP on a free port)
- [x] Bridge reports its version; server warns "GIMP plug-in outdated" on mismatch (protocol differs → warning; only version differs → note; tests keep both sides in sync)
- [x] README install steps: `uv sync`, point GIMP at the repo's `gimp_plugin` folder (Preferences → Folders → Plug-ins); plug-in marked executable in git for Linux/macOS
- [x] Client setup: config-file apps (LM Studio) use `examples/mcp_config.json` (verified launching as written)
- [x] Claude Desktop extension: `manifest.json` (MCP Bundle 0.4, `uv` type, "Allow Python in GIMP" setting) installed via Install unpacked extension — verified in Claude Desktop 5.1231
- [x] Claude Desktop draws in GIMP from a prompt (the Phase 1 goal) — done 2026-11-12

## Phase 2 — The eyes (goal: full loop works end-to-end) ✅
- [x] `get_preview(image_id=None, max_size=768)` → visible layers merged on a copy, transparency as checkerboard, downscaled, picture + info JSON with `scale` (verified end to end against headless GIMP)
- [x] `get_preview` labeled coordinate grid option (`grid=True`): magenta lines every round step (≈8 lines), numbers in real image pixels, `grid_step` in the info
- [x] Guard tests for verified GIMP traps (`get_by_id` needs `is_valid()`, merge needs resize, no color names in `Gegl.Color.new`); `execute_python` takes hex colors only (protocol 3; unknown names silently became cyan)
- [x] Activity log: every tool call as a JSON line (`GIMP_MCP_ACTIVITY_LOG`), live viewer `experiments/watch_activity.py`; ready for a frontend later
- [x] `get_image_state(image_id=None)` → JSON: size, name/file, layers top first (id, name, offsets, size, opacity, mode, visible, alpha; groups nest `children`), selected layer ids, selection box, fg/bg as hex, open images (protocol 4; verified end to end against headless GIMP)
- [x] One-layer preview: `get_preview(layer_id=...)` (option, not a separate tool): the layer's pixels at full strength, on a canvas the size of its image (protocol 5; verified end to end against headless GIMP)
- [x] ~~Loop prompt `create_and_refine`~~ (built, then removed in Step A below: a menu prompt only runs when the user picks it)
- [x] **Loop on every request, no menu** (the `create_and_refine` prompt only runs if the user picks it from the app's menu; the owner wants any normal request to loop):
  - [x] Step A — tell the model: server instructions (`MCPServer(instructions=...)`, used by some apps) + a checklist `"next"` line in `get_preview`'s reply (every app shows tool replies); `GIMP_MCP_MAX_ROUNDS` setting (default 3, 1–10, bad value → 3 + stderr warning; in `manifest.json` and `examples/mcp_config.json`); remove the `create_and_refine` prompt (`prompts.py` → `guidance.py`); keep the guard that names in the texts are real tools/parameters
  - [x] Step B — automatic preview: after a successful `execute_python`, the server exports the newest open image and returns it at 512 px with the checklist line (no picture if nothing to show; says which image id it shows); `execute_python` becomes text-only like `get_preview`

## Phase 2b — Ollama agent (after the loop fix, in a new session)
Like the owner's Research Agent project (`C:\Users\Taja\Documents\GitHub\MachineLearning\Research Agent`: PydanticAI + Ollama, Python runs fixed steps, the LLM only judges, answers as structured JSON). Here Python *forces* the loop, which the MCP server alone can't (it never sees the chat):
- [ ] Small agent program in this repo (own entry point, e.g. `uv run gimp-agent "..."`, own extra deps so the server stays lean); connects to our MCP server as just another client
- [ ] Steps: LLM draws (tools / execute_python) → CODE takes a preview → LLM judges the picture as JSON PASS/FAIL (brief, layout, colors, edges, fit) → CODE stops at all PASS or the round limit, else loops with the fails → CODE prints a summary
- [x] Model choice: one model draws and judges, `qwen3-vl:8b` (vision + tools, fits the 16 GB GPU); `GIMP_AGENT_MODEL` changes it
- [x] Step 1: optional `agent` extra (PydanticAI), `gimp-agent` entry point, `--check` asks Ollama if the model can see pictures and call tools; README section
- [x] Step 2: judge step: picture → checked PASS/FAIL per `guidance.CHECKS` (`NativeOutput`, one field per check); thinking off by default (`GIMP_AGENT_THINKING`); tried for real on a test picture
- [x] Step 3: draw step through our MCP server's tools: server as a child process, only `execute_python` + `get_image_state`, `"next"` checklist removed, tool-call cap; tested with a fake model + real server + mock bridge
- [x] Step 3b: `gimp-agent --setup` (a 16k-context copy of any model via Ollama's `/api/create`), default `qwen3-vl:8b-instruct`, then the real draw run: it drew a red circle in one `execute_python` call (24 s), but off-center; the judge caught it (layout FAIL)
- [ ] Step 4: the Python loop: round counting (`max_rounds_from_env()`), stop at all PASS or the limit, summary
- [ ] Step 5: tests with a fake model, then a real Ollama run against headless GIMP
- [ ] Later: a live page showing each round (like Research Agent's Streamlit page; see Phase 5 frontend)

## Phase 3 — Core toolset
Shared:
- [ ] `create_canvas`, `open_image`, `export_image`, `list_images`, `set_active_image`
- [ ] Layers: `add_layer`, `update_layer` (rename/opacity/mode/visibility/offset/order), `delete_layer`, `duplicate_layer`, `merge_down`
- [ ] Selection: `select_region` (rect/ellipse/all/none/invert), `select_by_color`
- [ ] Draw: `fill` (fg/bg/pattern/color), `draw_shape`, `draw_gradient`, `stroke_path`
- [ ] Text: `add_text` (font, size, color, alignment, box)
- [ ] Transform: `transform_layer` (scale/rotate/flip/crop), `resize_canvas`
- [ ] Adjust: `adjust_colors` (levels, curves, hue-sat, brightness-contrast, desaturate)
- [ ] Filters: `apply_filter(name, params)` over a curated GEGL whitelist (blur, noise, emboss, etc.)
- [ ] All mutating tools wrapped in undo groups

Textures (Blender):
- [ ] `make_seamless` + `get_tiled_preview(tiles=2|3)` so the model can spot seams
- [ ] Procedural generators: noise/clouds/cellular/plasma via GEGL
- [ ] `generate_map_set` (height → normal, roughness from desaturate+levels) — `gegl:normal-map` confirmed available
- [ ] Check GEGL edge handling ("abyss") for filters on tileable textures: blur/noise near edges must wrap, or seams appear (verify in GIMP first)
- [ ] Enforce/suggest power-of-two sizes; export map set with naming convention `name_albedo.png`, `name_normal.png`…

Logo/brand:
- [ ] Paths: create from points, stroke/fill, export paths to SVG
- [ ] `export_variants` (sizes list, transparent bg, favicon sizes)
- [ ] Palette tools: set/apply named brand palette

## Phase 4 — Discovery, safety, robustness
- [ ] `search_procedures(query)`, `describe_procedure(name)`, `call_procedure(name, args)`
- [ ] `checkpoint(name)` / `restore(name)` / `list_checkpoints` (XCF snapshots in a temp dir)
- [ ] `undo(steps)` / `redo(steps)`
- [ ] `compare(checkpoint_a, checkpoint_b|current)` → side-by-side image
- [ ] Config (env vars): port (`GIMP_MCP_PORT` ✓), host, preview max size, allow_python (`GIMP_MCP_ALLOW_PYTHON` ✓), timeout
- [ ] Structured error taxonomy + hints (e.g. bridge request missing `cmd` currently replies `KeyError: 'cmd'` → should be `InvalidRequest` with a hint)

## Phase 5 — Knowledge & multi-client
- [ ] MCP resources: GIMP 3 Python cheatsheet, filter catalog, texture workflow guide, logo workflow guide
- [ ] Prompts: `make_texture`, `edit_photo`, `design_logo`
- [ ] "Lite" tool profile for local models (fewer tools, smaller previews) via `GIMP_MCP_PROFILE=lite`
- [ ] Test with LM Studio (native MCP client) + a tool-calling vision model (e.g. Qwen-VL family)
- [ ] Test with Ollama via an MCP-capable front end (e.g. Open WebUI); our own agent program is Phase 2b
- [ ] Simple frontend: live activity view (reads the activity log's JSON lines)
- [ ] HTTP transport option (`streamable-http`) alongside stdio, so network-based clients (Open WebUI natively, or via `mcpo`) can connect
- [ ] Remote access for cloud clients (e.g. ChatGPT): HTTPS via a tunnel, authentication required, `execute_python` off by default when remote
- [ ] README: install, client configs, troubleshooting

## Later / ideas
- Release zip of `gimp_mcp_bridge/` — once the server can be installed without the repo (e.g. published, run with `uvx`); until then the repo-folder route keeps plug-in and server in step
- Optional image-generation hand-off (e.g. Qwen-Image / ComfyUI) → open result in GIMP for editing
- Blender bridge: push textures straight onto a material
- Eval set: fixed briefs + rubric to compare models/tool designs
