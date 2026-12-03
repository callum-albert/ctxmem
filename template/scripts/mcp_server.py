#!/usr/bin/env python3
"""Zero-dependency MCP Server (JSON-RPC 2.0 over stdio) for Project Memory.

Compatible with agy cli (via plugin mcp_config.json) and codex cli (via MCP config).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from memory_core import MEMORY_DIR_NAME, ProjectMemoryStore, VALID_CARD_TYPES, get_git_changed_files  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "project-memory", "version": "1.1.0"}

_PROJECT_ROOT_PROP: Dict[str, Any] = {
    "type": "string",
    "description": (
        "Absolute path to the current project workspace root. "
        "Pass this in global plugin mode (especially in AGY Desktop with multiple projects); "
        "optional in project-local mode."
    ),
}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "memory_handoff_get",
        "description": (
            "Get the current cross-session task handoff sheet (goal, progress, next steps, "
            "key decisions, open questions, related files/assets) and project memory stats."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": _PROJECT_ROOT_PROP,
            },
        },
    },
    {
        "name": "memory_handoff_update",
        "description": (
            "Update the cross-session task handoff sheet (.project-memory/handoff.md) so the next "
            "session can resume seamlessly without losing context or decisions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": _PROJECT_ROOT_PROP,
                "goal": {"type": "string", "description": "Current task/feature objective."},
                "status": {
                    "type": "string",
                    "enum": ["in_progress", "blocked", "ready_for_review", "done", "idle"],
                    "description": "Current status of the task.",
                },
                "constraints": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Hard working constraints or user interaction preferences that must be followed across sessions (placed above next_steps).",
                },
                "completed": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "What has been finished so far.",
                },
                "next_steps": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Concrete next actions for the next session.",
                },
                "key_decisions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Important architectural/product decisions and why.",
                },
                "open_questions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Unresolved blockers or questions.",
                },
                "related_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Key source code files touched or relevant.",
                },
                "assets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Paths/URLs to relevant images, mockups, or docs.",
                },
                "notes": {"type": "string", "description": "Optional extra notes."},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "memory_record",
        "description": (
            "Record a durable project memory card (architecture decision, bugfix pitfall, "
            "requirement change, milestone, or image/doc asset reference) into .project-memory/cards/ "
            "and index it for future sessions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": _PROJECT_ROOT_PROP,
                "title": {"type": "string", "description": "Short descriptive title."},
                "type": {
                    "type": "string",
                    "enum": list(VALID_CARD_TYPES),
                    "description": "Card category: decision, bugfix, task, requirement, asset, note, or preference (standing user interaction preferences/constraints always injected at SessionStart).",
                },
                "summary": {
                    "type": "string",
                    "description": "1-2 sentence concise conclusion (shown in search results).",
                },
                "details": {
                    "type": "string",
                    "description": "Full details, rationale, tradeoffs, or description of image/doc.",
                },
                "related_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Project-relative file or directory paths linked to this memory.",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Keywords/tags for search.",
                },
                "assets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Local paths or URLs of related images, specs, or documents.",
                },
            },
            "required": ["title", "summary"],
        },
    },
    {
        "name": "memory_search",
        "description": (
            "Search project memory cards (and optionally raw conversation archives) by keywords, "
            "file paths, or card type. Returns compact summaries first to save tokens; use "
            "memory_read to load full details of specific items."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": _PROJECT_ROOT_PROP,
                "query": {"type": "string", "description": "Search keywords (Chinese or English/code)."},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Related file paths to boost matching memories (defaults to git changed files if omitted and query is empty).",
                },
                "type": {
                    "type": "string",
                    "enum": list(VALID_CARD_TYPES),
                    "description": "Optional filter by card type.",
                },
                "include_archive": {
                    "type": "boolean",
                    "description": "Also search raw archived transcripts (L2). Default false.",
                },
                "limit": {"type": "integer", "description": "Max results (default 6, max 20)."},
            },
        },
    },
    {
        "name": "memory_read",
        "description": (
            "Read the full Markdown content of a specific memory card by id, OR read specific "
            "lines from a raw archived transcript session."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": _PROJECT_ROOT_PROP,
                "id": {"type": "string", "description": "Memory card ID (or unique prefix)."},
                "archive_session": {
                    "type": "string",
                    "description": "Archived conversation ID to inspect raw transcript lines.",
                },
                "line_start": {"type": "integer", "description": "Start line number for archive_session."},
                "line_end": {"type": "integer", "description": "End line number for archive_session."},
                "max_chars": {
                    "type": "integer",
                    "description": "Max characters per entry for archive_session (default 1200, max 8000).",
                },
            },
        },
    },
]


_LOCAL_AGENT_DIRS = {".agents", ".agent", "_agents", "_agent"}


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _is_project_local_plugin() -> bool:
    try:
        plugins_dir = SCRIPT_DIR.parent.parent
        agent_dir = plugins_dir.parent
        return plugins_dir.name == "plugins" and agent_dir.name in _LOCAL_AGENT_DIRS
    except Exception:
        return False


def _resolve_default_root(cli_root: Optional[str], global_mode: bool) -> Optional[Path]:
    if cli_root:
        return Path(cli_root).expanduser().resolve()
    env_root = os.environ.get("PROJECT_MEMORY_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    if _is_project_local_plugin():
        return SCRIPT_DIR.parent.parent.parent.parent.resolve()
    if global_mode:
        return None
    return Path.cwd().resolve()


class StoreManager:
    """Caches ProjectMemoryStore instances per workspace root (supports multi-project global mode)."""

    def __init__(self, default_root: Optional[Path], global_mode: bool) -> None:
        self.default_root = default_root
        self.global_mode = global_mode
        self._cache: Dict[Path, ProjectMemoryStore] = {}
        self._plugin_dir = SCRIPT_DIR.parent.resolve()

    def resolve_root(self, tool_args: Dict[str, Any]) -> Path:
        arg_root = str(tool_args.get("project_root") or "").strip()
        if arg_root:
            return Path(arg_root).expanduser().resolve()
        if self.default_root is not None:
            return self.default_root
        cwd = Path.cwd().resolve()
        # Avoid accidentally treating the global plugin directory itself as a project root
        if cwd == self._plugin_dir or self._plugin_dir in cwd.parents:
            raise ValueError(
                "Running in global plugin mode: please pass 'project_root' "
                "(the absolute path of the active workspace directory)."
            )
        return cwd

    def get_store(self, root: Path, create_if_missing: bool) -> Optional[ProjectMemoryStore]:
        mem_dir = root / MEMORY_DIR_NAME
        if not create_if_missing and not mem_dir.is_dir():
            return None
        store = self._cache.get(root)
        if store is None:
            store = ProjectMemoryStore(root)
            self._cache[root] = store
        if create_if_missing or mem_dir.is_dir():
            had_db = store.db_path.exists()
            store.ensure_initialized()
            if not had_db and store.cards_dir.is_dir() and any(store.cards_dir.glob("*.md")):
                store.rebuild_from_markdown()
        return store


def _call_tool(manager: StoreManager, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    root = manager.resolve_root(args)

    if name == "memory_handoff_get":
        store = manager.get_store(root, create_if_missing=False)
        if store is None:
            return {
                "handoff": "(Not initialized yet in this directory)",
                "stats": {"cards": 0, "archived_sessions": 0, "initialized": False},
            }
        return {
            "handoff": store.get_handoff(),
            "stats": store.stats(),
        }
    if name == "memory_handoff_update":
        store = manager.get_store(root, create_if_missing=True)
        assert store is not None
        content = store.update_handoff(
            goal=args.get("goal", ""),
            status=args.get("status", "in_progress"),
            constraints=args.get("constraints"),
            completed=args.get("completed"),
            next_steps=args.get("next_steps"),
            key_decisions=args.get("key_decisions"),
            open_questions=args.get("open_questions"),
            related_files=args.get("related_files"),
            assets=args.get("assets"),
            notes=args.get("notes", ""),
        )
        return {"ok": True, "path": ".project-memory/handoff.md", "handoff": content}
    if name == "memory_record":
        store = manager.get_store(root, create_if_missing=True)
        assert store is not None
        card = store.record_card(
            title=args.get("title", "Untitled"),
            card_type=args.get("type", "decision"),
            summary=args.get("summary", ""),
            details=args.get("details", ""),
            related_files=args.get("related_files"),
            tags=args.get("tags"),
            assets=args.get("assets"),
        )
        return {
            "ok": True,
            "id": card["id"],
            "file_path": card["file_path"],
            "title": card["title"],
        }
    if name == "memory_search":
        store = manager.get_store(root, create_if_missing=False)
        if store is None:
            return {"cards": [], "archive": []}
        files = args.get("files")
        query = args.get("query", "")
        if not files and not query:
            files = get_git_changed_files(store.project_root)
        return store.search(
            query=query,
            files=files,
            card_type=args.get("type", ""),
            include_archive=bool(args.get("include_archive", False)),
            limit=int(args.get("limit", 6) or 6),
        )
    if name == "memory_read":
        store = manager.get_store(root, create_if_missing=False)
        if store is None:
            return {"error": "Project memory is not initialized yet in this directory"}
        if args.get("archive_session"):
            res = store.read_archive_lines(
                session_id=str(args["archive_session"]),
                line_start=int(args.get("line_start", 1) or 1),
                line_end=int(args.get("line_end", 20) or 20),
                max_chars=int(args.get("max_chars", 1200) or 1200),
            )
            return res or {"error": "Archived session not found"}
        if args.get("id"):
            res = store.read_card(str(args["id"]))
            return res or {"error": f"Card not found: {args['id']}"}
        return {"error": "Provide either 'id' or 'archive_session'"}
    raise ValueError(f"Unknown tool: {name}")


def _send(msg: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_message(manager: StoreManager, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            payload = _call_tool(manager, tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, ensure_ascii=False, indent=2),
                        }
                    ]
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                },
            }
    if req_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    return None


def main() -> None:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(description="Project Memory MCP Server")
    parser.add_argument("--project-root", default=None)
    parser.add_argument(
        "--global-mode",
        action="store_true",
        help="Serve multiple workspaces dynamically via each tool's project_root argument",
    )
    args = parser.parse_args()

    default_root = _resolve_default_root(args.project_root, args.global_mode)
    manager = StoreManager(default_root=default_root, global_mode=args.global_mode)
    if default_root is not None and not args.global_mode:
        manager.get_store(default_root, create_if_missing=True)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        resp = handle_message(manager, msg)
        if resp is not None:
            _send(resp)


if __name__ == "__main__":
    main()
