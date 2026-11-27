#!/usr/bin/env python3
"""Lightweight CLI for inspecting, searching, recording, and rebuilding project memory."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from memory_core import ProjectMemoryStore, VALID_CARD_TYPES, get_git_changed_files  # noqa: E402


def _default_root() -> Path:
    candidate = SCRIPT_DIR.parent.parent.parent.parent
    if (candidate / ".agents").is_dir():
        return candidate.resolve()
    return Path.cwd().resolve()


def main() -> None:
    parser = argparse.ArgumentParser(prog="projmem", description="Project Memory CLI")
    parser.add_argument("--root", default=None, help="Project root directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show project memory stats")
    sub.add_parser("handoff", help="Show current cross-session handoff sheet")
    sub.add_parser("rebuild", help="Rebuild SQLite FTS5 index from .project-memory/cards/*.md")

    p_search = sub.add_parser("search", help="Search project memory cards and archives")
    p_search.add_argument("query", nargs="?", default="", help="Search query")
    p_search.add_argument("--file", action="append", default=[], help="Related file path")
    p_search.add_argument("--type", default="", choices=("",) + VALID_CARD_TYPES)
    p_search.add_argument("--archive", action="store_true", help="Include raw L2 transcript archive")
    p_search.add_argument("--limit", type=int, default=8)
    p_search.add_argument("--json", action="store_true", help="Output JSON")

    p_read = sub.add_parser("read", help="Read full content of a memory card")
    p_read.add_argument("id", help="Card ID or prefix")

    p_rec = sub.add_parser("record", help="Manually record a memory card")
    p_rec.add_argument("--title", required=True)
    p_rec.add_argument("--type", default="decision", choices=VALID_CARD_TYPES)
    p_rec.add_argument("--summary", required=True)
    p_rec.add_argument("--details", default="")
    p_rec.add_argument("--file", action="append", default=[])
    p_rec.add_argument("--tag", action="append", default=[])
    p_rec.add_argument("--asset", action="append", default=[])

    args = parser.parse_args()
    root = Path(args.root).resolve() if args.root else _default_root()
    store = ProjectMemoryStore(root)
    store.ensure_initialized()

    if args.cmd == "status":
        print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    elif args.cmd == "handoff":
        print(store.get_handoff())
    elif args.cmd == "rebuild":
        n = store.rebuild_from_markdown()
        print(f"Rebuilt SQLite index from {n} markdown card(s).")
    elif args.cmd == "search":
        files = args.file or ([] if args.query else get_git_changed_files(root))
        res = store.search(
            query=args.query,
            files=files,
            card_type=args.type,
            include_archive=args.archive,
            limit=args.limit,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        cards = res.get("cards") or []
        if not cards:
            print("No matching memory cards found.")
        else:
            for c in cards:
                print(f"[{c['type']}] {c['title']} ({c['id']}) score={c['score']}")
                print(f"  {c['summary']}")
                if c.get("related_files"):
                    print(f"  files: {', '.join(c['related_files'])}")
                if c.get("assets"):
                    print(f"  assets: {', '.join(c['assets'])}")
        ahits = res.get("archive_hits") or []
        if ahits:
            print("\n--- Archive Hits (L2) ---")
            for a in ahits:
                print(f"{a['session_id']}:{a['line_no']} [{a['role']}] {a['snippet'][:140]}")
    elif args.cmd == "read":
        res = store.read_card(args.id)
        if not res:
            print(f"Card not found: {args.id}", file=sys.stderr)
            sys.exit(1)
        print(res["content"])
    elif args.cmd == "record":
        card = store.record_card(
            title=args.title,
            card_type=args.type,
            summary=args.summary,
            details=args.details,
            related_files=args.file,
            tags=args.tag,
            assets=args.asset,
        )
        print(f"Recorded: {card['id']} -> {card['file_path']}")


if __name__ == "__main__":
    main()
