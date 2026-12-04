# GIMP MCP

Let an LLM drive GIMP 3.2 and review its own work visually: prompt → create in GIMP → preview → critique → refine → repeat.

Focus areas: seamless textures for Blender, editing existing images, logo/brand design. Works with Claude Desktop and with local models (LM Studio / Ollama front ends) that support tool calling and vision.

**Status:** early development. Chat apps get 34 tools: drawing (shapes, curves, gradients, text, vector shapes), layers, selections, colors and filters, seamless textures with PBR map sets, logo export (SVG, size variants, favicon, palettes), checkpoints to go back to, and any other GIMP procedure through search and call. After each change the model sees a picture of the result. A lite profile gives local models with a small context 16 tools and smaller pictures. The Ollama agent (`gimp-agent`) draws, checks and fixes on its own. Ideas for later, such as network apps and guides for the model, are in [docs/PLAN.md](docs/PLAN.md); how it works is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Install

You need:

- **GIMP 3.2**
- **uv**, which runs the server and installs what it needs ([install guide](https://docs.astral.sh/uv/getting-started/installation/))
- **This folder** on your computer (clone it with git, or download it from the Code button)

Then:

1. Open a terminal in this folder and run `uv sync` once. It downloads the server's packages, so the first start from your LLM app is quick.
2. In GIMP, open Edit → Preferences → Folders → Plug-ins. Add a new entry and choose the `gimp_plugin` folder inside this folder.
3. Restart GIMP. You should now have Filters → Development → MCP → Start Bridge.
4. Optional: Filters → Development → MCP → Toggle Bridge Autostart makes the bridge start by itself whenever GIMP opens. It's off by default; see Security below.

To update later, get the latest version of this folder (for example with `git pull`). That updates the server and the GIMP plug-in together. Then restart GIMP and your LLM app.

## Connect an LLM app

GIMP MCP is a standard MCP server, so any app that supports MCP can use it. Each app has its own way of adding one. First start the bridge in GIMP (Filters → Development → MCP → Start Bridge), then set up your app:

### Claude Desktop

GIMP MCP installs as a Claude Desktop extension, straight from this folder.

1. Open Settings → Desktop app → Extensions → Manage → Advanced settings.
2. Under Extension developer, click **Install unpacked extension** and choose this folder (the one containing `manifest.json`).
3. Confirm the install. The extension has four settings: **Allow Python in GIMP** (see Security below), **Review rounds**, **GIMP timeout (seconds)** and **Preview size (pixels)**, explained with the config-file settings below.
4. Ask Claude to "check GIMP is connected".

After updating this folder, install the extension again if Claude doesn't pick up the changes.

Older Claude Desktop versions that have Settings → Developer → Edit Config can use the config file instead, as described for LM Studio below.

### LM Studio, and other apps that use a config file

1. Open the app's MCP config. In **LM Studio**: right-hand sidebar → Program tab → Install → Edit `mcp.json`.
2. Copy the contents of [examples/mcp_config.json](examples/mcp_config.json) into it. If the file already lists other servers, add the `"gimp"` entry next to them.
3. Change `C:/path/to/Gimp_MCP` to where this folder is on your computer. Use forward slashes.
4. Save, then fully quit and reopen the app.

If the app says it can't find `uv`, replace `"uv"` in the config with the full path to `uv.exe` (run `where uv` in a terminal to find it).

The `"env"` part of that config holds the settings:

- **GIMP_MCP_ALLOW_PYTHON**: `1` lets the LLM run Python code inside GIMP; `0` turns that off. See Security below. `true`/`false`, `yes`/`no` and `on`/`off` work too; anything else stops the server with an error saying what's wrong, so a typo can't leave Python on by accident.
- **GIMP_MCP_PORT**: the port used to reach GIMP, `10008` by default (also when left empty). Leave it alone for now: the GIMP side always uses 10008. A value that isn't a port stops the server with an error.
- **GIMP_MCP_MAX_ROUNDS**: how many times the model changes the image, looks at a preview and fixes what's wrong before it stops, `3` by default (1 to 10). In Claude Desktop this is the **Review rounds** setting.
- **GIMP_MCP_TIMEOUT**: seconds to wait for GIMP to answer, `30` by default (5 to 600). Raise it if big images or slow filters time out. In Claude Desktop: **GIMP timeout (seconds)**.
- **GIMP_MCP_PROFILE**: `full` (every tool, the default, also when left empty) or `lite`, for local models with a small context. Lite offers 16 tools for drawing, text, simple photo edits and checkpoints. That halves what the tool list costs in every request (about 6,200 tokens instead of 12,400), and Lite's pictures are smaller (512 pixels). Any other word stops the server with an error. Not offered in Claude Desktop, which runs big models. See "Small local models: the lite profile" below.
- **GIMP_MCP_PREVIEW_SIZE**: the longest side of the pictures the model gets (128 to 2048). Empty means `768` pixels, or `512` in the lite profile; a number set here wins in either profile. The picture after each change is two thirds of it. Smaller pictures cost a local model fewer tokens; the model can still ask for a bigger one. In Claude Desktop: **Preview size (pixels)**.
- A bad number in the rounds, timeout or preview size setting is ignored: the server uses the default and writes a warning to the app's log.
- **GIMP_MCP_ACTIVITY_LOG**: where every tool call is written as one line, so you can follow along; empty means `%LOCALAPPDATA%\gimp-mcp\activity.jsonl`, `off` turns it off. Watch it live in a second terminal with `uv run python experiments/watch_activity.py`.

#### Small local models: the lite profile

A local model (for example a Qwen-VL model in LM Studio) has a small context, and every tool's description is sent with each request. To give it fewer tools and smaller pictures, change one line in the `"env"` part of your config:

```json
"GIMP_MCP_PROFILE": "lite",
```

Keep `"GIMP_MCP_PREVIEW_SIZE": ""` empty, so Lite's smaller pictures are used; a number there wins over the profile. Save and fully restart the app. Lite still needs a context of more than about 6,000 tokens before the chat even starts: set the model's context length to 16,000 or more in the app (in LM Studio: the model's load settings).

To see it from a terminal in this folder (PowerShell), start the server with Lite on:

```
$env:GIMP_MCP_PROFILE = "lite"; uv run gimp-mcp
```

The server then waits for an app to talk to it over stdin; press Ctrl+C to stop. The `$env:` value lasts until you close that PowerShell window. A typo like `lte` stops it straight away with a message saying what's wrong. MCP Inspector (`uv run mcp dev ...`) always shows every tool, because it skips the step that removes them.

### Ollama (gimp-agent)

`gimp-agent` is this project's own program for Ollama users. It uses an Ollama model to draw in GIMP, then makes the model look at the result and fix what's wrong, round after round.

You need, besides the Install steps above:

- **Ollama** ([download](https://ollama.com/download)), running.
- **A model that can see pictures and call tools.** The default is `qwen3-vl:8b-instruct` (about 6 GB); the setup below downloads it for you.

The agent needs a few extra packages that the other apps don't, so it's started with `--extra agent`. Open a terminal in this folder and run, once:

```
uv run --extra agent gimp-agent --setup
```

This downloads the model if you don't have it yet, then makes a copy of it called `qwen3-vl:8b-instruct-16k` with room for 16,384 tokens. Ollama often gives models only 4,096, which isn't enough to draw. The copy shares the model's files, so it takes no extra disk space, and your other Ollama models are left alone. Run it again whenever you change the model.

To check everything is ready at any time:

```
uv run --extra agent gimp-agent --check
```

It tells you whether Ollama is running and whether the model is set up and can see pictures and call tools. If something is missing, it says how to fix it. If you forget `--extra agent`, it reminds you.

Then start GIMP's bridge (Filters → Development → MCP → Start Bridge) and ask for something:

```
uv run --extra agent gimp-agent "a red circle in the middle of a white 512x512 image"
```

Each round, the model draws in GIMP, the agent takes a picture of the result, and the model checks it: brief, layout, colors, edges and fit, PASS or FAIL with a reason. If everything passes it stops; otherwise the failed checks go back to the model for another try, up to the round limit. It prints every round and ends with a one-line summary. Every step also appears in the activity log, so you can watch it live in a second terminal with `uv run python experiments/watch_activity.py`.

The model judges its own work, and an 8B model is sometimes too kind: look at the result in GIMP yourself.

Settings live in the `.env` file in the repo folder. `--setup` makes it the first time, as a copy of `.env.example`, which explains each setting and its default. Change a setting by editing `.env`:

- **GIMP_AGENT_MODEL**: the Ollama model that draws, `qwen3-vl:8b-instruct` by default. Any model that can see pictures and call tools works; run `--setup` after changing it.
- **GIMP_AGENT_JUDGE_MODEL**: the Ollama model that judges the pictures, the same model by default. It only needs to see pictures; run `--setup` after changing it. Two different models may not both fit in video memory, so Ollama swaps them each round (a few seconds).
- **GIMP_AGENT_OLLAMA_URL**: where Ollama runs, `http://localhost:11434` by default.
- **GIMP_AGENT_THINKING**: `1` lets the models think before drawing and judging (on/off words as for `GIMP_MCP_ALLOW_PYTHON`; a typo stops gimp-agent with a `Problem:` line). `0` by default: much slower, and it made no difference in our tests. Only for models that can switch thinking on and off.
- **GIMP_MCP_MAX_ROUNDS**: the round limit, `3` by default (1 to 10).
- **GIMP_MCP_PORT**, **GIMP_MCP_TIMEOUT**, **GIMP_MCP_PREVIEW_SIZE**, **GIMP_MCP_ACTIVITY_LOG**: passed on to the server the agent starts, as described above. That server always runs the full profile with Python allowed, because the agent chooses its own tools.

Every setting must stay in `.env`: if one is missing, gimp-agent stops and names it. A setting set in the terminal wins over `.env` for that run, which is handy for a quick try, e.g. in Git Bash `GIMP_AGENT_JUDGE_MODEL=gemma3:12b uv run --extra agent gimp-agent --check`, or in PowerShell `$env:GIMP_AGENT_JUDGE_MODEL = "gemma3:12b"` first (until you close the window). `.env` is only for gimp-agent: chat apps keep using their own config.

### Other apps

Apps that connect over the network instead of starting the server themselves, such as Open WebUI or cloud apps like ChatGPT, aren't supported yet; they're on the list of ideas for later in [docs/PLAN.md](docs/PLAN.md).

## Troubleshooting

To see what the model actually did, open a second terminal in this folder and run `uv run python experiments/watch_activity.py`: it shows every tool call, with its error if it failed.

**"GIMP bridge not connected" (`BridgeNotConnectedError`).** The bridge isn't running. In GIMP, choose Filters → Development → MCP → Start Bridge, then ask the model to check the connection again. Only one bridge can use a port at a time, so if two GIMPs are open, use the one that started its bridge first.

**No MCP menu in GIMP.** Check that Edit → Preferences → Folders → Plug-ins lists the `gimp_plugin` folder (not the `gimp_mcp_bridge` folder inside it), then restart GIMP: new plug-ins only show up after a restart. Make sure you're running GIMP 3.2, not an older GIMP 2.10 that may also be installed.

**"The GIMP plug-in is outdated" (or "The MCP server is outdated").** The server and the GIMP plug-in come from different versions of this folder. Get the latest version of the whole folder, restart GIMP, start the bridge again, and restart your app.

**"GIMP did not reply ... within 30 s" (`BridgeTimeoutError`).** Big images and slow filters can take longer than the 30-second default, and a dialog left open in GIMP can block it: close the dialog. Otherwise raise `GIMP_MCP_TIMEOUT` (in Claude Desktop: **GIMP timeout (seconds)**).

**`execute_python` refuses to run (`PythonDisabled`).** Python in GIMP is turned off: see Security below to turn it back on. The other tools still work without it.

**A small local model forgets the request, stops halfway, or repeats itself.** Its context is full: the tool list alone takes about 12,400 tokens in the full profile. Use the lite profile (about 6,200) and give the model a context of 16,000 tokens or more in your app; see "Small local models: the lite profile". For Ollama, `gimp-agent --setup` makes a 16k copy of the model for you.

**The model says everything passes, but the picture is wrong.** Small models (about 8B) write "PASS" without really checking: in our tests they passed text that wasn't centered and eyes drawn on a mouth, even with the positions given to them in numbers. Look at the result in GIMP yourself, use a bigger model, or use `gimp-agent`, which makes the model check every round with its own judging step.

**A `WrongImage` error.** The model gave a layer from another open image than the one it's working on. That's a safety check, not a bug: nothing was changed, and the error tells the model the right layer ids, so it usually fixes itself on the next call. If you switched images yourself, tell the model which image to work on.

**No picture after a change (`"no_preview"`).** There was nothing to show: no image open, or every layer hidden. The change itself still happened.

## Security

The `execute_python` tool lets the LLM run any Python code inside GIMP, with your user account's permissions: it can read, change, or delete your files, not just edit images. It is **on by default** because it makes the model far more capable.

- Turn it off with the **Allow Python in GIMP** setting in Claude Desktop, or by setting `GIMP_MCP_ALLOW_PYTHON` to `0` in a config file. Then restart the app. The tool then refuses to run code.
- With Python off, the model can still save files: `export_image`, `export_variants` and `call_procedure` (any GIMP save/export procedure) write where it asks, and replace an existing file only when it says `overwrite`. `call_procedure` refuses procedures that run code, quit GIMP, close images, change GIMP's settings (preferences, units, global parasites) or delete and rename the user's own brushes, palettes and other resources.
- The GIMP bridge only listens on `127.0.0.1` (this computer). The switch above controls the model; other programs on your computer could still talk to the bridge while it's running, so only start the bridge when you're using it. With autostart on, the bridge listens whenever GIMP is open.
