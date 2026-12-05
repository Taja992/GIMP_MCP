# GIMP MCP

A MCP to get LLMs to help you with GIMP projects.

- **34 tools:** shapes, curves, gradients, text and vector shapes; layers, selections, colors and filters; seamless textures with PBR map sets; logo export (SVG, size variants, favicon, palettes); checkpoints to go back to; and any other GIMP procedure through search and call.
- **A picture after every change**, so the model sees what it did.
- **A lite profile** for small local models: 16 tools and smaller pictures.
- **gimp-agent**, an Ollama program that draws, judges and fixes on its own.
- **A live web page** that shows every step as it happens.

## Install

You need **GIMP 3.2**, **[uv](https://docs.astral.sh/uv/getting-started/installation/)** (runs the server and installs its packages) and **this folder** on your computer (clone it, or download it from the Code button).

1. In a terminal in this folder, run `uv sync` once, so the first start from your app is quick.
2. In GIMP: Edit → Preferences → Folders → Plug-ins. Add the `gimp_plugin` folder inside this folder.
3. Restart GIMP. You now have **Filters → Development → MCP → Start Bridge**.
4. Optional: **Toggle Bridge Autostart** in the same menu starts the bridge whenever GIMP opens (off by default; see [Security](#security)).

Before using any app below, start the bridge in GIMP (Start Bridge).

**To update:** get the latest version of this folder (e.g. `git pull`): that updates the server and the plug-in together. Then restart GIMP and your app.

## Connect an app

GIMP MCP is a standard MCP server, so any app that supports MCP can use it. Chat apps (Claude Desktop, LM Studio) start the server themselves and let their model call its tools. Ollama only runs models, so this project brings its own app for it: gimp-agent.

```mermaid
%%{init: {"theme": "base", "themeVariables": {
  "primaryColor": "#1e2733", "primaryTextColor": "#e6edf3", "primaryBorderColor": "#22d3ee",
  "lineColor": "#7d8fa3", "textColor": "#e6edf3",
  "clusterBkg": "#141b24", "clusterBorder": "#2a3646",
  "edgeLabelBackground": "#141b24", "fontFamily": "sans-serif"}}}%%
flowchart LR
    you(["You"])

    subgraph ollama["Ollama"]
        agent["gimp-agent<br/>draws, judges, fixes"]
        model[("Ollama model")]
    end

    subgraph chat["Chat apps"]
        claude["Claude Desktop"]
        lmstudio["LM Studio"]
        webui["Open WebUI<br/>(planned)"]
    end

    server["GIMP MCP server<br/>the tools"]
    bridge["Bridge plug-in<br/>runs inside GIMP"]
    gimp[["GIMP 3.2"]]

    you -- "terminal or live page" --> agent
    agent <--> model
    you -- "chat" --> claude
    you -- "chat" --> lmstudio
    you -. "chat" .-> webui
    agent -- "MCP" --> server
    claude -- "MCP" --> server
    lmstudio -- "MCP" --> server
    webui -. "MCP over HTTP" .-> server
    server -- "this computer only" --> bridge
    bridge --> gimp

    classDef planned stroke:#7d8fa3,stroke-dasharray:5 4,color:#9aa7b4
    class webui planned
```

### Ollama: gimp-agent

`gimp-agent` uses an Ollama model to draw in GIMP, then has it look at the result and fix what's wrong, round after round. You need **[Ollama](https://ollama.com/download)** running and a model that can see pictures and call tools. The default is `qwen3-vl:8b-instruct` (about 6 GB), and setup downloads it for you.

> [!IMPORTANT]
> **`--setup` downloads an AI model to your PC** (about 6 GB for the default). Want a different model? Choose it **before** running setup: copy `.env.example` to `.env` and change `GIMP_AGENT_MODEL` (see [Settings](#settings)). Setup keeps an existing `.env` and downloads the model named there.

```
-----------------------------------------------------------------------
uv run --extra agent gimp-agent --setup     
# ^^^^ DOWNLOADS the model (~6 GB); pick the model first or it will download qwen3-vl:8b-instruct by default
----------------------------------------
uv run --extra agent gimp-agent --check     # is everything ready?
uv run --extra agent gimp-agent "a red circle in the middle of a white 512x512 image"
```

- **`--setup`:** makes `.env` (your settings) if it's missing, downloads the model if needed, and makes a copy called `qwen3-vl:8b-instruct-16k` with room for 16,384 tokens. Ollama often gives models only 4,096, which isn't enough to draw. The copy shares the model's files, so it uses no extra disk space, and your other Ollama models are left alone.
- **`--check`:** says whether Ollama runs and the model can see and call tools, and how to fix what's missing.
- **Each round:** the model draws, the agent takes a picture, and the model judges it on brief, layout, colors, edges and fit (PASS or FAIL with a reason). Failed checks go back for another try, up to the round limit; the run ends with a one-line summary.
- **Judge with care:** an 8B model judging its own work is sometimes too kind, so look at the result in GIMP yourself.

`--extra agent` adds packages the other apps don't need; if you forget it, the command reminds you. You can also start a run from the [live page](#watch-it-live).

### Claude Desktop

1. Settings → Desktop app → Extensions → Manage → Advanced settings.
2. Under Extension developer, click **Install unpacked extension** and choose this folder (the one with `manifest.json`).
3. Confirm. The extension's four settings are listed under [Settings](#settings).
4. Ask Claude to "check GIMP is connected".

After an update, install the extension again if Claude doesn't pick up the changes. Older versions with Settings → Developer → Edit Config can use the config file below instead.

### LM Studio and other apps with a config file

These steps are checked to start the server, but haven't yet been tried end to end with a model in LM Studio (on the list in [docs/PLAN.md](docs/PLAN.md)).

1. Open the app's MCP config (LM Studio: right-hand sidebar → Program → Install → Edit `mcp.json`).
2. Copy in [examples/mcp_config.json](examples/mcp_config.json). If other servers are listed, add the `"gimp"` entry next to them.
3. Change `C:/path/to/Gimp_MCP` to this folder's location, with forward slashes.
4. Save, then fully quit and reopen the app.

If the app can't find `uv`, put the full path to `uv.exe` instead of `"uv"` (find it with `where uv`).

<details>
<summary><b>Small local models: the lite profile</b> (for chat apps like LM Studio, not gimp-agent)</summary>

Every tool's description is sent with each request, and a local model's context is small. Lite cuts the tool list from about 12,400 to 6,200 tokens and uses 512-pixel pictures. In your config's `"env"` part:

```json
"GIMP_MCP_PROFILE": "lite",
"GIMP_MCP_PREVIEW_SIZE": "",
```

Leave the preview size empty so Lite's smaller pictures are used. Restart the app, and set the model's context length to 16,000 or more (LM Studio: the model's load settings). Lite offers 16 tools for drawing, text, simple photo edits and checkpoints.

To try it from PowerShell: `$env:GIMP_MCP_PROFILE = "lite"; uv run gimp-mcp`. The server then waits for an app on stdin (Ctrl+C stops it). MCP Inspector (`uv run mcp dev ...`) always shows every tool.

</details>

### Other apps

Apps that connect over the network (Open WebUI, ChatGPT and other cloud apps) aren't supported yet; see [docs/PLAN.md](docs/PLAN.md).

## Watch it live

```
uv run --extra viewer gimp-viewer
```

This opens a page in your browser. It has two tabs:

- **Live:** every tool call as it happens, each with its arguments, error and picture; gimp-agent's rounds with PASS/FAIL; the latest picture; and which tools were used.
  - **Draw it:** type a request and press Draw it to run gimp-agent from the page. Above the field, the page shows the models from `.env`, how much GPU memory is in use (any card brand), and roughly how much the run needs.
- **Eval runs:** saved evaluation results (below).

Dark and light themes are under ⋮ → Settings. 

In a terminal instead: `uv run python experiments/watch_activity.py`.

## Evaluation

```
uv run --extra agent gimp-agent --eval                    # all 12 cases
uv run --extra agent gimp-agent --eval --case circle,crop  # only some
```

Runs fixed requests through gimp-agent: circle, two_shapes, smiley, house, banner, logo, sky, halves, photo_edit, crop, missing_file and signature_layer. 

Then plain code (no model) measures the final pictures, and the report compares those checks with the model's own verdict: was the judge right, too kind or too strict?

- **What it needs:** the GIMP bridge and Ollama, like a normal run. All 12 cases took about 5 minutes on a 16 GB GPU (RTX 5080); expect much longer on a slower or busy one.
- **Results:** each run goes to `eval_results/<date_time>/` (pictures, the scores, `use_cases.md`), and the live page's Eval runs tab shows them.
- **To re-write `use_cases.md` again:** run `gimp-agent --report eval_results/<date_time>`.

**Saved runs** (the 5-tool drawer with `qwen3-vl:8b-instruct`, both 12 cases; each file has every request, round, tool call, picture and check):

| Run | Checks passed | Judge right |
|---|---|---|
| [2026-12-05 08:48](docs/evaluation/2026-12-05_084809/use_cases.md) | 4/12 | 7/12 (its house row is a bug in the case, fixed before the next run) |
| [2026-12-05 09:16](docs/evaluation/2026-12-05_091617/use_cases.md) | 5/12 | 11/12 |

The same requests scored quite differently, so one run is a sample, not a measurement.

## Settings

The server reads its settings from environment variables, which the app that starts it hands over. Where you set them depends on the app:

- **Chat apps with a config file (LM Studio and others):** in the `"env"` section of the app's JSON config, as in [examples/mcp_config.json](examples/mcp_config.json). That section is part of the JSON, not a `.env` file:
  ```json
  "env": { "GIMP_MCP_PORT": "10008", "GIMP_MCP_PROFILE": "lite" }
  ```
- **Claude Desktop:** in the extension's settings, which show four of them with plain names (listed below).
- **gimp-agent:** in the `.env` file in this folder (see "gimp-agent's settings" below the table); only gimp-agent reads that file.

| Setting | Default | What it does |
|---|---|---|
| `GIMP_MCP_ALLOW_PYTHON` | `1` | Lets the model run Python inside GIMP. Claude Desktop: **Allow Python in GIMP**. See [Security](#security). |
| `GIMP_MCP_MAX_ROUNDS` | `3` | Change, look, fix cycles before the model stops (1–10). Claude Desktop: **Review rounds**. |
| `GIMP_MCP_TIMEOUT` | `30` | Seconds to wait for GIMP (5–600); raise it for big images or slow filters. Claude Desktop: **GIMP timeout (seconds)**. |
| `GIMP_MCP_PREVIEW_SIZE` | `768` (lite: `512`) | Longest side of the model's pictures (128–2048); the picture after each change is two thirds of it. Claude Desktop: **Preview size (pixels)**. |
| `GIMP_MCP_PROFILE` | `full` | `lite` for small local models (see above). Not in Claude Desktop. |
| `GIMP_MCP_PORT` | `10008` | Port to reach GIMP. Leave it: the plug-in always uses 10008. |
| `GIMP_MCP_ACTIVITY_LOG` | `%LOCALAPPDATA%\gimp-mcp\activity.jsonl` | Where every tool call is logged (what the live page reads); `off` turns it off. |

- **Empty means default.** A number set for the preview size wins in either profile.
- **On/off settings** take `1`/`0`, `true`/`false`, `yes`/`no` or `on`/`off`.
- **A typo in an on/off setting, the profile or the port stops the server** (or gimp-agent) with an error saying what's wrong, so a typo can't leave Python on.
- **A bad number for rounds, timeout or preview size** falls back to the default, with a warning in the app's log.

<details>
<summary><b>gimp-agent's settings (the <code>.env</code> file)</b></summary>

gimp-agent reads `.env` in this folder (`--setup` copies it from `.env.example`, which explains each line). Every line must be there; if one is missing, gimp-agent names it. A value set in the terminal wins for that run, e.g. PowerShell `$env:GIMP_AGENT_JUDGE_MODEL = "gemma3:12b"` (lasts until the window closes). Chat apps don't read `.env`.

| Setting | Default | What it does |
|---|---|---|
| `GIMP_AGENT_MODEL` | `qwen3-vl:8b-instruct` | The model that draws: any model that sees pictures and calls tools. Run `--setup` after changing it. |
| `GIMP_AGENT_JUDGE_MODEL` | the drawing model | The model that judges (needs to see, not call tools). Run `--setup` after changing it. Two models may not both fit in GPU memory, so Ollama swaps them each round. |
| `GIMP_AGENT_OLLAMA_URL` | `http://localhost:11434` | Where Ollama runs. |
| `GIMP_AGENT_THINKING` | `0` | `1` lets models that can switch thinking on think first: much slower, and no better in our tests. |
| `GIMP_MCP_MAX_ROUNDS` | `3` | The round limit. |
| `GIMP_MCP_PORT`, `_TIMEOUT`, `_PREVIEW_SIZE`, `_ACTIVITY_LOG` | as above | Passed to the server gimp-agent starts. That server always has every tool and Python on, because the agent picks its own tools. |

</details>

## Troubleshooting

First look at what the model actually did: the [live page](#watch-it-live) shows every tool call and its error.

| What you see | What to do |
|---|---|
| "GIMP bridge not connected" (`BridgeNotConnectedError`) | Start the bridge in GIMP, then ask the model to check again. With two GIMPs open, use the one that started its bridge first (one bridge per port). |
| No MCP menu in GIMP | The plug-in folder must be `gimp_plugin` (not `gimp_mcp_bridge` inside it); restart GIMP. Make sure it's GIMP 3.2, not an older 2.10. |
| "The GIMP plug-in is outdated" / "The MCP server is outdated" | Server and plug-in are from different versions: update the whole folder, restart GIMP and the app, start the bridge. |

<details>
<summary><b>More problems</b></summary>

| What you see | What to do |
|---|---|
| "GIMP did not reply ... within 30 s" (`BridgeTimeoutError`) | Close any dialog left open in GIMP; otherwise raise `GIMP_MCP_TIMEOUT`. |
| `execute_python` refuses (`PythonDisabled`) | Python is off (see [Security](#security)); the other tools still work. |
| A small local model forgets the request, stops halfway or repeats itself | Its context is full: use the lite profile and a context of 16,000+ tokens. For Ollama, `gimp-agent --setup` makes the 16k copy. |
| The model says PASS, but the picture is wrong | ~8B models write PASS without checking (off-center text, eyes on a mouth). Check in GIMP, use a bigger model, or use gimp-agent, which judges every round. |
| `WrongImage` | The model used a layer from another open image. Nothing changed, and the error gives it the right layer ids, so it usually fixes itself. If you switched images, tell it which one to use. |
| No picture after a change (`"no_preview"`) | Nothing to show (no image open, or every layer hidden); the change still happened. |

</details>

## Security

- **`execute_python` runs any Python inside GIMP** with your account's permissions: it can read, change or delete your files. It's **on by default** because it makes the model far more capable. Turn it off with **Allow Python in GIMP** (Claude Desktop) or `GIMP_MCP_ALLOW_PYTHON=0`, then restart the app.
- **Without Python, the model can still save files** where it asks (`export_image`, `export_variants`, and save/export procedures via `call_procedure`), replacing a file only with `overwrite`. `call_procedure` refuses procedures that run code, quit GIMP, close images, change GIMP's settings (preferences, units, global parasites) or delete or rename your brushes, palettes and other resources.
- **The bridge only listens on this computer** (`127.0.0.1`), but other programs on it can talk to the bridge while it runs: start it only when you use it. With autostart on, it listens whenever GIMP is open. The live page is this-computer-only too.
