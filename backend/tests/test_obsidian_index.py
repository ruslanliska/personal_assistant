from __future__ import annotations

from pathlib import Path

from brain_copilot.brain.obsidian_index import ObsidianIndex, format_chunks_for_prompt


def _write_note(vault: Path, rel_path: str, content: str) -> Path:
    path = vault / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_index_search_and_wikilink_expansion(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()

    _write_note(
        vault,
        "Projects/Q3 Roadmap.md",
        """---
tags: [roadmap, pricing]
aliases: [Q3 Plan]
---
# Q3 Launch Goals

We decided to keep the Pro tier at $29/month and delay enterprise SSO to Q4.
See [[Enterprise SSO Spec]] for the security checklist.
""",
    )
    _write_note(
        vault,
        "Architecture/Enterprise SSO Spec.md",
        """# Enterprise SSO Spec

SAML 2.0 and SCIM provisioning require Okta verification before GA.
""",
    )
    _write_note(
        vault,
        ".obsidian/workspace.md",
        "# Secret hidden file\nShould never be indexed for roadmap pricing.",
    )

    index = ObsidianIndex(vault, tmp_path / "index.sqlite")
    try:
        count = index.sync()
        assert count == 2

        results = index.search("Hey what did we decide about Q3 roadmap pricing?", top_k=5)
        titles = [r.note_title for r in results]
        assert "Q3 Roadmap" in titles
        assert "Enterprise SSO Spec" in titles
        assert any(r.via_wikilink for r in results if r.note_title == "Enterprise SSO Spec")

        formatted = format_chunks_for_prompt(results)
        assert "[[Q3 Roadmap]]" in formatted
        assert "$29/month" in formatted
    finally:
        index.close()


def test_incremental_update_and_delete(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    note = _write_note(vault, "Latency.md", "# Audio\nInitial latency budget is 500ms.\n")

    index = ObsidianIndex(vault, tmp_path / "index.sqlite")
    try:
        assert index.sync() == 1
        assert index.search("500ms")

        note.write_text("# Audio\nUpdated latency budget is 250ms.\n", encoding="utf-8")
        index.index_file(note)
        assert not index.search("500ms")
        assert index.search("250ms")

        note.unlink()
        index.sync()
        assert index.note_count() == 0
        assert not index.search("250ms")
    finally:
        index.close()


def test_export_meeting_note(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    index = ObsidianIndex(vault, tmp_path / "index.sqlite")
    try:
        saved = index.export_meeting_note(
            meetings_folder="Meetings",
            provider="claude",
            qa_history=[("What is our Q3 pricing?", "- Pro tier stays at $29/month.")],
            transcript_lines=["[Them] What is our Q3 pricing?", "[Me] We kept Pro at $29."],
            title="Pricing Sync",
        )
        assert saved.exists()
        assert saved.parent == vault / "Meetings"
        text = saved.read_text(encoding="utf-8")
        assert "# Pricing Sync" in text
        assert "$29/month" in text
        assert index.search("Pricing Sync")

        # Marker-based safe delete moves file into .trash/
        temp_note = _write_note(vault, "Obsolete.md", "<!-- DELETE_NOTE -->\n")
        index.index_file(temp_note)
        trashed = index.sweep_delete_markers()
        assert trashed == ["Obsolete.md"]
        assert not temp_note.exists()
        assert (vault / ".trash" / "Obsolete.md").exists()
    finally:
        index.close()
