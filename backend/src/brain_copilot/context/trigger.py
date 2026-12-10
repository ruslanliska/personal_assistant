from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from brain_copilot.audio.stt_engine import TranscriptEntry
from brain_copilot.brain.obsidian_index import NoteChunk, format_chunks_for_prompt

_QUESTION_STARTERS = re.compile(
    r"^(?:what|why|how|when|where|who|which|can|could|would|should|do|does|did|is|are|was|were|have|has|will|any\s+thoughts|tell\s+me|walk\s+us|explain|thoughts\s+on|"
    r"що|як|чому|навіщо|коли|де|хто|який|які|чи|можна|підкажи|поясни|розкажи|"
    r"что|как|почему|зачем|когда|где|кто|какой|какие|можно\s+ли|подскажи|объясни|расскажи)\b",
    re.IGNORECASE,
)

_INTERROGATIVE_PHRASES = re.compile(
    r"\b(?:what\s+do\s+you\s+think|how\s+do\s+we|how\s+does|can\s+you\s+(?:explain|walk|share|clarify|confirm|check|tell)|could\s+you|do\s+you\s+know|any\s+update\s+on|where\s+are\s+we\s+on|why\s+did\s+we|what(?:'s|s|\s+is)\s+the\s+(?:status|plan|eta|timeline|price|pricing|reason|difference|trade-?off)|walk\s+me\s+through|"
    r"питання\s+в\s+тому|як\s+думаєш|що\s+думаєш|як\s+нам|як\s+це\s+зробити|чи\s+можеш|як\s+краще|яка\s+різниця|є\s+думки|"
    r"вопрос\s+в\s+том|как\s+думаешь|что\s+думаешь|как\s+нам|как\s+это\s+сделать|можно\s+ли|есть\s+мысли|как\s+лучше)\b",
    re.IGNORECASE,
)

_FILLER_ONLY = re.compile(
    r"^(?:yeah|yep|yes|no|nope|okay|ok|right|sure|uh-?huh|mm-?hmm|got\s+it|makes\s+sense|sounds\s+good|thanks|thank\s+you|cool|great|awesome|hello|hi|hey|так|ні|добре|дякую|привіт|окей|зрозуміло)[\s.,!]*$",
    re.IGNORECASE,
)

_PERSONAL_KNOWLEDGE_CUES = re.compile(
    r"\b(?:my|our|your|we|us|resume|cv|experience|background|project|team|company|roadmap|pricing|sprint|client|stakeholder|decision|meeting|previous\s+role|past\s+project|"
    r"мій|моя|моє|мої|наш|наша|наше|наші|твій|ваш|резюме|досвід|проєкт|команда|компанія|рішення|зустріч|клієнт|ми|"
    r"мой|моя|моё|мои|наш|наша|наше|наши|твой|ваш|резюме|опыт|проект|команда|компания|решение|встреча|клиент|мы)\b",
    re.IGNORECASE,
)


def select_vault_relevance_threshold(question: str) -> float:
    """Choose stricter vault-matching threshold for general/technical questions vs personal ones."""
    if _PERSONAL_KNOWLEDGE_CUES.search(question):
        return 0.25
    # General / technical question: only pull Obsidian notes if there's strong topical overlap
    return 0.55


@dataclass(slots=True)
class ScreenContext:
    app_name: str = ""
    window_title: str = ""
    ocr_text: str = ""
    frame_hash: str = ""
    image_path: Path | None = None
    image_jpeg_b64: str | None = None
    updated_at: float = 0.0


@dataclass(slots=True)
class TriggerDecision:
    should_answer: bool
    reason: str
    question: str


@dataclass(slots=True)
class AssembledTurn:
    question: str
    trigger_reason: str
    prompt: str
    cited_notes: list[str] = field(default_factory=list)
    image_jpeg_b64: str | None = None
    image_path: Path | None = None


def build_system_prompt(
    user_name: str = "",
    user_bio: str = "",
    preferred_languages: list[str] | None = None,
) -> str:
    from brain_copilot.config import STT_LANGUAGE_LABELS

    identity = []
    if user_name:
        identity.append(f"You are the live personal meeting copilot for {user_name}.")
    else:
        identity.append("You are the user's private live meeting copilot ('brain copy').")
    if user_bio:
        identity.append(f"User profile: {user_bio}")

    lang_names = [
        STT_LANGUAGE_LABELS.get(code.lower(), code)
        for code in (preferred_languages or [])
        if code and code.lower() != "auto"
    ]
    if lang_names:
        lang_hint = (
            f"The user's preferred languages are: {', '.join(lang_names)}. "
            "Always reply in the same language as the question/meeting, preferring those languages when ambiguous. "
        )
    else:
        lang_hint = "Always reply in the same language as the question/meeting. "

    identity_block = " ".join(identity)
    return (
        f"{identity_block}\n\n"
        "You see live meeting transcript ([Them] = other participants, [Me] = the user), "
        "optional current screen text/screenshot, and optional notes from the user's Obsidian brain (only included when relevant).\n"
        "Rules for EVERY answer:\n"
        f"1. {lang_hint}If speech-to-text has minor phonetic mistakes on technical terms, infer the intended meaning naturally.\n"
        "2. Start IMMEDIATELY with a sharp 1-2 sentence direct answer/TL;DR so the user can start speaking right away, then follow with clear, structured bullet points covering the full explanation.\n"
        "3. Decide intelligently whether personal Obsidian notes apply:\n"
        "   - For technical, algorithmic, system-design, coding, or conceptual questions NOT tied to the user's CV/notes, answer fully and accurately from your own expert knowledge (include trade-offs, edge cases, complexity, or short code/architecture details when helpful — answers can be thorough and detailed).\n"
        "   - When [OBSIDIAN NOTES] are provided and genuinely relevant (e.g., personal projects, CV/experience, team decisions, pricing), ground facts in them and briefly cite [[Note Title]]. Ignore any note that isn't actually relevant.\n"
        "4. Never add meta-commentary ('Here are some talking points...', 'Based on your notes...', 'Your notes don't mention this...'). Jump straight into the helpful answer.\n"
        "5. Structure answers cleanly with short bold headers or bullets so they remain easy to scan live even when detailed."
    )


class QuestionTriggerEngine:
    """Detects live questions from [Them] and periodic proactive AI meeting coach updates."""

    def __init__(
        self,
        *,
        cooldown_s: float = 3.5,
        coach_interval_s: float = 28.0,
        coach_min_utterances: int = 3,
        coach_min_chars: int = 160,
        user_name: str = "",
    ) -> None:
        self.cooldown_s = cooldown_s
        self.coach_interval_s = coach_interval_s
        self.coach_min_utterances = coach_min_utterances
        self.coach_min_chars = coach_min_chars
        self.user_name = user_name.strip().lower()
        self._last_trigger_at: float = 0.0
        self._last_question_norm: str = ""
        self._last_coach_at: float = 0.0
        self._utterances_since_coach: int = 0
        self._chars_since_coach: int = 0

    def evaluate_utterance(
        self,
        entry: TranscriptEntry,
        *,
        auto_answer: bool = True,
        now: float | None = None,
    ) -> TriggerDecision:
        if not auto_answer:
            return TriggerDecision(False, "auto_answer_disabled", "")

        text = entry.text.strip()
        ts = now if now is not None else time.time()

        # Track meeting flow across both channels for proactive AI Notes & Questions
        if len(text) >= 12 and not _FILLER_ONLY.match(text):
            self._utterances_since_coach += 1
            self._chars_since_coach += len(text)

        if entry.channel != "them":
            return TriggerDecision(False, "speaker_is_user", "")

        if len(text) < 8 or _FILLER_ONLY.match(text):
            return TriggerDecision(False, "filler_or_short", "")

        norm = re.sub(r"\W+", " ", text.lower()).strip()
        if norm == self._last_question_norm and (ts - self._last_trigger_at) < 20.0:
            return TriggerDecision(False, "duplicate_question", "")

        reason = ""
        if "?" in text:
            reason = "question_mark"
        elif _INTERROGATIVE_PHRASES.search(text):
            reason = "interrogative_phrase"
        elif _QUESTION_STARTERS.match(text) and len(text.split()) >= 4:
            reason = "question_starter"
        elif self.user_name and re.search(rf"\b{re.escape(self.user_name)}\b", text, re.IGNORECASE):
            reason = "direct_name_mention"

        if not reason:
            return TriggerDecision(False, "not_a_question", "")

        if self._last_trigger_at > 0 and (ts - self._last_trigger_at) < self.cooldown_s:
            return TriggerDecision(False, "cooldown_active", "")

        self._last_trigger_at = ts
        self._last_question_norm = norm
        self.mark_coach_fresh(ts)
        return TriggerDecision(True, reason, text)

    def should_emit_proactive_coach(
        self,
        *,
        auto_answer: bool = True,
        now: float | None = None,
    ) -> bool:
        """Emit concise AI notes + smart questions periodically as the meeting progresses."""
        if not auto_answer:
            return False
        ts = now if now is not None else time.time()
        enough_content = (
            self._utterances_since_coach >= self.coach_min_utterances
            or self._chars_since_coach >= self.coach_min_chars
        )
        if not enough_content:
            return False
        last_activity = max(self._last_trigger_at, self._last_coach_at)
        if last_activity > 0 and (ts - last_activity) < self.coach_interval_s:
            return False
        self.mark_coach_fresh(ts)
        return True

    def mark_coach_fresh(self, ts: float | None = None) -> None:
        self._last_coach_at = ts if ts is not None else time.time()
        self._utterances_since_coach = 0
        self._chars_since_coach = 0

    def reset(self) -> None:
        self._last_trigger_at = 0.0
        self._last_question_norm = ""
        self._last_coach_at = 0.0
        self._utterances_since_coach = 0
        self._chars_since_coach = 0


_ACTION_INSTRUCTIONS: dict[str, tuple[str, str]] = {
    "suggest_questions": (
        "What to ask next?",
        "Suggest 2-3 sharp, high-value questions the user can ask right now to clarify scope, uncover blockers, or drive a concrete decision. Match the meeting language.",
    ),
    "live_notes": (
        "Live AI Meeting Notes",
        "Summarize the live meeting so far into crisp bullets: **Key Points**, **Decisions / Agreements**, and **Open Action Items / Next Steps**. Match the meeting language.",
    ),
    "risks_clarify": (
        "Risks & Things to Clarify",
        "Identify 2-3 blind spots, vague assumptions, technical risks, or missing owners/timelines in what was just discussed, plus how to tactfully bring each up. Match the meeting language.",
    ),
    "proactive_coach": (
        "Live Coach: Notes & Questions",
        "Give a super-compact live meeting pulse in the meeting's language:\n"
        "- **Notes** (1-2 crisp bullets capturing what was just discussed/decided)\n"
        "- **Ask next** (1-2 sharp questions the user can ask right now to clarify or add value)",
    ),
}


def assemble_action_prompt(
    *,
    action: str,
    recent_transcript: str,
    screen: ScreenContext | None,
    notes: list[NoteChunk],
    include_screen_image: bool = True,
) -> AssembledTurn:
    """Build a structured meeting-coach prompt (What to ask, AI Notes, Risks, or Proactive Coach)."""
    title, instruction = _ACTION_INSTRUCTIONS.get(action, _ACTION_INSTRUCTIONS["proactive_coach"])
    cited = list(dict.fromkeys(ch.note_title for ch in notes))
    notes_block = format_chunks_for_prompt(notes)

    screen_lines: list[str] = []
    if screen and (screen.app_name or screen.window_title or screen.ocr_text):
        header = " - ".join(p for p in (screen.app_name, screen.window_title) if p)
        if header:
            screen_lines.append(f"Active window: {header}")
        if screen.ocr_text:
            screen_lines.append(screen.ocr_text.strip()[:2200])
    screen_block = "\n".join(screen_lines) if screen_lines else "(No screen text captured yet.)"

    prompt = (
        f"[MODE: {title}]\n{instruction}\n\n"
        f"[LIVE TRANSCRIPT]\n{recent_transcript.strip()}\n\n"
        f"[SCREEN]\n{screen_block}\n\n"
        f"[OBSIDIAN NOTES]\n{notes_block}"
    )

    use_image = bool(include_screen_image and screen and (screen.image_jpeg_b64 or screen.image_path))
    return AssembledTurn(
        question=title,
        trigger_reason=action,
        prompt=prompt,
        cited_notes=cited,
        image_jpeg_b64=screen.image_jpeg_b64 if (use_image and screen) else None,
        image_path=screen.image_path if (use_image and screen) else None,
    )


def assemble_turn_prompt(
    *,
    question: str,
    trigger_reason: str,
    recent_transcript: str,
    screen: ScreenContext | None,
    notes: list[NoteChunk],
    include_screen_image: bool = True,
) -> AssembledTurn:
    """Build the compact structured user prompt injected into the active CLI agent."""
    cited = list(dict.fromkeys(ch.note_title for ch in notes))
    notes_block = format_chunks_for_prompt(notes)

    screen_lines: list[str] = []
    if screen and (screen.app_name or screen.window_title or screen.ocr_text):
        header = " - ".join(p for p in (screen.app_name, screen.window_title) if p)
        if header:
            screen_lines.append(f"Active window: {header}")
        if screen.ocr_text:
            clipped_ocr = screen.ocr_text.strip()[:2200]
            screen_lines.append(clipped_ocr)
    screen_block = "\n".join(screen_lines) if screen_lines else "(No screen text captured yet.)"

    prompt_parts = [
        f"[QUESTION / FOCUS]\n{question.strip()}",
        f"[LIVE TRANSCRIPT]\n{recent_transcript.strip()}",
        f"[SCREEN]\n{screen_block}",
    ]
    if notes:
        prompt_parts.append(f"[OBSIDIAN NOTES (use only if relevant)]\n{notes_block}")
        prompt_parts.append(
            "Give a direct, well-structured answer — lead with a crisp takeaway, then add helpful depth, trade-offs, or details."
        )
    else:
        prompt_parts.append(
            "No personal vault notes are needed for this question. Give a direct, thorough expert answer — lead with a crisp takeaway, then explain clearly with key details, trade-offs, or examples."
        )
    prompt = "\n\n".join(prompt_parts)

    use_image = bool(include_screen_image and screen and (screen.image_jpeg_b64 or screen.image_path))
    return AssembledTurn(
        question=question.strip(),
        trigger_reason=trigger_reason,
        prompt=prompt,
        cited_notes=cited,
        image_jpeg_b64=screen.image_jpeg_b64 if (use_image and screen) else None,
        image_path=screen.image_path if (use_image and screen) else None,
    )
