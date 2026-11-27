#!/usr/bin/env python3
"""Lifecycle Hook Handlers for agy cli (SessionStart, PreInvocation, Stop).

Designed for low latency (<50ms), zero noise, and progressive disclosure:
- SessionStart: Injects current task handoff + L0 memory map + git-matched hints.
- PreInvocation: On each NEW user input, searches L1 cards by prompt + git files,
  and injects only a compact list of matched card titles/IDs (never dumps raw history).
- Stop: Incrementally archives the raw transcript into L2 (.local/archive/) and indexes it.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from memory_core import ProjectMemoryStore, get_git_changed_files  # noqa: E402

MAX_HANDOFF_CHARS = 2400
MAX_INDEX_CHARS = 1800


def _resolve_root(payload: Dict[str, Any]) -> Path:
    # Prefer workspace root containing .agents/plugins/project-memory
    candidate = SCRIPT_DIR.parent.parent.parent.parent
    if (candidate / ".agents").is_dir():
        return candidate.resolve()
    ws = payload.get("workspacePaths") or []
    if ws:
        return Path(ws[0]).resolve()
    cwd = payload.get("cwd")
    if cwd:
        return Path(cwd).resolve()
    return Path.cwd().resolve()


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n... (truncated; use memory_handoff_get / memory_search for full content)"


def handle_session_start(store: ProjectMemoryStore, payload: Dict[str, Any]) -> Dict[str, Any]:
    store.ensure_initialized()
    handoff = store.get_handoff()
    changed_files = get_git_changed_files(store.project_root)

    # Check if handoff has real content (not just initial placeholder)
    has_active_handoff = "(Not set yet)" not in handoff

    # Find cards related to currently modified files
    git_hits: List[Dict[str, Any]] = []
    if changed_files:
        res = store.search(query="", files=changed_files, limit=4)
        git_hits = res.get("cards") or []

    # Recent cards from INDEX
    index_text = store.index_md_path.read_text(encoding="utf-8") if store.index_md_path.exists() else ""
    has_cards = "(No cards recorded yet)" not in index_text

    if not has_active_handoff and not has_cards:
        return {}

    parts = [
        "[Project Memory Active] Cross-session memory is enabled in `.project-memory/`.",
        "Use MCP tools `memory_search` / `memory_read` to load full details on demand, and "
        "`memory_record` / `memory_handoff_update` to save key decisions and handoff state.",
    ]

    if has_active_handoff:
        parts.append("\n### Current Handoff\n" + _truncate(handoff, MAX_HANDOFF_CHARS))

    if git_hits:
        lines = ["\n### Memories Linked to Currently Modified Files"]
        for c in git_hits:
            lines.append(f"- `[{c['type']}]` **{c['title']}** (`{c['id']}`): {c['summary']}")
        parts.append("\n".join(lines))
    elif has_cards:
        parts.append("\n### Recent Memory Index (L0)\n" + _truncate(index_text, MAX_INDEX_CHARS))

    # Reset per-session hook dedup state
    conv_id = str(payload.get("conversationId") or "default")
    state = store.load_state()
    state.setdefault("sessions", {})[conv_id] = {
        "last_input_hash": "",
        "shown_ids": [c["id"] for c in git_hits],
    }
    # Keep state file tiny (last 20 sessions)
    if len(state["sessions"]) > 20:
        for old_k in list(state["sessions"].keys())[:-20]:
            state["sessions"].pop(old_k, None)
    store.save_state(state)

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "\n".join(parts),
                }
            }
        ]
    }


def handle_pre_invocation(store: ProjectMemoryStore, payload: Dict[str, Any]) -> Dict[str, Any]:
    user_input = str(payload.get("lastUserInput") or "").strip()
    if len(user_input) < 4:
        return {}

    conv_id = str(payload.get("conversationId") or "default")
    input_hash = hashlib.sha1(user_input.encode("utf-8")).hexdigest()[:12]

    state = store.load_state()
    sess = state.setdefault("sessions", {}).setdefault(
        conv_id, {"last_input_hash": "", "shown_ids": []}
    )
    # Only run once per new user message (avoid repeating inside multi-tool loops)
    if sess.get("last_input_hash") == input_hash:
        return {}
    sess["last_input_hash"] = input_hash

    changed_files = get_git_changed_files(store.project_root)
    res = store.search(query=user_input, files=changed_files, include_archive=False, limit=5)
    cards = res.get("cards") or []

    # Filter to reasonably relevant hits and avoid repeating cards already injected
    shown = set(sess.get("shown_ids") or [])
    fresh = [c for c in cards if c["id"] not in shown and float(c.get("score", 0)) >= 1.5][:4]

    if not fresh:
        store.save_state(state)
        return {}

    sess["shown_ids"] = list(shown.union(c["id"] for c in fresh))[-30:]
    store.save_state(state)

    lines = [
        "[Project Memory Recall] Relevant project memories matched this prompt "
        "(call `memory_read(id=...)` if you need full details):"
    ]
    for c in fresh:
        fhint = f" | files: {', '.join(c['related_files'][:2])}" if c.get("related_files") else ""
        ahint = f" | assets: {', '.join(c['assets'][:2])}" if c.get("assets") else ""
        lines.append(f"- `[{c['type']}]` **{c['title']}** (`{c['id']}`): {c['summary']}{fhint}{ahint}")

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "\n".join(lines),
                }
            }
        ]
    }


def handle_stop(store: ProjectMemoryStore, payload: Dict[str, Any]) -> Dict[str, Any]:
    transcript = str(payload.get("transcriptPath") or "").strip()
    conv_id = str(payload.get("conversationId") or "").strip()
    if transcript and conv_id:
        try:
            store.archive_transcript(transcript, conv_id)
        except Exception:
            pass
    return {"decision": "allow"}


def main() -> None:
    event_arg = sys.argv[1] if len(sys.argv) > 1 else ""
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except Exception:
        payload = {}

    event = event_arg or str(payload.get("hookEventName") or "")
    store = ProjectMemoryStore(_resolve_root(payload))

    try:
        if event == "SessionStart":
            out = handle_session_start(store, payload)
        elif event == "PreInvocation":
            out = handle_pre_invocation(store, payload)
        elif event == "Stop":
            out = handle_stop(store, payload)
        else:
            out = {}
    except Exception:
        # Never break the agent loop if a hook encounters an unexpected error
        out = {"decision": "allow"} if event == "Stop" else {}

    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
