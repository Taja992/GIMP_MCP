# Notes

How each feature works, in plain words. One heading per feature.

## Contents

- [Code quality tools](#code-quality-tools)
- [GIMP plug-in](#gimp-plug-in)
- [GIMP API check](#gimp-api-check)
- [Talks to GIMP (the bridge)](#talks-to-gimp-the-bridge)
- [Bridge autostart](#bridge-autostart)
- [Runs Python inside GIMP](#runs-python-inside-gimp)
- [Server talks to the bridge](#server-talks-to-the-bridge)
- [MCP server](#mcp-server)
- [Connect an LLM app](#connect-an-llm-app)
- [Lite profile (small models)](#lite-profile-small-models)
- [Version check](#version-check)
- [Takes a preview](#takes-a-preview)
- [Stays on the right image](#stays-on-the-right-image)
- [Describes an image](#describes-an-image)
- [Makes a new image](#makes-a-new-image)
- [Draws shapes](#draws-shapes)
- [Vector shapes (logos)](#vector-shapes-logos)
- [Fills areas](#fills-areas)
- [Paints gradients](#paints-gradients)
- [Manages layers](#manages-layers)
- [Adds text](#adds-text)
- [Opens and exports files](#opens-and-exports-files)
- [Exports size variants](#exports-size-variants)
- [Brand palettes](#brand-palettes)
- [Selects areas](#selects-areas)
- [Transforms layers](#transforms-layers)
- [Adjusts colors](#adjusts-colors)
- [Applies filters](#applies-filters)
- [Tileable edges (textures)](#tileable-edges-textures)
- [Generates textures](#generates-textures)
- [Makes texture map sets](#makes-texture-map-sets)
- [Goes back to a checkpoint](#goes-back-to-a-checkpoint)
- [Finds and runs GIMP procedures](#finds-and-runs-gimp-procedures)
- [Checks its own work](#checks-its-own-work)
- [Ollama agent](#ollama-agent)
- [Evaluates the agent](#evaluates-the-agent)
- [Saves results and the use-case file](#saves-results-and-the-use-case-file)
- [Activity log](#activity-log)
- [Live page](#live-page)
- [Draws from the page](#draws-from-the-page)
- [Tests without GIMP](#tests-without-gimp)

## Code quality tools

- `ruff format` rewrites code layout into one fixed style, like CSharpier does for C#.
- `ruff check --fix` finds likely bugs and messy code, and fixes many automatically.
- Pyright checks type hints (same engine as VS Code's squiggles); relaxed for the plug-in, which has no type info.
- VS Code formats, fixes, and sorts imports every time a Python file is saved.
- Rules live in `pyproject.toml`; each rule group has a comment saying why it's on.
- The `check` skill runs everything and explains the results.
- VS Code warns if the clashing mypy or autopep8 extensions are enabled.
- A fixed mistake gets an automatic check (lint rule, banned import, or guard test), so it can't sneak back.

## GIMP plug-in

- Lives in `gimp_plugin/gimp_mcp_bridge/`; the folder and `.py` file must share a name.
- The commands live in the `mcp_bridge/` package beside it, one module per area like the server's tools.
- GIMP loads it from the repo folder listed in Preferences → Folders → Plug-ins; users install it the same way.
- Runs on GIMP's own bundled Python 3.14, not our project's Python.
- A class inheriting `Gimp.PlugIn` tells GIMP which commands it offers and how to build them.
- Each command is a "procedure": a name, a function to run, menu location, and arguments.
- Code edits apply when the bridge is restarted; new menu items or procedures need a GIMP restart.
- Menu items: Filters → Development → MCP → Start Bridge, Toggle Bridge Autostart; usable with no image open.

## GIMP API check

- A script runs inside headless GIMP (batch mode, no window) and tests the API calls we rely on.
- PDB: look up a command by name, fill its config, run it, read the status.
- GEGL filters are applied with `DrawableFilter`, then merged into the layer.
- Export uses `Gimp.file_save`; the format comes from the file extension.
- Prints PASS/FAIL per check and saves a test PNG to `experiments/out/`.
- Re-run it after updating GIMP; verified patterns are written up in `docs/GIMP_API.md`.

## Talks to GIMP (the bridge)

- "Start Bridge" opens a socket on 127.0.0.1:10008, reachable only from this computer.
- Port already taken: the dialog says a bridge is running and gives the stop command.
- Messages are one JSON object per line; each request gets exactly one reply.
- A blocking `select()` loop sleeps until data arrives (like Script-Fu Server); GIMP stays usable.
- Commands are looked up in a dictionary of handlers; unknown ones get a helpful error.
- Every failure becomes an error reply with a hint, so bad input never crashes the bridge.
- A broken request line (not JSON, no `"cmd"`) gets `InvalidRequest` showing the right format.
- `ping` returns GIMP's version and open image count; `stop` shuts the bridge down.
- `experiments/ping_bridge.py` sends a command (optionally with JSON args) and prints the reply; it uses `GIMP_MCP_PORT` like the server.

## Bridge autostart

- Filters → Development → MCP → Toggle Bridge Autostart turns it on or off; off by default.
- GIMP starts a hidden "persistent" procedure at every launch; it checks the setting first.
- Off: it quits straight away. On: it runs the same bridge as Start Bridge.
- The setting lives in `gimp_mcp_bridge.json` in GIMP's settings folder; delete it to reset.
- If a bridge is already running, autostart quietly does nothing.
- Quitting GIMP ends the bridge and frees the port.

## Runs Python inside GIMP

- `execute_python` runs code sent by the model inside GIMP, with `Gimp`, `Gegl`, `GLib` ready to use.
- Printed text comes back as `output`; a variable named `result` comes back as JSON, or as text if JSON can't hold it.
- Errors say which line failed and what was printed before it; even `exit()` just reports an error.
- Colors must be hex like `"#ffa500"`; names raise a clear error, since GEGL silently turns most into cyan.
- Each call starts with fresh variables; nothing carries over between calls.
- A successful run also returns a small picture of the newest open image; none if no image is open.
- The code should wrap edits in an undo group itself; the bridge can't know which image.
- With `GIMP_MCP_ALLOW_PYTHON=0` the tool refuses with a hint, and nothing reaches GIMP.

## Server talks to the bridge

- `BridgeClient.send("ping")` opens a fresh connection, sends one line, reads one reply, closes.
- Fresh connections mean a GIMP restart needs no reconnect logic; the next call just works.
- Commands are never retried, so an edit can't accidentally happen twice.
- It's async (like C# `async Task`), so a slow GIMP filter doesn't freeze the server.
- Connecting gives up after 3 s; waiting for a reply gives up after 30 s (adjustable per call).
- Connection problems raise errors with a `hint` saying what to do; GIMP's own error replies are returned as data.

## MCP server

- `uv run gimp-mcp` starts it; the LLM client launches this and talks MCP over stdin/stdout.
- Built on the `mcp` library's `MCPServer` (called FastMCP in older versions and tutorials).
- Tools live one file per area in `tools/`; `@server.tool()` registers each when server.py imports its file.
- A "lifespan" creates the bridge client once at startup, like a singleton registered in .NET's `Program.cs`.
- Tools get it through a `ctx: Context[AppContext]` parameter, which the model never sees.
- Every reply holds `{"ok": ...}` JSON (as text next to a picture); errors always carry a type, message and hint.
- Settings are environment variables, all read in `config.py`; a typo in the port, an on/off word or the profile stops the server.
- `GIMP_MCP_TIMEOUT` (30 s) and `GIMP_MCP_PREVIEW_SIZE` (768 px): a bad number just warns and uses the default.
- `uv run mcp dev src/gimp_mcp/server.py` opens the MCP Inspector in a browser to call tools by hand.

## Connect an LLM app

- One standard MCP server; each app only needs its own small way of registering it.
- LM Studio and other config-file apps: copy `examples/mcp_config.json` in, change the path, restart.
- Claude Desktop: `manifest.json` makes the repo an extension; install it via Install unpacked extension.
- The extension shows four settings (Python, review rounds, timeout, preview size) and passes them to the server.
- Either way, the app starts our server itself with `uv run gimp-mcp` in the repo folder.
- Settings are environment variables set by the app; the server never reads `.env` (only gimp-agent does).
- Network apps (Open WebUI, ChatGPT) need an HTTP option, planned for later.

## Lite profile (small models)

- The app sends every tool's description with each request: 34 tools cost about 12,400 tokens.
- `GIMP_MCP_PROFILE=lite` keeps 16 tools (draw, text, simple photo edits, checkpoints): about 6,200 tokens.
- Both are kept short: schemas lose pydantic's filler, docstrings end in one "Replies with" line.
- Every tool registers as usual; `main()` removes the ones lite leaves out before any app connects.
- The instructions name only the tools the profile has; a guard test checks both versions.
- Lite pictures default to 512 px; a `GIMP_MCP_PREVIEW_SIZE` you set still wins.
- Full is the default; a typo like `lte` stops the server. gimp-agent's server is always full; Inspector shows full.
- `experiments/lite_trial.py` runs 4 requests in both profiles with Ollama; the judge scores them.

## Version check

- The plug-in and server update separately; GIMP may still run an old plug-in.
- `ping` reports the plug-in's version and its protocol number.
- Protocol number differs: `ping_gimp` adds a warning, because some tools will fail.
- Only the version differs: a gentle note; everything still works.
- The protocol number goes up whenever bridge commands or their arguments change.
- Tests fail if the plug-in's numbers drift from the server's or from `pyproject.toml`.

## Takes a preview

- Bridge command `export_preview` saves a copy to a temporary PNG; the real image and undo history never change.
- Visible layers are merged and grown back to full canvas size, so pixels match image coordinates.
- No `image_id` means the newest open image; a wrong id gets a hint listing open ids.
- The server opens the PNG with Pillow, deletes the temp file, and shrinks it to `max_size` (default `GIMP_MCP_PREVIEW_SIZE`: 768, or 512 in lite).
- Transparent areas get a grey checkerboard, because many vision models show transparency as black.
- The model gets the picture plus info text; `scale` turns preview positions into real image positions.
- `grid=True` adds magenta lines numbered in real image pixels, so positions are read off directly.
- `layer_id` shows one layer alone at its real spot, at full strength even if hidden.

## Stays on the right image

- The server remembers the working image: the one the last successful reply was about.
- A changing tool given a layer from another image is refused before anything changes.
- The error lists the working image's layer ids and how to switch images.
- Giving `image_id`, or only reading a layer (preview, export), is never refused.
- `open_image` lists its layer ids, so the model doesn't have to guess them.

## Describes an image

- `get_image_state` returns the numbers behind the picture as JSON; it changes nothing.
- Size, name, file path, unsaved changes, and the list of all open images with ids.
- Every layer: id, name, position, size, opacity, blend mode, visible; top layer first.
- Groups list their own layers under `children`, like folders in GIMP's Layers panel.
- Selection box and current colors, as hex like `"#ffa500"`, ready to reuse.
- The image's checkpoints (name, time, size), oldest first.
- Layer ids from here pick a layer, e.g. `get_preview(layer_id=4)` to see it alone.

## Makes a new image

- `create_canvas` makes an image with one "Background" layer, filled with a hex color or transparent.
- Width and height are required, 1 to 8192 pixels; the model must choose a size.
- The server refuses bad sizes or colors before GIMP sees them; the bridge checks again.
- Your foreground color stays the same: the fill saves and restores GIMP's settings (`context_push`/`pop`).
- Making it isn't an undo step and doesn't count as unsaved, just like File → New.
- It always opens a window so you can watch; headless GIMP answers "no screen".

## Draws shapes

- `draw_shape` draws rectangles, ellipses, lines, polygons and smooth curves, filled and/or outlined, in hex colors.
- Rectangles and ellipses use a box: x, y is the top-left corner, like every other tool.
- Outlines stay inside the box; GIMP would otherwise center them on the edge.
- Each shape gets its own new layer (named, e.g. "left eye"), so one part can be fixed alone.
- `layer_id` draws on an existing layer instead, e.g. both eyes on one layer.
- Your colors, brush settings and selection come back afterwards; one call is one undo step.
- Curves pass through every point given; our code places the handles you'd drag in GIMP's Paths tool.
- The reply has a small picture of the image it drew on.

## Vector shapes (logos)

- `draw_shape(vector=true)` makes a GIMP 3.2 vector layer: a path plus fill and outline settings.
- It stays editable in GIMP and redraws sharp when the image is scaled; pixels would blur.
- Always a new layer, solid colors only; fade it with layer opacity instead.
- Filling, painting or filtering it turns it into pixels; the reply then carries a note.
- `get_image_state` marks editable vector layers with `"vector": true`.
- Scaling the image scales the shape, not the outline width: a 12 px outline stays 12 px.
- `update_layer` recolors one later (`fill_color`, `stroke_color`, `stroke_width`) without redrawing it.

## Fills areas

- `fill` paints one color into the selection, or the whole layer when nothing is selected.
- With `select_by_color` it works like the paint bucket; with `select_region` it fills boxes and circles.
- It paints on a new layer unless given `layer_id`; "transparent" erases a hole in that layer.
- The last two hex digits make paint see-through in every tool: `#ff000080` is half see-through red.
- `fill(pattern="Bricks")` uses GIMP's built-in patterns; they repeat from the layer's corner.
- A pattern repeats evenly only when its size divides the canvas; the reply says so.

## Paints gradients

- `draw_gradient` blends 2 to 16 hex colors, evenly spaced, on its own new layer.
- Without points it runs top to bottom, the usual background; start and end points set any direction.
- All 11 GIMP shapes: linear, radial (glows), shapeburst (follows the selection's edges), spirals and more.
- See-through colors work, e.g. a glow that fades to nothing.

## Manages layers

- `add_layer` adds an empty layer, or one filled with a color, on top or above another layer.
- `update_layer` changes name, opacity, visibility, blend mode, position or stack order (0 = top), and vector shape colors.
- Layer opacity is the editable way to make something see-through.
- `delete_layer` won't delete an image's only layer; `duplicate_layer` puts the copy right above.
- `merge_down` makes one plain layer from two: blend modes and opacity get baked in.
- Tools that change the look send a picture; renaming, empty layers and copies don't.

## Adds text

- `add_text` puts text on its own new text layer; you can still edit it in GIMP.
- x or y can be the word "center" (the default): small models fill fields rather than leave them out.
- A box (width and height together) makes long text wrap inside it.
- An unknown font is refused with a list of close names; "Sans-serif" always works.

## Opens and exports files

- `open_image` opens any file GIMP can read and shows it in a window.
- `export_image` saves the visible layers to PNG, JPG, WebP, TIFF, BMP, XCF or SVG, picked by the extension.
- Only when the user asks for a file; its description tells the model never to save on its own.
- SVG uses GIMP's own export: vector shapes become real paths, text stays text, other layers are embedded pictures.
- It never overwrites a file unless the model says `overwrite=true`.
- Exporting doesn't change the image, so no picture comes back.
- `layer_id` saves just one layer, even a hidden one: how texture maps are saved.

## Exports size variants

- `export_variants` saves a logo as `logo-16.png` ... `logo-512.png`, only when the user asks.
- Each size is the longest side; the shape is kept, so wide logos get short files.
- Vector outlines shrink with the logo; GIMP alone would keep them at full width.
- `transparent=true` leaves out the bottom layer, like a white background.
- `favicon=true` adds one `favicon.ico` with 16, 32 and 48 px squares.
- Works on a copy: the image in GIMP stays the same; existing files are never replaced unless told.

## Brand palettes

- `save_palette` stores named hex colors as a real GIMP palette, kept between chats.
- It can also pick an image's most common colors, each with its share in percent.
- `get_palette` reads a palette back as hex, or lists every palette name.
- `snap_to_palette` moves one layer's colors to the nearest palette colors.
- Vector shapes and text stay editable; pixels go through GIMP's Indexed mode, soft edges kept.
- "Nearest" is GIMP's own choice, so it matches what Image > Mode > Indexed would do.

## Selects areas

- `select_region` selects a rectangle or ellipse, everything, nothing, or flips the selection.
- `select_by_color` picks every pixel of a color, or the connected area at a point (like the magic wand).
- Each can replace, add to, subtract from, or intersect the current selection.
- A selection limits later edits; the reply is just its box, no picture.

## Transforms layers

- `transform_layer` scales, rotates (clockwise), flips or crops one layer; one undo step.
- Scaling keeps the top-left corner; rotating grows the layer so nothing is cut off.
- `resize_canvas` makes the canvas bigger or smaller; layers keep their size and move by the offset.
- Both send back a small picture of the image.

## Adjusts colors

- `adjust_colors` changes one layer's colors; the layer id is required.
- Several adjustments in one call: brightness, contrast, hue, saturation, levels, curve, color balance and more.
- Amounts use one simple scale, -100 to 100, where 0 means no change.
- They run in a fixed order, corrections first, effects like posterize and threshold last.
- A selection limits the change; one call is one undo step.

## Applies filters

- `apply_filter` runs one of 19 GEGL filters on a layer: blurs, noise, distortions, cartoon, drop shadow, vignette...
- Settings use GEGL's own names; left out, GIMP's defaults are used.
- `describe_filter` lists a filter's settings with ranges and choices, read live from GEGL.
- A wrong setting name is refused with the list of the right ones.
- The filter is baked into the pixels and follows the selection.

## Tileable edges (textures)

- A repeating texture's right edge touches its left edge, so filters must wrap around there.
- Most GEGL filters don't: blur treats the outside as empty or repeats the edge, leaving a seam.
- The tile trick: repeat the layer 3x3, filter, cut out the middle; `apply_filter(wrap_edges=true)` does this.
- Centered filters (vignette, whirl-pinch...) can't wrap; the layer must cover the canvas.
- Some generators can tile themselves (solid noise, given the layer's size); perlin, simplex, cells and plasma can't.
- `get_preview(tiles=2 or 3)` shows copies side by side, so seams and repeats become visible.
- `make_seamless` runs GIMP's Tile Seamless on a whole canvas-sized layer: great on busy textures, mixes up big shapes.
- The verify script measures seams: the jump across the wrap edge compared with normal neighbour jumps.

## Generates textures

- `generate_texture` paints noise, clouds, cells, plasma, waves, checkerboard, grid or maze onto a layer.
- They're GIMP's own Render filters; settings use GEGL's names, and `describe_filter` lists them.
- Seamless by default: a generator's own tiling switch, or Tile Seamless afterwards.
- Checkerboard, grid and maze repeat only when their cell size divides the canvas.
- `colors` recolors gray results dark to light, with GIMP's Gradient Map: wood, stone, sand.
- Texture tools' replies say to check seams with a tiled preview, and suggest power-of-two sizes.

## Makes texture map sets

- `generate_map_set` turns a color texture into height, normal and roughness maps for Blender.
- Height is the brightness; the normal map is GIMP's Normal Map filter, flipped to Blender's style.
- Roughness is the brightness inverted and squeezed, a starting point to adjust.
- Maps are hidden layers above the texture, so the image still looks the same.
- Each map is saved with `export_image(layer_id=...)`, named like `brick_normal.png`.

## Goes back to a checkpoint

- GIMP gives plug-ins no undo, so `checkpoint` saves a snapshot and `restore` returns to it.
- A snapshot is an XCF file of a copy; saving the image itself would mark it "saved".
- Name optional (default 1, 2, 3); the same name replaces; 10 per image, oldest dropped.
- Restore rebuilds the same image: size, mode, layers, paths, selection. Same id and window.
- Layers come back as copies, so they get new ids; the reply lists them.
- A restore is one undo step: Ctrl+Z in GIMP takes it back.
- Snapshots are temp files, deleted when the bridge stops or starts again.
- `get_preview(compare="name")` shows the checkpoint and now in one labelled picture, plus a `changed_box`.

## Finds and runs GIMP procedures

- `search_procedures` finds GIMP's ~1,000 script functions by words; every word must match, at most 15.
- An exact name gives the full description: arguments with kinds, defaults, ranges, choices.
- `call_procedure` runs one: ids for images and layers, paths, hex colors, names for choices.
- The bridge checks ranges and choices itself: GIMP silently ignores bad values.
- Save/export procedures refuse existing files unless `overwrite=true`; changes are one undo step.
- A picture comes back only if the image may have changed (not get/is/has/export/save).
- Code runners, quit, deleting images, saved GIMP settings and window-only procedures are hidden and refused.
- Enums come from GIMP's type library; building them by hand crashed the plug-in.

## Checks its own work

- Any normal request should loop: change the image, look, check, fix; no menu to pick.
- When an app connects, the server sends instructions describing this routine; some apps show the model, some don't.
- After any tool that changes the look, the reply includes a smaller picture (two thirds of the preview size, 512 px).
- That picture and every preview reply carry the checklist, since every app shows tool replies.
- Checks: brief, layout, colors, edges, fit, PASS or FAIL each; `GIMP_MCP_MAX_ROUNDS` limits rounds (default 3).
- Shapes and text also say where they landed, in numbers, next to the canvas center.
- Chat apps force only the looking; small models then write PASS on autopilot. gimp-agent forces looking, fixing, stopping.
- A test fails if the texts name a tool or setting the server doesn't have.

## Ollama agent

- `uv run --extra agent gimp-agent "request"`: Python forces draw → picture → judge → fix, up to `GIMP_MCP_MAX_ROUNDS` rounds.
- `--setup` makes `.env` and 16k-context copies of the models; `--check` confirms they're ready; the terminal overrides `.env`.
- It starts our MCP server like a chat app; the drawer gets the drawing tools, with `execute_python` as a fallback.
- The drawer may remove only layers it made; layers there before the run are protected, and a missing one stops it.
- All of the agent's own calls to GIMP go through one file (`gimp_client.py`), like a gateway class.
- The judge describes, lists differences, then PASS/FAIL per check; listed differences overrule an all-PASS. `experiments/judge_eval.py` scores it.
- Judges only the run's own image (never the user's); failed checks go back with its id, so it fixes that one.
- At the end the final image opens in a GIMP window, if this run made it.
- Runaway answers are capped (2,000 tokens, drawer and judge): a cut-off verdict fails that round, the run goes on.
- The activity log shows every drawing tool call, phase and verdict, live on the page or in `watch_activity.py`.

## Evaluates the agent

- `gimp-agent --eval` runs 12 fixed requests through the normal loop; `--case circle,crop` picks some.
- Each case is data: a request, maybe a setup (a photo to open, a protected layer), and its checks.
- Pillow checks measure the final picture: size, colors at points, where parts sit, no color left.
- The final image is exported full size by GIMP into `eval_results/<date_time>/`, git-ignored.
- Each case gets two scores: the judge's verdict and the checks; the scoreboard marks the judge too kind or too strict.
- Two cases must fail cleanly: a missing file, and deleting a protected layer.
- An image open before the case never counts, unless the case opened it (the photo to edit).
- A GIMP refusal fails that one case; the next case still runs.

## Saves results and the use-case file

- Each case is saved as JSON when it finishes, with the picture the judge saw each round.
- Saved files are Pydantic models: one class writes the JSON and reads it back checked (like System.Text.Json).
- Each round records the drawer's tool calls (ok, refused, failed) and Ollama's token counts.
- `use_cases.md` is made from the saved files only, so it shows exactly what was saved.
- `gimp-agent --report <folder>` rebuilds it without GIMP or models.
- For graders, copy a run's folder to `docs/evaluation/<date_time>/` by hand (one folder per run, same name as in `eval_results/`), so several runs can sit side by side.

## Activity log

- Every tool call the model makes becomes one line: tool, args, ok or error (type and message), picture, time.
- A middleware (like ASP.NET Core middleware) wraps every request, so nothing slips past, even refused calls.
- File: `%LOCALAPPDATA%\gimp-mcp\activity.jsonl`; `GIMP_MCP_ACTIVITY_LOG` changes it or sets it `off`.
- Lines are JSON for the live page; adding fields is fine, renaming or removing one bumps `schema`.
- Pictures the server sends are saved next to the log (`activity_pictures/`, newest 200).
- Also logged: the tool list each app gets, and when gimp-agent starts drawing or judging.
- `uv run python experiments/watch_activity.py` shows it all in a terminal, following the log setting.
- Long code is shortened; the file rolls over at about 1 MB, and readers finish the old file first.
- Never printed to stdout, because stdout carries the MCP conversation.

## Live page

- `uv run --extra viewer gimp-viewer` opens a Streamlit page (this computer only) that follows the activity log.
- Play-by-play, newest first: each tool call opens to its arguments, error and picture.
- gimp-agent rounds are cards: what the judge saw, differences, PASS or FAIL, the picture it judged.
- Beside it: the latest picture (collapsible) and every available tool with its call count.
- Top: what gimp-agent is doing now, call and failure counts, and a filter per process.
- An Eval runs tab shows saved `--eval` runs: KPI cards, a badge table, cases filtered by the judge's verdict.
- All decisions live in `timeline.py` / `runs.py` (no Streamlit, like a view model); the view files only draw.
- Dark and light themes (owner's design), switched in the ⋮ menu; only Streamlit parts, no hand CSS, no purple.

## Draws from the page

- A box on the Live tab: type a request, press Draw it; Stop ends the run.
- It starts the same `gimp-agent "request"` command as its own process; the page stays responsive.
- One run at a time for the whole page server; its printed output shows under the box.
- The models come from `.env`, read fresh each time; a model without its 16k copy turns Draw it off.
- GPU line for any brand: Windows counters, nvidia-smi, AMD's Linux files, Mac shared memory.
- Need estimate: model file plus context memory from its layout; Ollama's own number once loaded.
- Orange "may not fit" when the need is more than what's free: part runs on the CPU, slower.

## Tests without GIMP

- `tests/mock_bridge.py` is a fake bridge: a real TCP server on a free port; tests can swap its replies.
- `conftest.py` holds shared fixtures, like xUnit fixtures, injected by parameter name; it's never imported.
- Plain helpers and fakes (fake judge answers, fake Ollama) live in their own small modules, one copy each.
- Async tests run with anyio's pytest plugin; each test file opts in with `pytestmark = pytest.mark.anyio`.
- Server tests use the SDK's in-memory `Client(server)`: real MCP calls, no subprocess.
- Tests send the activity log to a temp file, never the real log folder.
- Guard tests scan our code: known GIMP traps, settings only in their module, one door to GIMP.
- One guard compares every tool's limits (sizes, ranges, choices) with what the bridge accepts.
- Run with `uv run pytest`; two tests take ~2 s because Windows is slow to refuse localhost connections.
