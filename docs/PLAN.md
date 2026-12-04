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

## Phase 2b — Ollama agent (goal: `gimp-agent "..."` draws, judges and fixes on its own)
Our own program for Ollama users, like the owner's Research Agent project (`C:\Users\Taja\Documents\GitHub\MachineLearning\Research Agent`: PydanticAI + Ollama, Python runs fixed steps, the LLM only draws and judges, answers as structured JSON). Here Python *forces* the change-look-fix loop, which the MCP server alone can't (it never sees the chat). The agent is just another MCP client of our server, so chat apps keep working unchanged.

Decisions made (details in DECISIONS.md):
- [x] One model draws and judges: `qwen3-vl:8b-instruct` (sees pictures, calls tools, fits the 16 GB GPU); `GIMP_AGENT_MODEL` changes it
- [x] PydanticAI is an optional `agent` extra (`uv run --extra agent gimp-agent`), explained in the README; the command says how to run it if the extra is missing
- [x] ~~The drawing model gets only `execute_python` + `get_image_state`~~ (superseded by step 39 below); the agent removes the server's `"next"` checklist from tool replies
- [x] Step 39 — The drawer gets the Phase 3 tools: `create_canvas`, `draw_shape`, `add_text`, `get_image_state`, `execute_python` as a fallback, plus the agent's own `remove_my_layer`. Layers that existed before the run are protected: `remove_my_layer` refuses them, `execute_python` code with `remove_layer` is refused, and a missing one stops the run (GIMP has no undo a plug-in can call). Real run: smiley passed in round 1, 5 named layers
- [ ] The drawer could get the newer tools (`fill`, `draw_gradient`, layer tools, `adjust_colors`, `apply_filter` incl. `wrap_edges`, `make_seamless`, `get_preview(tiles=...)`, `generate_texture`, `fill(pattern=...)`, `generate_map_set`, `export_image(layer_id=...)`; `draw_shape(vector=true)` it already sees, but its instructions don't mention it): its own step, ask the owner first
- [ ] gimp-agent speed: a real run took 20 min (judging alone ~5 min, was ~15 s) with the GPU nearly full; rerun on a free GPU, then decide whether the drawer should stop getting a picture after every shape

Steps:
- [x] Step 18 — Setup: `src/gimp_agent/`, `gimp-agent` entry point, `--check` asks Ollama (`/api/show`) if the model can see pictures and call tools; README section "Ollama (gimp-agent)"
- [x] Step 19 — Judge: `judge_picture()` turns a picture into PASS/FAIL + a reason for each check in `guidance.CHECKS` (`NativeOutput`, one field per check, temperature 0); thinking off by default (`GIMP_AGENT_THINKING`); tried for real on a test picture
- [x] Step 20 — Draw: `draw()` makes one attempt through our server (started as a child process), at most 8 tool calls; tested with a fake model + real server + mock bridge
- [x] Step 21 — `gimp-agent --setup`: downloads the model if needed (with progress) and makes a 16k-context copy `<model>-16k` via Ollama's `/api/create` (Ollama's default 4k was too small; works for any model); default switched to the instruct edition (the thinking edition never stopped thinking); guard test that the agent's tool calls reach the activity log
- [x] First real draw + judge in headless GIMP: drew a red circle in one `execute_python` call (24 s) but off-center; the judge caught it (layout FAIL)
- [x] Step 22 — The loop: `gimp-agent "draw a red circle"` → ping GIMP → draw → CODE takes a `get_preview` → judge → stop at all PASS or the round limit (`GIMP_MCP_MAX_ROUNDS`, default 3), else draw again with the failed checks → print a summary of each round
  - [x] Wire it up: run the `-16k` copy, read `GIMP_AGENT_THINKING` (drawing and judging), hide PydanticAI's startup banner
  - [x] Rounds and verdicts go to the activity log as `agent_round` lines; `watch_activity.py` shows them (owner: yes)
  - [x] Draw instructions say a shape's x, y is its top-left corner (owner: yes)
  - [x] Tests with a fake model: passes in round 1, passes after a fix, still failing at the limit, no picture, round lines in the log
  - [x] README: how to run it, and its settings
- [x] Step 23 — Real full runs in headless GIMP (qwen3-vl:8b-instruct-16k): red circle passed in round 1 (36 s); blue square + yellow circle on black passed in round 1 (48 s, picture checked: right); smiley face took 3 rounds (91 s): the judge rightly failed "off-center" and "straight line, not a smile", then **wrongly passed** a face with the eyes outside it and a flat oval for a mouth
- [x] Step 24 — Stricter judge, measured: `experiments/judge_eval.py` scores the real judge on saved pictures with known answers; the judge now writes a `description` and a `differences` list first, and code turns listed differences into a failed brief. Eval went from 4/5 to 5/5; a real smiley run then produced a new wrong face (straight bar mouth) that the judge passed, added to the eval: **5/6**
- [x] Step 26 — Separate judging model: setting `GIMP_AGENT_JUDGE_MODEL` (default: the drawing model; needs vision only); `--setup` / `--check` / the loop / `judge_eval.py` handle both models. Tried gemma3:12b: **4/6** (passed both wrong smileys, ~10 s per picture) against qwen3-vl:8b-instruct's **5/6** (~4 s). Kept one model; the judge still misses the bar mouth
- [x] Step 27 — Settings file: gimp-agent reads every setting from `.env` (made by `--setup` from the committed `.env.example`; every line required; a terminal value wins for that run). Chat apps keep their own config; the server never reads `.env`
- [x] Step 25 — Fix the same image: from round 2 the prompt names the image the judge saw (`image = Gimp.Image.get_by_id(N)`, `layer = image.get_layers()[0]`); earlier attempts stay open as history (owner's choice); at the end code opens a GIMP window for the final image if this run made it (headless: skipped). Real runs: all rounds drew on one image. Also fixed a crash found there: one runaway answer filled the 16k context, so answers are now capped at 2000 tokens and a cut-off answer is a note, not a crash
- Later (moved to Later / ideas): a live page showing each round (now part of the "Live frontend" idea); compare models (now part of the "Eval set" idea)

## Code quality cleanup (2026-12-03) ✅
No new features; same behavior, same test names (compared before and after each step).
- [x] Step 1 — small fixes: empty `GIMP_MCP_PORT` crashed the server (now 10008; a bad port stops with a clear error), unused code removed, `activity.new_event()` for every log line, mutually exclusive CLI modes
- [x] Step A — settings in one module per package (`gimp_mcp/config.py`, `gimp_agent/settings.py`); on/off typos stop with a clear error; guard `tests/test_config.py`
- [x] Step D — tests: shared fixtures (`mcp_client`, `call_tool`, `agent_server`), one helper per job, `MockBridge` as `async with`, `test_cli.py`; Ruff bans importing `conftest`
- [x] Step B — `gimp_agent/gimp_client.py`, the agent's only door to GIMP; guard `tests/test_gimp_client.py`
- [x] Step C — `render_preview` raises `PreviewError` instead of returning a tuple or an error dict
- [x] Pyright setting for `experiments/verify_gimp_api.py` (runs inside GIMP, has no stubs): `pyproject.toml` gives `experiments/` its own environment (Python 3.14, missing `gi` imports ignored)

## Quality check before Phase 5 (2026-12-03/04) ✅
No new features; same behavior unless a real bug was found (each listed).
- [x] Part 1 — bridge robustness: a client hanging up no longer kills the bridge, request lines capped at 16 MiB, damaged checkpoint → `CheckpointMissing`
- [x] Part 2 — small bugs: viewer follows `GIMP_MCP_ACTIVITY_LOG`, no-picture rounds log `image_id` None, too-big images get a hint, `--setup` handles odd Ollama answers
- [x] Parts 3 + 4 — activity log shows error messages/pictures/differences, viewer rollover; guard `test_bridge_limits.py` (tool limits = bridge limits)
- [x] Part 5 — docs: README/ARCHITECTURE/NOTES brought up to date; server instructions name every tool (guard `test_instructions_name_every_tool`)
- [x] Part 6 — server DRY: `JsonDict` defined once (guard), `HexColor`/`LayerId`/`LayerName`/`MAX_NAME_LENGTH` shared from `app.py`
- [x] Part 7 — bridge DRY: `int_between`, `read_stroke_width`, `close_names` (typo-tolerant names for patterns, fonts, palettes), `save_file`/`read_flag`/`optional_hex`/`read_name`/`is_see_through` used everywhere (guard `test_the_bridge_uses_its_shared_helpers`)
- [x] Part 8 — patterns: keyword-only arguments for `draw`, `run_loop`, `check_model`, `setup_model`; `take_preview` returns a `Preview` dataclass; `DEFAULT_VARIANT_SIZES` a tuple; mock bridge errors carry a hint
- [x] Part 9 — security: `call_procedure` hides procedures that change GIMP's saved settings or the user's resources (`gimp-gimprc-set` could point plug-in-path at an exported script); bridge split into the `mcp_bridge/` package (one module per area, code moved unchanged, guard `test_bridge_modules.py`)

## Phase 3 — Core toolset
- [x] Tools split into `src/gimp_mcp/tools/<area>.py`, shared parts in `app.py`, `server.py` = entry point (guards: every tool file registered, nothing imports `gimp_mcp.server`)

Shared:
- [x] `create_canvas` (protocol 6; hex or transparent background, opens a window; verified end to end against headless GIMP)
- [x] `open_image`, `export_image` (protocol 9; export never overwrites unless `overwrite=true`; `list_images`/`set_active_image` dropped: `get_image_state` lists images, every tool takes `image_id`)
- [x] Layers: `add_layer`, `update_layer` (rename/opacity/mode/visibility/offset/order), `delete_layer`, `duplicate_layer`, `merge_down` (protocol 11; 5 separate tools; order by position number, 0 = top; the only layer can't be deleted; merge_down's result is a new plain layer)
- [x] Selection: `select_region` (rect/ellipse/all/none/invert), `select_by_color` (protocol 9; replace/add/subtract/intersect; reply = selection box, no picture)
- [x] Draw: `draw_shape` rectangle/ellipse/line/polygon (protocol 7; a new layer per shape, 512 px picture back; verified end to end against headless GIMP)
- [x] Draw: `draw_shape` curves: `curve` / `closed_curve` through points, handles from `geometry.smooth_controls` (protocol 8; verified end to end against headless GIMP; no `arc`: points cover it, angles confuse small models)
- [x] Draw: `fill` (protocol 10): one hex color into the selection, or the whole layer if nothing is selected; a new layer on top unless `layer_id`; `"transparent"` erases (layer_id only). Fixed on the way: GIMP ignored the alpha of `#rrggbbaa` colors in every tool (now the paint opacity, `use_paint_color`)
- [x] Draw: `draw_gradient` (protocol 11; 2-16 hex colors evenly spaced, all 11 GIMP shapes, start/end points or top to bottom; a temporary GIMP gradient, deleted after)
- ~~Draw: `stroke_path`~~ dropped: `draw_shape` line/curve already stroke paths; fg/bg fill modes dropped: tools take hex colors
- [x] Text: `add_text` (font, size, color, alignment, box) (protocol 9; editable text layer, centered when x/y left out, unknown font lists close names)
- [x] Transform: `transform_layer` (scale/rotate/flip/crop), `resize_canvas` (protocol 9; all verified end to end against headless GIMP)
- [x] Adjust: `adjust_colors` (protocol 12; one layer, `layer_id` required; 22 optional adjustments in one call: brightness/contrast, hue/saturation/lightness, levels, curve, shadows/highlights, color balance, colorize, desaturate, invert, posterize, threshold, auto stretch, equalize; amounts -100..100; fixed order)
- [x] Filters: `apply_filter` + `describe_filter` (protocol 12; 19 GEGL filters in 4 groups; any GEGL setting by its real name, read live from GEGL; describe_filter lists names/ranges/choices and wrong names are refused with the valid list; baked in)
- [x] All mutating tools wrapped in undo groups (audit done in step 42; guard `test_every_changing_command_is_one_undo_step`)
- [x] Deprecated calls replaced (step 42b): 11 `Gimp.Drawable` color methods -> GIMP's own color filters (same pixels, verified side by side), PyGObject `__enum_values__` -> iterating the enum; guard test + verify script fails on any deprecation warning

Textures (Blender):
- [x] Pattern fills (step 46, protocol 16): `fill(pattern="Bricks")` (an option on `fill`, GIMP's Edit > Fill with Pattern); reply has `pattern_size` and `repeats_evenly` (most patterns are 45-160 px, not powers of two)
- [x] `make_seamless` + tiled preview so the model can spot seams (step 44, protocol 13): `get_preview(tiles=2|3)` (an option, not a separate tool) and `make_seamless(layer_id)` (GIMP's Tile Seamless, whole layer)
- [x] `apply_filter` `wrap_edges` option via the 3x3 tile trick (step 44b, protocol 14): off by default, centered filters refused, layer must cover the canvas
- [x] Procedural generators (step 45, protocol 15): `generate_texture(kind)`, 9 GEGL generators (solid noise, perlin, simplex, cells, plasma, sinus, checkerboard, grid, maze), seamless by default (own tiling or Tile Seamless), `colors` via GIMP's Gradient Map, new layer or `layer_id`; `describe_filter` lists their settings. Texture tools' replies add a seam check (+ power-of-two suggestion) to `"next"`, replacing the Phase 5 `make_texture` prompt
- [x] `generate_map_set` (step 47, protocol 17): height (desaturate), normal (`gegl:normal-map`, OpenGL style for Blender, tileable), roughness (inverted, 25-90%) as hidden layers above the albedo; picture = the normal map
- [x] Check GEGL edge handling ("abyss") for filters on tileable textures (step 43): most filters don't wrap (blur has no `loop`); the 3x3 tile trick (`gegl:tile` cut to 3 x 3 copies, shadow buffer) makes a filter wrap (corrected in step 44b: the endless version changed nothing); `noise-solid` tiles with its size set; perlin/simplex/cell/plasma need `tile-seamless` (GIMP_API.md)
- [x] Power-of-two sizes **suggested, not enforced** (Blender takes any size; texture replies name the nearest); map export = `export_image(layer_id=...)` (step 47, saves one layer even if hidden), the reply gives the `name_albedo.png`, `name_normal.png`… convention

Logo/brand (order agreed: vector + SVG, then variants, then palette; exporting only when the user asks):
- [x] Paths: making, filling and outlining paths was already `draw_shape` (steps 36-37); what was left is `export_image` saving `.svg` (step 48, protocol 18: GIMP 3.2's own SVG export; vector layers become real paths with colors, text stays text, pixel layers embedded). GIMP's older path-only export (outlines, no colors) not used
- [x] GIMP 3.2 **vector layers**, decided and built (step 48): `draw_shape(vector=true)`, off by default (drawings, textures, gimp-agent unchanged); always a new layer, solid colors only (fade with layer opacity); outline inside the box; tools that paint, fill or filter a vector layer turn it into pixels and say so in a `"note"`; `get_image_state` marks `"vector": true`. Export tools say to save files only when the user asks
- [x] `export_variants` (step 49, protocol 19; only when the user asks): `<name>-<size>.png` per size (default 16-512, size = longest side, shape kept), vector outlines scaled with the logo (GIMP keeps them otherwise), `transparent` hides the bottom layer, `favicon` adds one `favicon.ico` (16/32/48, one layer per size, centered on transparency, alpha so no stray "ICO" palette), `layer_id` exports one layer; shares `image_with_only` / file saving with `export_image`; existing files refused before anything is written
- [x] Palette tools (step 50, protocol 20, built in one step at the owner's request): `save_palette` (named hex colors, or the most common colors of an image/layer like GIMP's Import from image, with shares; replaced only with `overwrite`), `get_palette` (one palette or all names), `snap_to_palette` (vector shapes and text recolored and kept editable; pixels through GIMP's Indexed conversion with soft edges kept, inside the selection; "nearest" = GIMP's choice); `update_layer` `fill_color`/`stroke_color`/`stroke_width` recolor vector shapes. **Phase 3 done.** Tool count is now 30 (over the ~25 aim): the Phase 5 "Lite" profile is the answer

## Phase 4 — Discovery, safety, robustness
Order agreed (step 51): checkpoints first (the safety net), then `compare`, then discovery (search/describe first, `call_procedure` its own step), then the small robustness items.
- [x] `search_procedures(query)` (step 53, protocol 23): one tool for both search and describe (words → at most 15 matches + total; an exact name → full description with argument kinds, defaults, ranges, choices, return values, `deprecated`). Hidden list (`HIDDEN_PROCEDURES` + prefixes/suffixes in the bridge) is reused by `call_procedure`.
- [x] `call_procedure(name, args, overwrite)` (step 54, protocol 24): refuses the hidden ones (now also `gimp-image-delete`, `gimp-display-delete`); arguments checked by us (ranges and choices: GIMP silently ignores bad ones), images/layers by id, files as paths, colors hex, resources by name, number lists; run-mode always non-interactive; one undo step on the image it touches; save/export procedures refuse an existing file unless `overwrite`; picture only when the image may have changed (not get/is/has/export/save names). Arguments it can't build (export options, displays, parasites, bytes) → use `execute_python`
- [x] Checkpoints (step 51, protocol 21): `checkpoint(name?, image_id?)` saves an XCF of a *copy* in a temp folder per port (name optional, default 1, 2, 3; same name replaces; 10 per image, oldest dropped); `restore(name, image_id?)` rebuilds the same image in place as one undo step (size, mode, layers with names, paths, selection; layers get new ids, listed in the reply, plus a picture); `get_image_state` lists them (no `list_checkpoints` tool). They last until the bridge stops
- ~~`undo(steps)` / `redo(steps)`~~ replaced by checkpoints: GIMP 3.2 has no undo or redo a plug-in can call (only undo-group/enable/freeze procedures; probed again in step 51)
- [x] Compare (step 52, protocol 22): `get_preview(compare="<checkpoint>")`, an option, not a tool (owner's choice; tool count stays 32): the checkpoint and the image now in one labelled picture within `max_size`, side by side or stacked (whichever shows them bigger), plus `changed_box` (image pixels around every visible change; null = none; left out when sizes differ). Checkpoint vs now only (no two-checkpoint compare). Bridge: `export_preview(checkpoint=...)`
- [x] Config (step 55, all in `config.py`): port (`GIMP_MCP_PORT`), allow_python (`GIMP_MCP_ALLOW_PYTHON`), `GIMP_MCP_TIMEOUT` (seconds, default 30, 5-600; `execute_python`'s `timeout_seconds` still overrides it per call) and `GIMP_MCP_PREVIEW_SIZE` (get_preview's default, 768, 128-2048; automatic pictures are two thirds; a model can still ask for up to 2048 with `max_size`). This is the one preview-size setting Phase 5's lite profile turns down. ~~host~~ dropped (owner's choice): the bridge listens on this computer only, so a bridge host could never point elsewhere
- [x] Structured error taxonomy + hints (step 56): broken request lines get `InvalidRequest` (not JSON, not an object, no `"cmd"` text, `"args"` not an object) with the line format as hint; `CommandError`'s hint is a required argument (5 errors had none) and unexpected errors get a general hint, so every error reply has one; every error type is explained in ARCHITECTURE.md "Error types" (guard `tests/test_error_types.py`)
- [x] gimp-agent: judge answers capped at `MAX_VERDICT_TOKENS` 2000 (step 56); a cut-off answer raises `VerdictCutOffError`, the loop fails that round on "brief" with the reason and goes on. **Phase 4 done.**

## Phase 5 — Small local models & sharing
Trimmed 2026-12-04 (owner): items that wait on HTTP or overlap existing tools moved to Later / ideas. Order: trial finding 1 → findings 2 + 3 → README → logo/photo checks (only if finding 2 works; it didn't, so they moved to Later). ✅
- ~~Prompts: `make_texture`, `edit_photo`, `design_logo`~~ dropped: MCP prompts only run when the user picks them (why `create_and_refine` was removed in Step A); task-specific checks go into the tools' `"next"` replies instead (textures: with the generators step; photo/logo: with their tools)
- ~~Logo/photo checks in `"next"`~~ moved to Later / ideas (step 61, owner's choice): the lite trial showed small models ignore reply text, and the checks would cost tokens on lite's most-used tools
- [x] "Lite" tool profile for local models (fewer tools, smaller previews via Phase 4's preview-size setting) via `GIMP_MCP_PROFILE=lite`. Measured first: 34 tools ≈ 15,900 tokens of tool descriptions in every request (Ollama's and LM Studio's usual context: 4,000). Split in three:
  - [x] Part 1 (step 57): `GIMP_MCP_PROFILE` = `full` (default) or `lite` (unknown word stops the server); `profiles.LITE_TOOLS` (16 tools, "General 16"), removed by `server.main()` with `server.remove_tool`; instructions name only the profile's tools (`guidance.LITE_STEP_2`, guarded); lite previews default to 512 px (a set `GIMP_MCP_PREVIEW_SIZE` wins); gimp-agent's server always full; not in `manifest.json` (Claude Desktop runs big models). Lite ≈ 8,900 tokens with instructions (full ≈ 16,500)
  - [x] Part 2 (step 58): `schema.compact_tool_list` middleware drops pydantic's `title`s, `anyOf [T, null]` wrappers and `default: null` from what clients see (validation unchanged); every "Replies with {JSON}" paragraph → one short line; hand-trimmed `draw_shape`, `get_preview`, `adjust_colors`, `update_layer`, `fill`, `add_text` (+ `get_image_state`'s reply text), examples kept; the 2 mentions of tools lite removes gone. With instructions: full 16,500 → 12,400 tokens, lite 8,870 → 6,200. Guards: no filler in schemas, no `{"ok"` in descriptions, lite tools never name a removed tool
  - [x] Part 3 (step 59): LM Studio isn't installed, so a repeatable Ollama trial instead: `experiments/lite_trial.py` acts like a minimal chat app (our server in lite or full, server instructions sent, nothing filtered, the model decides when it's done), 4 fixed requests (circle, banner, smiley, open + black and white + flip), the gimp-agent judge scores each final picture; prints tool calls, bad calls and Ollama's real token counts. First run (qwen3-vl:8b-instruct-16k): lite 3/4 passed, first request ~7,300 tokens, peak 13,200; full 1/4, first ~14,400, peak ~16,000 (the whole 16k context). Real counts run ~1,100 above the chars/4 estimate. A start on the "Eval set" idea; the LM Studio test moved to Later / ideas (owner: on hold)
- [x] Lite trial findings (after step 60: lite 4/4 by the judge, photo now right):
  - [x] (1) a guessed `layer_id` that exists in **another** image edited that image without an error (full photo run desaturated the smiley). Step 60 (protocol 25, owner chose "guard + ids"): `open_image` lists its layers; the server remembers the working image (last successful reply) and the bridge refuses a layer from another image on changing commands (`WrongImage`, hint lists the right layer ids); explicit `image_id` and read-only uses skip it. Verified end to end on 10009
  - [x] (2) the model never did a second round in any chat, though every picture reply carries the `"next"` checklist. Step 60: `lite_trial.py` prints each chat's final answer and its `get_preview` looks. Run 1: the model **does** write the checklist (every answer "PASS: ...") but passes wrong pictures (eyes on the mouth, "centered" text starting at the middle). So `draw_shape`/`add_text` replies now say where the part landed next to the canvas center (`guidance.placement_text`; `add_text` replies `"box"`). Run 2: still 0 second rounds, still "centered" for text at x=0. Closed (owner's choice): kept the numbers (bigger models can use them); small models won't self-check from reply text, for them gimp-agent is the loop. The full profile's failures were its 16k context running full
  - [x] (3) `add_text` with x/y set to the canvas center puts the text's corner there (both banners off-center; the judge passed one: a false PASS). Step 61 (owner's choice): `x`/`y` also take the word `"center"` (the default; the server sends nothing, the bridge centers once the size is known); the example shows `x="center"`. Small models fill every field, so the right choice is a value. Server only; `compact_schema` now drops the null option from any `anyOf` (a real choice like int-or-"center" stays). Not tried on the GPU yet (owner: the next trial run will show it)
  - [x] (4) the lite smiley passed with an eye over the face's edge: closed, the same misplacement as (2) (the placement numbers cover what the server can do); the judge passing it belongs to the "Eval set" idea
- [x] README (step 61): install and client configs were up to date; new Troubleshooting section (bridge not connected, no menu, outdated plug-in, timeouts, Python off, small model's context full, PASS on wrong pictures, `WrongImage`, no picture; the activity viewer first); status line and "Other apps" updated. **Phase 5 done.**

## Later / ideas
- Release zip of `gimp_mcp_bridge/` — once the server can be installed without the repo (e.g. published, run with `uvx`); until then the repo-folder route keeps plug-in and server in step
- Optional image-generation hand-off (e.g. Qwen-Image / ComfyUI) → open result in GIMP for editing
- Blender bridge: push textures straight onto a material
- Test with LM Studio (native MCP client) + a tool-calling vision model (e.g. Qwen-VL), in the lite profile (on hold, 2026-12-04: not installed; `experiments/lite_trial.py` covers the same question with Ollama; `examples/mcp_config.json` was verified to launch in Phase 1)
- Eval set: fixed briefs + rubric to compare models/tool designs, incl. Phase 2b's "compare models" (a bigger one, or separate drawing and judging models) (started: `experiments/lite_trial.py`, 4 requests, judged by gimp-agent's judge)
- Live frontend: a page showing tool calls and gimp-agent rounds from the activity log (like Research Agent's Streamlit page); `experiments/watch_activity.py` already shows it in a terminal
- HTTP transport option (`streamable-http`) alongside stdio (needs its own setting for where the *server* listens; not the bridge host, which was dropped in step 55), so network-based clients (Open WebUI natively, or via `mcpo`) can connect
- Test with Ollama via an MCP-capable front end (e.g. Open WebUI): needs HTTP transport first
- Remote access for cloud clients (e.g. ChatGPT): needs HTTP transport; HTTPS via a tunnel, authentication required, `execute_python` off by default when remote; decide about `call_procedure` too (it can save files anywhere and run any visible plug-in)
- Logo/photo checks in `"next"` (promised when the prompts were dropped; textures have `texture_check_text`): e.g. logo = readable at 16 px, brand colors exact, transparent edges clean; photo = compare with a checkpoint before keeping a color change. Moved here in step 61: small models ignored reply text in the lite trial, and the checks cost tokens on lite's most-used tools; maybe for the full profile (big models) only
- MCP resources: GIMP 3 Python cheatsheet, texture and logo workflow guides with a short "which filter for what" part (no filter catalog: `describe_filter` lists settings live). Moved here 2026-12-04: most clients only show a resource when the user attaches it, and guides cost small models context
- [x] ~~`fill(pattern=...)`: typos could also list close names with `difflib`, as unknown palette names already do~~ (done in the quality check: one bridge `close_names` for patterns, fonts and palettes)
