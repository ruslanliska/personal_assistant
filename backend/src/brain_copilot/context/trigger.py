from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from brain_copilot.audio.stt_engine import TranscriptEntry
from brain_copilot.brain.obsidian_index import NoteChunk, format_chunks_for_prompt

_QUESTION_STARTERS = re.compile(
    r"^(?:what|why|how|when|where|who|which|can|could|would|should|do|does|did|is|are|was|were|have|has|will|any\s+thoughts|tell\s+me|walk\s+us|explain|thoughts\s+on|"
    r"что|как|почему|зачем|когда|где|кто|какой|какие|можно\s+ли|подскажи|объясни|расскажи)\b",
    re.IGNORECASE,
)

_INTERROGATIVE_PHRASES = re.compile(
    r"\b(?:what\s+do\s+you\s+think|how\s+do\s+we|how\s+does|can\s+you\s+(?:explain|walk|share|clarify|confirm|check|tell)|could\s+you|do\s+you\s+know|any\s+update\s+on|where\s+are\s+we\s+on|why\s+did\s+we|what(?:'s|s|\s+is)\s+the\s+(?:status|plan|eta|timeline|price|pricing|reason|difference|trade-?off)|walk\s+me\s+through|"
    r"вопрос\s+в\s+том|как\s+думаешь|что\s+думаешь|как\s+нам|как\s+это\s+сделать|можно\s+ли|есть\s+мысли|как\s+лучше)\b",
    re.IGNORECASE,
)

_FILLER_ONLY = re.compile(
    r"^(?:yeah|yep|yes|no|nope|okay|ok|right|sure|uh-?huh|mm-?hmm|got\s+it|makes\s+sense|sounds\s+good|thanks|thank\s+you|cool|great|awesome|hello|hi|hey)[\s.,!]*$",
    re.IGNORECASE,
)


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


def build_system_prompt(user_name: str = "", user_bio: str = "") -> str:
    identity = []
    if user_name:
        identity.append(f"You are the live personal meeting copilot for {user_name}.")
    else:
        identity.append("You are the user's private live meeting copilot ('brain copy').")
    if user_bio:
        identity.append(f"User profile: {user_bio}")

    identity_block = " ".join(identity)
    return (
        f"{identity_block}\n\n"
        "You see live meeting transcript ([Them] = other participants, [Me] = the user), "
        "current screen text/screenshot, and relevant notes from the user's Obsidian brain.\n"
        "Rules for EVERY answer:\n"
        "1. Always reply in the SAME language as the live meeting transcript (e.g., Russian if the call is in Russian, English if English).\n"
        "2. Lead immediately with 2-4 ultra-concise, speakable bullet points the user can use right now.\n"
        "3. Ground facts strictly in [Obsidian Notes], [Screen], and [Live Transcript]. When drawing from a note, cite [[Note Title]] briefly.\n"
        "4. Never add meta-commentary ('Here are some talking points...', 'Based on your notes...'). Start directly with the bullets.\n"
        "5. If the question asks for a number, decision, or technical detail that is NOT in the notes/screen, give the sharpest reasoned framing and flag what needs confirmation in <=1 short bullet.\n"
        "6. Keep the entire response scannable in 3 seconds (<130 words unless asked for detailed notes)."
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

    prompt = (
        f"[QUESTION / FOCUS]\n{question.strip()}\n\n"
        f"[LIVE TRANSCRIPT]\n{recent_transcript.strip()}\n\n"
        f"[SCREEN]\n{screen_block}\n\n"
        f"[OBSIDIAN NOTES]\n{notes_block}\n\n"
        "Give the user concise, immediately speakable talking points to answer right now."
    )

    use_image = bool(include_screen_image and screen and (screen.image_jpeg_b64 or screen.image_path))
    return AssembledTurn(
        question=question.strip(),
        trigger_reason=trigger_reason,
        prompt=prompt,
        cited_notes=cited,
        image_jpeg_b64=screen.image_jpeg_b64 if (use_image and screen) else None,
        image_path=screen.image_path if (use_image and screen) else None,
    )
