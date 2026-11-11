---
name: explain
description: Walk through existing code in plain words so the owner understands how it works. Use when the owner asks "how does X work", "explain this file", "walk me through", or selects code and asks about it.
---

# Explain

Helps the owner understand code that already exists. Explaining only: don't change anything unless asked.

## How to explain
1. **Start with the big picture.** In one or two sentences: what this code is for, and where it sits in the project (MCP server, bridge plug-in, or the wire between them; what calls it, what it calls).
2. **Then go piece by piece,** top to bottom, in plain words. Quote short snippets only when that helps.
3. **Name the patterns.** If a design pattern or Python feature is used (a decorator, a context manager, a handler registry, async, GLib main-loop callbacks), say what it is and what problem it solves here.
4. **Explain jargon** the first time it appears (MCP, PDB, GEGL, drawable, undo group…).
5. **Show how to try it:** a command to run, a test to read, or a GIMP menu item to click.

## Keep it right-sized
- Pitch it for someone mid-level in Python.
- Keep it short: lists over paragraphs. Offer to go deeper on any part instead of covering everything at once.
- If you spot a code smell or bug while explaining, mention it at the end as a suggestion. Don't fix it unasked.
