from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from brain_copilot.agents.base import AssistantRequest
from brain_copilot.audio.stt_engine import TARGET_SAMPLE_RATE
from brain_copilot.config import AppConfig, ProviderName
from brain_copilot.server import create_app


class FakeProvider:
    def __init__(self, name: ProviderName = "claude") -> None:
        self.name: ProviderName = name
        self.requests: list[AssistantRequest] = []

    async def start_session(self, system_prompt: str) -> None:
        pass

    async def ask_stream(self, request: AssistantRequest) -> AsyncIterator[str]:
        self.requests.append(request)
        yield "- Keep Pro tier at $29/month. "
        yield "[[Q3 Roadmap]]"

    async def reset_session(self) -> None:
        pass

    async def close(self) -> None:
        pass


class FixedQuestionTranscriber:
    def transcribe(self, audio_f32: np.ndarray) -> str:
        return "What did we decide on Q3 pricing?"


def _speech_chunk_b64() -> str:
    t = np.arange(int(TARGET_SAMPLE_RATE * 0.5), dtype=np.float32) / TARGET_SAMPLE_RATE
    tone = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)
    silence = np.zeros(int(TARGET_SAMPLE_RATE * 0.4), dtype=np.float32)
    audio = np.concatenate([tone, silence])
    int16 = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2")
    return base64.b64encode(int16.tobytes()).decode("ascii")


def test_websocket_end_to_end_audio_screen_obsidian_and_save(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "Q3 Roadmap.md").write_text("# Q3 Pricing\nPro tier stays $29/month.\n", encoding="utf-8")

    created: dict[str, FakeProvider] = {}

    def fake_factory(name: ProviderName, _cfg: AppConfig, _model: str | None) -> FakeProvider:
        p = FakeProvider(name)
        created[name] = p
        return p

    cfg = AppConfig(
        provider="claude",
        obsidian_vault_path=vault,
        data_dir=tmp_path / "data",
        stt_backend="mock",
        vad_rms_threshold=0.02,
        vad_silence_ms=250,
        vad_min_speech_ms=200,
    )
    app = create_app(cfg, transcriber=FixedQuestionTranscriber(), provider_factory=fake_factory)

    with TestClient(app) as client:
        health = client.get("/health").json()
        assert health["ok"] is True
        assert health["indexed_notes"] == 1

        with client.websocket_connect("/ws") as ws:
            status = ws.receive_json()
            assert status["type"] == "status"
            assert status["provider"] == "claude"
            assert status["model"] == "haiku"
            assert "sonnet" in status["available_models"]["claude"]

            notes_list = ws.receive_json()
            assert notes_list["type"] == "knowledge_notes"
            assert len(notes_list["notes"]) == 1
            assert notes_list["notes"][0]["title"] == "Q3 Roadmap"

            # Send screen context
            ws.send_json(
                {
                    "type": "screen_update",
                    "app_name": "Zoom",
                    "window_title": "Pricing Sync",
                    "ocr_text": "Slide 2: Q3 Tier Comparison",
                    "image_jpeg_b64": base64.b64encode(b"\xff\xd8\xff\xe0test").decode("ascii"),
                    "frame_hash": "abc123",
                }
            )
            ack = ws.receive_json()
            assert ack["type"] == "screen_ack"
            assert ack["has_image"] is True

            # Send system audio asking a question -> triggers auto-answer
            ws.send_json(
                {
                    "type": "audio_chunk",
                    "channel": "them",
                    "sample_rate": 16000,
                    "pcm16_b64": _speech_chunk_b64(),
                }
            )
            msgs = [ws.receive_json() for _ in range(5)]
            types = [m["type"] for m in msgs]
            assert types == ["transcript", "answer_start", "answer_delta", "answer_delta", "answer_done"]
            assert msgs[1]["cited_notes"] == ["Q3 Roadmap"]
            assert "$29/month" in msgs[4]["full_text"]
            assert created["claude"].requests[0].image_jpeg_b64 is not None

            # Switch to Offline mode -> ignores audio/screen updates
            ws.send_json({"type": "set_listening", "live": False})
            offline_status = ws.receive_json()
            assert offline_status["type"] == "status"
            assert offline_status["meeting_active"] is False

            # Switch provider to codex
            ws.send_json({"type": "set_provider", "provider": "codex"})
            switched = ws.receive_json()
            assert switched["type"] == "status"
            assert switched["provider"] == "codex"

            # Save meeting notes back to Obsidian vault
            ws.send_json({"type": "save_meeting_notes", "title": "Pricing Sync"})
            saved = ws.receive_json()
            assert saved["type"] == "notes_saved"
            assert Path(saved["path"]).exists()
            _ = ws.receive_json()  # updated status
            updated_notes = ws.receive_json()
            assert updated_notes["type"] == "knowledge_notes"
            assert len(updated_notes["notes"]) == 2

            # Delete a note safely into .trash
            ws.send_json({"type": "delete_note", "rel_path": "Q3 Roadmap.md"})
            after_del_status = ws.receive_json()
            assert after_del_status["type"] == "status"
            assert after_del_status["indexed_notes"] == 1
            after_del_notes = ws.receive_json()
            assert after_del_notes["type"] == "knowledge_notes"
            assert (vault / ".trash" / "Q3 Roadmap.md").exists()
