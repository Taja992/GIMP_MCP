# GIMP MCP

An MCP server that lets an LLM drive a live GIMP 3.2 instance and visually review its own work:
**prompt → act in GIMP → preview image → model critiques → edit → repeat until satisfied.**

The MCP server only exposes tools; the *client* (LM Studio, Ollama front ends, Claude Desktop, etc.) runs the loop.

**Local models first.** The main target is local tool-calling vision models (Ollama, LM Studio, e.g. Qwen-VL); big paid models (Claude, GPT) are supported but secondary. Justify design choices from local-model behavior: small context windows, weaker tool calling, image cost set by resolution. Never reason from one vendor's behavior, and call it "the client", not a specific app.

## How we work (read first)

The owner is **learning** while building this. Understanding matters as much as the code.

- **Talk before building.** Never write or change code without first saying what you'll do, which files change, and why — then wait for a go-ahead. Small, one-idea steps.
- **Explain in detail as we go:** what each part does, why it's built that way, the pattern or Python feature used (and what problem it solves), jargon explained the first time, and how to run/try it.
- **Relate examples to .NET / C#** — the owner knows C# best. Compare Python concepts to their C# counterparts (e.g. decorator ≈ attribute, `pyproject.toml` ≈ `.csproj`, `async def` ≈ `async Task`, Protocol ≈ interface, `ruff format` ≈ CSharpier) and say where the analogy breaks.
- **Ask real choices** with the AskUserQuestion menu in plain words, recommended option first. No lettered/numbered text lists of questions.
- The owner wants to be able to **explain this code to others later** — favor clear, conventional code over clever code.
- **Fixed a mistake? Make it impossible to repeat.** A comment explaining the fix isn't enough: add an automatic check that fails if the same mistake comes back, and run it in `check`. Prefer, in order: turn on an existing Ruff rule; ban the bad API or import with Ruff's `flake8-tidy-imports` `banned-api` (with a message saying what to use instead); otherwise a small guard test that scans the source (like `tests/test_versions.py`). Explain the new check to the owner, and note it in DECISIONS.md if it's non-obvious.
- Leave changes uncommitted; suggest a commit message. The owner commits.
- Skills: `next-step` (guided build step), `check` (format/lint/types/tests), `explain` (walk through code), `add-tool`, `handoff` (wrap up and write a prompt for a fresh Claude instance).

## Current status

**Phase 1 done (2026-11-12):** Claude Desktop drew in GIMP from a prompt. What exists:

- **Bridge plug-in** (`gimp_plugin/gimp_mcp_bridge/`): Start Bridge + Toggle Bridge Autostart menu items (Filters → Development → MCP, usable with no image open); hidden `PERSISTENT` autostart procedure (off by default, setting in `gimp_mcp_bridge.json` in GIMP's settings folder). Commands: `ping` (reports `bridge_version` + `protocol_version`), `stop`, `execute_python`. Typed errors via `CommandError`.
- **Server** (`src/gimp_mcp/`): mcp 2.x `MCPServer` (FastMCP's new name); lifespan creates the `BridgeClient`, tools get it via `ctx: Context[AppContext]`. Tools: `ping_gimp` (adds `warning`/`note` on plug-in version mismatch), `execute_python` (off via `GIMP_MCP_ALLOW_PYTHON`), plus Phase 2's `get_preview` and `get_image_state`, and Phase 3's `create_canvas` and `draw_shape`; server instructions carry the change-look-fix routine (`guidance.py`). Settings are env vars set by the client; the server never reads `.env` (that's gimp-agent's).
- **Clients:** Claude Desktop 5.x via `manifest.json` (MCP Bundle 0.4, `uv` type, installed with "Install unpacked extension"); config-file apps (LM Studio) via `examples/mcp_config.json`. Server is client-agnostic; HTTP transport for network clients is planned (PLAN Phase 5).
- **Tests** (90): anyio pytest plugin, in-memory `Client(server)` against `tests/mock_bridge.py`; `test_versions.py` / `test_manifest.py` keep versions and the manifest in sync.

**Phase 2 ("the eyes") done (2026-12-02):** bridge command `export_preview` done (protocol 2, verified headless on port 10009): merges visible layers on a duplicate, full canvas size, transparency kept, temp PNG path returned. **Activity log** done: SDK middleware (`activity.py`) writes every tool call as a JSON line to `%LOCALAPPDATA%\gimp-mcp\activity.jsonl` (`GIMP_MCP_ACTIVITY_LOG` path or `off`); viewer `experiments/watch_activity.py`; the line format is the contract for a future frontend. Tests redirect it to a temp file (autouse fixture in `conftest.py`).

`get_preview` server tool done: `imaging.make_preview` (Pillow) puts transparency on a checkerboard and shrinks to `max_size` (default 768, range 64–2048); returns `[Image, info JSON text]` with `scale` for mapping preview → image coords; an `Image` return type makes the tool unstructured, so errors arrive as JSON text. Verified end to end against headless GIMP. It already caught a GIMP trap: unknown `Gegl.Color` names silently become cyan (GIMP_API.md).

**Hex colors only (protocol 3):** while `execute_python` code runs, the bridge swaps `Gegl.Color.new` for a hex-only version (`hex_colors_only()`, pattern borrowed from Blender MCP's `weak_sandbox.py`); names raise `InvalidColorError`. `tests/test_gimp_traps.py` guards the known GIMP traps by scanning the source.

**Grid done:** `get_preview(grid=True)` overlays magenta lines labeled in real image pixels (`imaging.grid_step` / `draw_grid`, server only); info gains `grid_step`.

**`get_image_state` done (protocol 4):** read-only JSON of an image: size, layers top first (groups nest `children`), selected layer ids, selection box, fg/bg as hex, open images. Verified end to end against headless GIMP. `ping_bridge.py` now honors `GIMP_MCP_PORT` (it used to hard-code 10008; guard test added).

**One-layer preview done (protocol 5):** `get_preview(layer_id=N)` (an option, not a separate tool): bridge copies the layer with `Gimp.Layer.new_from_drawable` into a temporary canvas-sized image, at full strength (visible, 100%, normal). Verified end to end against headless GIMP.

**Loop on every request, Step A done:** the `create_and_refine` menu prompt was removed (MCP prompts only run when the user picks them). `guidance.py` now holds the routine: `CHECKS` (brief, layout, colors, edges, fit, as data so the Phase 2b agent can reuse it), `max_rounds_from_env()` (`GIMP_MCP_MAX_ROUNDS`, default 3, 1–10, bad value → 3 + warning), `instructions_text()` (sent as server instructions; some apps pass them to the model) and `checklist_text()` (added as `"next"` to every `get_preview` reply, which every app shows). `server.MAX_ROUNDS` is read once at import. The setting is in `manifest.json` ("Review rounds") and `examples/mcp_config.json`. `tests/test_guidance.py` guards that tool/parameter names in the texts are real.

**Step B done (automatic preview):** after a successful `execute_python`, the server exports the newest open image (shared helper `render_preview`, also used by `get_preview`) and returns `[Image 512 px, info text]`; info adds `"preview"` (same fields as get_preview's result) and `"next"` (`guidance.auto_preview_text`: which image it shows + the checklist). No image open → no picture, `"no_preview"` says why (not an error). Failed code → no export. `execute_python` now always replies as text. Verified end to end against headless GIMP (10009). No bridge change. Phase 2 is done.

**Phase 2b (Ollama agent) started, step 1 done:** `src/gimp_agent/` (same package as the server, both in `tool.uv.build-backend.module-name`; the server never imports it). Owner chose **one model** for drawing and judging, `qwen3-vl:8b` (`GIMP_AGENT_MODEL`), and PydanticAI as an **optional extra** (`uv run --extra agent gimp-agent`; plain `uv sync` removes it again). `gimp-agent --check` asks Ollama's `/api/show` (`GIMP_AGENT_OLLAMA_URL`, root address, not PydanticAI's `/v1` `OLLAMA_BASE_URL`) for `vision` + `tools`; without the extra it prints how to run it. HTTP via `httpx2` (what mcp/PydanticAI use). README has an "Ollama (gimp-agent)" section.

**Step 2 (judge) done:** `judge.py`: `judge_picture(request, png, model, thinking=False) -> Verdict` (`NativeOutput`, temperature 0; `Verdict` = one `CheckResult(reason, passed)` field per check, reason first; `failed()` gives name → reason; guard test keeps fields = `guidance.CHECKS`). `ollama.py` builds the `OllamaModel` (kept out of `model_check.py`: cli imports that before the extras check; guard test runs a fresh process to prove cli doesn't import PydanticAI). `thinking_from_env()` (`GIMP_AGENT_THINKING`, off) exists but nothing reads it yet: wire it and document it in the README in step 4. Real run with qwen3-vl:8b on a Pillow red circle: right verdicts, ~10–40 s per picture without thinking (89/49 s with). Dev group includes `gimp-mcp[agent]`, so plain `uv sync`/`uv run pytest` keep PydanticAI. PydanticAI prints a banner on first run: set `PYDANTIC_AI_NO_BANNER=1` in the CLI (step 4).

**Step 3 (draw) done, real run pending:** `draw.py`: `gimp_server()` = `MCPToolset(StdioTransport(sys.executable -m gimp_mcp.server, env=copy of os.environ))`; `draw(request, fails, server, model, thinking=False) -> str` (one attempt; toolset `.filtered` to `execute_python` + `get_image_state`; `process_tool_call=without_checklist` drops `"next"`, PydanticAI has already parsed the JSON text into a dict; `UsageLimits(tool_calls_limit=8)`, hitting it returns a note, not an error). Verified: FastMCP client ↔ our mcp 2.x server works over stdio; tool-return images go to Ollama as a user message after the tool message. `tests/test_draw.py` runs the real server as a child process against the mock bridge. 117 tests.

**Step 3b (`--setup`) done (2026-12-02):** default model `qwen3-vl:8b-instruct` (the installed `qwen3-vl:8b` is the thinking edition: ignored `thinking=False`, filled Ollama's 4k default context thinking; `/v1` ignores `options.num_ctx`, tested). `setup.py`: `setup_model()` = `/api/show` → `/api/pull` with progress if missing → `/api/create` copy `context_copy_name(model)` = `<model>-16k` with `num_ctx` 16384 → `check_model`. `check_model` now checks the copy and says to run `--setup`. **The agent must run the copy:** pass `ollama_model(context_copy_name(model_from_env()), ...)` in the loop step. Tests: `tests/fake_ollama.py` (stateful fake: show/pull/create), `test_setup.py`; `test_draw.py::test_drawing_shows_up_in_the_activity_log` proves agent tool calls reach the server's activity log (owner asked to guard this). Real runs: `--setup` downloaded + made the copy; a draw in headless GIMP made a red circle in one `execute_python` call (24 s) but **off-center** (model used the center as the ellipse's top-left); the judge caught it (layout FAIL, 41 s). 127 tests.

**Steps 22 + 23 done (2026-12-02), Phase 2b works end to end:** `loop.py`: `drive(request)` (check model → `-16k` copy → start server → `ping_gimp` → `run_loop` → `summary`; exit 0 only if all passed); `run_loop()` draws, takes `get_preview` by code (`take_preview`), judges, sends `failed` back; no picture = failed `brief`. Each round is written as an `agent_round` line to the server's activity log (`activity.append_event`: open-append-close, the server does the rotating; `watch_activity.py` prints it). `cli.py` takes a request and imports `loop` lazily (keeps the no-PydanticAI guard). `GIMP_AGENT_THINKING` now covers drawing and judging. Banner off via `pydantic_ai.BANNER_ENABLED = False`. Draw instructions explain x, y = top-left of the shape's box (owner's choice). Real runs: 2 simple requests passed in round 1; a smiley took 3 rounds and got a **false PASS** (eyes outside the face). The drawer also makes a new image every round. 133 tests.

**Step 24 (stricter judge) done (2026-12-02):** `experiments/judge_eval.py` + `experiments/judge_eval/*.png` (6 pictures with known answers; needs Ollama, not GIMP; run before/after any judge or model change). `Verdict` = `description`, `differences: list[str]`, then the 5 checks; `failed()` turns listed differences into a failed `brief` when every check passed (the 8B judge described a wrong smiley correctly and still passed it). Loop prints `sees:` / `differs:` lines; `agent_round` log lines gain `description`. Eval: old judge 4/5, describe-first alone 4/5, with differences 5/5; a real smiley run then made a bar-mouth face the judge passed, added: **5/6**. Judging now ~15 s per picture (was ~5). Instruct model has no thinking capability. 135 tests.

**Step 25 (fix the same image) done (2026-12-02):** `run_loop` keeps the `image_id` from `get_preview`'s info (`take_preview` returns `(png, image_id)`, `Round.image_id`, logged in `agent_round`); from round 2 `draw_prompt` names it with `get_by_id` + `get_layers()[0]` + an `is_valid()` fallback (the first real try failed with NameError: no layer). Old attempts stay open as history (owner's choice). `drive` records `open_image_ids` before the run; `show_result` opens `Gimp.Display.new` for the final image only if the run made it (no API lists displays; headless → TypeError → "no screen"). Real runs: all rounds on one image. A real round crashed with `OutputTokenLimitExceeded` (runaway answer filled 16k; GPU was fine, 100% GPU): drawer answers capped at `MAX_ANSWER_TOKENS` 2000, cut-off = note. The `get_by_id` guard test caught the missing `is_valid()`. 139 tests.

**Step 26 (separate judging model) done (2026-12-02), Phase 2b done:** `GIMP_AGENT_JUDGE_MODEL` (`judge_model_from_env`, default the drawing model); `check_model`/`setup_model` take `needs` (`NEEDED_CAPABILITIES` to draw, `JUDGE_NEEDS` = vision only); `models_from_env()` = drawer + judge if different, used by `--setup`, `--check` and `drive`; `run_loop(judge_model=...)`; `judge_eval.py` scores the judge model. Eval: gemma3:12b 4/6 (passed both wrong smileys, ~10 s/picture) vs qwen3-vl:8b-instruct 5/6 (~4 s): kept one model. gemma3:12b is still installed (~8 GB, owner may `ollama rm`). 144 tests.

**Step 27 (gimp-agent `.env`) done (2026-12-03):** `src/gimp_agent/settings.py`: `SETTINGS` (7 names), `load_settings(env_file=None, environ=None) -> problem | None` (python-dotenv `dotenv_values`; `.env` required, every line required, a line without `=` counts as missing, empty value allowed; `setdefault` so a terminal value wins), `make_env_file()` (copies `.env.example`, never overwrites). `ENV_FILE` = repo root via `__file__`. `cli.main` loads settings after the extras check (lazy import: python-dotenv is in the `agent` extra); `--setup` makes `.env` first. `judge_eval.py` loads them too. The agent's server always gets `GIMP_MCP_ALLOW_PYTHON=1` (`settings.server_environment()`; the agent draws with execute_python). `.env` git-ignored; `.env.example` committed. Guards (`tests/test_settings.py`): example names == `SETTINGS`, example values == code defaults, every `GIMP_AGENT_*`/`GIMP_MCP_*` in `src` is in `SETTINGS` (except ALLOW_PYTHON). CLI tests use a temp `.env` fixture. Owner's choices: only gimp-agent reads it; terminal overrides; file + every line required. 156 tests.

**Code quality cleanup done (2026-12-03):** no new features, same behavior; owner approved each part.
- Bug: an empty `GIMP_MCP_PORT=` crashed the server; empty now means 10008, a bad port stops with a clear error.
- Settings read in one module per package: `gimp_mcp/config.py` and `gimp_agent/settings.py`; a typo'd on/off word stops with a clear error (`settings_problem()` in the CLI).
- `BridgeClient(port=...)` is keyword-only and required; `activity.new_event()` builds every log line.
- Tests: shared fixtures (`mcp_client`, `call_tool`, `agent_server`), helpers in `tests/helpers.py` / `fake_models.py`, `MockBridge` is `async with`, one test file per module (`test_cli.py`, `test_gimp_client.py`).
- Agent: `gimp_agent/gimp_client.py` is its only door to GIMP; `loop.py` only loops, `draw.py` only draws.
- Server: `render_preview` returns `RenderedPreview` or raises `PreviewError` (same replies for the model).
- New guards: `tests/test_config.py`, `tests/test_gimp_client.py`, Ruff `TID251` bans importing `conftest`. 190 tests.

**Phase 3 started, step 1 (tools split) done (2026-12-03):** no behavior change. `server.py` is only the entry point; the shared parts moved to `app.py`, the tools to `tools/core.py` and `tools/look.py` (every moved function checked identical to the old file). Why `app.py`: Claude Desktop runs `server.py` as a file (`__main__`), so a tool file importing `gimp_mcp.server` would load a second copy and register its tools there. Guards in `test_server.py`: every `tools/*.py` is in `server.TOOL_MODULES`; nothing in the package imports `gimp_mcp.server`. Verified: started as a file and with `-m`, the server lists all 4 tools. 196 tests.

Phase 3 order agreed with the owner: `create_canvas` → `draw_shape` (rect/ellipse/line/polygon) → `draw_shape` arcs/curves (GIMP paths, verify first) → `fill`/selections → `add_text` → layers → `open_image`/`export_image` → transform/adjust/filters → textures and logo extras; giving gimp-agent the new tools is its own step after the curves. `list_images` and `set_active_image` were dropped in step 38.

**Step 35 (`create_canvas`) done (2026-12-03, protocol 6):** first tool that changes GIMP, in `tools/image.py`. `width`/`height` required (1–8192), `background` hex or `"transparent"` (default `#ffffff`), checked by the server (pydantic `pattern`/`ge`/`le`, refused before GIMP) and again by the bridge (`require_size`, `is_allowed_color`, shared with the hex-only `Gegl.Color.new` swap). Bridge: undo off during setup + `clean_all()` (like File → New), fill inside `context_push`/`context_pop` (user's colors untouched), always opens a window (`"window": "opened"` or `"no screen"`), deletes a half-made image on error. No automatic preview. Verified: `verify_gimp_api.py` check "New canvas" (11/11) and end to end through the server on 10009 (exact orange pixels, transparent checkerboard, fg unchanged, not dirty, bridge refuses bad values itself). 212 tests.

**Step 36 (`draw_shape`) done (2026-12-03, protocol 7):** `tools/draw.py`. Shapes: rectangle/ellipse (top-left box `x, y, width, height`; outline drawn **inside** the box: selection shrunk by half the width, since GIMP centers strokes on the edge), line (2+ points, stroke only) and polygon (3+ points; fill by `select_polygon`, outline by a closed `Gimp.Path`). `fill_color`/`stroke_color` hex (at least one), `stroke_width` 1–500 (default 2). Owner's choice: **each call makes a new transparent layer on top** (named `name` or the shape; GIMP adds " #1" to repeats); `layer_id` draws on an existing layer (not a group; `name` then refused). One undo group; user's colors/line settings (`user_context_kept`, now also used by create_canvas) and selection (`selection_kept`: `Selection.save` channel → `select_item` → `remove_channel`) are restored. Server checks types/ranges/patterns; the bridge checks which arguments fit which shape. Reply = 512 px picture of **that** image via `look.reply_with_picture` (shared with execute_python; `auto_preview_text(..., newest=)` says whether the image was guessed). Server instructions now name create_canvas/draw_shape. Verified: `verify_gimp_api.py` "Draw shapes" (12/12; 4 px line = 4 rows, ellipse outline stays in its box) and end to end on 10009 (a face: layers, `layer_id`, repeated name, selection and fg kept, exact pixels, 6 bridge refusals). 227 tests.

**Step 37 (curves) done (2026-12-03, protocol 8):** `draw_shape` gains `curve` (open, 3+ points, stroke only, like line) and `closed_curve` (loops back, can be filled, like polygon): one smooth curve through every point. The owner asked whether this reinvents GIMP's curve tool: no script function draws "a smooth curve through points" (checked the whole PDB); every path API wants the handle positions a person drags in the Paths tool. So the new `geometry.py` (server, no GIMP) places them with Catmull-Rom (`smooth_controls(points, *, closed)`: handles at point ± (next − previous)/6) and the server sends them as `controls`; the bridge only builds the path. All point shapes now draw through one `Gimp.Path` (polygon fill too: `select_item(path)` → fill). Verified: `verify_gimp_api.py` "Curve path" (13/13: order is (handle before, anchor, handle after); a path becomes a selection) and end to end on 10009 (smiley with a curved mouth and brow, a filled closed-curve cloud, no paths left behind, bridge refusals). Open ends run nearly straight; the docstring says to give ~5 points for a rounder curve. GIMP 3.2's editable vector layers noted in PLAN for the logo tools. 236 tests.

**Step 38 (four checkboxes in one turn) done (2026-12-03, protocol 9):** owner asked for "the easiest 4 in 1 turn", so defaults were picked without menus (listed in DECISIONS.md to overrule). New tools: `open_image`, `export_image` (never overwrites unless `overwrite=true`), `resize_canvas` (in `image.py`); `select_region`, `select_by_color` (new `tools/select.py`, JSON reply, no picture); `transform_layer` scale/rotate/flip/crop (new `tools/layers.py`); `add_text` (in `draw.py`, editable text layer, centered when x/y left out). `list_images`/`set_active_image` dropped. Shared helpers: `app.given_args` (drop None arguments) and `look.run_and_show` (bridge call + picture of that image), `draw_shape` uses both. Mock replies for the 7 commands are one `CANNED_RESULTS` table in `mock_bridge.py`. The end-to-end run on 10009 caught two bugs, both now guarded in `test_gimp_traps.py`: `add_text`/`transform_layer` replied with `"id"` instead of `"layer_id"` (bridge `changed_layer()`; only get_image_state may use `describe_layer`), and crop crashed on text layers (`TextLayer.resize` takes 2 arguments: call `Gimp.Layer.resize(layer, ...)`). Also guarded: `verify_gimp_api.py` must be ASCII (gimp-console prints in cp1252; `→` crashed it). Verified: `verify_gimp_api.py` 17/17 (Files, Selections, Transforms, Text) and every tool + 11 bridge refusals end to end. 273 tests.

**Step 39 (gimp-agent gets the new tools) done (2026-12-03):** the drawer's `DRAW_TOOLS` = `create_canvas`, `draw_shape`, `add_text`, `get_image_state`, `execute_python` (fallback); `DRAW_INSTRUCTIONS` now explain the tools instead of GIMP code; round 2 says `image_id=N` and lists the layers the model made. Owner's rule: the drawer may only remove layers it made. `gimp_client.layer_names` (every layer of every open image; no answer → `LayerListError`) and `remove_layer`; `run_loop` protects the layers that existed before round 1; `draw.remove_my_layer` (PydanticAI agent tool, deps `DrawDeps`) refuses those; `draw.WithoutLayerRemoval` (a `WrapperToolset`) refuses `execute_python` code containing `remove_layer`; `loop.own_layers_after_drawing` raises `LayerRemovedError` if one is gone (GIMP has no undo a plug-in can call: checked). `draw(..., *, protected)` is required. Guards: `test_instructions_explain_exactly_the_drawers_tools` (`SNAKE_CASE_WORD` moved to `helpers.py`); the `is_valid` guard now matches `Image.get_by_id(` only. Real run (qwen3-vl:8b-instruct, headless GIMP 10009): the smiley **passed in round 1**: create_canvas + 5 named shape layers, eyes inside the face, curved mouth (about 24 px right of center). But it took 20 min (judging alone ~5 min, was ~15 s) with 15 of 16 GB GPU memory in use: rerun on a free GPU before blaming the per-shape pictures (PLAN item). 284 tests.

**Step 40 (`fill`) done (2026-12-03, protocol 10):** `tools/draw.py` `fill(color, layer_id, name, image_id)`: the selection (or the whole layer) in one hex color, on a new layer on top unless `layer_id`; `"transparent"` erases (layer_id only; `add_alpha()` first, since clearing without alpha paints the background color). Bridge: `shape_target` became `paint_target(args, default_name)` and `new_top_layer` is shared with `draw_shape`. **Bug found end to end and fixed:** GIMP ignores a color's alpha when painting, so `#rrggbbaa` came out solid in every tool; now `use_paint_color()` sets the foreground *and* the paint opacity from the alpha (draw_shape fill/outline, fill, create_canvas, which makes an RGBA background for a see-through color). Guard: only `use_paint_color` calls `context_set_foreground` (`functions_calling` now also sees `x.name(...)` calls). PLAN's Draw line split: `draw_gradient` next, `stroke_path` dropped, pattern fills moved to Textures. Verified: `verify_gimp_api.py` 18/18 ("Fill") and end to end on 10009 (sky/grass/half see-through sun, paint bucket via select_by_color, a hole erased in the background, see-through canvas/fill/outline all alpha 80, user's colors kept, 4 bridge refusals). The gimp-agent drawer doesn't get `fill` (its tool list is its own step). 293 tests.

**Step 41 (layer tools + `draw_gradient`, merged at the owner's request) done (2026-12-03, protocol 11):** `tools/layers.py`: `add_layer` (empty or `fill_color`, top or `above_layer_id`), `update_layer` (name, opacity, visible, blend `mode`, x/y, `position` 0 = top; only what's given), `delete_layer` (never the only layer), `duplicate_layer` (right above), `merge_down` (result = new plain layer). `tools/draw.py`: `draw_gradient` (2-16 colors, all 11 GIMP shapes, start/end or top to bottom; temporary `Gimp.Gradient`, deleted after; gradients keep alpha). Owner chose every default (DECISIONS.md). Pictures only when the look changes: not for empty add_layer, renames, duplicates. Bridge: `read_name`, `new_layer(image, name, parent, position)` (was `new_top_layer`), `siblings`, `layer_details`, `plain_paint` (normal blend mode + opacity; `use_paint_color` uses it), `is_point` is a `TypeGuard`. `HexColor` moved to `app.py`. Tests: `BRIDGE_FILE` and `bridge_constant` moved to `helpers.py` (were copied in test files); guard: server `LayerMode` == bridge `LAYER_MODES`. Found end to end: merge_down's result loses the lower layer's mode/opacity (now sends a picture). Verified: `verify_gimp_api.py` 20/20 ("Layers", "Gradient"; bottom merge_down returns None silently) and end to end on 10009 (3-color sky, radial glow fading out, shapeburst hill in a selection, every layer tool, 13 bridge refusals). 318 tests.

**Step 42 (`adjust_colors` + filters + undo audit) done (2026-12-03, protocol 12), Phase 3's shared tools done:** new `tools/adjust.py`. `adjust_colors(layer_id, ...)`: 22 optional adjustments in one call (brightness/contrast, hue/saturation/lightness, levels black/white/midtones, curve, shadows/highlights, color balance, colorize, desaturate, invert, posterize, threshold, auto_stretch, equalize), amounts -100..100, fixed order (bridge `apply_adjustments`). `apply_filter(layer_id, filter, settings)`: 19 GEGL filters (server `Filter` == bridge `FILTERS`, guard), settings by GEGL's own names, checked live against `Gegl.Operation.list_properties` (`filter_settings`, `setting_value`); `describe_filter` lists names, ranges, choices (JSON, no picture); baked in with `merge_filter`. Owner chose every default (DECISIONS.md). Undo audit: guard `test_every_changing_command_is_one_undo_step` (exceptions listed in `NO_UNDO_STEP_NEEDED`). **Bug found end to end and fixed:** inside the plug-in GEGL listed no settings until `Gegl.init(None)` (now in `run_bridge`; guard in `test_gimp_traps.py`; the verify script calls it itself, so it hid this). Verified: `verify_gimp_api.py` 22/22 ("Adjustments", "Filters"; `curves_spline` is deprecated in 3.2 but works, PLAN item) and end to end on 10009 (every adjustment, colorize limited to a selection, describe ripple/dropshadow, dropshadow/noise/ripple/blur, 4 bad settings + 8 bridge refusals). 341 tests.

**Step 42b (deprecated calls) done (2026-12-03):** GIMP 3.2 deprecated 11 of the `Gimp.Drawable` color methods adjust_colors used (`curves_spline`, `levels`, `brightness_contrast`, `hue_saturation`, ...): `apply_adjustments` now runs GIMP's own color filters through `merge_gimp_filter` (shared with `apply_filter`), each proven to give the same pixels (difference 0; levels needs `trc` linear, curves non-linear, colorize its `color` setting). PyGObject's deprecated `__enum_values__` became iterating the enum. Guards: `test_no_deprecated_gimp_calls` (names in `DEPRECATED_GIMP_CALLS` / `DEPRECATED_ATTRIBUTES`) and the verify script fails on any `DeprecationWarning`. Verified: verify 22/22 and every end-to-end script rerun on 10009 with GIMP's output captured: no tracebacks, no deprecation warnings, adjust_colors pixels identical to before. 343 tests.

**Phase 3 Textures, step 43 (edge check) done (2026-12-03):** verify only, no tool, no protocol change. Owner's order: edge check → tiled preview + `make_seamless` → generators → pattern fills → map set + power-of-two, one PLAN line per step, defaults asked per step. `verify_gimp_api.py` check "Edges" (23/23): `seam_ratio` (wrap-edge jump / neighbour jump; ~1.2 clean, 3+ seam) on per-pixel noise. Findings (GIMP_API.md "Edges of tileable textures"): gaussian-blur has no `loop` abyss (seam 8-11), only ripple has `loop`; the **tile trick** (`wrapped_filter`: `buffer-source` → `gegl:tile` → filter → `crop` → `write-buffer` on the shadow buffer → `merge_shadow(True)`) makes any filter wrap, keeps the layer id and selection, undoable, fast; `noise-solid` tiles only with `width`/`height` = layer size (trap); perlin/simplex/cell/plasma don't tile, `tile-seamless` brings them to ~1.6-2.5; `layer.offset` wrap-around moves a seam to the middle; `gegl:linear-gradient` is hidden from `DrawableFilter` (TypeError). Whole-layer read: `layer.get_buffer().get(rect, 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE)`. 343 tests.

**Next:** step 44, tiled preview + `make_seamless` (+ decide whether `apply_filter` gets a "wrap edges" option using the tile trick). Ask the owner every default (tile count, separate tool vs `get_preview` option, make_seamless method: tile-seamless vs offset, which layer). Still open: rerun the gimp-agent smiley on a free GPU (ask first, one round); the gimp-agent drawer could get `fill`/layer/adjust tools (its own step). See [docs/PLAN.md](docs/PLAN.md).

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
- **Server** (`src/gimp_mcp/`): all tool definitions, validation, image downscaling/grid overlays, the review-loop texts (MCP resources planned). Must work with no GIMP running (returns a clear "bridge not connected" error).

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
uv run --extra agent gimp-agent --check  # Ollama agent: check the model (GIMP_AGENT_MODEL)
uv run pytest                            # tests (use mock bridge; no GIMP needed)
uv run pytest --collect-only -q          # list test names (compare before/after a refactor)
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
- Images returned to the model are downscaled (default max 768px, `DEFAULT_PREVIEW_SIZE`) PNG via MCP `ImageContent`. Token cost matters: local vision models pay by image size, and every preview stays in the chat.
- Model-agnostic, local first: no vendor-specific behavior. Must work well with LM Studio / Ollama-backed clients using tool-calling VLMs (short tool lists, plain JSON, small previews by default).
- New tool = bridge handler + server tool + mock-bridge test + PLAN.md checkbox. Use the `add-tool` skill.
- New or changed bridge command → bump `PROTOCOL_VERSION` in **both** the bridge and `bridge_client.py`. Release → bump `BRIDGE_VERSION` with `pyproject.toml`'s version. `tests/test_versions.py` enforces both.

## Code map (who does what)

Server, `src/gimp_mcp/` (no PydanticAI, no `.env`):
- `config.py`: every `GIMP_MCP_*` setting and its default; the **only** server file that reads the environment.
- `bridge_client.py`: TCP to the bridge, `PROTOCOL_VERSION`, typed `BridgeError`s. Gets its port passed in.
- `app.py`: what every tool shares: the `server` object, the lifespan (reads settings per connection), `AppContext`, `call_bridge`, `error_result`, `given_args`, `MAX_ROUNDS`.
- `tools/<area>.py`: the tools, one file per area: `core.py` (`ping_gimp`, `execute_python`), `look.py` (`get_preview`, `get_image_state`, `render_preview`, `reply_with_picture`, `run_and_show`), `image.py` (whole images: `create_canvas`, `open_image`, `export_image`, `resize_canvas`), `draw.py` (adding to an image: `draw_shape`, `fill`, `draw_gradient`, `add_text`), `select.py` (`select_region`, `select_by_color`), `layers.py` (layers: `add_layer`, `update_layer`, `delete_layer`, `duplicate_layer`, `merge_down`, `transform_layer`), `adjust.py` (a layer's look: `adjust_colors`, `describe_filter`, `apply_filter`). Shared color patterns and the `HexColor` argument type live in `app.py`. Import shared parts from `app`, **never** from `gimp_mcp.server` (guard in `test_server.py`).
- `server.py`: the entry point only: imports every tool file (`TOOL_MODULES`, guard checks none is missing) and runs the server.
- `imaging.py` (Pillow: shrink, checkerboard, grid), `geometry.py` (plain math for drawing: `smooth_controls` for curves), `guidance.py` (the checks and texts only), `activity.py` (the log middleware, `new_event`, `append_event`).

Agent, `src/gimp_agent/` (the `agent` extra; the server never imports it):
- `settings.py`: every `GIMP_AGENT_*` setting, the `.env` file, the child server's environment.
- `cli.py`: the command; must start without the extra (imports `loop` lazily; guard in `test_cli.py`).
- `model_check.py` / `setup.py` / `ollama.py`: Ollama checks, `--setup`, the PydanticAI model.
- `gimp_client.py`: the **only** agent file that calls server tools itself (start the server, ping, preview, list images and layers, remove a layer, open a window).
- `draw.py` (one drawing attempt; the drawer's tools, its own `remove_my_layer`, the `remove_layer` refusal), `judge.py` (picture → `Verdict`), `loop.py` (rounds, log lines, summary, `drive`).

Tests, `tests/`:
- `conftest.py`: fixtures only (`bridge`, `client`, `mcp_client`, `call_tool`, `agent_server`, autouse temp activity log). Never imported.
- Plain helper modules, imported by name: `mock_bridge.py` (fake bridge + `ok_reply`/`error_reply`/`replying_to`), `helpers.py` (incl. `BRIDGE_FILE`, `bridge_constant` for guards that read the bridge), `fake_models.py`, `fake_ollama.py`.
- One `test_<module>.py` per source module, plus guard tests (`test_config`, `test_gimp_traps`, `test_versions`, `test_manifest`, `test_settings`).

## Coding practices (follow these in every change)

Design:
- **One job per module.** If a file starts doing a second job (reading settings, talking to GIMP, parsing replies), move that job to the module that owns it (see Code map) instead of copying it.
- **Settings:** a new setting's name, default and reader go in `config.py` (server) or `settings.py` (agent), and nowhere else; add it to `.env.example` / `manifest.json` / `examples/mcp_config.json` as fits. A bad value that could quietly do the wrong thing (port, on/off) raises `ValueError` with a clear message; only harmless ones fall back with a warning (rounds).
- **Outside systems behind one door:** the bridge behind `bridge_client.py`, GIMP-from-the-agent behind `gimp_client.py`, Ollama behind `model_check.py`/`setup.py`. Logic code never parses wire replies itself.
- **Errors:** the model always gets `{"ok": false, "error": {...}}`. Inside our own code, a function that can fail raises a specific exception (like `PreviewError`) that the tool catches once; don't return "a value or an error dict". Don't use the SDK's `ToolError` for things the model should read as our normal error shape.
- **Explicit over hidden:** required dependencies are required arguments (keyword-only, `*`) rather than silent defaults that read the environment; named results (a frozen `@dataclass`) over tuples.
- **Optional packages** (PydanticAI, python-dotenv) are imported inside the function that needs them when a module must load without the `agent` extra.
- **No dead code:** remove unused functions, fields, constants and imports when you find them (check with Grep that nothing uses them, tests included).
- **DRY, but plainly:** a second copy of the same logic becomes one shared function; don't build abstractions for one caller, and drop a planned helper if it saves only a line or two (say so).

Tests:
- Use the shared fixtures and helpers; never copy a fixture or a fake into a test file. Something with setup/teardown → fixture in `conftest.py`; a plain value or function → a helper module.
- Fakes: `MockBridge` (with `replying_to(cmd, reply)` for one custom command), `fake_verdict(...)`, `FakeOllama` / `unreachable()`. Settings in tests use the constants from `config.py`/`settings.py`, never the literal names.
- A refactor keeps behavior and test names: save `uv run pytest --collect-only -q` names before, compare after, and explain every difference.
- **Fixed a mistake → add a check** (Ruff rule, `banned-api`, or a guard test that scans the source with `ast`), plus a test that the guard really fires on the bad pattern.

Process:
- Big changes (new module, moving code between files, changing a public function) → describe the plan, which files change and why, then ask before building. Split a cleanup into small steps the owner approves one by one.
- Every change: `check` skill passes (format, lint, Pyright, tests); docs updated (Current status, PLAN.md, DECISIONS.md for non-obvious choices, NOTES.md bullets that became untrue, ARCHITECTURE.md if structure changed).

## Security

- Bridge binds `127.0.0.1` only. `execute_python` is gated by config (`GIMP_MCP_ALLOW_PYTHON`, default on for local dev; document the risk).
