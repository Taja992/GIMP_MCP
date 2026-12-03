---
name: next-step
description: Run the next small build step of this project in the guided, explain-as-you-go style. Use when the owner says "next step", "let's continue", "what's next", or names a step to work on.
---

# Next step

Builds the project one small, understandable piece at a time. The owner is learning, so the explanation matters as much as the code.

## 1. Find the step
- Read **Current status** in `CLAUDE.md` and the next unchecked item in `docs/PLAN.md`. If the owner named a step, use that one instead.
- If the step is bigger than about one file or one idea, split it, and only do the first part now.
- Read the **whole** `docs/PLAN.md`, not just this item: list which later items this step touches (reuses, replaces, conflicts with). Don't build a throwaway version a later item will redo differently. If the step does something a later item planned, update PLAN.md in this step. Flag out-of-date or overlapping plan items to the owner.

## 2. Say the plan first, then wait
Before writing anything, tell the owner in a few lines:
- what this piece adds, and why it's needed now
- which files will change
- any real choice they need to make, with your recommendation

If there's a real choice, ask it with the **AskUserQuestion menu** in plain, everyday words (recommended option first). Never use a text list of lettered or numbered questions. **Wait for a go-ahead before building.**

## 3. Build it
- Follow the rules in `CLAUDE.md`, especially the GIMP 3 API rules and **Coding practices** (one job per module, settings only in `config.py`/`settings.py`, outside systems behind one door, exceptions not "value or error dict", no dead code, shared test fixtures and fakes). Check the **Code map** for where new code belongs. Verify any GIMP API you're not sure of instead of guessing.
- Write the test in the same step as the behavior, using the shared fixtures in `conftest.py` and the helper modules (mock bridge for server code).
- Keep it to what this piece needs. Don't add anything for "later".

## 4. Check it
Run the `check` skill. Fix anything it reports before moving on. If the step touches the bridge, give the owner the exact steps to try it in GIMP.

## 5. Explain what was built
In plain words, walk through each new or changed file:
- what each part does, and why it's built that way
- the design pattern used, if any, and what problem it solves
- how to run or try it (the exact command or GIMP menu path)

Link files as clickable paths. Keep it brief: a short list per file, not an essay.

## 6. Update the docs
- Update **Current status** in `CLAUDE.md` (and the **Code map** if a module was added or changed its job), and tick items in `docs/PLAN.md`.
- Update `docs/ARCHITECTURE.md` if the structure, wire protocol or settings changed.
- Add any decision to `docs/DECISIONS.md`.
- Update `docs/NOTES.md` (the owner's reference, sorted by feature, with a table of contents at the top):
  - Keep it simple: short plain feature names ("Talks to GIMP", "Takes a preview"), **3 to 8 bullets each**, max 20 words a bullet, saying how it works. No lists of file names, no history, no tiny details.
  - A new feature gets a new heading and a line in the table of contents. If a feature would pass 8 bullets, merge or drop some.
  - **Fix or remove any bullet this step made untrue**, and don't repeat a point that's already there.

## 7. Stop
Leave everything uncommitted (the owner reviews and commits). Suggest a commit message, and say what the next piece would be. Don't start it.
