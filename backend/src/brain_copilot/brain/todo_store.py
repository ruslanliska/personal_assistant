from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_TASK_LINE_RE = re.compile(r"^(\s*[-*]\s*)\[([ xX])\]\s+(.+?)\s*$")
_SOURCE_TAG_RE = re.compile(r"\s+\*\((meeting|chat|manual)\)\*\s*$")
_DATE_TAG_RE = re.compile(r"\s+`(\d{4}-\d{2}-\d{2})`\s*$")

_INLINE_TODO_RE = re.compile(
    r"^(?:"
    r"(?:add\s+)?(?:to-?do|task)\s*[:\-]?\s+|"
    r"remind\s+me\s+to\s+|"
    r"don'?t\s+forget\s+to\s+|"
    r"(?:додай|створи)\s+(?:задачу|таску|todo)\s*[:\-]?\s*|"
    r"нагадай(?:\s+мені)?\s+|"
    r"треба\s+(?:зробити|не\s+забути)\s+|"
    r"добавь\s+задачу\s*[:\-]?\s*"
    r")(.+)$",
    re.IGNORECASE,
)


@dataclass(slots=True)
class TodoItem:
    id: str
    text: str
    done: bool = False
    source: str = "manual"
    date: str = ""


def _make_todo_id(line_index: int, text: str) -> str:
    digest = hashlib.sha1(f"{line_index}:{text.strip().lower()}".encode("utf-8")).hexdigest()
    return digest[:10]


def detect_inline_todo_intent(prompt: str) -> str | None:
    """Detect if a chat prompt is explicitly asking to create a to-do item."""
    match = _INLINE_TODO_RE.match(prompt.strip())
    if not match:
        return None
    task_text = match.group(1).strip().rstrip(".")
    return task_text if len(task_text) >= 3 else None


def parse_extracted_todos(raw_llm_output: str) -> list[str]:
    """Parse bullet / checkbox lines returned by an LLM into clean task strings."""
    items: list[str] = []
    seen: set[str] = set()
    for raw_line in raw_llm_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.upper() in ("NONE", "NO ACTION ITEMS", "NO TASKS"):
            continue
        m = _TASK_LINE_RE.match(line)
        if m:
            candidate = m.group(3).strip()
        elif line.startswith(("- ", "* ", "• ")):
            candidate = line[2:].strip()
        elif re.match(r"^\d+\.\s+", line):
            candidate = re.sub(r"^\d+\.\s+", "", line).strip()
        else:
            continue

        candidate = re.sub(r"^\[[ xX]\]\s+", "", candidate).strip()
        if len(candidate) < 4:
            continue
        norm = candidate.lower()
        if norm not in seen:
            seen.add(norm)
            items.append(candidate)
    return items[:12]


class ObsidianTodoStore:
    """Stores to-do items as native Obsidian checkboxes in `<vault>/Tasks.md`."""

    def __init__(self, vault_path: Path, filename: str = "Tasks.md") -> None:
        self.vault_path = vault_path.expanduser().resolve()
        self.file_path = self.vault_path / filename

    def _ensure_file(self) -> None:
        self.vault_path.mkdir(parents=True, exist_ok=True)
        if not self.file_path.exists():
            self.file_path.write_text(
                "---\n"
                "tags: [tasks, brain-copilot]\n"
                "---\n\n"
                "# Tasks\n\n",
                encoding="utf-8",
            )

    def _read_lines(self) -> list[str]:
        if not self.file_path.exists():
            return []
        return self.file_path.read_text(encoding="utf-8", errors="replace").splitlines()

    def _write_lines(self, lines: list[str]) -> None:
        self._ensure_file()
        content = "\n".join(lines).rstrip() + "\n"
        self.file_path.write_text(content, encoding="utf-8")

    def list_todos(self) -> list[TodoItem]:
        lines = self._read_lines()
        todos: list[TodoItem] = []
        for idx, line in enumerate(lines):
            m = _TASK_LINE_RE.match(line)
            if not m:
                continue
            done = m.group(2).lower() == "x"
            body = m.group(3).strip()
            source = "manual"
            src_m = _SOURCE_TAG_RE.search(body)
            if src_m:
                source = src_m.group(1)
                body = body[: src_m.start()].strip()
            date_str = ""
            date_m = _DATE_TAG_RE.search(body)
            if date_m:
                date_str = date_m.group(1)
                body = body[: date_m.start()].strip()

            todos.append(
                TodoItem(
                    id=_make_todo_id(idx, body),
                    text=body,
                    done=done,
                    source=source,
                    date=date_str,
                )
            )
        # Keep open tasks first, completed below
        todos.sort(key=lambda t: (t.done,))
        return todos

    def add_todos(self, texts: list[str], *, source: str = "manual") -> tuple[list[TodoItem], int]:
        self._ensure_file()
        existing = self.list_todos()
        existing_norm = {t.text.strip().lower() for t in existing}

        today = datetime.now().strftime("%Y-%m-%d")
        lines = self._read_lines()
        added = 0
        for raw in texts:
            cleaned = " ".join(raw.strip().splitlines()).strip()
            if not cleaned:
                continue
            norm = cleaned.lower()
            if norm in existing_norm:
                continue
            existing_norm.add(norm)
            lines.append(f"- [ ] {cleaned} `{today}` *({source})*")
            added += 1

        if added > 0:
            self._write_lines(lines)
        return self.list_todos(), added

    def toggle_todo(self, todo_id: str) -> list[TodoItem]:
        lines = self._read_lines()
        changed = False
        for idx, line in enumerate(lines):
            m = _TASK_LINE_RE.match(line)
            if not m:
                continue
            body = _SOURCE_TAG_RE.sub("", m.group(3).strip()).strip()
            body = _DATE_TAG_RE.sub("", body).strip()
            if _make_todo_id(idx, body) == todo_id:
                new_mark = " " if m.group(2).lower() == "x" else "x"
                lines[idx] = f"{m.group(1)}[{new_mark}] {m.group(3)}"
                changed = True
                break
        if changed:
            self._write_lines(lines)
        return self.list_todos()

    def delete_todo(self, todo_id: str) -> list[TodoItem]:
        lines = self._read_lines()
        new_lines: list[str] = []
        changed = False
        for idx, line in enumerate(lines):
            m = _TASK_LINE_RE.match(line)
            if m:
                body = _SOURCE_TAG_RE.sub("", m.group(3).strip()).strip()
                body = _DATE_TAG_RE.sub("", body).strip()
                if _make_todo_id(idx, body) == todo_id:
                    changed = True
                    continue
            new_lines.append(line)
        if changed:
            self._write_lines(new_lines)
        return self.list_todos()

    def clear_completed(self) -> list[TodoItem]:
        lines = self._read_lines()
        new_lines: list[str] = []
        changed = False
        for line in lines:
            m = _TASK_LINE_RE.match(line)
            if m and m.group(2).lower() == "x":
                changed = True
                continue
            new_lines.append(line)
        if changed:
            self._write_lines(new_lines)
        return self.list_todos()
