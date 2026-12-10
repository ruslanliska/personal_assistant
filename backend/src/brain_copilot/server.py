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
from brain_copilot.brain.todo_store import (
    ObsidianTodoStore,
    detect_inline_todo_intent,
    parse_extracted_todos,
)
from brain_copilot.config import (
    PROVIDER_MODELS,
    STT_LANGUAGE_LABELS,
    STT_MODELS,
    AppConfig,
    ProviderName,
    detect_available_providers,
    load_config,
    persist_config_values,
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
    AddTodoMessage,
    AnswerCancelledMessage,
    AnswerDeltaMessage,
    AnswerDoneMessage,
    AnswerStartMessage,
    AudioChunkMessage,
    ChatClearedMessage,
    ChatDeltaMessage,
    ChatDoneMessage,
    ChatResetMessage,
    ChatSendMessage,
    ChatStartMessage,
    ClearCompletedTodosMessage,
    ClientMessage,
    DeleteNoteMessage,
    DeleteTodoMessage,
    ErrorMessage,
    ExtractMeetingTodosMessage,
    KnowledgeAskMessage,
    KnowledgeDeltaMessage,
    KnowledgeDoneMessage,
    KnowledgeNotesMessage,
    KnowledgeStartMessage,
    ListNotesMessage,
    ListTodosMessage,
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
    SetSttConfigMessage,
    SetVaultPathMessage,
    StatusMessage,
    TodoItemSchema,
    TodosUpdateMessage,
    ToggleTodoMessage,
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
        self.system_prompt: str = build_system_prompt(
            config.user_name,
            config.user_bio,
            config.preferred_languages,
        )

        self.stt = DualChannelSTTEngine(config, transcriber=transcriber)
        self.trigger = QuestionTriggerEngine(
            cooldown_s=config.trigger_cooldown_s,
            user_name=config.user_name,
        )
        self.obsidian: ObsidianIndex | None = None
        self.todo_store: ObsidianTodoStore | None = None
        self.screen: ScreenContext = ScreenContext()
        self._last_sent_frame_hash: str = ""
        self.qa_history: list[tuple[str, str]] = []

        self.provider: AssistantProvider = self._provider_factory(config.provider, config, None)
        self.knowledge_agent = KnowledgeVaultAgent(config)
        self._active_task: asyncio.Task[None] | None = None
        self._active_turn_id: str | None = None
        self._knowledge_task: asyncio.Task[None] | None = None
        self._chat_task: asyncio.Task[None] | None = None
        self.chat_history: list[tuple[str, str]] = []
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
        self.todo_store = ObsidianTodoStore(resolved)
        logger.info("Indexed %d Obsidian notes from %s", count, resolved)

    async def shutdown(self) -> None:
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
        if self._knowledge_task and not self._knowledge_task.done():
            self._knowledge_task.cancel()
        if self._chat_task and not self._chat_task.done():
            self._chat_task.cancel()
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

    def _active_stt_profile(self) -> str:
        return "accurate" if "large" in self.config.stt_model else "fast"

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
            stt_language=self.config.stt_language or "auto",
            preferred_languages=list(self.config.preferred_languages),
            available_languages=dict(STT_LANGUAGE_LABELS),
            stt_profile=self._active_stt_profile(),
            meeting_active=self.listening,
        )

    def build_notes_list(self) -> KnowledgeNotesMessage:
        raw = self.obsidian.list_notes() if self.obsidian else []
        return KnowledgeNotesMessage(notes=[VaultNoteMeta(**item) for item in raw])

    def build_todos_update(self, *, extracting: bool = False, added_count: int = 0) -> TodosUpdateMessage:
        items = self.todo_store.list_todos() if self.todo_store else []
        return TodosUpdateMessage(
            todos=[
                TodoItemSchema(id=t.id, text=t.text, done=t.done, source=t.source, date=t.date)
                for t in items
            ],
            extracting=extracting,
            added_count=added_count,
        )

    async def register_client(self, ws: WebSocket) -> None:
        self._clients.add(ws)
        await self._send_ws(ws, self.build_status())
        await self._send_ws(ws, self.build_notes_list())
        await self._send_ws(ws, self.build_todos_update())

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
        elif isinstance(msg, SetSttConfigMessage):
            await self._handle_set_stt_config(msg)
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
        elif isinstance(msg, ListTodosMessage):
            await self._send_ws(ws, self.build_todos_update())
        elif isinstance(msg, AddTodoMessage):
            await self._handle_add_todo(msg)
        elif isinstance(msg, ToggleTodoMessage):
            await self._handle_toggle_todo(msg)
        elif isinstance(msg, DeleteTodoMessage):
            await self._handle_delete_todo(msg)
        elif isinstance(msg, ClearCompletedTodosMessage):
            await self._handle_clear_completed_todos()
        elif isinstance(msg, ExtractMeetingTodosMessage):
            await self._handle_extract_meeting_todos()
        elif isinstance(msg, ChatSendMessage):
            await self._handle_chat_send(msg)
        elif isinstance(msg, ChatResetMessage):
            await self._handle_chat_reset()

    async def _handle_set_stt_config(self, msg: SetSttConfigMessage) -> None:
        new_model = STT_MODELS.get(msg.profile) if msg.profile else None
        self.stt.configure_stt(
            model=new_model,
            language=msg.language,
            update_language=msg.language is not None,
            preferred_languages=msg.preferred_languages,
        )
        # Refresh dynamic language guidance in system prompt when preferred_languages changes
        if msg.preferred_languages is not None:
            self.system_prompt = build_system_prompt(
                self.config.user_name,
                self.config.user_bio,
                self.config.preferred_languages,
            )
            if self.config.stt_backend != "mock":
                try:
                    await self.provider.close()
                    await self.provider.start_session(self.system_prompt)
                except Exception as exc:
                    logger.warning("Failed to refresh provider session for new languages: %s", exc)

        # Persist language preferences cleanly when running outside mock tests
        if self.config.stt_backend != "mock":
            to_save: dict[str, str | list[str]] = {}
            if msg.language is not None:
                to_save["stt_language"] = self.config.stt_language or "auto"
            if msg.preferred_languages is not None:
                to_save["preferred_languages"] = list(self.config.preferred_languages)
            if new_model:
                to_save["stt_model"] = new_model
            if to_save:
                persist_config_values(to_save, self.config.config_path)

        if new_model and self.config.stt_backend != "mock":
            warm_task = asyncio.create_task(self.stt.warmup())
            self._stt_tasks.add(warm_task)
            warm_task.add_done_callback(self._stt_tasks.discard)
        await self.broadcast(self.build_status())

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
        if question and self.todo_store is not None:
            inline_task = detect_inline_todo_intent(question)
            if inline_task:
                _, added = self.todo_store.add_todos([inline_task], source="chat")
                if self.obsidian is not None and self.todo_store.file_path.exists():
                    self.obsidian.index_file(self.todo_store.file_path)
                await self.broadcast(self.build_todos_update(added_count=added))
                await self.broadcast(self.build_status())
                await self.broadcast(self.build_notes_list())
                turn_id = uuid.uuid4().hex[:10]
                confirm = f"Added to To-Do list (`Tasks.md`): **{inline_task}**"
                await self.broadcast(
                    AnswerStartMessage(
                        turn_id=turn_id,
                        provider=self.provider.name,
                        trigger_reason="todo_added",
                        question=question,
                        cited_notes=["Tasks"],
                    )
                )
                await self.broadcast(AnswerDoneMessage(turn_id=turn_id, full_text=confirm, latency_ms=5))
                return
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
            await self.broadcast(self.build_todos_update())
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
            await self.broadcast(self.build_todos_update())
        except Exception as exc:
            await self.broadcast(ErrorMessage(message=f"Could not delete note: {exc}"))

    async def _sync_todo_file(self) -> None:
        if self.obsidian is not None and self.todo_store is not None and self.todo_store.file_path.exists():
            self.obsidian.index_file(self.todo_store.file_path)

    async def _handle_add_todo(self, msg: AddTodoMessage) -> None:
        if self.todo_store is None:
            await self.broadcast(ErrorMessage(message="No Obsidian vault configured."))
            return
        _, added = self.todo_store.add_todos([msg.text], source=msg.source)
        await self._sync_todo_file()
        await self.broadcast(self.build_todos_update(added_count=added))
        await self.broadcast(self.build_status())
        await self.broadcast(self.build_notes_list())

    async def _handle_toggle_todo(self, msg: ToggleTodoMessage) -> None:
        if self.todo_store is None:
            return
        self.todo_store.toggle_todo(msg.id)
        await self._sync_todo_file()
        await self.broadcast(self.build_todos_update())

    async def _handle_delete_todo(self, msg: DeleteTodoMessage) -> None:
        if self.todo_store is None:
            return
        self.todo_store.delete_todo(msg.id)
        await self._sync_todo_file()
        await self.broadcast(self.build_todos_update())

    async def _handle_clear_completed_todos(self) -> None:
        if self.todo_store is None:
            return
        self.todo_store.clear_completed()
        await self._sync_todo_file()
        await self.broadcast(self.build_todos_update())

    async def _handle_extract_meeting_todos(self) -> None:
        if self.todo_store is None:
            await self.broadcast(ErrorMessage(message="No Obsidian vault configured."))
            return

        transcript_lines = [e.format_line() for e in self.stt.transcript.all_entries()]
        qa_lines = [f"Q: {q}\nA: {a}" for q, a in self.qa_history[-10:]]
        if not transcript_lines and not qa_lines:
            await self.broadcast(ErrorMessage(message="No meeting transcript or chat captured yet to extract tasks from."))
            return

        async def _extract() -> None:
            await self.broadcast(self.build_todos_update(extracting=True))
            existing_titles = [t.text for t in self.todo_store.list_todos()] if self.todo_store else []
            prompt = (
                "Extract concrete, actionable TO-DO items for the user from this meeting transcript and Q&A.\n"
                "Rules:\n"
                "- Output ONLY a Markdown checklist (`- [ ] ...`), one concise task per line, in the same language as the meeting.\n"
                "- Include owner/person or deadline if mentioned.\n"
                "- Skip generic discussion points that are not action items.\n"
                "- Do not repeat tasks already in [EXISTING TASKS].\n"
                "- If there are no concrete action items, reply with `NONE`.\n\n"
                f"[EXISTING TASKS]\n" + ("\n".join(f"- {t}" for t in existing_titles) or "(none)") + "\n\n"
                f"[TRANSCRIPT]\n" + ("\n".join(transcript_lines[-80:]) or "(none)") + "\n\n"
                f"[Q&A HIGHLIGHTS]\n" + ("\n\n".join(qa_lines) or "(none)")
            )
            chunks: list[str] = []
            try:
                req = AssistantRequest(prompt=prompt, system_prompt=self.system_prompt)
                async for delta in self.provider.ask_stream(req):
                    chunks.append(delta)
                raw = "".join(chunks)
                extracted = parse_extracted_todos(raw)
                added = 0
                if extracted and self.todo_store is not None:
                    _, added = self.todo_store.add_todos(extracted, source="meeting")
                    await self._sync_todo_file()
                await self.broadcast(self.build_todos_update(extracting=False, added_count=added))
                await self.broadcast(self.build_status())
                await self.broadcast(self.build_notes_list())
            except Exception as exc:
                logger.exception("Failed to extract meeting todos: %s", exc)
                await self.broadcast(self.build_todos_update(extracting=False))
                await self.broadcast(ErrorMessage(message=f"Could not extract tasks: {exc}"))

        task = asyncio.create_task(_extract())
        self._stt_tasks.add(task)
        task.add_done_callback(self._stt_tasks.discard)

    async def _handle_chat_reset(self) -> None:
        if self._chat_task and not self._chat_task.done():
            self._chat_task.cancel()
        self.chat_history.clear()
        await self.broadcast(ChatClearedMessage())

    async def _handle_chat_send(self, msg: ChatSendMessage) -> None:
        prompt = msg.prompt.strip()
        if not prompt:
            return

        # Fast-path explicit inline to-do commands right from personal Chat
        if self.todo_store is not None:
            inline_task = detect_inline_todo_intent(prompt)
            if inline_task:
                _, added = self.todo_store.add_todos([inline_task], source="chat")
                await self._sync_todo_file()
                await self.broadcast(self.build_todos_update(added_count=added))
                await self.broadcast(self.build_status())
                await self.broadcast(self.build_notes_list())
                turn_id = uuid.uuid4().hex[:10]
                confirm = f"Added to To-Do list (`Tasks.md`): **{inline_task}**"
                self.chat_history.append((prompt, confirm))
                await self.broadcast(
                    ChatStartMessage(
                        turn_id=turn_id,
                        provider=self.provider.name,
                        prompt=prompt,
                        cited_notes=["Tasks"],
                    )
                )
                await self.broadcast(ChatDoneMessage(turn_id=turn_id, full_text=confirm, latency_ms=5))
                return

        if self._chat_task and not self._chat_task.done():
            self._chat_task.cancel()

        vault_hits = []
        if msg.use_brain and self.obsidian is not None:
            min_rel = select_vault_relevance_threshold(prompt)
            vault_hits = self.obsidian.search(
                prompt,
                top_k=self.config.obsidian_top_k,
                min_relevance=min_rel,
            )
        cited_notes = [h.title for h in vault_hits]

        sections: list[str] = [
            "Mode: Direct 1-on-1 personal chat with the user (NOT a live meeting cue). "
            "Reply naturally, clearly, and helpfully in the same language as the user's message. "
            "Use clean Markdown formatting when useful."
        ]
        if vault_hits:
            notes_block = "\n\n".join(
                f"### [[{h.title}]] ({h.rel_path})\n{h.snippet}" for h in vault_hits
            )
            sections.append(f"[RELEVANT OBSIDIAN NOTES]\n{notes_block}")

        screen_b64: str | None = None
        screen_path: Path | None = None
        if msg.include_screen and (self.screen.ocr_text or self.screen.image_jpeg_b64):
            header = f"{self.screen.app_name} — {self.screen.window_title}".strip(" —")
            ocr = self.screen.ocr_text.strip()[:1800]
            sections.append(f"[CURRENT SCREEN: {header}]\n{ocr or '(image attached)'}")
            screen_b64 = self.screen.image_jpeg_b64
            screen_path = self.screen.image_path

        if self.chat_history:
            recent_turns = "\n\n".join(
                f"User: {u}\nAssistant: {a}" for u, a in self.chat_history[-10:]
            )
            sections.append(f"[RECENT CHAT HISTORY]\n{recent_turns}")

        sections.append(f"[USER MESSAGE]\n{prompt}")
        full_prompt = "\n\n".join(sections)

        turn_id = uuid.uuid4().hex[:10]
        provider = self.provider
        req = AssistantRequest(
            prompt=full_prompt,
            system_prompt=self.system_prompt,
            image_jpeg_b64=screen_b64,
            image_path=screen_path,
        )

        async def _run_chat() -> None:
            started = time.perf_counter()
            chunks: list[str] = []
            await self.broadcast(
                ChatStartMessage(
                    turn_id=turn_id,
                    provider=provider.name,
                    prompt=prompt,
                    cited_notes=cited_notes,
                )
            )
            try:
                async for delta in provider.ask_stream(req):
                    chunks.append(delta)
                    await self.broadcast(ChatDeltaMessage(turn_id=turn_id, delta=delta))
                full_text = "".join(chunks).strip()
                latency_ms = int((time.perf_counter() - started) * 1000)
                if full_text:
                    self.chat_history.append((prompt, full_text))
                    if len(self.chat_history) > 30:
                        self.chat_history = self.chat_history[-30:]
                await self.broadcast(
                    ChatDoneMessage(turn_id=turn_id, full_text=full_text, latency_ms=latency_ms)
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Personal chat failed: %s", exc)
                await self.broadcast(ErrorMessage(message=f"Chat error: {exc}"))

        self._chat_task = asyncio.create_task(_run_chat())
        if self.config.stt_backend == "mock":
            await self._chat_task

    async def _handle_knowledge_ask(self, msg: KnowledgeAskMessage) -> None:
        if self.obsidian is None or self.config.obsidian_vault_path is None:
            await self.broadcast(ErrorMessage(message="No Obsidian vault configured. Set your vault first."))
            return
        prompt = msg.prompt.strip()
        if not prompt:
            return

        # Fast-path explicit inline to-do commands from Knowledge chat too
        if self.todo_store is not None:
            inline_task = detect_inline_todo_intent(prompt)
            if inline_task:
                _, added = self.todo_store.add_todos([inline_task], source="chat")
                await self._sync_todo_file()
                await self.broadcast(self.build_todos_update(added_count=added))
                await self.broadcast(self.build_status())
                await self.broadcast(self.build_notes_list())
                turn_id = uuid.uuid4().hex[:10]
                await self.broadcast(
                    KnowledgeStartMessage(turn_id=turn_id, provider=self.provider.name, prompt=prompt)
                )
                await self.broadcast(
                    KnowledgeDoneMessage(
                        turn_id=turn_id,
                        full_text=f"Added to `Tasks.md`: **{inline_task}**",
                        latency_ms=5,
                    )
                )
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
                await self.broadcast(self.build_todos_update())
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
