# Project Memory Workflow Rules

This workspace has a local cross-session **Project Memory** system (`.project-memory/`) exposed via MCP tools (`memory_handoff_get`, `memory_handoff_update`, `memory_record`, `memory_search`, `memory_read`). Always pass the active workspace root path as `project_root` when calling these tools.

## Core Habits (Keep Context Lean & Never Lose Decisions)

1. **Progressive Recall (Do NOT dump history)**:
   - When `[Project Memory Recall]` lists candidate card IDs, only call `memory_read(id=...)` for cards actually relevant to the current task.
   - Before making architectural changes or touching a complex module with prior history, call `memory_search(query=..., files=[...])` to check past decisions and pitfalls.
   - If you need exact wording from an older conversation that wasn't summarized in a card, call `memory_search(query=..., include_archive=True)` and then `memory_read(archive_session=..., line_start=..., line_end=...)`.

2. **Record Durable Decisions, Preferences & Assets as You Go**:
   - Call `memory_record(...)` whenever you:
     - Receive a standing user preference, workflow pace, output style, or behavioral constraint (`type="preference"`) — write an actionable rule in `summary` so it is always injected on `SessionStart` regardless of prompt keywords.
     - Finalize an important architecture/API/schema decision (`type="decision"`) — always capture **why**, not just what.
     - Solve a non-obvious bug or environment pitfall (`type="bugfix"`).
     - Receive or reference important images, UI mockups, PDFs, or spec docs (`type="asset"`) — write a clear text summary + file path in `assets` so future sessions can find and inspect them.
   - Always fill `related_files` with project-relative paths so git-aware recall can automatically surface the card later.

3. **Cross-Session Handoff (Prevent Context Bloat)**:
   - At the end of a multi-step task, before wrapping up, or when the user asks to hand off / checkpoint, call `memory_handoff_update(...)` with the current goal, `constraints` (any active user preferences/rules that `next_steps` must obey), concise completed items, concrete next steps, key decisions, open questions, and related files/assets.
   - Keep `completed` concise (offload detailed historical milestones into cards) so `handoff.md` stays compact and never gets truncated.
   - Every turn's raw transcript is already archived in L2 with a 0-token `Latest Auto-Checkpoint` anchor in L0, so the user can start a fresh session at any time without returning to a stale/long session just to update `handoff.md`.
