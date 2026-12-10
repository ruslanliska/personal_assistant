from __future__ import annotations

import base64

import numpy as np
import pytest

from brain_copilot.audio.stt_engine import (
    TARGET_SAMPLE_RATE,
    ChannelVADBuffer,
    DualChannelSTTEngine,
    TranscriptBuffer,
)
from brain_copilot.config import AppConfig


def _tone_f32(duration_s: float, amplitude: float = 0.25, freq: float = 440.0) -> np.ndarray:
    t = np.arange(int(TARGET_SAMPLE_RATE * duration_s), dtype=np.float32) / TARGET_SAMPLE_RATE
    return (amplitude * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


def _silence_f32(duration_s: float) -> np.ndarray:
    return np.zeros(int(TARGET_SAMPLE_RATE * duration_s), dtype=np.float32)


def _encode_pcm16(audio: np.ndarray) -> str:
    clipped = np.clip(audio, -1.0, 1.0)
    int16 = (clipped * 32767.0).astype("<i2")
    return base64.b64encode(int16.tobytes()).decode("ascii")


def test_vad_segments_utterance_on_pause() -> None:
    vad = ChannelVADBuffer("them", rms_threshold=0.02, silence_ms=300, min_speech_ms=200)
    stream = np.concatenate([_silence_f32(0.2), _tone_f32(0.6), _silence_f32(0.4)])
    utterances = vad.push(stream, now=100.0)
    assert len(utterances) == 1
    assert utterances[0].channel == "them"
    assert utterances[0].duration_s >= 0.6


def test_vad_ignores_brief_blip() -> None:
    vad = ChannelVADBuffer("me", rms_threshold=0.02, silence_ms=300, min_speech_ms=350)
    stream = np.concatenate([_tone_f32(0.1), _silence_f32(0.5)])
    utterances = vad.push(stream, now=100.0)
    assert utterances == []


@pytest.mark.asyncio
async def test_dual_channel_engine_tags_them_and_me() -> None:
    class FixedTranscriber:
        def __init__(self) -> None:
            self.calls = 0

        def transcribe(self, audio_f32: np.ndarray) -> str:
            self.calls += 1
            return "How does our caching layer work?" if self.calls == 1 else "We use Redis."

    cfg = AppConfig(stt_backend="mock", vad_rms_threshold=0.02, vad_silence_ms=250, vad_min_speech_ms=200)
    engine = DualChannelSTTEngine(cfg, transcriber=FixedTranscriber())
    try:
        them_audio = _encode_pcm16(np.concatenate([_tone_f32(0.5), _silence_f32(0.35)]))
        me_audio = _encode_pcm16(np.concatenate([_tone_f32(0.5), _silence_f32(0.35)]))

        e1 = await engine.ingest_pcm16_b64("them", them_audio)
        e2 = await engine.ingest_pcm16_b64("me", me_audio)

        assert len(e1) == 1 and e1[0].channel == "them"
        assert len(e2) == 1 and e2[0].channel == "me"

        formatted = engine.transcript.format_recent()
        assert "[Them] How does our caching layer work?" in formatted
        assert "[Me] We use Redis." in formatted
    finally:
        engine.close()


def test_transcript_buffer_window() -> None:
    buf = TranscriptBuffer(window_s=60.0)
    buf.add("them", "Old line", timestamp=10.0)
    buf.add("me", "Recent line", timestamp=95.0)
    recent = buf.recent(now=100.0)
    assert len(recent) == 1
    assert recent[0].text == "Recent line"
