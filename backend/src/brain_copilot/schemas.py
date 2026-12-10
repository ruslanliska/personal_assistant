from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

from brain_copilot.config import ProviderName

AudioChannel = Literal["them", "me"]


# --- Client -> Server Messages ---


class AudioChunkMessage(BaseModel):
    type: Literal["audio_chunk"] = "audio_chunk"
    channel: AudioChannel
    sample_rate: int = 16000
    pcm16_b64: str


class ScreenUpdateMessage(BaseModel):
    type: Literal["screen_update"] = "screen_update"
    window_title: str = ""
    app_name: str = ""
    ocr_text: str = ""
    image_jpeg_b64: str | None = None
    frame_hash: str = ""


class ManualAskMessage(BaseModel):
    type: Literal["manual_ask"] = "manual_ask"
    prompt: str | None = None
    include_screen: bool = True
    action: Literal["answer", "suggest_questions", "live_notes", "risks_clarify"] = "answer"


class SetProviderMessage(BaseModel):
    type: Literal["set_provider"] = "set_provider"
    provider: ProviderName
    model: str | None = None


class SetAutoAnswerMessage(BaseModel):
    type: Literal["set_auto_answer"] = "set_auto_answer"
    enabled: bool


class SetListeningMessage(BaseModel):
    type: Literal["set_listening"] = "set_listening"
    live: bool


class SetSttConfigMessage(BaseModel):
    type: Literal["set_stt_config"] = "set_stt_config"
    language: str | None = None
    preferred_languages: list[str] | None = None
    profile: Literal["fast", "accurate"] | None = None


class SetVaultPathMessage(BaseModel):
    type: Literal["set_vault_path"] = "set_vault_path"
    path: str


class ResetMeetingMessage(BaseModel):
    type: Literal["reset_meeting"] = "reset_meeting"


class SaveMeetingNotesMessage(BaseModel):
    type: Literal["save_meeting_notes"] = "save_meeting_notes"
    title: str | None = None


class KnowledgeAskMessage(BaseModel):
    type: Literal["knowledge_ask"] = "knowledge_ask"
    prompt: str
    include_meeting: bool = False


class ListNotesMessage(BaseModel):
    type: Literal["list_notes"] = "list_notes"


class DeleteNoteMessage(BaseModel):
    type: Literal["delete_note"] = "delete_note"
    rel_path: str


class ListTodosMessage(BaseModel):
    type: Literal["list_todos"] = "list_todos"


class AddTodoMessage(BaseModel):
    type: Literal["add_todo"] = "add_todo"
    text: str
    source: Literal["manual", "chat", "meeting"] = "manual"


class ToggleTodoMessage(BaseModel):
    type: Literal["toggle_todo"] = "toggle_todo"
    id: str


class DeleteTodoMessage(BaseModel):
    type: Literal["delete_todo"] = "delete_todo"
    id: str


class ClearCompletedTodosMessage(BaseModel):
    type: Literal["clear_completed_todos"] = "clear_completed_todos"


class ExtractMeetingTodosMessage(BaseModel):
    type: Literal["extract_meeting_todos"] = "extract_meeting_todos"


class ChatSendMessage(BaseModel):
    type: Literal["chat_send"] = "chat_send"
    prompt: str
    use_brain: bool = True
    include_screen: bool = False


class ChatResetMessage(BaseModel):
    type: Literal["chat_reset"] = "chat_reset"


class PingMessage(BaseModel):
    type: Literal["ping"] = "ping"


ClientMessage = Annotated[
    Union[
        AudioChunkMessage,
        ScreenUpdateMessage,
        ManualAskMessage,
        SetProviderMessage,
        SetAutoAnswerMessage,
        SetListeningMessage,
        SetSttConfigMessage,
        SetVaultPathMessage,
        ResetMeetingMessage,
        SaveMeetingNotesMessage,
        KnowledgeAskMessage,
        ListNotesMessage,
        DeleteNoteMessage,
        ListTodosMessage,
        AddTodoMessage,
        ToggleTodoMessage,
        DeleteTodoMessage,
        ClearCompletedTodosMessage,
        ExtractMeetingTodosMessage,
        ChatSendMessage,
        ChatResetMessage,
        PingMessage,
    ],
    Field(discriminator="type"),
]


# --- Server -> Client Messages ---


class StatusMessage(BaseModel):
    type: Literal["status"] = "status"
    provider: ProviderName
    model: str = "haiku"
    available_providers: list[ProviderName]
    available_models: dict[str, list[str]] = Field(default_factory=dict)
    auto_answer: bool
    vault_path: str | None = None
    indexed_notes: int = 0
    stt_ready: bool = True
    stt_language: str = "auto"
    preferred_languages: list[str] = Field(default_factory=lambda: ["uk", "en"])
    available_languages: dict[str, str] = Field(default_factory=dict)
    stt_profile: str = "fast"
    meeting_active: bool = True


class TranscriptMessage(BaseModel):
    type: Literal["transcript"] = "transcript"
    id: str
    channel: AudioChannel
    text: str
    timestamp: float


class ScreenAckMessage(BaseModel):
    type: Literal["screen_ack"] = "screen_ack"
    app_name: str
    window_title: str
    ocr_chars: int
    has_image: bool


class AnswerStartMessage(BaseModel):
    type: Literal["answer_start"] = "answer_start"
    turn_id: str
    provider: ProviderName
    trigger_reason: str
    question: str
    cited_notes: list[str] = Field(default_factory=list)


class AnswerDeltaMessage(BaseModel):
    type: Literal["answer_delta"] = "answer_delta"
    turn_id: str
    delta: str


class AnswerDoneMessage(BaseModel):
    type: Literal["answer_done"] = "answer_done"
    turn_id: str
    full_text: str
    latency_ms: int


class AnswerCancelledMessage(BaseModel):
    type: Literal["answer_cancelled"] = "answer_cancelled"
    turn_id: str


class NotesSavedMessage(BaseModel):
    type: Literal["notes_saved"] = "notes_saved"
    path: str


class VaultNoteMeta(BaseModel):
    rel_path: str
    title: str
    tags: list[str] = Field(default_factory=list)
    size: int = 0
    mtime: float = 0.0


class KnowledgeNotesMessage(BaseModel):
    type: Literal["knowledge_notes"] = "knowledge_notes"
    notes: list[VaultNoteMeta] = Field(default_factory=list)


class KnowledgeStartMessage(BaseModel):
    type: Literal["knowledge_start"] = "knowledge_start"
    turn_id: str
    provider: ProviderName
    prompt: str


class KnowledgeDeltaMessage(BaseModel):
    type: Literal["knowledge_delta"] = "knowledge_delta"
    turn_id: str
    delta: str


class KnowledgeDoneMessage(BaseModel):
    type: Literal["knowledge_done"] = "knowledge_done"
    turn_id: str
    full_text: str
    latency_ms: int
    trashed_notes: list[str] = Field(default_factory=list)


class TodoItemSchema(BaseModel):
    id: str
    text: str
    done: bool = False
    source: str = "manual"
    date: str = ""


class TodosUpdateMessage(BaseModel):
    type: Literal["todos_update"] = "todos_update"
    todos: list[TodoItemSchema] = Field(default_factory=list)
    extracting: bool = False
    added_count: int = 0


class ChatStartMessage(BaseModel):
    type: Literal["chat_start"] = "chat_start"
    turn_id: str
    provider: ProviderName
    prompt: str
    cited_notes: list[str] = Field(default_factory=list)


class ChatDeltaMessage(BaseModel):
    type: Literal["chat_delta"] = "chat_delta"
    turn_id: str
    delta: str


class ChatDoneMessage(BaseModel):
    type: Literal["chat_done"] = "chat_done"
    turn_id: str
    full_text: str
    latency_ms: int


class ChatClearedMessage(BaseModel):
    type: Literal["chat_cleared"] = "chat_cleared"


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    message: str


class PongMessage(BaseModel):
    type: Literal["pong"] = "pong"
