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

from memory_core import ProjectMemoryStore, VALID_CARD_TYPES, get_git_changed_files  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "project-memory", "version": "1.0.0"}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "memory_handoff_get",
        "description": (
            "Get the current cross-session task handoff sheet (goal, progress, next steps, "
            "key decisions, open questions, related files/assets) and project memory stats."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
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
                "goal": {"type": "string", "description": "Current task/feature objective."},
                "status": {
                    "type": "string",
                    "enum": ["in_progress", "blocked", "ready_for_review", "done", "idle"],
                    "description": "Current status of the task.",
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
                "title": {"type": "string", "description": "Short descriptive title."},
                "type": {
                    "type": "string",
                    "enum": list(VALID_CARD_TYPES),
                    "description": "Card category: decision, bugfix, task, requirement, asset, or note.",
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
                "id": {"type": "string", "description": "Memory card ID (or unique prefix)."},
                "archive_session": {
                    "type": "string",
                    "description": "Archived conversation ID to inspect raw transcript lines.",
                },
                "line_start": {"type": "integer", "description": "Start line number for archive_session."},
                "line_end": {"type": "integer", "description": "End line number for archive_session."},
            },
        },
    },
]


def _resolve_project_root(cli_root: Optional[str]) -> Path:
    if cli_root:
        return Path(cli_root).resolve()
    env_root = os.environ.get("PROJECT_MEMORY_ROOT")
    if env_root:
        return Path(env_root).resolve()
    # If placed inside <project>/.agents/plugins/project-memory/scripts/mcp_server.py
    candidate = SCRIPT_DIR.parent.parent.parent.parent
    if (candidate / ".agents").is_dir():
        return candidate.resolve()
    return Path.cwd().resolve()


def _call_tool(store: ProjectMemoryStore, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "memory_handoff_get":
        return {
            "handoff": store.get_handoff(),
            "stats": store.stats(),
        }
    if name == "memory_handoff_update":
        content = store.update_handoff(
            goal=args.get("goal", ""),
            status=args.get("status", "in_progress"),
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
        if args.get("archive_session"):
            res = store.read_archive_lines(
                session_id=str(args["archive_session"]),
                line_start=int(args.get("line_start", 1) or 1),
                line_end=int(args.get("line_end", 20) or 20),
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


def handle_message(store: ProjectMemoryStore, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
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
            payload = _call_tool(store, tool_name, tool_args)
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
    parser = argparse.ArgumentParser(description="Project Memory MCP Server")
    parser.add_argument("--project-root", default=None)
    args = parser.parse_args()

    store = ProjectMemoryStore(_resolve_project_root(args.project_root))
    store.ensure_initialized()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        resp = handle_message(store, msg)
        if resp is not None:
            _send(resp)


if __name__ == "__main__":
    main()
