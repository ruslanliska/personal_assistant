from __future__ import annotations

import asyncio
import base64
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, TypeAdapter, ValidationError

from brain_copilot.agents.base import AssistantProvider, AssistantRequest, create_provider
from brain_copilot.agents.knowledge_agent import KnowledgeVaultAgent
from brain_copilot.audio.stt_engine import DualChannelSTTEngine, Transcriber
from brain_copilot.brain.obsidian_index import ObsidianIndex
from brain_copilot.config import (
    PROVIDER_MODELS,
    AppConfig,
    ProviderName,
    detect_available_providers,
    load_config,
    persist_vault_path,
)
from brain_copilot.context.trigger import (
    QuestionTriggerEngine,
    ScreenContext,
    assemble_action_prompt,
    assemble_turn_prompt,
    build_system_prompt,
    select_vault_relevance_threshold,
)
from brain_copilot.schemas import (
    AnswerCancelledMessage,
    AnswerDeltaMessage,
    AnswerDoneMessage,
    AnswerStartMessage,
    AudioChunkMessage,
    ClientMessage,
    DeleteNoteMessage,
    ErrorMessage,
    KnowledgeAskMessage,
    KnowledgeDeltaMessage,
    KnowledgeDoneMessage,
    KnowledgeNotesMessage,
    KnowledgeStartMessage,
    ListNotesMessage,
    ManualAskMessage,
    NotesSavedMessage,
    PingMessage,
    PongMessage,
    ResetMeetingMessage,
    SaveMeetingNotesMessage,
    ScreenAckMessage,
    ScreenUpdateMessage,
    SetAutoAnswerMessage,
    SetListeningMessage,
    SetProviderMessage,
    SetVaultPathMessage,
    StatusMessage,
    TranscriptMessage,
    VaultNoteMeta,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

_CLIENT_ADAPTER: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)

ProviderFactory = Callable[[ProviderName, AppConfig, str | None], AssistantProvider]


class MeetingSession:
    """Coordinates live audio STT, screen OCR/frames, Obsidian brain, and CLI agent streaming."""

    def __init__(
        self,
        config: AppConfig,
        *,
        transcriber: Transcriber | None = None,
        provider_factory: ProviderFactory = create_provider,
    ) -> None:
        self.config = config
        self._provider_factory = provider_factory
        self.available_providers: list[ProviderName] = detect_available_providers()
        self.auto_answer: bool = config.auto_answer
        self.listening: bool = True
        self.system_prompt: str = build_system_prompt(config.user_name, config.user_bio)

        self.stt = DualChannelSTTEngine(config, transcriber=transcriber)
        self.trigger = QuestionTriggerEngine(
            cooldown_s=config.trigger_cooldown_s,
            user_name=config.user_name,
        )
        self.obsidian: ObsidianIndex | None = None
        self.screen: ScreenContext = ScreenContext()
        self._last_sent_frame_hash: str = ""
        self.qa_history: list[tuple[str, str]] = []

        self.provider: AssistantProvider = self._provider_factory(config.provider, config, None)
        self.knowledge_agent = KnowledgeVaultAgent(config)
        self._active_task: asyncio.Task[None] | None = None
        self._active_turn_id: str | None = None
        self._knowledge_task: asyncio.Task[None] | None = None
        self._stt_tasks: set[asyncio.Task[None]] = set()
        self._clients: set[WebSocket] = set()
        self._started = False

    async def startup(self) -> None:
        if self._started:
            return
        self._started = True
        if self.config.obsidian_vault_path and self.config.obsidian_vault_path.is_dir():
            self._attach_vault(self.config.obsidian_vault_path)
        else:
            logger.info("No Obsidian vault configured or auto-discovered yet.")

        try:
            await self.provider.start_session(self.system_prompt)
            if self.config.stt_backend != "mock" and hasattr(self.provider, "warmup"):
                warm_llm = asyncio.create_task(self.provider.warmup())  # type: ignore[attr-defined]
                self._stt_tasks.add(warm_llm)
                warm_llm.add_done_callback(self._stt_tasks.discard)
        except Exception as exc:
            logger.warning("Could not pre-warm %s provider on startup: %s", self.provider.name, exc)

        # Warm up local MLX Whisper in the background without blocking server startup
        if self.config.stt_backend != "mock":
            warm_task = asyncio.create_task(self.stt.warmup())
            self._stt_tasks.add(warm_task)
            warm_task.add_done_callback(self._stt_tasks.discard)

    def _attach_vault(self, vault_path: Path) -> None:
        if self.obsidian is not None:
            self.obsidian.close()
            self.obsidian = None
        resolved = vault_path.expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError(f"Obsidian vault directory not found: {resolved}")
        self.config.obsidian_vault_path = resolved
        index = ObsidianIndex(resolved, self.config.resolved_index_db_path())
        count = index.sync()
        index.start_watching()
        self.obsidian = index
        logger.info("Indexed %d Obsidian notes from %s", count, resolved)

    async def shutdown(self) -> None:
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
        if self._knowledge_task and not self._knowledge_task.done():
            self._knowledge_task.cancel()
        await self.provider.close()
        if self.obsidian is not None:
            self.obsidian.close()
        self.stt.close()

    def _active_model_name(self) -> str:
        if self.provider.name == "claude":
            return self.config.claude_model
        if self.provider.name == "codex":
            return self.config.codex_model or "auto"
        return self.config.cursor_model or "auto"

    def build_status(self) -> StatusMessage:
        return StatusMessage(
            provider=self.provider.name,
            model=self._active_model_name(),
            available_providers=self.available_providers or ["claude", "codex", "cursor"],
            available_models={k: list(v) for k, v in PROVIDER_MODELS.items()},
            auto_answer=self.auto_answer,
            vault_path=str(self.config.obsidian_vault_path) if self.config.obsidian_vault_path else None,
            indexed_notes=self.obsidian.note_count() if self.obsidian else 0,
            stt_ready=True,
            meeting_active=self.listening,
        )

    def build_notes_list(self) -> KnowledgeNotesMessage:
        raw = self.obsidian.list_notes() if self.obsidian else []
        return KnowledgeNotesMessage(notes=[VaultNoteMeta(**item) for item in raw])

    async def register_client(self, ws: WebSocket) -> None:
        self._clients.add(ws)
        await self._send_ws(ws, self.build_status())
        await self._send_ws(ws, self.build_notes_list())

    def unregister_client(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def _send_ws(self, ws: WebSocket, msg: BaseModel) -> None:
        try:
            await ws.send_text(msg.model_dump_json())
        except Exception:
            self._clients.discard(ws)

    async def broadcast(self, msg: BaseModel) -> None:
        if not self._clients:
            return
        payload = msg.model_dump_json()
        stale: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_text(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._clients.discard(ws)

    async def handle_message(self, ws: WebSocket, raw_text: str) -> None:
        try:
            msg = _CLIENT_ADAPTER.validate_json(raw_text)
        except ValidationError as exc:
            await self._send_ws(ws, ErrorMessage(message=f"Invalid message: {exc.errors()[0]['msg']}"))
            return

        if isinstance(msg, PingMessage):
            await self._send_ws(ws, PongMessage())
        elif isinstance(msg, AudioChunkMessage):
            await self._handle_audio_chunk(msg)
        elif isinstance(msg, ScreenUpdateMessage):
            await self._handle_screen_update(msg)
        elif isinstance(msg, ManualAskMessage):
            await self._handle_manual_ask(msg)
        elif isinstance(msg, SetProviderMessage):
            await self._handle_set_provider(msg)
        elif isinstance(msg, SetAutoAnswerMessage):
            self.auto_answer = msg.enabled
            await self.broadcast(self.build_status())
        elif isinstance(msg, SetListeningMessage):
            await self._handle_set_listening(msg)
        elif isinstance(msg, SetVaultPathMessage):
            await self._handle_set_vault_path(msg)
        elif isinstance(msg, ResetMeetingMessage):
            await self._handle_reset_meeting()
        elif isinstance(msg, SaveMeetingNotesMessage):
            await self._handle_save_notes(msg)
        elif isinstance(msg, KnowledgeAskMessage):
            await self._handle_knowledge_ask(msg)
        elif isinstance(msg, ListNotesMessage):
            await self._send_ws(ws, self.build_notes_list())
        elif isinstance(msg, DeleteNoteMessage):
            await self._handle_delete_note(msg)

    async def _handle_set_listening(self, msg: SetListeningMessage) -> None:
        self.listening = msg.live
        if not msg.live:
            if self._active_task and not self._active_task.done():
                prev_id = self._active_turn_id
                self._active_task.cancel()
                if prev_id:
                    await self.broadcast(AnswerCancelledMessage(turn_id=prev_id))
            for buf in self.stt._buffers.values():
                buf.reset()
        await self.broadcast(self.build_status())

    async def _handle_audio_chunk(self, msg: AudioChunkMessage) -> None:
        if not self.listening:
            return
        utterances = self.stt.push_pcm16_b64(msg.channel, msg.pcm16_b64, sample_rate=msg.sample_rate)
        if not utterances:
            return

        async def _transcribe_and_dispatch() -> None:
            for utt in utterances:
                entry = await self.stt.transcribe_utterance(utt)
                if entry is None:
                    continue
                logger.info("Transcript [%s]: %s", entry.channel, entry.text)
                await self.broadcast(
                    TranscriptMessage(
                        id=entry.id,
                        channel=entry.channel,
                        text=entry.text,
                        timestamp=entry.timestamp,
                    )
                )
                decision = self.trigger.evaluate_utterance(entry, auto_answer=self.auto_answer)
                if decision.should_answer:
                    await self._start_answer_turn(
                        question=decision.question,
                        trigger_reason=decision.reason,
                        include_screen=True,
                    )
                elif (
                    self.config.stt_backend != "mock"
                    and self.trigger.should_emit_proactive_coach(auto_answer=self.auto_answer)
                ):
                    await self._start_action_turn(action="proactive_coach", include_screen=True)

        # In mock/test mode run inline for deterministic test ordering; in live mode run non-blocking
        if self.config.stt_backend == "mock":
            await _transcribe_and_dispatch()
        else:
            task = asyncio.create_task(_transcribe_and_dispatch())
            self._stt_tasks.add(task)
            task.add_done_callback(self._stt_tasks.discard)

    async def _handle_screen_update(self, msg: ScreenUpdateMessage) -> None:
        if not self.listening:
            return
        image_path = self.screen.image_path
        image_b64 = self.screen.image_jpeg_b64
        if msg.image_jpeg_b64:
            image_b64 = msg.image_jpeg_b64
            try:
                raw_bytes = base64.b64decode(msg.image_jpeg_b64)
                frame_path = self.config.resolved_frame_dir() / "latest_screen.jpg"
                tmp_path = frame_path.with_suffix(".tmp")
                tmp_path.write_bytes(raw_bytes)
                tmp_path.replace(frame_path)
                image_path = frame_path
            except Exception as exc:
                logger.warning("Failed to persist screen frame: %s", exc)

        self.screen = ScreenContext(
            app_name=msg.app_name,
            window_title=msg.window_title,
            ocr_text=msg.ocr_text,
            frame_hash=msg.frame_hash,
            image_path=image_path,
            image_jpeg_b64=image_b64,
            updated_at=time.time(),
        )
        await self.broadcast(
            ScreenAckMessage(
                app_name=msg.app_name,
                window_title=msg.window_title,
                ocr_chars=len(msg.ocr_text),
                has_image=bool(image_b64),
            )
        )

    async def _handle_manual_ask(self, msg: ManualAskMessage) -> None:
        if msg.action in ("suggest_questions", "live_notes", "risks_clarify"):
            self.trigger.mark_coach_fresh()
            await self._start_action_turn(action=msg.action, include_screen=msg.include_screen)
            return

        question = (msg.prompt or "").strip()
        if not question:
            recent = self.stt.transcript.recent()
            them_lines = [e.text for e in recent if e.channel == "them"]
            if them_lines:
                question = them_lines[-1]
            elif recent:
                question = recent[-1].text
            elif self.screen.ocr_text:
                question = "Help me respond to what is currently shown on my screen."
            else:
                question = "Summarize the current meeting context and suggest what to say next."

        self.trigger.mark_coach_fresh()
        await self._start_answer_turn(
            question=question,
            trigger_reason="manual_hotkey" if not msg.prompt else "manual_prompt",
            include_screen=msg.include_screen,
        )

    async def _handle_set_provider(self, msg: SetProviderMessage) -> None:
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
        old = self.provider
        normalized_model = None if (not msg.model or msg.model == "auto") else msg.model
        if msg.model is not None:
            if msg.provider == "claude":
                self.config.claude_model = normalized_model or "haiku"
            elif msg.provider == "codex":
                self.config.codex_model = normalized_model
            elif msg.provider == "cursor":
                self.config.cursor_model = normalized_model
        try:
            new_provider = self._provider_factory(msg.provider, self.config, normalized_model)
            await new_provider.start_session(self.system_prompt)
            self.provider = new_provider
            self.config.provider = msg.provider
            self._last_sent_frame_hash = ""
            await old.close()
            if self.config.stt_backend != "mock" and hasattr(new_provider, "warmup"):
                warm_task = asyncio.create_task(new_provider.warmup())  # type: ignore[attr-defined]
                self._stt_tasks.add(warm_task)
                warm_task.add_done_callback(self._stt_tasks.discard)
            await self.broadcast(self.build_status())
        except Exception as exc:
            await self.broadcast(ErrorMessage(message=f"Failed to switch to {msg.provider}: {exc}"))

    async def _handle_set_vault_path(self, msg: SetVaultPathMessage) -> None:
        try:
            self._attach_vault(Path(msg.path))
            if self.config.obsidian_vault_path is not None:
                persist_vault_path(self.config.obsidian_vault_path, self.config.config_path)
            await self.broadcast(self.build_status())
            await self.broadcast(self.build_notes_list())
        except Exception as exc:
            await self.broadcast(ErrorMessage(message=str(exc)))

    async def _handle_reset_meeting(self) -> None:
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
        self.stt.reset()
        self.trigger.reset()
        self._last_sent_frame_hash = ""
        self.qa_history.clear()
        try:
            await self.provider.reset_session()
        except Exception as exc:
            logger.warning("Failed to reset provider session: %s", exc)
        await self.broadcast(self.build_status())

    async def _handle_save_notes(self, msg: SaveMeetingNotesMessage) -> None:
        if self.obsidian is None:
            await self.broadcast(ErrorMessage(message="No Obsidian vault configured. Set your vault path first."))
            return
        try:
            transcript_lines = [e.format_line() for e in self.stt.transcript.all_entries()]
            saved_path = self.obsidian.export_meeting_note(
                meetings_folder=self.config.obsidian_meetings_folder,
                provider=self.provider.name,
                qa_history=self.qa_history,
                transcript_lines=transcript_lines,
                title=msg.title or (self.screen.window_title or "Live Meeting"),
            )
            await self.broadcast(NotesSavedMessage(path=str(saved_path)))
            await self.broadcast(self.build_status())
            await self.broadcast(self.build_notes_list())
        except Exception as exc:
            await self.broadcast(ErrorMessage(message=f"Failed to save meeting notes: {exc}"))

    async def _handle_delete_note(self, msg: DeleteNoteMessage) -> None:
        if self.obsidian is None:
            await self.broadcast(ErrorMessage(message="No Obsidian vault configured."))
            return
        try:
            self.obsidian.trash_note(msg.rel_path)
            await self.broadcast(self.build_status())
            await self.broadcast(self.build_notes_list())
        except Exception as exc:
            await self.broadcast(ErrorMessage(message=f"Could not delete note: {exc}"))

    async def _handle_knowledge_ask(self, msg: KnowledgeAskMessage) -> None:
        if self.obsidian is None or self.config.obsidian_vault_path is None:
            await self.broadcast(ErrorMessage(message="No Obsidian vault configured. Set your vault first."))
            return
        prompt = msg.prompt.strip()
        if not prompt:
            return

        if self._knowledge_task and not self._knowledge_task.done():
            self._knowledge_task.cancel()

        turn_id = uuid.uuid4().hex[:10]
        provider_name = self.provider.name
        vault_path = self.config.obsidian_vault_path

        meeting_ctx: str | None = None
        if msg.include_meeting:
            parts: list[str] = []
            all_lines = [e.format_line() for e in self.stt.transcript.all_entries()]
            if all_lines:
                parts.append("Transcript:\n" + "\n".join(all_lines[-60:]))
            if self.qa_history:
                qa_str = "\n\n".join(f"Q: {q}\nA: {a}" for q, a in self.qa_history[-10:])
                parts.append("Live Q&A / Notes:\n" + qa_str)
            if self.screen.ocr_text:
                parts.append(f"Current Screen ({self.screen.app_name} - {self.screen.window_title}):\n{self.screen.ocr_text[:1500]}")
            if parts:
                meeting_ctx = "\n\n".join(parts)

        async def _run_knowledge() -> None:
            t0 = time.monotonic()
            await self.broadcast(
                KnowledgeStartMessage(
                    turn_id=turn_id,
                    provider=provider_name,
                    prompt=prompt,
                )
            )
            chunks: list[str] = []
            try:
                async for delta in self.knowledge_agent.run_stream(
                    provider=provider_name,
                    vault_path=vault_path,
                    instruction=prompt,
                    meeting_context=meeting_ctx,
                ):
                    chunks.append(delta)
                    await self.broadcast(KnowledgeDeltaMessage(turn_id=turn_id, delta=delta))

                trashed: list[str] = []
                if self.obsidian is not None:
                    trashed = self.obsidian.sweep_delete_markers()
                    self.obsidian.sync()

                full_text = "".join(chunks).strip()
                latency_ms = int((time.monotonic() - t0) * 1000)
                await self.broadcast(
                    KnowledgeDoneMessage(
                        turn_id=turn_id,
                        full_text=full_text,
                        latency_ms=latency_ms,
                        trashed_notes=trashed,
                    )
                )
                await self.broadcast(self.build_status())
                await self.broadcast(self.build_notes_list())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Knowledge agent %s failed on turn %s", provider_name, exc)
                await self.broadcast(ErrorMessage(message=f"Knowledge ({provider_name}): {exc}"))

        self._knowledge_task = asyncio.create_task(_run_knowledge())

    def _should_attach_screen_image(self, include_screen: bool) -> bool:
        """Attach JPEG screenshot only when screen changed since the previous turn (saves ~1s TTFT)."""
        if not include_screen or not (self.screen.image_jpeg_b64 or self.screen.image_path):
            return False
        if not self.screen.frame_hash:
            return True
        if self.screen.frame_hash == self._last_sent_frame_hash:
            return False
        self._last_sent_frame_hash = self.screen.frame_hash
        return True

    async def _start_action_turn(self, *, action: str, include_screen: bool) -> None:
        recent_text = self.stt.transcript.format_recent(window_s=300.0 if action == "live_notes" else None)
        search_query = f"{recent_text[-400:]} {self.screen.window_title} {self.screen.ocr_text[:250]}"
        notes = self.obsidian.search(search_query, top_k=self.config.obsidian_top_k) if self.obsidian else []
        attach_img = self._should_attach_screen_image(include_screen)
        turn = assemble_action_prompt(
            action=action,
            recent_transcript=recent_text,
            screen=self.screen if include_screen else None,
            notes=notes,
            include_screen_image=attach_img,
        )
        await self._execute_turn(turn)

    async def _start_answer_turn(self, *, question: str, trigger_reason: str, include_screen: bool) -> None:
        min_rel = select_vault_relevance_threshold(question)
        search_query = f"{question} {self.screen.window_title}"
        notes = (
            self.obsidian.search(search_query, top_k=self.config.obsidian_top_k, min_relevance=min_rel)
            if self.obsidian
            else []
        )
        attach_img = self._should_attach_screen_image(include_screen)

        turn = assemble_turn_prompt(
            question=question,
            trigger_reason=trigger_reason,
            recent_transcript=self.stt.transcript.format_recent(),
            screen=self.screen if include_screen else None,
            notes=notes,
            include_screen_image=attach_img,
        )
        await self._execute_turn(turn)

    async def _execute_turn(self, turn) -> None:
        # Cancel any in-flight answer so the newest live question takes priority
        if self._active_task and not self._active_task.done():
            prev_id = self._active_turn_id
            self._active_task.cancel()
            if prev_id:
                await self.broadcast(AnswerCancelledMessage(turn_id=prev_id))

        turn_id = uuid.uuid4().hex[:10]
        self._active_turn_id = turn_id

        async def _run_turn() -> None:
            t0 = time.monotonic()
            await self.broadcast(
                AnswerStartMessage(
                    turn_id=turn_id,
                    provider=self.provider.name,
                    trigger_reason=turn.trigger_reason,
                    question=turn.question,
                    cited_notes=turn.cited_notes,
                )
            )
            chunks: list[str] = []
            try:
                req = AssistantRequest(
                    prompt=turn.prompt,
                    system_prompt=self.system_prompt,
                    image_jpeg_b64=turn.image_jpeg_b64,
                    image_path=turn.image_path,
                )
                async for delta in self.provider.ask_stream(req):
                    chunks.append(delta)
                    await self.broadcast(AnswerDeltaMessage(turn_id=turn_id, delta=delta))

                full_text = "".join(chunks).strip()
                latency_ms = int((time.monotonic() - t0) * 1000)
                if full_text:
                    self.qa_history.append((turn.question, full_text))
                await self.broadcast(
                    AnswerDoneMessage(turn_id=turn_id, full_text=full_text, latency_ms=latency_ms)
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Provider %s failed during turn %s", self.provider.name, exc)
                await self.broadcast(ErrorMessage(message=f"{self.provider.name}: {exc}"))

        self._active_task = asyncio.create_task(_run_turn())


def create_app(
    config: AppConfig | None = None,
    *,
    transcriber: Transcriber | None = None,
    provider_factory: ProviderFactory = create_provider,
) -> FastAPI:
    cfg = config or load_config()
    session = MeetingSession(cfg, transcriber=transcriber, provider_factory=provider_factory)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await session.startup()
        try:
            yield
        finally:
            await session.shutdown()

    app = FastAPI(title="Brain Copilot Local Backend", version="0.1.0", lifespan=lifespan)
    app.state.session = session

    @app.get("/health")
    async def health() -> dict:
        status = session.build_status()
        return {"ok": True, **status.model_dump()}

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        await session.register_client(ws)
        try:
            while True:
                raw_text = await ws.receive_text()
                await session.handle_message(ws, raw_text)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            session.unregister_client(ws)

    return app


def main() -> None:
    cfg = load_config()
    app = create_app(cfg)
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    main()
