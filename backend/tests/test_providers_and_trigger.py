from __future__ import annotations

import json
from pathlib import Path

from brain_copilot.agents.base import AssistantRequest
from brain_copilot.agents.claude_provider import (
    ClaudeCLIProvider,
    build_claude_user_envelope,
    parse_claude_stream_line,
)
from brain_copilot.agents.codex_provider import CodexCLIProvider, parse_codex_json_line
from brain_copilot.agents.cursor_provider import CursorCLIProvider, parse_cursor_stream_line
from brain_copilot.audio.stt_engine import TranscriptEntry
from brain_copilot.brain.obsidian_index import NoteChunk
from brain_copilot.context.trigger import (
    QuestionTriggerEngine,
    ScreenContext,
    assemble_turn_prompt,
)


def test_claude_stream_parser_and_envelope() -> None:
    delta_line = json.dumps(
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "- Keep Pro at $29/mo"},
            },
        }
    )
    ev = parse_claude_stream_line(delta_line)
    assert ev.kind == "delta"
    assert ev.text == "- Keep Pro at $29/mo"

    done_line = json.dumps({"type": "result", "subtype": "success", "result": "OK"})
    ev_done = parse_claude_stream_line(done_line)
    assert ev_done.kind == "done"
    assert ev_done.text == "OK"

    req = AssistantRequest(prompt="What is our SLA?", system_prompt="sys", image_jpeg_b64="AAAA")
    env = json.loads(build_claude_user_envelope(req))
    assert env["type"] == "user"
    assert env["message"]["content"][0]["type"] == "image"
    assert env["message"]["content"][1]["text"] == "What is our SLA?"

    provider = ClaudeCLIProvider(model="sonnet", effort="low", binary="/usr/bin/claude")
    cmd = provider.build_command("sys")
    assert "--input-format" in cmd and "stream-json" in cmd
    assert "--include-partial-messages" in cmd


def test_codex_json_parser_and_resume_command(tmp_path: Path) -> None:
    ev_t = parse_codex_json_line('{"type":"thread.started","thread_id":"thr_123"}')
    assert ev_t.kind == "thread" and ev_t.text == "thr_123"

    ev_m = parse_codex_json_line(
        '{"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":"We ship Friday."}}'
    )
    assert ev_m.kind == "message" and ev_m.text == "We ship Friday."

    ev_d = parse_codex_json_line('{"type":"turn.completed","usage":{"output_tokens":5}}')
    assert ev_d.kind == "done"

    img = tmp_path / "frame.jpg"
    img.write_bytes(b"\xff\xd8\xff")
    provider = CodexCLIProvider(binary="/usr/bin/codex")
    cmd1, prompt1 = provider.build_command(AssistantRequest("Q1", "SYS", image_path=img))
    assert cmd1[:3] == ["/usr/bin/codex", "exec", "--json"]
    assert "-i" in cmd1 and str(img) in cmd1
    assert "SYS" in prompt1

    provider._thread_id = "thr_123"
    cmd2, prompt2 = provider.build_command(AssistantRequest("Q2", "SYS"))
    assert cmd2[:4] == ["/usr/bin/codex", "exec", "resume", "thr_123"]
    assert prompt2 == "Q2"


def test_cursor_stream_parser_and_command() -> None:
    ev_s = parse_cursor_stream_line('{"type":"system","session_id":"chat_99"}')
    assert ev_s.kind == "session" and ev_s.text == "chat_99"

    ev_a = parse_cursor_stream_line(
        '{"type":"assistant","message":{"content":[{"type":"text","text":"Use Redis."}]}}'
    )
    assert ev_a.kind == "delta" and ev_a.text == "Use Redis."

    ev_auth = parse_cursor_stream_line("Error: Authentication required. Please run 'cursor agent login'")
    assert ev_auth.kind == "error" and "cursor agent login" in ev_auth.text

    provider = CursorCLIProvider(binary="/usr/local/bin/cursor")
    cmd = provider.build_command(AssistantRequest("Q1", "SYS"))
    assert cmd[:4] == ["/usr/local/bin/cursor", "agent", "-p", "--mode"]


def test_question_trigger_heuristics_and_cooldown() -> None:
    trig = QuestionTriggerEngine(cooldown_s=3.0, user_name="Ruslan")

    # Filler ignored
    d0 = trig.evaluate_utterance(TranscriptEntry("1", "them", "Yeah sounds good", 10.0), now=10.0)
    assert not d0.should_answer

    # User speech ignored
    d1 = trig.evaluate_utterance(TranscriptEntry("2", "me", "What is the price?", 11.0), now=11.0)
    assert not d1.should_answer

    # Question triggers
    d2 = trig.evaluate_utterance(
        TranscriptEntry("3", "them", "How does our billing pipeline handle retries?", 12.0),
        now=12.0,
    )
    assert d2.should_answer and d2.reason == "question_mark"

    # Cooldown suppresses immediate follow-up
    d3 = trig.evaluate_utterance(
        TranscriptEntry("4", "them", "What about webhooks?", 13.0),
        now=13.0,
    )
    assert not d3.should_answer and d3.reason == "cooldown_active"

    # After cooldown, direct name mention triggers even without '?'
    d4 = trig.evaluate_utterance(
        TranscriptEntry("5", "them", "Ruslan walk us through the architecture latency", 20.0),
        now=20.0,
    )
    assert d4.should_answer


def test_assemble_turn_prompt() -> None:
    turn = assemble_turn_prompt(
        question="What is our Q3 target?",
        trigger_reason="question_mark",
        recent_transcript="[Them] What is our Q3 target?",
        screen=ScreenContext(app_name="Zoom", window_title="Q3 Review", ocr_text="Slide 4: ARR Target"),
        notes=[NoteChunk("Q3 Roadmap", "Q3 Roadmap.md", "Targets", "Target is $2M ARR.")],
    )
    assert turn.cited_notes == ["Q3 Roadmap"]
    assert "Slide 4: ARR Target" in turn.prompt
    assert "[[Q3 Roadmap]]" in turn.prompt


def test_proactive_coach_and_russian_questions() -> None:
    from brain_copilot.context.trigger import assemble_action_prompt

    trig = QuestionTriggerEngine(cooldown_s=3.0, coach_interval_s=20.0, coach_min_utterances=2)
    # Two discussion lines trigger proactive AI notes + questions even without '?'
    trig.evaluate_utterance(TranscriptEntry("1", "me", "Мы обсуждаем архитектуру мобильного приложения.", 10.0), now=10.0)
    assert not trig.should_emit_proactive_coach(now=11.0)
    trig.evaluate_utterance(TranscriptEntry("2", "me", "Надо созвониться с Сашей на 15 минут и решить по Expo.", 12.0), now=12.0)
    assert trig.should_emit_proactive_coach(now=12.0)
    # Cooldown prevents spam right after
    assert not trig.should_emit_proactive_coach(now=15.0)

    # Ukrainian question from [Them] triggers direct answer
    d_uk = trig.evaluate_utterance(
        TranscriptEntry("3", "them", "Як краще побудувати авторизацію в цьому проєкті", 40.0),
        now=40.0,
    )
    assert d_uk.should_answer

    action_turn = assemble_action_prompt(
        action="suggest_questions",
        recent_transcript="[Me] Обсуждаем релиз в Expo.",
        screen=None,
        notes=[],
    )
    assert action_turn.question == "What to ask next?"
    assert "questions" in action_turn.prompt.lower()


def test_technical_question_skips_unrelated_cv_notes(tmp_path: Path) -> None:
    from brain_copilot.brain.obsidian_index import ObsidianIndex
    from brain_copilot.context.trigger import select_vault_relevance_threshold

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "About Me.md").write_text(
        "# About Me\nI am a backend engineer working on mobile apps and distributed team projects.\n",
        encoding="utf-8",
    )
    idx = ObsidianIndex(vault, tmp_path / "idx.sqlite")
    try:
        idx.sync()
        tech_q = "How does Raft consensus handle leader election in distributed systems?"
        min_rel = select_vault_relevance_threshold(tech_q)
        assert min_rel >= 0.5
        hits = idx.search(tech_q, top_k=5, min_relevance=min_rel)
        assert hits == []

        turn = assemble_turn_prompt(
            question=tech_q,
            trigger_reason="question_mark",
            recent_transcript=f"[Them] {tech_q}",
            screen=None,
            notes=hits,
        )
        assert "[OBSIDIAN NOTES" not in turn.prompt
        assert "No personal vault notes are needed" in turn.prompt
    finally:
        idx.close()
