# Decisions

Short log of non-obvious choices. Newest at bottom. Format: date — decision — why.

- 2026-11-11 — Two-process design (FastMCP server + in-GIMP socket bridge) — plug-ins can't host an MCP stdio server cleanly and lack pip packages; live GUI lets the user watch.
- 2026-11-11 — Hybrid tool surface (~25 curated tools + PDB discovery + `execute_python`) — exposing the whole PDB floods context; curated tools are reliable, escape hatches cover the long tail.
- 2026-11-11 — Previews passed via temp file path, not over the socket — same machine; avoids base64 framing and size limits.
- 2026-11-11 — Model-agnostic, with a planned "lite" profile — must run on local VLMs via LM Studio/Ollama with smaller context and weaker tool calling.
- 2026-11-11 — Target GIMP 3.2 API only — GIMP 2.10 is also installed but its Python 2 / gimpfu API is incompatible.
- 2026-11-12 — Ruff (format + curated lint set) and Pyright — Ruff is one tool for formatting and linting with auto-fix; Pyright matches VS Code's Pylance so editor and checks agree. mypy's plugin advantage isn't needed here.
- 2026-11-12 — Install the plug-in the standard GIMP way (no custom installer) — GIMP docs and popular plug-ins (e.g. Batcher) use "put the folder in plug-ins, restart"; dev adds the repo folder via Preferences → Folders → Plug-ins; public gets a release zip.
- 2026-11-12 — Pyright relaxed for `gimp_plugin/` (missing imports off) — GIMP's API ships only as a binary typelib, no type info; Ruff still lints it fully, real proof is running it in GIMP.
