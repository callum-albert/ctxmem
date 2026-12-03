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
from typing import Any, Dict, List, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from memory_core import MEMORY_DIR_NAME, ProjectMemoryStore, get_git_changed_files  # noqa: E402

MAX_HANDOFF_CHARS = 2400
MAX_INDEX_CHARS = 1800
MAX_PREFS_CHARS = 1200
MAX_CHECKPOINT_CHARS = 600
_LOCAL_AGENT_DIRS = {".agents", ".agent", "_agents", "_agent"}


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _is_project_local_plugin() -> bool:
    """Return True if this hook script lives inside <project>/.agents/plugins/project-memory/scripts/."""
    # scripts -> project-memory -> plugins -> .agents -> <project>
    try:
        plugins_dir = SCRIPT_DIR.parent.parent
        agent_dir = plugins_dir.parent
        return plugins_dir.name == "plugins" and agent_dir.name in _LOCAL_AGENT_DIRS
    except Exception:
        return False


def _resolve_root(payload: Dict[str, Any]) -> Tuple[Path, bool]:
    """Return (project_root, is_global_plugin)."""
    if _is_project_local_plugin():
        return SCRIPT_DIR.parent.parent.parent.parent.resolve(), False
    ws = payload.get("workspacePaths") or []
    if ws:
        return Path(ws[0]).resolve(), True
    cwd = payload.get("cwd")
    if cwd:
        return Path(cwd).resolve(), True
    return Path.cwd().resolve(), True


def _should_activate(project_root: Path, is_global: bool) -> bool:
    """Lazy-init guard for global plugin mode.

    - Project-local plugin (deployed via ctxmem-init): always active.
    - Global plugin: active if .project-memory/ already exists, or if project_root
      is a Git repository (has .git) and not the user's home/filesystem root.
    """
    if not is_global:
        return True
    if not project_root.is_dir():
        return False
    if (project_root / MEMORY_DIR_NAME).is_dir():
        return True
    # Avoid auto-creating .project-memory in home dir or filesystem root
    try:
        if project_root == Path.home().resolve() or project_root == project_root.parent:
            return False
    except Exception:
        pass
    return (project_root / ".git").exists()


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n... (truncated; use memory_handoff_get / memory_search for full content)"


def handle_session_start(store: ProjectMemoryStore, payload: Dict[str, Any]) -> Dict[str, Any]:
    had_db = store.db_path.exists()
    store.ensure_initialized()
    if not had_db and store.cards_dir.is_dir() and any(store.cards_dir.glob("*.md")):
        store.rebuild_from_markdown()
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

    # Standing user preferences / constraints (always injected unconditionally, before handoff)
    pref_cards = store.get_cards_by_type("preference", limit=12)

    # Zero-token auto-checkpoint from the previous session's L2 archive
    conv_id = str(payload.get("conversationId") or "default")
    ckpt = store.load_auto_checkpoint()
    ckpt_sid = str(ckpt.get("session_id") or "")
    has_checkpoint = bool(ckpt_sid and ckpt_sid != conv_id)

    if not has_active_handoff and not has_cards and not pref_cards and not has_checkpoint:
        return {}

    parts = [
        "[Project Memory Active] Cross-session memory is enabled in `.project-memory/`.",
        "Use MCP tools `memory_search` / `memory_read` to load full details on demand, and "
        "`memory_record` / `memory_handoff_update` to save key decisions, preferences, and handoff state.",
    ]

    if pref_cards:
        pref_lines = ["\n### Standing User Preferences & Constraints (MUST FOLLOW)"]
        pref_chars = 0
        for c in pref_cards:
            line = f"- **{c['title']}** (`{c['id']}`): {c['summary']}"
            if pref_chars + len(line) > MAX_PREFS_CHARS:
                pref_lines.append("- ... (more preferences exist; use `memory_search(type='preference')` to inspect)")
                break
            pref_lines.append(line)
            pref_chars += len(line)
        parts.append("\n".join(pref_lines))

    if has_active_handoff:
        parts.append("\n### Current Handoff\n" + _truncate(handoff, MAX_HANDOFF_CHARS))

    if has_checkpoint:
        ck_lines = [
            "\n### Latest Auto-Checkpoint (0-Token L2 Anchor)",
            f"- **Last Session**: `{ckpt_sid}` (lines 1-{ckpt.get('total_lines', '?')}, updated {ckpt.get('updated_at', '')})",
        ]
        if ckpt.get("last_user"):
            ck_lines.append(f"- **Last User**: {ckpt['last_user']}")
        if ckpt.get("last_assistant"):
            ck_lines.append(f"- **Last Assistant**: {ckpt['last_assistant']}")
        if ckpt.get("changed_files"):
            ck_lines.append(f"- **Modified Files**: {', '.join(ckpt['changed_files'][:5])}")
        ck_lines.append(
            "- *(Use `memory_read(archive_session=..., line_start=..., line_end=...)` if you need exact details from that session.)*"
        )
        parts.append("\n".join(ck_lines)[:MAX_CHECKPOINT_CHARS])

    if git_hits:
        lines = ["\n### Memories Linked to Currently Modified Files"]
        for c in git_hits:
            lines.append(f"- `[{c['type']}]` **{c['title']}** (`{c['id']}`): {c['summary']}")
        parts.append("\n".join(lines))
    elif has_cards:
        parts.append("\n### Recent Memory Index (L0)\n" + _truncate(index_text, MAX_INDEX_CHARS))

    # Reset per-session hook dedup state
    state = store.load_state()
    shown_seed = [c["id"] for c in git_hits] + [c["id"] for c in pref_cards]
    state.setdefault("sessions", {})[conv_id] = {
        "last_input_hash": "",
        "shown_ids": list(dict.fromkeys(shown_seed)),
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
        # Lightweight L2 archive fallback hint only when L1 cards didn't match
        l2_res = store.search(query=user_input, files=None, include_archive=True, limit=2)
        archive_hits = (l2_res.get("archive_hits") or [])[:2]
        store.save_state(state)
        if not archive_hits:
            return {}
        l2_lines = [
            "[Project Memory Recall] No L1 card matched, but L2 archive has hits "
            "(call `memory_read(archive_session=..., line_start=..., line_end=...)` if needed):"
        ]
        for ah in archive_hits:
            snip = str(ah.get("snippet") or "")[:140]
            l2_lines.append(
                f"- `{ah['session_id']}` line {ah['line_no']} ({ah['role']}): {snip}"
            )
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": "\n".join(l2_lines),
                    }
                }
            ]
        }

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
    _configure_stdio_utf8()
    event_arg = sys.argv[1] if len(sys.argv) > 1 else ""
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except Exception:
        payload = {}

    event = event_arg or str(payload.get("hookEventName") or "")
    project_root, is_global = _resolve_root(payload)

    if not _should_activate(project_root, is_global):
        out = {"decision": "allow"} if event == "Stop" else {}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        sys.stdout.flush()
        return

    store = ProjectMemoryStore(project_root)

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
