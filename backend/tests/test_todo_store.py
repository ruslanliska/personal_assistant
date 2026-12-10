from __future__ import annotations

from pathlib import Path

from brain_copilot.brain.todo_store import (
    ObsidianTodoStore,
    detect_inline_todo_intent,
    parse_extracted_todos,
)


def test_todo_store_crud_and_dedup(tmp_path: Path) -> None:
    store = ObsidianTodoStore(tmp_path)
    todos, added = store.add_todos(["Follow up with Sasha", "follow up with sasha", "Review PR #42"], source="meeting")
    assert added == 2
    assert len(todos) == 2
    assert (tmp_path / "Tasks.md").exists()

    # Toggle first task done
    first_id = todos[0].id
    after_toggle = store.toggle_todo(first_id)
    done_items = [t for t in after_toggle if t.done]
    assert len(done_items) == 1

    # Clear completed
    after_clear = store.clear_completed()
    assert len(after_clear) == 1
    assert not after_clear[0].done

    # Delete remaining
    after_delete = store.delete_todo(after_clear[0].id)
    assert after_delete == []


def test_inline_todo_detection_en_and_uk() -> None:
    assert detect_inline_todo_intent("todo: send Q3 deck to Alex") == "send Q3 deck to Alex"
    assert detect_inline_todo_intent("remind me to update resume tonight") == "update resume tonight"
    assert detect_inline_todo_intent("додай задачу перевірити авторизацію в Expo") == "перевірити авторизацію в Expo"
    assert detect_inline_todo_intent("нагадай написати Саші завтра") == "написати Саші завтра"
    assert detect_inline_todo_intent("How does Raft consensus work?") is None


def test_parse_extracted_todos() -> None:
    raw = """
- [ ] Sync with Sasha on Expo auth for 15 minutes
- [ ] Update Q3 pricing doc
- [ ] Sync with Sasha on Expo auth for 15 minutes
1. Check mobile build pipeline
"""
    parsed = parse_extracted_todos(raw)
    assert parsed == [
        "Sync with Sasha on Expo auth for 15 minutes",
        "Update Q3 pricing doc",
        "Check mobile build pipeline",
    ]
