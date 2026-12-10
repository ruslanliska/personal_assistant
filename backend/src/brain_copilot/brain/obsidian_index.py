from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
_INLINE_TAG_RE = re.compile(r"(?<!\w)#([A-Za-z][A-Za-z0-9_/-]*)")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.MULTILINE)
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,}")

_STOPWORDS = frozenset(
    {
        "about", "after", "again", "against", "all", "also", "am", "an", "and", "any",
        "are", "as", "at", "be", "because", "been", "before", "being", "between", "both",
        "but", "by", "can", "could", "did", "do", "does", "doing", "down", "during",
        "each", "few", "for", "from", "further", "get", "got", "had", "has", "have",
        "having", "he", "her", "here", "hers", "him", "his", "how", "if", "in", "into",
        "is", "it", "its", "just", "know", "like", "make", "me", "more", "most", "my",
        "need", "no", "nor", "not", "now", "of", "off", "on", "once", "one", "only",
        "or", "other", "our", "out", "over", "own", "please", "really", "right", "said",
        "same", "say", "see", "she", "should", "so", "some", "such", "tell", "than",
        "that", "the", "their", "them", "then", "there", "these", "they", "thing",
        "think", "this", "those", "through", "to", "too", "under", "until", "up", "us",
        "very", "want", "was", "we", "well", "were", "what", "when", "where", "which",
        "while", "who", "whom", "why", "will", "with", "would", "yeah", "yes", "you",
        "your",
    }
)


@dataclass(slots=True)
class ParsedChunk:
    heading: str
    body: str


@dataclass(slots=True)
class NoteChunk:
    note_title: str
    rel_path: str
    heading: str
    body: str
    tags: list[str] = field(default_factory=list)
    score: float = 0.0
    via_wikilink: bool = False


def _parse_frontmatter(text: str) -> tuple[dict[str, list[str] | str], str]:
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, text

    raw_yaml = match.group(1)
    body = text[match.end() :]
    meta: dict[str, list[str] | str] = {}
    current_list_key: str | None = None

    for raw_line in raw_yaml.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("- ") and current_list_key:
            val = line[2:].strip().strip("'\"")
            existing = meta.setdefault(current_list_key, [])
            if isinstance(existing, list) and val:
                existing.append(val)
            continue

        current_list_key = None
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip().lower()
        val = val.strip()
        if not val:
            meta[key] = []
            current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            items = [item.strip().strip("'\"") for item in val[1:-1].split(",") if item.strip()]
            meta[key] = items
        else:
            meta[key] = val.strip("'\"")

    return meta, body


def _chunk_markdown(body: str, max_chars: int = 1200) -> list[ParsedChunk]:
    """Split markdown body by H1-H3 headings and bound each chunk to max_chars."""
    matches = list(_HEADING_RE.finditer(body))
    sections: list[tuple[str, str]] = []

    if not matches:
        sections.append(("Overview", body.strip()))
    else:
        preamble = body[: matches[0].start()].strip()
        if preamble:
            sections.append(("Overview", preamble))
        for idx, m in enumerate(matches):
            heading = m.group(2).strip()
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
            sec_text = body[start:end].strip()
            if sec_text:
                sections.append((heading, sec_text))

    chunks: list[ParsedChunk] = []
    for heading, sec_text in sections:
        if len(sec_text) <= max_chars:
            chunks.append(ParsedChunk(heading=heading, body=sec_text))
            continue
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", sec_text) if p.strip()]
        buf: list[str] = []
        buf_len = 0
        part = 1
        for para in paragraphs:
            if buf and buf_len + len(para) + 2 > max_chars:
                label = heading if part == 1 else f"{heading} (part {part})"
                chunks.append(ParsedChunk(heading=label, body="\n\n".join(buf)))
                buf = [para]
                buf_len = len(para)
                part += 1
            else:
                buf.append(para)
                buf_len += len(para) + 2
        if buf:
            label = heading if part == 1 else f"{heading} (part {part})"
            chunks.append(ParsedChunk(heading=label, body="\n\n".join(buf)))

    return chunks or [ParsedChunk(heading="Overview", body="")]


def extract_query_terms(query: str, max_terms: int = 14) -> list[str]:
    """Extract meaningful search tokens from a natural spoken question or screen snippet."""
    seen: set[str] = set()
    terms: list[str] = []
    for match in _TOKEN_RE.findall(query):
        low = match.lower()
        if low in _STOPWORDS or low in seen:
            continue
        seen.add(low)
        terms.append(low)
        if len(terms) >= max_terms:
            break
    return terms


def _is_ignored_path(rel_path: Path) -> bool:
    return any(part.startswith(".") for part in rel_path.parts)


class _VaultWatchHandler(FileSystemEventHandler):
    def __init__(self, index: ObsidianIndex) -> None:
        self._index = index

    def _handle_path(self, raw_path: str) -> None:
        path = Path(raw_path)
        if path.suffix.lower() != ".md":
            return
        try:
            rel = path.relative_to(self._index.vault_path)
        except ValueError:
            return
        if _is_ignored_path(rel):
            return
        if path.exists():
            self._index.index_file(path)
        else:
            self._index.remove_file(path)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._handle_path(str(event.src_path))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._handle_path(str(event.src_path))

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._handle_path(str(event.src_path))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._handle_path(str(event.src_path))
            if hasattr(event, "dest_path"):
                self._handle_path(str(event.dest_path))


class ObsidianIndex:
    """SQLite FTS5 hybrid index over a local Obsidian vault with live Watchdog sync."""

    def __init__(self, vault_path: Path, db_path: Path) -> None:
        self.vault_path = vault_path.expanduser().resolve()
        self.db_path = db_path.expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._observer: Observer | None = None
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;

                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rel_path TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    mtime_ns INTEGER NOT NULL,
                    size INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                    heading TEXT NOT NULL,
                    body TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS links (
                    source_note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                    target_title TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_links_source ON links(source_note_id);
                CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_title);

                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    chunk_id UNINDEXED,
                    note_title,
                    heading,
                    tags,
                    body,
                    tokenize = 'porter unicode61'
                );
                """
            )
            self._conn.commit()

    def sync(self) -> int:
        """Incrementally index all Markdown files in the vault and prune deleted files."""
        if not self.vault_path.is_dir():
            return 0

        existing: dict[str, tuple[int, int]] = {}
        with self._lock:
            for row in self._conn.execute("SELECT rel_path, mtime_ns, size FROM notes"):
                existing[row["rel_path"]] = (row["mtime_ns"], row["size"])

        seen_paths: set[str] = set()
        for md_path in self.vault_path.rglob("*.md"):
            try:
                rel = md_path.relative_to(self.vault_path)
            except ValueError:
                continue
            if _is_ignored_path(rel):
                continue
            rel_str = rel.as_posix()
            seen_paths.add(rel_str)
            try:
                st = md_path.stat()
            except OSError:
                continue
            prev = existing.get(rel_str)
            if prev is None or prev != (st.st_mtime_ns, st.st_size):
                self.index_file(md_path)

        deleted = set(existing.keys()) - seen_paths
        for rel_str in deleted:
            self._remove_rel_path(rel_str)

        return self.note_count()

    def index_file(self, md_path: Path) -> None:
        """Parse and upsert a single Obsidian Markdown file."""
        try:
            rel_str = md_path.resolve().relative_to(self.vault_path).as_posix()
            st = md_path.stat()
            raw_text = md_path.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            return

        meta, body = _parse_frontmatter(raw_text)
        title = str(meta.get("title") or md_path.stem).strip() or md_path.stem

        tags: list[str] = []
        fm_tags = meta.get("tags")
        if isinstance(fm_tags, list):
            tags.extend(t.lstrip("#") for t in fm_tags)
        elif isinstance(fm_tags, str):
            tags.extend(t.strip().lstrip("#") for t in fm_tags.split(",") if t.strip())
        tags.extend(_INLINE_TAG_RE.findall(body))
        unique_tags = sorted(set(t.lower() for t in tags if t))
        tags_str = " ".join(unique_tags)

        aliases = meta.get("aliases")
        alias_suffix = ""
        if isinstance(aliases, list) and aliases:
            alias_suffix = " " + " ".join(str(a) for a in aliases)
        elif isinstance(aliases, str) and aliases:
            alias_suffix = f" {aliases}"

        wikilinks = sorted(set(m.strip().lower() for m in _WIKILINK_RE.findall(body) if m.strip()))
        chunks = _chunk_markdown(body)

        with self._lock:
            cur = self._conn.cursor()
            row = cur.execute("SELECT id FROM notes WHERE rel_path = ?", (rel_str,)).fetchone()
            if row is not None:
                note_id = row["id"]
                cur.execute(
                    "DELETE FROM chunks_fts WHERE chunk_id IN (SELECT id FROM chunks WHERE note_id = ?)",
                    (note_id,),
                )
                cur.execute("DELETE FROM chunks WHERE note_id = ?", (note_id,))
                cur.execute("DELETE FROM links WHERE source_note_id = ?", (note_id,))
                cur.execute(
                    "UPDATE notes SET title = ?, tags = ?, mtime_ns = ?, size = ? WHERE id = ?",
                    (title, tags_str, st.st_mtime_ns, st.st_size, note_id),
                )
            else:
                cur.execute(
                    "INSERT INTO notes (rel_path, title, tags, mtime_ns, size) VALUES (?, ?, ?, ?, ?)",
                    (rel_str, title, tags_str, st.st_mtime_ns, st.st_size),
                )
                note_id = int(cur.lastrowid)

            title_for_fts = f"{title}{alias_suffix}"
            for ch in chunks:
                cur.execute(
                    "INSERT INTO chunks (note_id, heading, body) VALUES (?, ?, ?)",
                    (note_id, ch.heading, ch.body),
                )
                chunk_id = int(cur.lastrowid)
                cur.execute(
                    "INSERT INTO chunks_fts (chunk_id, note_title, heading, tags, body) VALUES (?, ?, ?, ?, ?)",
                    (chunk_id, title_for_fts, ch.heading, tags_str, ch.body),
                )

            if wikilinks:
                cur.executemany(
                    "INSERT INTO links (source_note_id, target_title) VALUES (?, ?)",
                    [(note_id, target) for target in wikilinks],
                )
            self._conn.commit()

    def remove_file(self, md_path: Path) -> None:
        try:
            rel_str = md_path.resolve().relative_to(self.vault_path).as_posix()
        except ValueError:
            return
        self._remove_rel_path(rel_str)

    def _remove_rel_path(self, rel_str: str) -> None:
        with self._lock:
            cur = self._conn.cursor()
            row = cur.execute("SELECT id FROM notes WHERE rel_path = ?", (rel_str,)).fetchone()
            if row is None:
                return
            note_id = row["id"]
            cur.execute(
                "DELETE FROM chunks_fts WHERE chunk_id IN (SELECT id FROM chunks WHERE note_id = ?)",
                (note_id,),
            )
            cur.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            self._conn.commit()

    def note_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM notes").fetchone()
            return int(row["cnt"]) if row else 0

    def list_notes(self, limit: int = 120) -> list[dict]:
        """Return metadata for indexed notes sorted by most recently updated."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT rel_path, title, tags, size, mtime_ns
                FROM notes
                ORDER BY mtime_ns DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    "rel_path": r["rel_path"],
                    "title": r["title"],
                    "tags": r["tags"].split() if r["tags"] else [],
                    "size": int(r["size"]),
                    "mtime": float(r["mtime_ns"]) / 1e9,
                }
                for r in rows
            ]

    def trash_note(self, rel_path: str) -> Path:
        """Safely move a vault note into <vault>/.trash/ and remove it from the index."""
        candidate = (self.vault_path / rel_path).resolve()
        if not candidate.is_relative_to(self.vault_path) or not candidate.is_file():
            raise ValueError(f"Note not found inside vault: {rel_path}")
        trash_dir = self.vault_path / ".trash"
        trash_dir.mkdir(parents=True, exist_ok=True)
        dest = trash_dir / candidate.name
        if dest.exists():
            dest = trash_dir / f"{candidate.stem}-{int(time.time())}{candidate.suffix}"
        candidate.rename(dest)
        self._remove_rel_path(candidate.relative_to(self.vault_path).as_posix())
        return dest

    def sweep_delete_markers(self) -> list[str]:
        """Move any Markdown files explicitly marked with <!-- DELETE_NOTE --> into .trash/."""
        trashed: list[str] = []
        if not self.vault_path.is_dir():
            return trashed
        for md_path in list(self.vault_path.rglob("*.md")):
            try:
                rel = md_path.relative_to(self.vault_path)
            except ValueError:
                continue
            if _is_ignored_path(rel):
                continue
            try:
                head = md_path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if head == "<!-- DELETE_NOTE -->":
                rel_str = rel.as_posix()
                self.trash_note(rel_str)
                trashed.append(rel_str)
        return trashed

    def search(self, query: str, top_k: int = 5, *, min_relevance: float = 0.0) -> list[NoteChunk]:
        """Search indexed Obsidian notes via BM25 + 1-hop wikilink expansion.

        When `min_relevance > 0`, drops low-overlap incidental matches so unrelated
        general/technical questions are not polluted with irrelevant CV/personal notes.
        """
        terms = extract_query_terms(query)
        if not terms:
            return []

        term_set = set(terms)
        fts_expr = " OR ".join(f'"{t}"*' for t in terms)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT
                    c.id AS chunk_id,
                    n.id AS note_id,
                    n.title AS note_title,
                    n.rel_path AS rel_path,
                    n.tags AS tags,
                    c.heading AS heading,
                    c.body AS body,
                    bm25(chunks_fts, 0.0, 3.0, 2.0, 1.5, 1.0) AS rank
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.chunk_id
                JOIN notes n ON n.id = c.note_id
                WHERE chunks_fts MATCH ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                (fts_expr, max(top_k * 3, 12)),
            ).fetchall()

            results: list[NoteChunk] = []
            seen_chunks: set[int] = set()
            note_hits: dict[int, int] = {}
            top_note_ids: list[int] = []

            for r in rows:
                note_id = int(r["note_id"])
                chunk_id = int(r["chunk_id"])
                # Limit at most 2 chunks per note so answers cover broader vault context
                if note_hits.get(note_id, 0) >= 2:
                    continue

                if min_relevance > 0.0:
                    haystack = f"{r['note_title']} {r['heading']} {r['tags']} {r['body']}".lower()
                    matched = sum(1 for t in term_set if t in haystack)
                    denom = max(1, min(len(term_set), 4))
                    overlap = matched / float(denom)
                    title_hit = any(t in r["note_title"].lower() for t in term_set)
                    if overlap < min_relevance and not title_hit:
                        continue

                note_hits[note_id] = note_hits.get(note_id, 0) + 1
                seen_chunks.add(chunk_id)
                if note_id not in top_note_ids:
                    top_note_ids.append(note_id)
                results.append(
                    NoteChunk(
                        note_title=r["note_title"],
                        rel_path=r["rel_path"],
                        heading=r["heading"],
                        body=r["body"],
                        tags=r["tags"].split() if r["tags"] else [],
                        score=float(-r["rank"]),
                        via_wikilink=False,
                    )
                )
                if len(results) >= top_k:
                    break

            # 1-hop wikilink boost: pull first chunk of a linked note not already included
            if top_note_ids and len(results) < top_k + 2:
                placeholders = ",".join("?" for _ in top_note_ids[:3])
                linked_rows = self._conn.execute(
                    f"""
                    SELECT DISTINCT n.id AS note_id, n.title AS note_title, n.rel_path AS rel_path, n.tags AS tags
                    FROM links l
                    JOIN notes n ON LOWER(n.title) = l.target_title
                    WHERE l.source_note_id IN ({placeholders})
                    LIMIT 4
                    """,
                    top_note_ids[:3],
                ).fetchall()

                for lr in linked_rows:
                    linked_note_id = int(lr["note_id"])
                    if linked_note_id in note_hits:
                        continue
                    first_chunk = self._conn.execute(
                        "SELECT id, heading, body FROM chunks WHERE note_id = ? ORDER BY id ASC LIMIT 1",
                        (linked_note_id,),
                    ).fetchone()
                    if first_chunk and int(first_chunk["id"]) not in seen_chunks:
                        seen_chunks.add(int(first_chunk["id"]))
                        note_hits[linked_note_id] = 1
                        results.append(
                            NoteChunk(
                                note_title=lr["note_title"],
                                rel_path=lr["rel_path"],
                                heading=first_chunk["heading"],
                                body=first_chunk["body"],
                                tags=lr["tags"].split() if lr["tags"] else [],
                                score=0.5,
                                via_wikilink=True,
                            )
                        )
                        if len(results) >= top_k:
                            break

        return results[:top_k]

    def start_watching(self) -> None:
        if self._observer is not None or not self.vault_path.is_dir():
            return
        observer = Observer()
        observer.schedule(_VaultWatchHandler(self), str(self.vault_path), recursive=True)
        observer.daemon = True
        observer.start()
        self._observer = observer

    def stop_watching(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=2.0)
            self._observer = None

    def close(self) -> None:
        self.stop_watching()
        with self._lock:
            self._conn.close()

    def export_meeting_note(
        self,
        *,
        meetings_folder: str,
        provider: str,
        qa_history: Iterable[tuple[str, str]],
        transcript_lines: Iterable[str],
        title: str | None = None,
    ) -> Path:
        """Write an Obsidian-ready Markdown summary of the meeting to the vault."""
        now = datetime.now()
        safe_title = (title or "Meeting Notes").strip()
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", safe_title).strip("-").lower() or "meeting"
        filename = f"{now.strftime('%Y-%m-%d-%H%M')}-{slug}.md"

        target_dir = self.vault_path / meetings_folder
        target_dir.mkdir(parents=True, exist_ok=True)
        out_path = target_dir / filename

        lines = [
            "---",
            f"date: {now.strftime('%Y-%m-%d %H:%M')}",
            f"provider: {provider}",
            "tags:",
            "  - meeting",
            "  - brain-copilot",
            "---",
            "",
            f"# {safe_title} ({now.strftime('%Y-%m-%d %H:%M')})",
            "",
            "## Live Q&A Highlights",
            "",
        ]

        qa_list = list(qa_history)
        if qa_list:
            for idx, (question, answer) in enumerate(qa_list, start=1):
                lines.append(f"### {idx}. {question}")
                lines.append("")
                lines.append(answer.strip())
                lines.append("")
        else:
            lines.append("_No Q&A turns recorded._")
            lines.append("")

        lines.extend(["## Transcript", ""])
        t_list = list(transcript_lines)
        if t_list:
            for item in t_list:
                lines.append(f"- {item}")
        else:
            lines.append("_No transcript captured._")
        lines.append("")

        out_path.write_text("\n".join(lines), encoding="utf-8")
        self.index_file(out_path)
        return out_path


def format_chunks_for_prompt(chunks: list[NoteChunk], max_total_chars: int = 3500) -> str:
    """Format retrieved Obsidian note chunks cleanly for the assistant prompt."""
    if not chunks:
        return "(No matching Obsidian notes found.)"

    parts: list[str] = []
    used = 0
    for ch in chunks:
        link_marker = " [linked]" if ch.via_wikilink else ""
        header = f"### [[{ch.note_title}]] > {ch.heading}{link_marker} ({ch.rel_path})"
        snippet = ch.body.strip()
        block = f"{header}\n{snippet}"
        if used + len(block) > max_total_chars:
            remaining = max_total_chars - used - len(header) - 10
            if remaining > 120:
                block = f"{header}\n{snippet[:remaining]}..."
                parts.append(block)
            break
        parts.append(block)
        used += len(block) + 2

    return "\n\n".join(parts)
