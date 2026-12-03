# Architecture

## Components

```
┌──────────────┐ stdio MCP ┌──────────────────────┐ TCP 127.0.0.1:10008 ┌────────────────────────┐
│ LLM client   │◄─────────►│ gimp_mcp server      │◄───────────────────►│ gimp_mcp_bridge plug-in│
│ Claude       │           │ (uv, MCPServer)      │  NDJSON req/resp    │ (inside GIMP 3.2)      │
│ Desktop /    │           │ tools, validation,   │                     │ executes Gimp/PDB/GEGL │
│ LM Studio /… │           │ image post-process   │                     │ on GIMP main loop      │
└──────────────┘           └──────────────────────┘                     └────────────────────────┘
```

### Why two processes
GIMP plug-ins run on GIMP's bundled interpreter with GIMP's lifecycle and no pip packages. The MCP server needs the `mcp` SDK, Pillow, etc., and must be launchable by any MCP client over stdio. A localhost socket decouples them and lets the user watch edits live in the GUI.

## Repository layout

```
gimp_plugin/gimp_mcp_bridge/gimp_mcp_bridge.py   # bridge (stdlib + gi only)
src/gimp_mcp/          # the MCP server (no PydanticAI, never reads .env)
  config.py            # every GIMP_MCP_* setting: names, defaults, readers (the only env reader)
  bridge_client.py     # TCP client, framing, timeouts, PROTOCOL_VERSION, typed BridgeErrors
  app.py               # shared by every tool: the MCPServer (mcp 2.x; FastMCP's new name), lifespan, call_bridge, given_args
  tools/               # the tools, one file per area; each registers on app.server when imported
    core.py            #   ping_gimp, execute_python
    look.py            #   get_preview, get_image_state, render_preview, run_and_show (picture replies)
    image.py           #   whole images: create_canvas, open_image, export_image, resize_canvas
    draw.py            #   adding to an image: draw_shape, fill, draw_gradient, add_text
    select.py          #   selections: select_region, select_by_color
    layers.py          #   layers: add, update, delete, duplicate, merge_down, transform_layer
    adjust.py          #   a layer's look: adjust_colors, describe_filter, apply_filter
    texture.py         #   repeating textures: generate_texture, make_seamless, generate_map_set
  server.py            # entry point only: imports every tool file (TOOL_MODULES), runs over stdio
  imaging.py           # shrink, checkerboard, grid overlay (Pillow)
  geometry.py          # plain math: smooth curve handles (Catmull-Rom), power-of-two sizes
  guidance.py          # change-look-fix routine: CHECKS, instructions/checklist texts, texture checks
  activity.py          # activity-log middleware, new_event / append_event
src/gimp_agent/        # gimp-agent, the Ollama agent (optional `agent` extra)
  settings.py          # every GIMP_AGENT_* setting, the .env file, the child server's environment
  cli.py               # the gimp-agent command (starts without the extra)
  model_check.py       # is the Ollama model there and able? (+ shared Report type)
  setup.py             # --setup: download, make the <model>-16k copy
  ollama.py            # the PydanticAI Ollama model
  gimp_client.py       # the agent's only door to GIMP: starts our server, ping/preview/images/window
  draw.py              # one drawing attempt (the model calls execute_python / get_image_state)
  judge.py             # picture -> Verdict (PASS/FAIL per check)
  loop.py              # the rounds, agent_round log lines, summary, drive()
tests/                 # see "Tests" below
experiments/           # ping_bridge, watch_activity, verify_gimp_api, judge_eval
docs/
```

Why `app.py` and not `server.py` holds the shared parts: `server.py` is also run as a file (the Claude Desktop extension's `entry_point`), where Python names it `__main__`. A tool file importing `gimp_mcp.server` would then load it a second time, with a second `server` object, and register its tools there instead of on the running one. `tests/test_server.py` fails if anything in the package imports `gimp_mcp.server`, or if a `tools/*.py` file is missing from `TOOL_MODULES`.

Planned, not built yet: `resources/` (markdown knowledge as MCP resources).

## Settings

- Server settings are environment variables set by the client app (`manifest.json`, `examples/mcp_config.json`). Only `config.py` reads them; `tests/test_config.py` fails if any other file reads the environment or spells a setting name or the port 10008.
- The lifespan reads port, allow-python and the log path **each time a client connects**; `GIMP_MCP_MAX_ROUNDS` is read once at import, because the server instructions are fixed when `server` is created.
- Bad values: an empty port means 10008; a non-port, or an on/off word outside `1/true/yes/on` and `0/false/no/off`, raises `ValueError` with a clear message (a quiet fallback could do the opposite of what was meant). A bad rounds value falls back to 3 with a warning (harmless).
- gimp-agent reads `.env` (python-dotenv, imported lazily) into the environment, then the same readers; a terminal value wins. Its child server gets a copy of the environment with `GIMP_MCP_ALLOW_PYTHON=1`.

## Wire protocol v1

Newline-delimited JSON over TCP, one request → one response, `id` echoed.

Request:
```json
{"id": "7f3a", "cmd": "add_layer", "args": {"image_id": 1, "name": "bg", "fill": "white"}}
```
Success:
```json
{"id": "7f3a", "ok": true, "result": {"layer_id": 4}}
```
Error:
```json
{"id": "7f3a", "ok": false, "error": {"type": "InvalidArgument", "message": "no image with id 9", "hint": "call get_image_state to list open images"}}
```

- Binary payloads (previews) are **not** sent over the socket. The bridge exports to a temp file and returns its path; the server reads, post-processes and returns `ImageContent`. Same machine, so this is fastest and simplest.
- Bridge dispatches `cmd` via a handler registry: `HANDLERS = {"ping": handle_ping, ...}`. Unknown cmd → `UnknownCommand` error. Handlers raise `CommandError(type, message, hint)` for expected failures (e.g. `InvalidArgument`); any other exception becomes an error reply (type = exception class name). The bridge never crashes on bad input.
- `execute_python` (`args: {"code": str}`): runs the code with `exec()` on the bridge's thread, in a fresh namespace with `Gimp`, `Gegl`, `GLib`, `Gio`, `GObject`. Returns `{"output": <printed text>, "result": <the code's `result` variable, JSON-safe>}`. Errors carry the failing line and prior output in `hint`. No automatic undo group (the code may touch any image); `Gimp.displays_flush()` runs afterwards. While the code runs, `Gegl.Color.new` accepts hex only (`#rgb`, `#rrggbb`, `#rrggbbaa`, `transparent`); anything else raises `InvalidColorError` (since protocol 3).
- `export_preview` (`args: {"image_id": int}`, optional; default = newest open image): saves the visible layers, merged on a duplicate at full canvas size with transparency, to `gimp_mcp_preview_<random>.png` in the temp folder. Returns `{"image_id", "width", "height", "path"}`; the server reads and deletes the file. Errors: `NoImage`, `InvalidArgument` (hint lists open ids), `NothingVisible`, `ExportFailed`. Doesn't touch the original image (no undo step). With `"layer_id": int` (protocol 5): only that layer, copied with `Gimp.Layer.new_from_drawable` into a temporary canvas-sized image at its real position, shown visible / 100% / normal mode (groups include their children); `image_id` is then taken from the layer, and the result echoes `"layer_id"`. Unknown id → `InvalidArgument` with a hint to call `get_image_state`.
- `get_image_state` (`args: {"image_id": int}`, optional; default = newest open image): read-only description. Returns `{"image_id", "name", "file" (path or null), "width", "height", "mode", "unsaved_changes", "selection" ({"x","y","width","height"} or null), "foreground", "background" (hex, `#rrggbb` or `#rrggbbaa`), "selected_layer_ids", "layers", "open_images"}`. Each layer: `{"id", "name", "visible", "opacity", "mode", "x", "y", "width", "height", "has_alpha"}`, top first; groups add `"children"` (same form); editable vector layers add `"vector": true` (protocol 18; not once turned into pixels). Errors: `NoImage`, `InvalidArgument`.
- `create_canvas` (`args: {"width": int, "height": int, "background": str}`, protocol 6): new RGB image, 1–8192 px per side, with one layer `"Background"` filled with `background` (hex `#rgb`/`#rrggbb`/`#rrggbbaa`, default `#ffffff`) or, for `"transparent"`, an RGBA layer filled transparent. Setup runs with undo off and ends with `clean_all()` (no undo step, no unsaved mark, like File → New); the fill runs inside `Gimp.context_push()`/`context_pop()`, so the user's foreground color is unchanged. Opens a window with `Gimp.Display.new`. Returns `{"image_id", "layer_id", "width", "height", "window"}` (`"opened"` or `"no screen"` when headless). Errors: `InvalidArgument` (size, color) with a hint; a failure halfway deletes the new image.
- `draw_shape` (protocols 7–8): `args: {"shape": "rectangle"|"ellipse"|"line"|"polygon"|"curve"|"closed_curve", "x", "y", "width", "height"` (box shapes, top-left) `| "points": [[x, y], ...]` (line 2+, the others 3+) `+ "controls"` (curves only: 3 `[x, y]` per point, handle before / point / handle after, added by the server's `geometry.smooth_controls`), `"fill_color"`, `"stroke_color"` (hex; at least one; line and curve are open: stroke only), `"stroke_width"` (1–500, default 2), `"name"`, `"layer_id"`, `"image_id"}`. Without `layer_id`: a new transparent canvas-sized layer at the top of the image (`image_id`, default newest), named `name` or the shape. With `layer_id`: that layer (groups refused; `name` refused). Box outlines are drawn inside the box (selection inset by half the width, stroked with `edit_stroke_selection`). Point shapes are one temporary `Gimp.Path` (straight segments = each point repeated as its own handles; curves = the given controls; closed for polygon/closed_curve): filled via `select_item(path)`, outlined with `edit_stroke_item`, centered on the points; the path is removed afterwards. Antialiased, line width in pixels. One undo group; the user's context (`context_push`/`pop`) and selection (saved to a channel, restored, channel removed) are kept. Returns `{"image_id", "layer_id", "layer_name", "shape", "box": {"x", "y", "width", "height"}, "vector"}` (points: their bounding box). Errors: `InvalidArgument` with a hint (shape, colors, width, wrong placement arguments, points, controls, group layer), `NoImage`. With `"vector": true` (protocol 18; `draw_vector_shape`): the same path (box shapes via `box_path`, moved in by half the outline width; point shapes via `add_path`) becomes a `Gimp.VectorLayer` on top, named after its path (which stays in the image's Paths), fill/outline set on the layer, then `refresh()`; refused with `layer_id` or a see-through color (`InvalidArgument`, hint: layer opacity).
- `open_image` (`args: {"path": str}`, protocol 9): loads any format GIMP reads (`Gimp.file_load`; a missing file is checked first, because file_load doesn't raise for one) and opens a window. Returns `{"image_id", "name", "width", "height", "layer_count", "window"}`. Errors: `InvalidArgument` (no file), `OpenFailed`.
- `export_image` (`args: {"path": str, "image_id" | "layer_id", "overwrite": bool}`, protocol 9; `layer_id` protocol 17): saves the visible layers merged to `path` (`Gimp.file_save` picks the format from the extension: `.png .jpg .jpeg .webp .tif .tiff .bmp .xcf .svg`; `.svg` since protocol 18 = GIMP's own SVG export: vector layers as paths, text as text, pixel layers embedded). The tool's docstring tells the model to export only when the user asks for a file. Refuses an existing file unless `overwrite` is true (`FileExists`), a missing folder or another extension (`InvalidArgument`). Doesn't change the image. With `layer_id` (not together with `image_id`) it saves only that layer, canvas-sized and as painted (even if hidden), through the temporary `image_with_only` image the one-layer preview uses, deleted afterwards. Returns `{"image_id", "path", "bytes", "width", "height"}` (+ `"layer_id"`).
- `select_region` (`args: {"shape": "rectangle"|"ellipse"|"all"|"none"|"invert", "x", "y", "width", "height"` (box shapes only), `"operation": "replace"|"add"|"subtract"|"intersect"`, `"image_id"}`, protocol 9): changes the selection (antialiased ellipse). Returns `{"image_id", "selection": {"x", "y", "width", "height"} | null}`.
- `select_by_color` (`args: {"color"` hex **or** `"x", "y"`, `"threshold"` 0–255 (default 15), `"operation"`, `"layer_id"`, `"image_id"}`, protocol 9): `color` = every pixel of that color (`select_color`); `x, y` = the connected area there (`select_contiguous_color`). Samples all visible layers unless `layer_id` is given. Same reply as `select_region`.
- `transform_layer` (`args: {"layer_id", "operation": "scale"|"rotate"|"flip"|"crop", "width", "height"` (scale, crop) `, "x", "y"` (crop) `, "angle"` (rotate, degrees, positive = clockwise) `, "direction": "horizontal"|"vertical"` (flip)`}`, protocol 9): one undo step; cubic interpolation; rotate grows the layer to fit (`TransformResize.ADJUST`); scale keeps the top-left corner; crop = `Gimp.Layer.resize(layer, w, h, old_x - x, old_y - y)` (called through `Gimp.Layer`, since a text layer's own `resize` takes 2 arguments). Every argument is checked before anything changes. Returns `{"image_id", "layer_id", "layer_name", "x", "y", "width", "height"}` (the layer afterwards).
- `resize_canvas` (`args: {"width", "height", "offset_x", "offset_y", "image_id"}`, protocol 9): `image.resize`: the canvas changes, layers move by the offset and keep their size (new area is empty). Returns `{"image_id", "width", "height"}`.
- `add_text` (`args: {"text", "size", "color", "font", "x", "y", "align": "left"|"center"|"right", "box_width", "box_height", "name", "image_id"}`, protocol 9): a `Gimp.TextLayer` at the top (still editable). Left-out x or y = centered that way; `box_width` + `box_height` (both or neither) = a fixed box the text wraps in. Unknown font → `InvalidArgument` listing close names (`Gimp.Font.get_by_name` returns None). Same reply as `transform_layer`, plus `"font"`.
- `fill` (`args: {"color": hex | "transparent" | "pattern": name, "layer_id", "name", "image_id"}`, protocol 10; `pattern` protocol 16): exactly one of `color` / `pattern`; fills the selection, or the whole layer if nothing is selected (`edit_fill`). Without `layer_id`: a new transparent layer on top, named `name` or `"fill"` (same `paint_target` / `new_top_layer` as `draw_shape`). `"transparent"` erases (`edit_clear`, after `add_alpha()` if the layer has none) and needs `layer_id`. `pattern` = GIMP's Edit > Fill with Pattern (`context_set_pattern` + `edit_fill(PATTERN)`; repeats from the layer's corner); an unknown name lists close (or all) names. One undo step; the user's colors kept. Returns `changed_layer()` plus `"selection"` (the filled box, or null = whole layer); with a pattern also `"pattern"`, `"pattern_size"`, `"repeats_evenly"` (canvas-sized layer and the pattern size divides the canvas).
- `draw_gradient` (`args: {"colors": [hex, ...] (2-16), "shape"` (a `Gimp.GradientType` nick, default `"linear"`)`, "start", "end"` ([x, y] image pixels, both or neither; neither = (0, 0) to (0, height))`, "layer_id", "name", "image_id"}`, protocol 11): builds a temporary `Gimp.Gradient` (evenly split segments, our colors with their alpha), `edit_gradient_fill` inside the selection, deletes the gradient. Same layer rules as `fill` (default name `"gradient"`). Returns `changed_layer()` plus `shape`, `start`, `end`, `selection`.
- Layer commands (protocol 11), all one undo step, all replying with `layer_details()` (= `changed_layer()` + `opacity`, `visible`, `mode`, `position`) unless noted: `add_layer` (`name` (default "Layer"), `fill_color` hex (fills the whole layer, ignoring the user's selection), `above_layer_id` or `image_id`; default the top), `update_layer` (`layer_id` + any of `name`, `opacity` 0-100, `visible`, `mode` (one of the bridge's `LAYER_MODES`, same list as the server's `LayerMode`, guard in `test_layers.py`), `x`, `y`, `position` (0 = top of its group or the image); nothing given = `InvalidArgument`; all checked before anything changes), `delete_layer` (refuses the image's only top-level layer; replies `{"image_id", "deleted_layer_id", "layer_count"}`), `duplicate_layer` (`layer.copy()` right above the original, named "<name> copy" unless `name`), `merge_down` (refuses the bottom layer of its group/image; `image.merge_down` returns None with no error when nothing visible is below -> `MergeFailed`; the result is a new layer, normal mode, 100%).
- `use_paint_color` / `plain_paint`: paint opacity from the color's alpha and the normal blend mode, whatever the user had set (the user's paint mode would otherwise change our fills).
- See-through colors: GIMP ignores a color's alpha when it fills or strokes, so every paint color goes through the bridge's `use_paint_color()`, which sets the foreground and the paint opacity from the alpha (`#ff000080` = red at 50%). `create_canvas` makes an RGBA background for a see-through color. Guard in `test_gimp_traps.py`: only `use_paint_color` calls `context_set_foreground`.
- A vector layer that a command turned into pixels (GIMP does that when it is painted, filled or filtered) gets a `"note"` in the reply, from `became_pixels()` inside `changed_layer()` (and `draw_shape`'s own reply).
- Commands that make or change one layer reply through the bridge's `changed_layer()` (`layer_id`, `layer_name`); only `get_image_state` uses `describe_layer` (`"id"`, guard in `test_gimp_traps.py`).
- `adjust_colors` (`args: {"layer_id"` (required, not a group) + any of the adjustments, protocol 12): numbers on -100..100 except `hue` (-180..180), `black_point`/`white_point`/`threshold`/`colorize_saturation` (0-100), `colorize_hue` (0-360), `posterize` (2-255), `curve` ([[in, out], ...] 0-100, 2+ points); flags `auto_stretch`, `equalize`, `desaturate`, `invert`. Nothing given = `InvalidArgument`; `colorize_saturation` needs `colorize_hue`. Applied in a fixed order (`apply_adjustments`) inside one undo step, limited by the selection, each through GIMP's own color filter (`merge_gimp_filter`, shared with `apply_filter`; the matching `Gimp.Drawable` methods are deprecated in 3.2). Returns `changed_layer()` + `applied` (names) + `selection`.
- `describe_filter` (`args: {"filter"}`, one of the bridge's `FILTERS`, same list as the server's `Filter`, guard in `test_adjust.py`): read-only; `{"filter", "settings": [{"name", "description", "kind" (number/integer/boolean/choice/color), "default", "min"/"max" (null = no limit) or "choices"}]}` read live from `Gegl.Operation.list_properties` (strings, buffers and other kinds are left out).
- `apply_filter` (`args: {"layer_id", "filter", "settings": {gegl name: value}}`): every setting checked against GEGL's spec before anything changes (unknown name -> hint listing the filter's settings; choices by name; colors hex); `Gimp.DrawableFilter` + `merge_filter` in one undo step (baked in, follows the selection). With `"wrap_edges": true` (protocol 14) the filter runs through `wrapped_filter` instead: the 3x3 tile trick (a GEGL graph in the plug-in: buffer-source -> tile -> crop 3x3 -> filter -> crop middle -> write-buffer on the shadow buffer -> `merge_shadow`), so the edges wrap; refused for `CENTERED_FILTERS` and for a layer not exactly canvas-sized at 0,0 (`require_canvas_sized`, shared with `make_seamless`). Returns `changed_layer()` + `filter`, `settings` (as given), `wrap_edges`, `selection`.
- `make_seamless` (`args: {"layer_id"}`, protocol 13): GIMP's Tile Seamless (`gegl:tile-seamless` through `merge_gimp_filter`) on the **whole** layer: the selection is cleared inside `selection_kept` and comes back afterwards (Tile Seamless on part of a layer leaves a seam, verified). Refuses groups (`paintable_layer`) and a layer that isn't exactly canvas-sized at 0,0 (`InvalidArgument`: a texture repeats at the canvas edges). One undo step. Returns `changed_layer()`.
- `generate_texture` (`args: {"kind", "settings", "seamless" (default true), "colors" (2-16 hex), "layer_id", "name", "image_id"}`, protocol 15): one of `GENERATORS` (GEGL generators) via `merge_gimp_filter` on a new layer (or `layer_id`). The bridge sets `width`/`height` to the layer size and the tiling switch itself (`AUTOMATIC_SETTINGS`, refused from the model). seamless: generators in `NATIVE_TILING` use their own setting, `BLENDED_TILING` ones get `gegl:tile-seamless` after; the whole layer (selection kept), layer must be canvas-sized; seamless=false follows the selection. `colors` = GIMP's Gradient Map (`plug-in-gradmap`, drawables via `config.set_core_object_array`) with the temporary gradient `draw_gradient` uses. Returns `changed_layer()` + `kind`, `settings`, `seamless`, `repeats_evenly` (cell patterns: cell size fits, `CELL_TILING`), `colors`, `selection`. `describe_filter` also takes the generator names.
- `generate_map_set` (`args: {"layer_id", "strength"}`, protocol 17): from a canvas-sized albedo layer, three hidden layers above it (`map_layer`): height (`gimp:desaturate` luminance), normal (`gegl:normal-map`, `flip-y` = OpenGL, `tileable`), roughness (`gegl:invert-gamma` + `gimp:levels` output 0.25-0.9). Whole layer (selection kept), one undo step. Returns `{"image_id", "width", "height", "strength", "maps": {"albedo"|"height"|"normal"|"roughness": {"layer_id", "layer_name"}}}`; the server replies with a picture of the normal map alone (`reply_with_picture(layer_id=...)`).
- Texture replies: `generate_texture`, `make_seamless`, `generate_map_set` and `fill(pattern=...)` add `guidance.texture_check_text` to `"next"` (look with `get_preview(tiles=2)`; a power-of-two suggestion when the size isn't one), via `run_and_show(..., texture=True)`.
- The bridge calls `Gegl.init(None)` when it starts: inside a plug-in GEGL lists no operation settings until then (guard in `test_gimp_traps.py`).
- Undo: every command that changes an image runs inside `one_undo_step`; only the read-only ones, `execute_python` (the model's code makes its own undo groups), `export_image`, and `create_canvas`/`open_image` (a new image starts with undo off, like File -> New) don't. Guard: `test_every_changing_command_is_one_undo_step`.
- Versions: `ping` returns `bridge_version` (must equal `pyproject.toml`'s version) and `protocol_version` (an integer, bumped whenever bridge commands or their arguments change; server's copy is `bridge_client.PROTOCOL_VERSION`). `ping_gimp` adds a `warning` if the protocols differ (tools will fail) or a `note` if only the versions differ. `tests/test_versions.py` fails if the constants drift.
- Procedures the plug-in registers: **Start Bridge** and **Toggle Bridge Autostart** (menu, usable with no image open) and a hidden `PERSISTENT` autostart procedure GIMP runs at every launch. Autostart reads `{"autostart": bool}` from `gimp_mcp_bridge.json` in `Gimp.directory()` (missing file = off) and, if on, runs the same bridge as the menu item; if the port is taken it exits quietly.
- `stop` is a bridge-control command (handled by the server, not `HANDLERS`): replies, then the plug-in exits cleanly.
- The bridge waits with a blocking `select()` loop on one thread (same pattern as GIMP's Script-Fu Server). Multiple clients can connect; requests are handled one at a time.
- Every mutating handler: undo group around the work, `Gimp.displays_flush()` after.
- Default timeout 30s (filters on large images can be slow); configurable per call.

## Activity log

- Every tool call is recorded by `activity.log_tool_calls`, an mcp 2.x **server middleware** (wraps every request, like ASP.NET Core middleware; only `tools/call` is logged). It sees calls that never reach GIMP too (refusals, bad arguments, unknown tools).
- One JSON object per line (JSON Lines), appended to `GIMP_MCP_ACTIVITY_LOG` (a path, or `off`). Default: `%LOCALAPPDATA%\gimp-mcp\activity.jsonl` (macOS `~/Library/Logs/gimp-mcp/`, Linux `~/.local/state/gimp-mcp/`). Rolls over at ~1 MB, keeps 3 old files.
- Event (the contract for viewers and a future frontend; renaming/removing a field bumps `schema`):
  ```json
  {"schema": 1, "time": "2026-12-02T08:33:35.944+00:00", "event": "tool_call", "tool": "ping_gimp",
   "args": {}, "ok": false, "error_type": "BridgeNotConnectedError", "duration_ms": 2036, "pid": 6452}
  ```
  `ok`/`error_type` come from our `{"ok": false, "error": {"type"}}` replies (structured or JSON text); SDK failures (`isError`) are `ToolError`. String args over 200 chars are cut. Images are never logged. `pid` tells apart servers run by different apps.
- Never written to stdout (stdout carries MCP in stdio mode). Viewer: `experiments/watch_activity.py`, which opens the file only briefly so rollover works on Windows.
- Known limit: two servers writing at once (two apps) share the file; a rollover can then fail with a "Logging error" on stderr, and logging carries on.

## Images & IDs
- Images/layers referenced by GIMP integer IDs (`image.get_id()`, `Gimp.Image.get_by_id`). `image_id` optional on most tools → defaults to the most recently created/active image.
- Coordinates: pixels, origin top-left of the image.

## Review loop support
- `get_preview(image_id=None, max_size=768)`: bridge `export_preview` → server reads and deletes the PNG → `imaging.make_preview` (Pillow, in a worker thread) paints transparency over a checkerboard and shrinks to `max_size` (never enlarges) → returns `[ImageContent, info text]`. Info: `{"ok": true, "result": {image_id, width, height, preview_width, preview_height, scale}, "next": <checklist>}`; preview position × `scale` = image position. Errors come back as the usual JSON, as text (a tool returning images has no structured output). `grid=True`: `imaging.draw_grid` overlays see-through magenta lines every `grid_step` image pixels (a round number from 10, 20, 25, 50 × 10ⁿ giving ≤ 8 lines, fewer on small previews so lines stay ≥ 40 preview px apart), labelled in *original* image pixels along the top and left edges, inside the picture (size and `scale` unchanged); the info gains `grid_step`. `layer_id=N` passes through to the bridge for a one-layer export; everything after (shrink, checkerboard, scale, grid) is the same, and the info gains `layer_id`.
- **The loop on every request (no menu)** (`guidance.py`): `MCPServer(instructions=instructions_text(MAX_ROUNDS))` sends the routine when an app connects (get_image_state → change with execute_python → get_preview, grid only for positions → PASS/FAIL per check → fix only fails → stop at all PASS or after `MAX_ROUNDS`); some apps put it in the model's background rules, some ignore it. So every `get_preview` info also has `"next": checklist_text(MAX_ROUNDS)`, since every app shows tool replies. And `execute_python` forces the looking: after a successful run the server calls `render_preview(ctx, {}, AUTO_PREVIEW_SIZE=512)` (the same helper as `get_preview`) for the newest open image and returns `[ImageContent, info text]`, the info adding `"preview"` (get_preview's result fields) and `"next"` (`auto_preview_text`: "the picture shows image N…" + the checklist). `render_preview` returns a `RenderedPreview(png, info)` or raises `PreviewError`, which carries the standard error dict: `get_preview` returns that dict as is, `execute_python` turns it into a note. If the export fails (no image open, nothing visible) the reply has `"no_preview"` with the reason and no picture; failed code skips the export. So `execute_python` is unstructured now too: all its replies, errors included, are JSON text. `CHECKS` (brief, layout, colors, edges, fit) is data, for reuse by the Phase 2b agent. `MAX_ROUNDS` = `config.max_rounds_from_env()` (`GIMP_MCP_MAX_ROUNDS`, default 3, 1–10, `"5.0"` accepted, bad value → 3 + a `logging` warning on stderr), read once at import because the instructions are fixed when `server` is created. No MCP prompts: they only run when the user picks one. `tests/test_guidance.py` fails if the texts name a tool or parameter the server doesn't have.
- `get_preview(tiles=2|3)` (server only, no bridge change): `imaging.make_preview` shrinks one copy to `max_size // tiles`, pastes tiles × tiles copies (`imaging.tiled`), then puts the checkerboard under the whole sheet (one per copy would break where copies meet and look like a seam). Shrinking first keeps memory small (3×3 of 4096 px would be 12288 px). The info gains `"tiles"`; `"scale"` is for one copy. `grid` with `tiles` is refused before anything is exported.
- `compare`: two renders side-by-side with labels.
- `get_image_state(image_id=None)`: the bridge's `get_image_state` reply, passed through as structured JSON; the numbers behind the picture (layer ids for later tools, positions, colors as hex).

## gimp-agent (Ollama)

```
cli.main ──► loop.drive ──► model_check (Ollama ready?) ──► gimp_client.gimp_server()  (our server as a child process, stdio MCP)
                 │                                                   ▲
                 └─ run_loop: draw.draw ──(model's tool calls via PydanticAI)───┤
                              gimp_client.take_preview ─────────────────────────┤
                              judge.judge_picture  (no GIMP: picture in, Verdict out)
```

- Python runs the rounds; the models only draw and judge. The drawing model sees `create_canvas`, `draw_shape`, `add_text`, `get_image_state` and `execute_python` (`draw.DRAW_TOOLS`), without the `"next"` checklist (`gimp_client.without_checklist`), plus the agent's own tool `remove_my_layer`.
- Layer protection: `run_loop` lists every layer of every open image before round 1 (`gimp_client.layer_names`; no answer raises `LayerListError`, never "no layers"). Those ids are `protected`: `remove_my_layer` refuses them, `draw.WithoutLayerRemoval` refuses `execute_python` code containing `remove_layer`, and after each draw step `own_layers_after_drawing` raises `LayerRemovedError` if one is gone (`drive` prints it, exit 1). The other layers are the drawer's; round 2 names them in the prompt.
- The code's own calls (ping, preview, open images, list layers, remove a layer, open a window) are in `gimp_client.py` only; `tests/test_gimp_client.py` fails if another agent module calls `.client.call_tool(...)`.
- Each round is an `agent_round` line in the server's activity log (same envelope, `activity.new_event`).

## Tests

- No GIMP, no Ollama: `tests/mock_bridge.py` is a real TCP fake bridge (`replying_to(cmd, reply)` swaps one command's answer; `ok_reply`/`error_reply` build replies); `fake_ollama.py` fakes Ollama's HTTP API; PydanticAI's `FunctionModel` plus `fake_models.fake_verdict` fake the models.
- `conftest.py` holds fixtures only: `bridge`, `client`, `mcp_client` (in-memory `Client(server)`), `call_tool` (fresh bridge with custom replies per call), `agent_server` (the real server as a child process), and an autouse temp activity log. Plain helpers live in `helpers.py`; Ruff bans importing `conftest`.
- One `test_<module>.py` per module, plus guard tests that scan the source: `test_config` (settings in one place), `test_gimp_client` (one door to GIMP), `test_gimp_traps` (known GIMP API traps), `test_versions`, `test_manifest`, `test_settings`.

## Multi-client notes
- Claude Desktop (current versions): an extension defined by `manifest.json` at the repo root (MCP Bundle 0.4, `uv` server type), installed with "Install unpacked extension"; it runs `uv run --directory ${__dirname} gimp-mcp` and maps its "Allow Python in GIMP" setting to `GIMP_MCP_ALLOW_PYTHON` and "Review rounds" to `GIMP_MCP_MAX_ROUNDS`. Older versions: `claude_desktop_config.json`, same shape as `examples/mcp_config.json`.
- The server itself is client-agnostic; each client only needs its own small registration (manifest, config snippet). Network clients (Open WebUI, ChatGPT) will need an HTTP transport (see PLAN Phase 5).
- LM Studio: has an MCP host (`mcp.json`, same shape). Needs a model with tool calling + vision.
- Ollama: not an MCP client itself; use our `gimp-agent` (above) or an MCP-capable front end.
- Qwen-Image is an image *generator*, not a tool-calling vision chat model. For the reviewing/driving model use a VLM with tool calling (e.g. Qwen-VL family). Qwen-Image may fit later as an asset-generation tool.
