#!/usr/bin/env python3
"""Project Memory Core Engine (Zero external dependencies, Python 3.9+).

Manages:
- L0: INDEX.md (auto-generated lightweight map of project memory)
- L0/Active: handoff.md (cross-session task handoff sheet)
- L1: cards/*.md (human-readable Markdown cards with YAML frontmatter, Git-friendly)
- L1 Index: .local/index.db (SQLite FTS5 index with CJK + code tokenizer, rebuildable)
- L2: .local/archive/*.jsonl (incremental raw transcript archive, searchable by line)
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MEMORY_DIR_NAME = ".project-memory"
LOCAL_DIR_NAME = ".local"
CARDS_DIR_NAME = "cards"
ASSETS_DIR_NAME = "assets"
ARCHIVE_DIR_NAME = "archive"
HANDOFF_FILE = "handoff.md"
INDEX_FILE = "INDEX.md"
DB_FILE = "index.db"
STATE_FILE = "state.json"
AUTO_CHECKPOINT_FILE = "auto_checkpoint.json"

VALID_CARD_TYPES = ("decision", "bugfix", "task", "requirement", "asset", "note", "preference")

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[A-Za-z0-9_./:-]+")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def local_now_str() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def tokenize_for_fts(text: str) -> str:
    """Mixed CJK + English/Code tokenizer for SQLite FTS5 without external deps.

    - Splits camelCase and snake_case/path segments so code identifiers match easily.
    - Generates 2-grams (and 1-grams for short runs) for CJK text so Chinese queries match.
    """
    if not text:
        return ""
    tokens: List[str] = []

    # 1. English / code / path tokens
    for raw in _WORD_RE.findall(text):
        low = raw.lower()
        tokens.append(low)
        # Split path/separator parts
        parts = re.split(r"[/._:-]+", raw)
        for p in parts:
            if not p:
                continue
            pl = p.lower()
            if pl != low:
                tokens.append(pl)
            # Split camelCase
            camel_parts = _CAMEL_RE.split(p)
            if len(camel_parts) > 1:
                for cp in camel_parts:
                    if cp:
                        tokens.append(cp.lower())

    # 2. CJK bigrams + unigrams for short segments
    for seg in _CJK_RE.findall(text):
        n = len(seg)
        if n == 1:
            tokens.append(seg)
        else:
            for i in range(n - 1):
                tokens.append(seg[i : i + 2])
            if n <= 4:
                for ch in seg:
                    tokens.append(ch)

    return " ".join(tokens)


def build_fts_query(query: str) -> str:
    """Convert a natural language / code query into a safe FTS5 MATCH expression."""
    raw_tokens = tokenize_for_fts(query).split()
    # Deduplicate while preserving order, cap to 16 terms
    seen = set()
    uniq: List[str] = []
    for t in raw_tokens:
        clean = t.replace('"', "").strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        uniq.append(clean)
        if len(uniq) >= 16:
            break
    if not uniq:
        return ""
    # Use OR so partial matches rank by BM25 instead of returning 0 results
    return " OR ".join(f'"{t}"' for t in uniq)


def slugify(text: str, max_len: int = 36) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "-", text.strip()).strip("-")
    if not cleaned:
        return "card"
    return cleaned[:max_len].strip("-") or "card"


def _yaml_escape(val: str) -> str:
    s = str(val).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{s}"'


def _parse_frontmatter(md_text: str) -> Tuple[Dict[str, Any], str]:
    """Minimal YAML-subset frontmatter parser for memory cards."""
    if not md_text.startswith("---\n"):
        return {}, md_text
    end = md_text.find("\n---\n", 4)
    if end == -1:
        return {}, md_text
    fm_block = md_text[4:end]
    body = md_text[end + 5 :].lstrip("\n")
    meta: Dict[str, Any] = {}
    current_list_key: Optional[str] = None
    for line in fm_block.splitlines():
        if not line.strip():
            continue
        if line.startswith("  - ") and current_list_key:
            item = line[4:].strip()
            if len(item) >= 2 and item[0] == '"' and item[-1] == '"':
                item = item[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            meta.setdefault(current_list_key, []).append(item)
            continue
        current_list_key = None
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if v == "" or v == "[]":
                meta[k] = []
                if v == "":
                    current_list_key = k
            else:
                if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                    v = v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                meta[k] = v
    return meta, body


def _render_card_md(card: Dict[str, Any]) -> str:
    lines = ["---"]
    for key in ("id", "title", "type", "created_at", "updated_at", "summary", "raw_ref"):
        val = card.get(key, "")
        if val:
            lines.append(f"{key}: {_yaml_escape(str(val))}")
    for list_key in ("related_files", "tags", "assets"):
        vals = card.get(list_key) or []
        if vals:
            lines.append(f"{list_key}:")
            for item in vals:
                lines.append(f"  - {_yaml_escape(str(item))}")
        else:
            lines.append(f"{list_key}: []")
    lines.append("---")
    lines.append("")
    lines.append(f"# {card.get('title', card.get('id', 'Untitled'))}")
    lines.append("")
    if card.get("summary"):
        lines.append(f"> {card['summary']}")
        lines.append("")
    details = (card.get("details") or "").strip()
    if details:
        lines.append(details)
        lines.append("")
    return "\n".join(lines)


def get_git_changed_files(project_root: Path) -> List[str]:
    """Return relative paths of currently modified/untracked files in git."""
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        if res.returncode != 0:
            return []
        files: List[str] = []
        for line in res.stdout.splitlines():
            if len(line) < 4:
                continue
            path = line[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1].strip()
            if path and not path.startswith(MEMORY_DIR_NAME):
                files.append(path)
        return files[:30]
    except Exception:
        return []


class ProjectMemoryStore:
    def __init__(self, project_root: Path):
        self.project_root = Path(project_root).resolve()
        self.memory_dir = self.project_root / MEMORY_DIR_NAME
        self.cards_dir = self.memory_dir / CARDS_DIR_NAME
        self.assets_dir = self.memory_dir / ASSETS_DIR_NAME
        self.local_dir = self.memory_dir / LOCAL_DIR_NAME
        self.archive_dir = self.local_dir / ARCHIVE_DIR_NAME
        self.handoff_path = self.memory_dir / HANDOFF_FILE
        self.index_md_path = self.memory_dir / INDEX_FILE
        self.db_path = self.local_dir / DB_FILE
        self.state_path = self.local_dir / STATE_FILE
        self.checkpoint_path = self.local_dir / AUTO_CHECKPOINT_FILE

    def ensure_initialized(self) -> None:
        self.cards_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.archive_dir.mkdir(parents=True, exist_ok=True)

        gitignore = self.memory_dir / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text(
                "# Local SQLite index and raw transcript archive (auto-rebuilt / private)\n"
                ".local/\n",
                encoding="utf-8",
            )

        if not self.handoff_path.exists():
            self.handoff_path.write_text(
                "# Current Task Handoff\n\n"
                f"- **Updated**: {local_now_str()}\n"
                "- **Status**: idle\n"
                "- **Goal**: (Not set yet)\n\n"
                "## Completed\n- (None)\n\n"
                "## Next Steps\n- (None)\n\n"
                "## Key Decisions\n- (None)\n\n"
                "## Related Files & Assets\n- (None)\n",
                encoding="utf-8",
            )

        self._init_db()
        if not self.index_md_path.exists():
            self.rebuild_index_md()

    def _connect(self) -> sqlite3.Connection:
        self.local_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cards (
                    id TEXT PRIMARY KEY,
                    file_path TEXT NOT NULL,
                    title TEXT NOT NULL,
                    type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details TEXT NOT NULL,
                    related_files TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    assets TEXT NOT NULL,
                    raw_ref TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts USING fts5(
                    id UNINDEXED,
                    search_tokens
                );

                CREATE TABLE IF NOT EXISTS archive_entries (
                    session_id TEXT NOT NULL,
                    line_no INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    snippet TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    PRIMARY KEY (session_id, line_no)
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS archive_fts USING fts5(
                    session_id UNINDEXED,
                    line_no UNINDEXED,
                    search_tokens
                );
                """
            )

    def _index_card_row(self, conn: sqlite3.Connection, card: Dict[str, Any], rel_path: str) -> None:
        related_files = card.get("related_files") or []
        tags = card.get("tags") or []
        assets = card.get("assets") or []

        conn.execute(
            """
            INSERT OR REPLACE INTO cards
            (id, file_path, title, type, summary, details, related_files, tags, assets, raw_ref, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                card["id"],
                rel_path,
                card.get("title", ""),
                card.get("type", "note"),
                card.get("summary", ""),
                card.get("details", ""),
                json.dumps(related_files, ensure_ascii=False),
                json.dumps(tags, ensure_ascii=False),
                json.dumps(assets, ensure_ascii=False),
                card.get("raw_ref", ""),
                card.get("created_at", ""),
                card.get("updated_at", ""),
            ),
        )
        conn.execute("DELETE FROM cards_fts WHERE id = ?", (card["id"],))
        blob = "\n".join(
            [
                card.get("title", ""),
                card.get("title", ""),  # boost title
                card.get("summary", ""),
                card.get("details", ""),
                " ".join(related_files),
                " ".join(tags),
                " ".join(assets),
                card.get("type", ""),
            ]
        )
        conn.execute(
            "INSERT INTO cards_fts (id, search_tokens) VALUES (?, ?)",
            (card["id"], tokenize_for_fts(blob)),
        )

    def rebuild_from_markdown(self) -> int:
        """Rebuild SQLite cards index completely from cards/*.md (safe after git pull)."""
        self.ensure_initialized()
        count = 0
        with self._connect() as conn:
            conn.execute("DELETE FROM cards")
            conn.execute("DELETE FROM cards_fts")
            for md_file in sorted(self.cards_dir.glob("*.md")):
                text = md_file.read_text(encoding="utf-8")
                meta, body = _parse_frontmatter(text)
                card_id = meta.get("id") or md_file.stem
                card = {
                    "id": card_id,
                    "title": meta.get("title") or card_id,
                    "type": meta.get("type") or "note",
                    "summary": meta.get("summary") or "",
                    "details": body.strip(),
                    "related_files": meta.get("related_files") or [],
                    "tags": meta.get("tags") or [],
                    "assets": meta.get("assets") or [],
                    "raw_ref": meta.get("raw_ref") or "",
                    "created_at": meta.get("created_at") or "",
                    "updated_at": meta.get("updated_at") or meta.get("created_at") or "",
                }
                rel_path = str(md_file.relative_to(self.project_root))
                self._index_card_row(conn, card, rel_path)
                count += 1
        self.rebuild_index_md()
        return count

    def record_card(
        self,
        title: str,
        card_type: str = "decision",
        summary: str = "",
        details: str = "",
        related_files: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        assets: Optional[List[str]] = None,
        raw_ref: str = "",
        card_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self.ensure_initialized()
        ctype = card_type if card_type in VALID_CARD_TYPES else "note"
        now = utc_now_iso()
        if not card_id:
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            short_hash = hashlib.sha1(f"{stamp}:{title}".encode("utf-8")).hexdigest()[:4]
            card_id = f"{stamp}-{short_hash}-{slugify(title, 28)}"

        card = {
            "id": card_id,
            "title": title.strip(),
            "type": ctype,
            "summary": (summary or title).strip(),
            "details": (details or "").strip(),
            "related_files": [f.strip() for f in (related_files or []) if f and f.strip()],
            "tags": [t.strip() for t in (tags or []) if t and t.strip()],
            "assets": [a.strip() for a in (assets or []) if a and a.strip()],
            "raw_ref": (raw_ref or "").strip(),
            "created_at": now,
            "updated_at": now,
        }

        md_path = self.cards_dir / f"{card_id}.md"
        md_path.write_text(_render_card_md(card), encoding="utf-8")
        rel_path = str(md_path.relative_to(self.project_root))

        with self._connect() as conn:
            self._index_card_row(conn, card, rel_path)

        self.rebuild_index_md()
        card["file_path"] = rel_path
        return card

    def update_handoff(
        self,
        goal: str,
        status: str = "in_progress",
        constraints: Optional[List[str]] = None,
        completed: Optional[List[str]] = None,
        next_steps: Optional[List[str]] = None,
        key_decisions: Optional[List[str]] = None,
        open_questions: Optional[List[str]] = None,
        related_files: Optional[List[str]] = None,
        assets: Optional[List[str]] = None,
        notes: str = "",
    ) -> str:
        self.ensure_initialized()

        def _bullets(items: Optional[List[str]]) -> str:
            clean = [i.strip() for i in (items or []) if i and i.strip()]
            return "\n".join(f"- {i}" for i in clean) if clean else "- (None)"

        sections = [
            "# Current Task Handoff",
            "",
            f"- **Updated**: {local_now_str()}",
            f"- **Status**: {status}",
            f"- **Goal**: {goal.strip()}",
        ]
        if constraints and any(c and c.strip() for c in constraints):
            sections.extend(["", "## Working Constraints & Preferences", _bullets(constraints)])

        sections.extend(
            [
                "",
                "## Completed",
                _bullets(completed),
                "",
                "## Next Steps",
                _bullets(next_steps),
                "",
                "## Key Decisions",
                _bullets(key_decisions),
                "",
                "## Open Questions / Blockers",
                _bullets(open_questions),
                "",
                "## Related Files",
                _bullets(related_files),
                "",
                "## Related Assets (Images / Docs)",
                _bullets(assets),
            ]
        )
        if notes and notes.strip():
            sections.extend(["", "## Extra Notes", notes.strip()])
        sections.append("")

        content = "\n".join(sections)
        self.handoff_path.write_text(content, encoding="utf-8")
        self.rebuild_index_md()
        return content

    def get_handoff(self) -> str:
        self.ensure_initialized()
        return self.handoff_path.read_text(encoding="utf-8")

    def get_cards_by_type(self, card_type: str, limit: int = 12) -> List[Dict[str, Any]]:
        """Return cards of a specific type ordered by most recently updated."""
        self.ensure_initialized()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, file_path, title, type, summary, details, related_files, tags, assets, updated_at
                FROM cards
                WHERE type = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (card_type, max(1, min(limit, 50))),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "file_path": r["file_path"],
                "title": r["title"],
                "type": r["type"],
                "summary": r["summary"],
                "details": r["details"],
                "related_files": json.loads(r["related_files"] or "[]"),
                "tags": json.loads(r["tags"] or "[]"),
                "assets": json.loads(r["assets"] or "[]"),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def rebuild_index_md(self) -> str:
        """Generate compact L0 INDEX.md (map of content)."""
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, title, type, summary, related_files, assets, updated_at
                FROM cards
                ORDER BY updated_at DESC
                LIMIT 40
                """
            ).fetchall()

        lines = [
            "# Project Memory Index (L0)",
            "",
            f"> Auto-generated at {local_now_str()} | Total indexed cards shown: {len(rows)}",
            "",
            "## Active Handoff",
            f"- See `{MEMORY_DIR_NAME}/{HANDOFF_FILE}` for current cross-session task state.",
            "",
            "## Recent Memory Cards",
        ]
        if not rows:
            lines.append("- (No cards recorded yet)")
        else:
            for r in rows:
                files = json.loads(r["related_files"] or "[]")
                file_hint = f" | files: {', '.join(files[:3])}" if files else ""
                lines.append(
                    f"- `[{r['type']}]` **{r['title']}** (`{r['id']}`): {r['summary']}{file_hint}"
                )
        lines.append("")
        content = "\n".join(lines)
        self.index_md_path.write_text(content, encoding="utf-8")
        return content

    def search(
        self,
        query: str = "",
        files: Optional[List[str]] = None,
        card_type: str = "",
        include_archive: bool = False,
        limit: int = 8,
    ) -> Dict[str, Any]:
        """Hybrid search across L1 cards (FTS5 + file path boost + recency) and optional L2 archive."""
        self.ensure_initialized()
        limit = max(1, min(int(limit or 8), 20))
        files = [f.strip() for f in (files or []) if f and f.strip()]

        # Ensure DB is populated if cards exist on disk (e.g., right after git clone/pull)
        with self._connect() as conn:
            db_count = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
        if db_count == 0 and any(self.cards_dir.glob("*.md")):
            self.rebuild_from_markdown()

        scores: Dict[str, float] = {}
        matched_rows: Dict[str, sqlite3.Row] = {}

        with self._connect() as conn:
            # 1. FTS5 search on query
            fts_q = build_fts_query(query)
            if fts_q:
                try:
                    fts_rows = conn.execute(
                        """
                        SELECT c.*, bm25(cards_fts) AS rank
                        FROM cards_fts f
                        JOIN cards c ON c.id = f.id
                        WHERE cards_fts MATCH ?
                        ORDER BY rank
                        LIMIT 30
                        """,
                        (fts_q,),
                    ).fetchall()
                    for r in fts_rows:
                        if card_type and r["type"] != card_type:
                            continue
                        # bm25 in SQLite is negative (more negative = better)
                        scores[r["id"]] = scores.get(r["id"], 0.0) + max(0.5, 10.0 - float(r["rank"]))
                        matched_rows[r["id"]] = r
                except sqlite3.OperationalError:
                    pass

            # 2. File path match boost (huge signal in software dev)
            if files:
                all_rows = conn.execute("SELECT * FROM cards ORDER BY updated_at DESC LIMIT 200").fetchall()
                for r in all_rows:
                    if card_type and r["type"] != card_type:
                        continue
                    cfiles = json.loads(r["related_files"] or "[]")
                    if not cfiles:
                        continue
                    hit = 0.0
                    for target in files:
                        t_low = target.lower()
                        t_base = os.path.basename(t_low)
                        t_dir = os.path.dirname(t_low)
                        for cf in cfiles:
                            cf_low = cf.lower()
                            if cf_low == t_low:
                                hit += 12.0
                            elif t_base and t_base == os.path.basename(cf_low):
                                hit += 6.0
                            elif t_dir and (cf_low.startswith(t_dir) or t_dir.startswith(cf_low)):
                                hit += 3.5
                    if hit > 0:
                        scores[r["id"]] = scores.get(r["id"], 0.0) + hit
                        matched_rows[r["id"]] = r

            # 3. Fallback: if no query and no files, return recent cards
            if not query and not files:
                sql = "SELECT * FROM cards"
                params: List[Any] = []
                if card_type:
                    sql += " WHERE type = ?"
                    params.append(card_type)
                sql += " ORDER BY updated_at DESC LIMIT ?"
                params.append(limit)
                for idx, r in enumerate(conn.execute(sql, params).fetchall()):
                    scores[r["id"]] = 10.0 - idx * 0.1
                    matched_rows[r["id"]] = r

            # Sort cards by score desc, then updated_at desc
            ranked_ids = sorted(
                matched_rows.keys(),
                key=lambda cid: (scores.get(cid, 0.0), matched_rows[cid]["updated_at"]),
                reverse=True,
            )[:limit]

            card_results = []
            for cid in ranked_ids:
                r = matched_rows[cid]
                card_results.append(
                    {
                        "id": r["id"],
                        "title": r["title"],
                        "type": r["type"],
                        "summary": r["summary"],
                        "related_files": json.loads(r["related_files"] or "[]"),
                        "tags": json.loads(r["tags"] or "[]"),
                        "assets": json.loads(r["assets"] or "[]"),
                        "updated_at": r["updated_at"],
                        "score": round(scores.get(cid, 0.0), 2),
                    }
                )

            archive_results = []
            if include_archive and fts_q:
                try:
                    arows = conn.execute(
                        """
                        SELECT a.session_id, a.line_no, a.role, a.snippet, a.timestamp
                        FROM archive_fts f
                        JOIN archive_entries a
                          ON a.session_id = f.session_id AND a.line_no = f.line_no
                        WHERE archive_fts MATCH ?
                        ORDER BY bm25(archive_fts)
                        LIMIT ?
                        """,
                        (fts_q, min(limit, 6)),
                    ).fetchall()
                    for ar in arows:
                        archive_results.append(
                            {
                                "session_id": ar["session_id"],
                                "line_no": ar["line_no"],
                                "role": ar["role"],
                                "snippet": ar["snippet"],
                                "timestamp": ar["timestamp"],
                            }
                        )
                except sqlite3.OperationalError:
                    pass

        return {
            "cards": card_results,
            "archive_hits": archive_results,
        }

    def read_card(self, card_id: str) -> Optional[Dict[str, Any]]:
        self.ensure_initialized()
        md_path = self.cards_dir / f"{card_id}.md"
        if not md_path.exists():
            # Allow prefix match for convenience
            matches = list(self.cards_dir.glob(f"{card_id}*.md"))
            if not matches:
                return None
            md_path = matches[0]
        content = md_path.read_text(encoding="utf-8")
        meta, _ = _parse_frontmatter(content)
        return {
            "id": meta.get("id") or md_path.stem,
            "file_path": str(md_path.relative_to(self.project_root)),
            "content": content,
        }

    def archive_transcript(self, transcript_path: str, conversation_id: str) -> int:
        """Incrementally copy and index raw transcript.jsonl into L2 archive."""
        self.ensure_initialized()
        src = Path(transcript_path)
        if not src.exists() or not conversation_id:
            return 0

        dst = self.archive_dir / f"{conversation_id}.jsonl"
        existing_lines = 0
        if dst.exists():
            with dst.open("r", encoding="utf-8", errors="replace") as f:
                for _ in f:
                    existing_lines += 1

        new_entries: List[Tuple[str, int, str, str, str, str]] = []
        with src.open("r", encoding="utf-8", errors="replace") as sf:
            all_src_lines = sf.readlines()

        if len(all_src_lines) <= existing_lines:
            return 0

        delta_lines = all_src_lines[existing_lines:]
        with dst.open("a", encoding="utf-8") as df:
            df.writelines(delta_lines)

        last_user = ""
        last_assistant = ""
        for offset, raw_line in enumerate(delta_lines):
            line_no = existing_lines + offset + 1
            text, role, ts = _extract_transcript_text(raw_line)
            if text:
                snippet = text[:400].replace("\n", " ")
                new_entries.append((conversation_id, line_no, role, snippet, ts, text))
                kind = _classify_role(role)
                if kind == "user":
                    last_user = text.replace("\n", " ").strip()
                elif kind == "assistant":
                    last_assistant = text.replace("\n", " ").strip()

        if new_entries:
            with self._connect() as conn:
                for sid, lno, role, snippet, ts, full_text in new_entries:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO archive_entries
                        (session_id, line_no, role, snippet, timestamp)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (sid, lno, role, snippet, ts),
                    )
                    conn.execute(
                        "DELETE FROM archive_fts WHERE session_id = ? AND line_no = ?",
                        (sid, lno),
                    )
                    conn.execute(
                        "INSERT INTO archive_fts (session_id, line_no, search_tokens) VALUES (?, ?, ?)",
                        (sid, lno, tokenize_for_fts(full_text)),
                    )
            self.update_auto_checkpoint(
                conversation_id=conversation_id,
                total_lines=len(all_src_lines),
                last_user=last_user,
                last_assistant=last_assistant,
            )
        return len(new_entries)

    def read_archive_lines(
        self,
        session_id: str,
        line_start: int = 1,
        line_end: int = 20,
        max_chars: int = 1200,
    ) -> Optional[Dict[str, Any]]:
        self.ensure_initialized()
        path = self.archive_dir / f"{session_id}.jsonl"
        if not path.exists():
            matches = list(self.archive_dir.glob(f"{session_id}*.jsonl"))
            if not matches:
                return None
            path = matches[0]
        start = max(1, int(line_start or 1))
        end = max(start, min(int(line_end or start + 20), start + 80))
        cap = max(200, min(int(max_chars or 1200), 8000))
        extracted = []
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for idx, line in enumerate(f, start=1):
                if idx < start:
                    continue
                if idx > end:
                    break
                text, role, ts = _extract_transcript_text(line, include_tool_output=True)
                if text:
                    extracted.append(
                        {"line_no": idx, "role": role, "timestamp": ts, "text": text[:cap]}
                    )
        return {
            "session_id": path.stem,
            "line_start": start,
            "line_end": end,
            "entries": extracted,
        }

    def load_auto_checkpoint(self) -> Dict[str, Any]:
        if not self.checkpoint_path.exists():
            return {}
        try:
            data = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def update_auto_checkpoint(
        self,
        conversation_id: str,
        total_lines: int,
        last_user: str = "",
        last_assistant: str = "",
        changed_files: Optional[List[str]] = None,
    ) -> None:
        self.local_dir.mkdir(parents=True, exist_ok=True)
        prev = self.load_auto_checkpoint()
        same_session = prev.get("session_id") == conversation_id
        user_text = last_user[:180] if last_user else (prev.get("last_user", "") if same_session else "")
        asst_text = last_assistant[:240] if last_assistant else (prev.get("last_assistant", "") if same_session else "")
        files = changed_files if changed_files is not None else get_git_changed_files(self.project_root)
        payload = {
            "session_id": conversation_id,
            "total_lines": int(total_lines),
            "updated_at": local_now_str(),
            "last_user": user_text,
            "last_assistant": asst_text,
            "changed_files": files[:5],
        }
        self.checkpoint_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def load_state(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_state(self, state: Dict[str, Any]) -> None:
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def stats(self) -> Dict[str, Any]:
        self.ensure_initialized()
        with self._connect() as conn:
            cards_count = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
            archive_count = conn.execute("SELECT COUNT(*) FROM archive_entries").fetchone()[0]
            sessions_count = conn.execute(
                "SELECT COUNT(DISTINCT session_id) FROM archive_entries"
            ).fetchone()[0]
        return {
            "project_root": str(self.project_root),
            "memory_dir": str(self.memory_dir),
            "cards_count": cards_count,
            "archive_sessions": sessions_count,
            "archive_indexed_lines": archive_count,
        }


def _classify_role(role: str) -> str:
    low = (role or "").lower()
    if "user" in low:
        return "user"
    if any(k in low for k in ("assistant", "model", "planner")):
        return "assistant"
    return "other"


def _extract_transcript_text(
    raw_line: str, include_tool_output: bool = False
) -> Tuple[str, str, str]:
    """Best-effort extraction of readable user/assistant text from JSONL transcript lines."""
    raw_line = raw_line.strip()
    if not raw_line:
        return "", "", ""
    try:
        obj = json.loads(raw_line)
    except Exception:
        return "", "", ""
    if not isinstance(obj, dict):
        return "", "", ""

    ts = str(obj.get("timestamp") or obj.get("createdAt") or obj.get("time") or "")
    role = str(obj.get("role") or obj.get("type") or obj.get("stepType") or "event")

    # Always skip noisy injected system messages; skip tool outputs during FTS indexing unless requested
    low_role = role.lower()
    if "system_message" in low_role:
        return "", "", ""
    if not include_tool_output and any(k in low_role for k in ("tool_result", "tool_output")):
        return "", "", ""

    # Common text locations across CLI transcript schemas
    candidates: List[str] = []
    for key in ("text", "content", "message", "userMessage", "response", "summary"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
        elif isinstance(val, dict):
            for sub in ("text", "content", "userMessage", "response"):
                sv = val.get(sub)
                if isinstance(sv, str) and sv.strip():
                    candidates.append(sv.strip())
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    candidates.append(item["text"].strip())

    # Nested step payloads (e.g. userInput / plannerResponse)
    for nested_key in ("userInput", "plannerResponse", "payload", "data"):
        nested = obj.get(nested_key)
        if isinstance(nested, dict):
            for sub in ("userResponse", "response", "text", "content", "items"):
                sv = nested.get(sub)
                if isinstance(sv, str) and sv.strip():
                    candidates.append(sv.strip())

    merged = "\n".join(c for c in candidates if c).strip()
    if not merged or len(merged) < 4:
        return "", "", ""
    return merged, role, ts
