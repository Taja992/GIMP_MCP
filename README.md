# GIMP MCP

Let an LLM drive GIMP 3.2 and review its own work visually: prompt → create in GIMP → preview → critique → refine → repeat.

Focus areas: seamless textures for Blender, editing existing images, logo/brand design. Works with Claude Desktop and with local models (LM Studio / Ollama front ends) that support tool calling and vision.

**Status:** early development (Phase 1: connectivity). See [docs/PLAN.md](docs/PLAN.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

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

Each LLM app keeps its own config file listing the MCP servers it may start. You add GIMP MCP to that file once.

1. Open the app's config:
   - **Claude Desktop:** Settings → Developer → Edit Config. This opens `claude_desktop_config.json`.
   - **LM Studio:** in the right-hand sidebar, open the Program tab → Install → Edit `mcp.json`.
2. Copy the contents of [examples/mcp_config.json](examples/mcp_config.json) into it. If the file already lists other servers, add the `"gimp"` entry next to them.
3. Change `C:/path/to/Gimp_MCP` to where this folder is on your computer. Use forward slashes.
4. Save, then fully quit and reopen the app.
5. In GIMP, choose Filters → Development → MCP → Start Bridge. Then ask the LLM to "check GIMP is connected".

If the app says it can't find `uv`, replace `"uv"` in the config with the full path to `uv.exe` (run `where uv` in a terminal to find it).

### Settings

The `"env"` part of the config holds the settings:

- **GIMP_MCP_ALLOW_PYTHON**: `1` lets the LLM run Python code inside GIMP; `0` turns that off. See Security below.
- **GIMP_MCP_PORT**: the port used to reach GIMP, `10008` by default. Leave it alone for now: the GIMP side always uses 10008.

## Security

The `execute_python` tool lets the LLM run any Python code inside GIMP, with your user account's permissions: it can read, change, or delete your files, not just edit images. It is **on by default** because it makes the model far more capable.

- Turn it off by setting `GIMP_MCP_ALLOW_PYTHON` to `0` in the app's config (see Settings above), then restart the app. The tool then refuses to run code.
- The GIMP bridge only listens on `127.0.0.1` (this computer). The switch above controls the model; other programs on your computer could still talk to the bridge while it's running, so only start the bridge when you're using it. With autostart on, the bridge listens whenever GIMP is open.
