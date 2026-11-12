# Notes

How each feature works, in plain words. One heading per feature.

## Contents

- [Code quality tools](#code-quality-tools)
- [GIMP plug-in](#gimp-plug-in)
- [GIMP API check](#gimp-api-check)
- [Talks to GIMP (the bridge)](#talks-to-gimp-the-bridge)
- [Server talks to the bridge](#server-talks-to-the-bridge)
- [Tests without GIMP](#tests-without-gimp)

## Code quality tools

- `ruff format` rewrites code layout into one fixed style, like CSharpier does for C#.
- `ruff check --fix` finds likely bugs and messy code, and fixes many automatically.
- Pyright checks type hints; it's the same engine as VS Code's red squiggles.
- VS Code formats, fixes, and sorts imports every time a Python file is saved.
- Rules live in `pyproject.toml`; each rule group has a comment saying why it's on.
- The `check` skill runs everything and explains the results.
- Pyright is relaxed for the plug-in, because GIMP's API has no type info.

## GIMP plug-in

- Lives in `gimp_plugin/gimp_mcp_bridge/`; the folder and `.py` file must share a name.
- GIMP loads it from the repo because that folder is listed in Preferences → Folders → Plug-ins.
- Runs on GIMP's own bundled Python 3.14, not our project's Python.
- A class inheriting `Gimp.PlugIn` tells GIMP which commands it offers and how to build them.
- Each command is a "procedure": a name, a function to run, menu location, and arguments.
- Edit the code, restart GIMP, and changes take effect.
- Offers one menu item: Filters → Development → MCP → Start Bridge.

## GIMP API check

- A script runs inside headless GIMP (batch mode, no window) and tests the API calls we rely on.
- PDB: look up a command by name, fill its config, run it, read the status.
- GEGL filters are applied with `DrawableFilter`, then merged into the layer.
- Export uses `Gimp.file_save`; the format comes from the file extension.
- Prints PASS/FAIL per check and saves a test PNG to `experiments/out/`.
- Re-run it after updating GIMP; verified patterns are written up in `docs/GIMP_API.md`.

## Talks to GIMP (the bridge)

- "Start Bridge" opens a socket on 127.0.0.1:10008, reachable only from this computer.
- Messages are one JSON object per line; each request gets exactly one reply.
- A blocking `select()` loop sleeps until data arrives, like GIMP's own Script-Fu Server.
- Only the plug-in's process waits; GIMP's window stays usable.
- Commands are looked up in a dictionary of handlers; unknown ones get a helpful error.
- Every failure becomes an error reply, so bad input never crashes the bridge.
- `ping` returns GIMP's version and open image count; `stop` shuts the bridge down.
- `experiments/ping_bridge.py` sends a command and prints the reply.

## Server talks to the bridge

- `BridgeClient.send("ping")` opens a fresh connection, sends one line, reads one reply, closes.
- Fresh connections mean a GIMP restart needs no reconnect logic; the next call just works.
- Commands are never retried, so an edit can't accidentally happen twice.
- It's async (like C# `async Task`), so a slow GIMP filter doesn't freeze the server.
- Connecting gives up after 3 s; waiting for a reply gives up after 30 s (adjustable per call).
- Connection problems raise errors with a `hint` saying what to do; GIMP's own error replies are returned as data.

## Tests without GIMP

- `tests/mock_bridge.py` is a fake bridge: a real TCP server on a free port with canned replies.
- Each test can swap in its own reply function: slow, hang up, wrong id.
- `conftest.py` holds shared fixtures, like xUnit fixtures, injected by parameter name.
- Run with `uv run pytest`; two tests take ~2 s because Windows is slow to refuse localhost connections.
