# GIMP MCP

An MCP server that lets an LLM drive a live GIMP 3.2 instance and visually review its own work:
**prompt → act in GIMP → preview image → model critiques → edit → repeat until satisfied.**

The MCP server only exposes tools; the *client* (Claude Desktop, LM Studio, etc.) runs the loop. Ollama can't talk MCP, so this repo's own client, **gimp-agent**, runs the loop for Ollama models (and adds a judge).

**Local models first.** The main target is local tool-calling vision models (Ollama, LM Studio, e.g. Qwen-VL); big paid models (Claude, GPT) are supported but secondary. Justify design choices from local-model behavior: small context windows, weaker tool calling, image cost set by resolution. Never reason from one vendor's behavior, and call it "the client", not a specific app.

## How we work (read first)

The owner is **learning** while building this. Understanding matters as much as the code.

- **Talk before building.** Never write or change code without first saying what you'll do, which files change, and why — then wait for a go-ahead. Small, one-idea steps.
- **Explain in detail as we go:** what each part does, why it's built that way, the pattern or Python feature used (and what problem it solves), jargon explained the first time, and how to run/try it.
- **Relate examples to .NET / C#** — the owner knows C# best. Compare Python concepts to their C# counterparts (e.g. decorator ≈ attribute, `pyproject.toml` ≈ `.csproj`, `async def` ≈ `async Task`, Protocol ≈ interface, `ruff format` ≈ CSharpier) and say where the analogy breaks.
- **Ask real choices** with the AskUserQuestion menu in plain words, recommended option first. No lettered/numbered text lists of questions.
- The owner wants to be able to **explain this code to others later** — favor clear, conventional code over clever code.
- **Fixed a mistake? Make it impossible to repeat.** A comment explaining the fix isn't enough: add an automatic check that fails if the same mistake comes back, and run it in `check`. Prefer, in order: turn on an existing Ruff rule; ban the bad API or import with Ruff's `flake8-tidy-imports` `banned-api` (with a message saying what to use instead); otherwise a small guard test that scans the source (like `tests/test_versions.py`). Explain the new check to the owner, and note it in DECISIONS.md if it's non-obvious.
- **Check the whole plan every step.** Before building, read all of `docs/PLAN.md` and say which later items the step touches (reuses, replaces, conflicts). Built something a later item planned? Update PLAN.md in the same step. Never build a throwaway version that a later item will redo differently: raise it and build it the final way, or wait. Flag plan items that are out of date or overlap.
- Leave changes uncommitted; suggest a commit message. The owner commits.
- Skills: `next-step` (guided build step), `check` (format/lint/types/tests), `explain` (walk through code), `add-tool`, `handoff` (wrap up and write a prompt for a fresh Claude instance).

## Current status

Keep this section short: where things stand and what's next. The history of each step lives in `docs/PLAN.md` (what), `docs/DECISIONS.md` (why), `docs/GIMP_API.md` (verified GIMP behavior) and git; add details there, not here.

**Done (Phases 1-5 and most of 6, as of 2026-12-04):**
- **Server + bridge:** 34 tools (drawing, text, vector shapes, layers, selections, colors, filters, textures with PBR map sets, logo export and palettes, checkpoints and compare, procedure search and call); a picture after every change; typed errors with hints; the working-image guard (`WrongImage`); protocol 25. Settings come from the client's environment; the server never reads `.env`.
- **Profiles:** `GIMP_MCP_PROFILE=lite` offers 16 tools and 512 px pictures for small local models; a middleware shortens every tool schema (`schema.py`).
- **Clients:** Claude Desktop through `manifest.json` (Install unpacked extension); config-file apps (LM Studio) through `examples/mcp_config.json`, which starts the server but hasn't been tried end to end with a model (LM Studio isn't installed; Later list). HTTP transport (Open WebUI, cloud apps) is a Later idea.
- **gimp-agent** (Ollama, PydanticAI, `agent` extra): code runs the loop draw → picture → judge → fix; one model `qwen3-vl:8b-instruct` (its `-16k` copy made by `--setup`) draws and judges; the drawer has 5 server tools (`create_canvas`, `draw_shape`, `add_text`, `get_image_state`, `execute_python`) + `remove_my_layer`; it judges only its own image and can't remove layers it didn't make. Settings in `.env` (only gimp-agent reads it).
- **Evaluation:** `gimp-agent --eval [--case a,b]` runs 12 fixed cases, each scored by the judge and by deterministic Pillow checks; results in `eval_results/<date_time>/` (git-ignored) with `use_cases.md`; `--report FOLDER` rebuilds it. Two full 12-case baseline runs (2026-12-05) in `docs/evaluation/<date_time>/`, one folder each (owner's choice): `2026-12-05_084809` (checks 4/12, judge right 7/12, made before the house case fix) and `2026-12-05_091617` (checks 5/12, judge right 11/12); runs vary. A model answer can't stop a run (guard `test_agent_runs.py`).
- **Activity log + live page:** every tool call (with its picture) goes to `%LOCALAPPDATA%\gimp-mcp\activity.jsonl`; `gimp-viewer` (Streamlit, `viewer` extra, localhost only) shows it live, the saved eval runs, and a box that starts gimp-agent with a GPU check. The Eval runs tab has the new dark/light style; the Live tab doesn't yet.
- **Repo:** public at https://github.com/Taja992/GIMP_MCP (`origin`, `main`). README order: Ollama, Claude Desktop, LM Studio. Commits show only the owner: no Co-Authored-By or AI lines.
- **Tests:** 753, all without GIMP (mock bridge, fake models, fake Ollama), plus many guard tests that scan the source.

**Course assignment ("LLMs & AI Agents"):** the owner's assessment is `extra/assignment_fit.md` (git-ignored, nothing else links it; read it for anything assignment-related). Every requirement is met on paper. Hand-in 2 (use-case file) is each run's `docs/evaluation/<date_time>/use_cases.md`. Hand-in 1, the design document, is `extra/DESIGN.md` (owner's choice: git-ignored, not linked from the README; Claude drafted it, the owner edits). The README's Evaluation section links both saved runs. Left: the owner's edit of the design document, then push again.

**Next:** the push (after the owner edits `extra/DESIGN.md`), then Part 4 chunk 2 of the live page (the Live tab in the new style, including the box).

**Loose ends to ask about (don't just do them):** the gimp-agent drawer getting the newer tools (and `x="center"` in its instructions); a gimp-agent `--image N` option to edit an open image; gimp-agent speed on a free GPU; removing gemma3:12b from Ollama (~8 GB); logo/photo checks in `"next"`; remote-access rules for `execute_python`/`call_procedure`; deleting the local `backup/before-history-cleanup` branch.

## Links

- Roadmap & status: [docs/PLAN.md](docs/PLAN.md) — update checkboxes as work lands.
- Architecture & wire protocol: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Decisions log: [docs/DECISIONS.md](docs/DECISIONS.md) — append when making a non-obvious choice.
- Verified GIMP behavior and traps: [docs/GIMP_API.md](docs/GIMP_API.md)
- The owner's reference, by feature: [docs/NOTES.md](docs/NOTES.md)
- Course assignment assessment: `extra/assignment_fit.md` (git-ignored)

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

- **Bridge** (`gimp_plugin/gimp_mcp_bridge/`: the file GIMP runs + the `mcp_bridge/` package): thin. Receives a command, runs it against the Gimp/PDB API on the main loop, returns JSON. No business logic, no MCP imports — it runs on GIMP's interpreter which has no third-party packages.
- **Server** (`src/gimp_mcp/`): all tool definitions, validation, image downscaling/grid overlays, the review-loop texts, the activity log. Must work with no GIMP running (returns a clear "bridge not connected" error).

## Environment

- Windows 11, GIMP **3.2.6** at `C:\Users\Taja\AppData\Local\Programs\GIMP 3\bin\gimp-3.exe`. Its bundled Python is **3.14.7** (`...\GIMP 3\bin\python.exe`) — the bridge runs on this.
- GIMP 2.10 is *also* installed (`C:\Program Files\GIMP 2`) — never target it.
- GIMP 3.2 user config: `%APPDATA%\GIMP\3.2\`. GIMP's own plug-in API folder is named `3.0` (API version) — don't confuse the two.
- Plug-in install (GIMP's standard way): the repo's `gimp_plugin\` folder is added in GIMP → Edit → Preferences → Folders → Plug-ins, so edits are live: GIMP rereads the `.py` on every run, so after a code edit just `stop` the bridge and Start Bridge again (verified). Only registration changes (new procedures/menu items, `do_create_procedure`) need a GIMP restart. Public users do the same with their copy of the repo (README → Install); a release zip comes later, once the server ships without the repo. Folder name MUST equal the `.py` file name.
- Server tooling: `uv` (installed). System Python 3.11: the server supports 3.11, so no 3.12-only syntax like `def f[T]` (Ruff catches it).
- `experiments/verify_gimp_api.py` must be ASCII only: gimp-console prints in cp1252 (guard in `test_gimp_traps.py`).
- Headless test GIMP: gimp-console on port 10009 with a scratch copy of the plug-in, started hidden; the owner's own GIMP bridge is on 10008 (never ping or stop it).

## Commands

```
uv sync                                  # install deps
uv run gimp-mcp                          # run MCP server (stdio); bridge port: GIMP_MCP_PORT (default 10008)
uv run --extra agent gimp-agent --check  # Ollama agent: check the model (GIMP_AGENT_MODEL)
uv run --extra agent gimp-agent --eval   # the 12 fixed cases (GIMP bridge + Ollama + GPU)
uv run --extra viewer gimp-viewer        # the live page (Streamlit, localhost)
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
- Keep the tool count small (34 today; lite offers 16). Long-tail functionality goes through `search_procedures` / `call_procedure` / `execute_python`, not new tools.
- Images returned to the model are downscaled (default max 768px, `DEFAULT_PREVIEW_SIZE`) PNG via MCP `ImageContent`. Token cost matters: local vision models pay by image size, and every preview stays in the chat.
- Model-agnostic, local first: no vendor-specific behavior. Must work well with LM Studio / Ollama-backed clients using tool-calling VLMs (short tool lists, plain JSON, small previews by default).
- New tool = bridge handler + server tool + mock-bridge test + PLAN.md checkbox. Use the `add-tool` skill.
- New or changed bridge command → bump `PROTOCOL_VERSION` in **both** the bridge (`mcp_bridge/common.py`) and `bridge_client.py`. Release → bump `BRIDGE_VERSION` with `pyproject.toml`'s version. `tests/test_versions.py` enforces both.

## Code map (who does what)

Server, `src/gimp_mcp/` (no PydanticAI, no `.env`):
- `config.py`: every `GIMP_MCP_*` setting and its default; the **only** server file that reads the environment.
- `bridge_client.py`: TCP to the bridge, `PROTOCOL_VERSION`, typed `BridgeError`s. Gets its port passed in.
- `app.py`: what every tool shares: the `server` object, the lifespan (reads settings per connection), `AppContext`, `call_bridge` (also keeps the working image: `with_working_image`, `image_in`), `error_result`, `given_args`, `MAX_ROUNDS`, `PROFILE`.
- `tools/<area>.py`: the tools, one file per area: `core.py` (`ping_gimp`, `execute_python`), `look.py` (`get_preview`, `get_image_state`, `render_preview`, `reply_with_picture`, `run_and_show`), `image.py` (whole images: `create_canvas`, `open_image`, `export_image`, `export_variants`, `resize_canvas`), `draw.py` (adding to an image: `draw_shape` incl. `vector=true`, `fill`, `draw_gradient`, `add_text`), `select.py` (`select_region`, `select_by_color`), `layers.py` (layers: `add_layer`, `update_layer` incl. vector shape colors, `delete_layer`, `duplicate_layer`, `merge_down`, `transform_layer`), `adjust.py` (a layer's look: `adjust_colors`, `describe_filter`, `apply_filter`), `texture.py` (repeating textures: `generate_texture`, `make_seamless`, `generate_map_set`), `palette.py` (brand palettes: `save_palette`, `get_palette`, `snap_to_palette`), `checkpoints.py` (going back: `checkpoint`, `restore`), `procedures.py` (discovery: `search_procedures`, `call_procedure`). Shared color patterns and the `HexColor` argument type live in `app.py`. Import shared parts from `app`, **never** from `gimp_mcp.server` (guard in `test_server.py`).
- `profiles.py`: which tools each `GIMP_MCP_PROFILE` offers (`LITE_TOOLS`, `tools_to_remove`).
- `schema.py`: the middleware that shortens the tool schemas clients see (`compact_tool_list`). Docstrings end with one short "Replies with" line, never the reply's JSON shape (guard).
- `server.py`: the entry point only: imports every tool file (`TOOL_MODULES`, guard checks none is missing), removes the tools the profile leaves out (`apply_profile`, in `main()`) and runs the server.
- `imaging.py` (Pillow: shrink, checkerboard, grid, tiles, comparisons), `geometry.py` (plain math: `smooth_controls` for curves, power-of-two sizes), `guidance.py` (the checks and texts only, incl. `texture_check_text` and `map_set_text`), `activity.py` (the log middleware: tool calls and their pictures, tool lists; `new_event`, `append_event`), `activity_reader.py` (reading the log as it grows; both viewers use it).

Bridge, `gimp_plugin/gimp_mcp_bridge/` (GIMP's Python 3.14, stdlib + `gi` only):
- `gimp_mcp_bridge.py`: the file GIMP runs (must share the folder's name): `HANDLERS` (command → handler), the socket server, the autostart setting, the menu procedures. Never imported by the package (GIMP runs it as `__main__`; guard in `test_bridge_modules.py`).
- `mcp_bridge/common.py`: HOST/PORT, versions, `CommandError`, argument checks (`require_int`, `int_between`, `read_number`, `read_flag`, `optional_hex`, `read_name`, `require_choice`, `require_size`), `find_image`/`find_layer`, `top_layers`, `check_working_image` (the WrongImage guard the dispatcher runs), `one_undo_step`, context/selection keepers, paint helpers, `changed_layer`, `close_names`.
- `mcp_bridge/<area>.py`: the handlers, named like the server's tool files (`core`, `look`, `image`, `draw`, `select`, `layers`, `adjust`, `texture`, `palette`, `checkpoints`, `procedures`). Imports go one way: common ← image ← checkpoints ← look; common ← draw/adjust ← texture/palette/procedures.

Agent, `src/gimp_agent/` (the `agent` extra; the server never imports it):
- `settings.py`: every `GIMP_AGENT_*` setting, the `.env` file, the child server's environment.
- `cli.py`: the command; must start without the extra (imports `loop` lazily; guard in `test_cli.py`).
- `model_check.py` / `setup.py` / `ollama.py`: Ollama checks, `--setup`, the PydanticAI models (`ready_models()`: check + build, shared by every run).
- `gimp_client.py`: the **only** agent file that calls server tools itself (start the server, ping, preview, list images and layers, remove a layer, open a window).
- `draw.py` (one drawing attempt; the drawer's tools, its own `remove_my_layer`, the `remove_layer` refusal), `judge.py` (picture → `Verdict`), `loop.py` (rounds, log lines, summary, `drive`).
- `run_record.py`: tool calls and token counts read from a PydanticAI message list (draw, judge, `lite_trial.py`).
- The evaluation (`--eval`): `pixel_checks.py` (deterministic Pillow checks only, no GIMP/model), `eval_cases.py` (the fixed cases as data, no GIMP calls), `evaluate.py` (runs them: setup, `run_loop`, export, checks, saves each case), `eval_results.py` (the saved format: write and `load_results`), `eval_report.py` (shows saved results only: scoreboard, `use_cases.md`, `--report`).

Live page, `src/gimp_viewer/` (the `viewer` extra: Streamlit; nothing else imports it):
- `cli.py`: the `gimp-viewer` command (streamlit command line, localhost only; starts without the extra and says how to install it).
- `theme.py`: the look (dark + light `Palette`s, fonts, sizes) as Streamlit theme options; `markup.py`: shared Streamlit Markdown (badges, code chips).
- `agent_runner.py`: starts and stops the one gimp-agent run the page allows, keeps its output. `readiness.py`: can it run (`.env`'s models set up?) and does it fit the GPU. `gpu.py`: the only file that reads graphics memory (any brand).
- `timeline.py`: every decision about what the page shows, from log events; no Streamlit, so it's tested directly.
- `page.py`: the entry (page setup, two tabs). `live_view.py` (Live tab; reruns its `live()` part every second) and `results_view.py` (Eval runs tab) only draw.
- `runs.py`: what the Eval runs tab shows, read through `gimp_agent.eval_results` (why the `viewer` extra includes `agent`).

Tests, `tests/`:
- `conftest.py`: fixtures only (`bridge`, `client`, `mcp_client`, `call_tool`, `agent_server`, `agent_server_with(reply)`, autouse temp activity log). Never imported.
- Plain helper modules, imported by name: `mock_bridge.py` (fake bridge + `ok_reply`/`error_reply`/`replying_to`), `helpers.py` (incl. `bridge_source()` = every bridge file as one text, `BRIDGE_FILES`, `bridge_constant` for guards that read the bridge, `load_experiment` to test an `experiments/` script), `fake_models.py`, `fake_ollama.py`, `fake_results.py` (saved eval results), `fake_events.py` (activity log lines).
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
- Every change: `check` skill passes (format, lint, Pyright, tests); docs updated (Current status kept short, PLAN.md, DECISIONS.md for non-obvious choices, NOTES.md bullets that became untrue, ARCHITECTURE.md if structure changed).

## Security

- Bridge binds `127.0.0.1` only; the live page listens on localhost only (guard). `execute_python` is gated by config (`GIMP_MCP_ALLOW_PYTHON`, default on for local dev; document the risk). `call_procedure` hides procedures that could run code or change GIMP's settings (`HIDDEN_PROCEDURES`).
