from __future__ import annotations

import asyncio
import base64
import logging
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from brain_copilot.config import AppConfig
from brain_copilot.schemas import AudioChannel

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000

_HALLUCINATION_PHRASES = frozenset(
    {
        "",
        ".",
        "...",
        "you",
        "thank you",
        "thank you.",
        "thanks for watching",
        "thanks for watching.",
        "thank you for watching.",
        "bye.",
        "bye",
        "[blank_audio]",
        "(blank audio)",
        "[silence]",
    }
)


@dataclass(slots=True)
class AudioUtterance:
    channel: AudioChannel
    audio: np.ndarray  # float32 mono at 16 kHz
    duration_s: float
    timestamp: float


@dataclass(slots=True)
class TranscriptEntry:
    id: str
    channel: AudioChannel
    text: str
    timestamp: float

    def format_line(self) -> str:
        speaker = "Them" if self.channel == "them" else "Me"
        return f"[{speaker}] {self.text}"


class Transcriber(Protocol):
    def transcribe(self, audio_f32: np.ndarray) -> str: ...


class MockTranscriber:
    """Deterministic lightweight transcriber for testing and dry runs."""

    def transcribe(self, audio_f32: np.ndarray) -> str:
        dur = len(audio_f32) / TARGET_SAMPLE_RATE
        return f"(mock speech {dur:.1f}s)"


_LANGUAGE_PROMPTS: dict[str, str] = {
    "uk": "Розмова українською мовою.",
    "en": "Technical meeting and interview in English.",
    "de": "Technisches Gespräch auf Deutsch.",
    "pl": "Rozmowa techniczna po polsku.",
    "es": "Reunión técnica en español.",
    "fr": "Réunion technique en français.",
    "it": "Riunione tecnica in italiano.",
    "pt": "Reunião técnica em português.",
    "nl": "Technisch gesprek in het Nederlands.",
    "cs": "Technická schůzka v češtině.",
    "ja": "日本語の技術ミーティング。",
    "ko": "한국어 기술 미팅.",
    "zh": "中文技术会议。",
    "tr": "Türkçe teknik toplantı.",
}


def build_whisper_initial_prompt(language: str | None, preferred_languages: list[str]) -> str | None:
    """Dynamically assemble Whisper's initial_prompt from active or preferred languages."""
    codes = [language] if (language and language != "auto") else [c for c in preferred_languages if c and c != "auto"]
    snippets: list[str] = []
    for code in codes:
        snippet = _LANGUAGE_PROMPTS.get(code.lower())
        if snippet:
            snippets.append(snippet)
    return " ".join(snippets) if snippets else None


class MlxWhisperTranscriber:
    """Apple Silicon local MLX Whisper transcriber (serialized for Metal safety)."""

    def __init__(
        self,
        model: str,
        language: str | None = None,
        preferred_languages: list[str] | None = None,
    ) -> None:
        self.model = model
        self.language = None if (not language or language == "auto") else language.strip().lower()
        self.preferred_languages = list(preferred_languages or ["uk", "en"])
        self._resolved_path: str | None = None
        self._loaded = False

    def configure(
        self,
        *,
        model: str | None = None,
        language: str | None = None,
        update_language: bool = False,
        preferred_languages: list[str] | None = None,
    ) -> None:
        if model and model != self.model:
            self.model = model
            self._resolved_path = None
            self._loaded = False
        if update_language:
            self.language = None if (not language or language.strip().lower() == "auto") else language.strip().lower()
        if preferred_languages is not None:
            cleaned = [c.strip().lower() for c in preferred_languages if c.strip() and c.strip().lower() != "auto"]
            self.preferred_languages = cleaned or ["en"]

    def _resolve_model_path(self) -> str:
        if self._resolved_path is not None:
            return self._resolved_path
        from pathlib import Path

        if Path(self.model).exists():
            self._resolved_path = self.model
            return self._resolved_path
        try:
            from huggingface_hub import snapshot_download

            try:
                self._resolved_path = snapshot_download(self.model, local_files_only=True)
            except Exception:
                self._resolved_path = snapshot_download(self.model)
        except Exception:
            self._resolved_path = self.model
        return self._resolved_path

    def transcribe(self, audio_f32: np.ndarray) -> str:
        import mlx_whisper

        model_path = self._resolve_model_path()
        kwargs: dict = {
            "path_or_hf_repo": model_path,
            "condition_on_previous_text": False,
            "fp16": True,
            "temperature": 0.0,
            "no_speech_threshold": 0.6,
        }
        prompt = build_whisper_initial_prompt(self.language, self.preferred_languages)
        if prompt:
            kwargs["initial_prompt"] = prompt
        if self.language:
            kwargs["language"] = self.language

        result = mlx_whisper.transcribe(audio_f32, **kwargs)
        self._loaded = True
        text = str(result.get("text", "")).strip()
        if text.lower() in _HALLUCINATION_PHRASES:
            return ""
        return text


def decode_pcm16_b64(pcm16_b64: str, sample_rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    """Decode base64 little-endian int16 mono PCM into float32 mono at 16 kHz."""
    raw = base64.b64decode(pcm16_b64)
    if len(raw) < 2:
        return np.empty(0, dtype=np.float32)
    usable = len(raw) - (len(raw) % 2)
    samples = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
    if sample_rate == TARGET_SAMPLE_RATE or samples.size == 0:
        return samples

    # Simple linear resample to 16 kHz
    ratio = TARGET_SAMPLE_RATE / float(sample_rate)
    out_len = max(1, int(round(samples.size * ratio)))
    x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=out_len, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


class ChannelVADBuffer:
    """Segments a continuous mono 16 kHz stream into discrete spoken utterances."""

    def __init__(
        self,
        channel: AudioChannel,
        *,
        rms_threshold: float = 0.012,
        silence_ms: int = 750,
        min_speech_ms: int = 350,
        max_utterance_s: float = 15.0,
        preroll_ms: int = 250,
    ) -> None:
        self.channel = channel
        self.rms_threshold = rms_threshold
        self.silence_samples = int(TARGET_SAMPLE_RATE * silence_ms / 1000)
        self.min_speech_samples = int(TARGET_SAMPLE_RATE * min_speech_ms / 1000)
        self.max_utterance_samples = int(TARGET_SAMPLE_RATE * max_utterance_s)
        self.preroll_samples = int(TARGET_SAMPLE_RATE * preroll_ms / 1000)

        self._preroll: deque[np.ndarray] = deque()
        self._preroll_len = 0
        self._active_chunks: list[np.ndarray] = []
        self._active_samples = 0
        self._speech_samples = 0
        self._trailing_silence = 0
        self._in_speech = False
        self._noise_floor = rms_threshold * 0.5

    def push(self, samples: np.ndarray, now: float | None = None) -> list[AudioUtterance]:
        if samples.size == 0:
            return []

        ts = now if now is not None else time.time()
        emitted: list[AudioUtterance] = []

        # Process in 30ms subframes (480 samples at 16 kHz) for crisp utterance boundaries
        frame_size = 480
        offset = 0
        while offset < samples.size:
            frame = samples[offset : offset + frame_size]
            offset += frame_size
            rms = float(np.sqrt(np.mean(frame * frame))) if frame.size else 0.0
            dynamic_thresh = max(self.rms_threshold, self._noise_floor * 2.2)
            is_speech = rms >= dynamic_thresh

            if not self._in_speech:
                if is_speech:
                    self._in_speech = True
                    self._active_chunks = list(self._preroll)
                    self._active_samples = self._preroll_len
                    self._preroll.clear()
                    self._preroll_len = 0
                    self._active_chunks.append(frame)
                    self._active_samples += frame.size
                    self._speech_samples = frame.size
                    self._trailing_silence = 0
                else:
                    # Slowly adapt noise floor on silence
                    self._noise_floor = self._noise_floor * 0.98 + rms * 0.02
                    self._preroll.append(frame)
                    self._preroll_len += frame.size
                    while self._preroll_len > self.preroll_samples and self._preroll:
                        dropped = self._preroll.popleft()
                        self._preroll_len -= dropped.size
            else:
                self._active_chunks.append(frame)
                self._active_samples += frame.size
                if is_speech:
                    self._speech_samples += frame.size
                    self._trailing_silence = 0
                else:
                    self._trailing_silence += frame.size

                hit_silence = self._trailing_silence >= self.silence_samples
                hit_max = self._active_samples >= self.max_utterance_samples
                if hit_silence or hit_max:
                    utt = self._finalize(ts)
                    if utt is not None:
                        emitted.append(utt)

        return emitted

    def flush(self, now: float | None = None) -> AudioUtterance | None:
        if not self._in_speech:
            return None
        return self._finalize(now if now is not None else time.time())

    def _finalize(self, ts: float) -> AudioUtterance | None:
        chunks = self._active_chunks
        speech_samples = self._speech_samples
        self._active_chunks = []
        self._active_samples = 0
        self._speech_samples = 0
        self._trailing_silence = 0
        self._in_speech = False

        if speech_samples < self.min_speech_samples or not chunks:
            return None

        audio = np.concatenate(chunks).astype(np.float32)
        return AudioUtterance(
            channel=self.channel,
            audio=audio,
            duration_s=audio.size / float(TARGET_SAMPLE_RATE),
            timestamp=ts,
        )

    def reset(self) -> None:
        self._preroll.clear()
        self._preroll_len = 0
        self._active_chunks.clear()
        self._active_samples = 0
        self._speech_samples = 0
        self._trailing_silence = 0
        self._in_speech = False


class TranscriptBuffer:
    """Stores full meeting transcript and exposes a rolling recent window."""

    def __init__(self, window_s: float = 120.0) -> None:
        self.window_s = window_s
        self._entries: list[TranscriptEntry] = []

    def add(self, channel: AudioChannel, text: str, timestamp: float | None = None) -> TranscriptEntry:
        entry = TranscriptEntry(
            id=uuid.uuid4().hex[:10],
            channel=channel,
            text=text.strip(),
            timestamp=timestamp if timestamp is not None else time.time(),
        )
        self._entries.append(entry)
        return entry

    def recent(self, window_s: float | None = None, now: float | None = None) -> list[TranscriptEntry]:
        w = window_s if window_s is not None else self.window_s
        cutoff = (now if now is not None else time.time()) - w
        return [e for e in self._entries if e.timestamp >= cutoff]

    def all_entries(self) -> list[TranscriptEntry]:
        return list(self._entries)

    def format_recent(self, window_s: float | None = None, now: float | None = None) -> str:
        items = self.recent(window_s=window_s, now=now)
        if not items:
            return "(No recent speech transcribed yet.)"
        return "\n".join(e.format_line() for e in items)

    def clear(self) -> None:
        self._entries.clear()


class DualChannelSTTEngine:
    """Manages independent [Them] and [Me] VAD buffers and serialized MLX transcription."""

    def __init__(self, config: AppConfig, transcriber: Transcriber | None = None) -> None:
        self.config = config
        if transcriber is not None:
            self._transcriber: Transcriber = transcriber
        elif config.stt_backend == "mock":
            self._transcriber = MockTranscriber()
        else:
            self._transcriber = MlxWhisperTranscriber(
                model=config.stt_model,
                language=config.stt_language,
                preferred_languages=config.preferred_languages,
            )

        self._buffers: dict[AudioChannel, ChannelVADBuffer] = {
            "them": ChannelVADBuffer(
                "them",
                rms_threshold=config.vad_rms_threshold,
                silence_ms=config.vad_silence_ms,
                min_speech_ms=config.vad_min_speech_ms,
                max_utterance_s=config.vad_max_utterance_s,
            ),
            "me": ChannelVADBuffer(
                "me",
                rms_threshold=config.vad_rms_threshold,
                silence_ms=config.vad_silence_ms,
                min_speech_ms=config.vad_min_speech_ms,
                max_utterance_s=config.vad_max_utterance_s,
            ),
        }
        self.transcript = TranscriptBuffer(window_s=config.transcript_window_s)
        self._last_them_speech_at: float = 0.0
        self._last_them_rms: float = 0.0
        # Single worker thread guarantees MLX Metal calls never contend across threads
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx-stt")

    def push_pcm16_b64(
        self,
        channel: AudioChannel,
        pcm16_b64: str,
        sample_rate: int = TARGET_SAMPLE_RATE,
    ) -> list[AudioUtterance]:
        """Fast non-blocking VAD segmentation with cross-channel speaker echo suppression."""
        samples = decode_pcm16_b64(pcm16_b64, sample_rate=sample_rate)
        if samples.size == 0:
            return []

        now = time.time()
        rms = float(np.sqrt(np.mean(samples * samples)))
        if channel == "them":
            if rms >= self.config.vad_rms_threshold:
                self._last_them_speech_at = now
                self._last_them_rms = rms
        elif channel == "me":
            # Duck speaker-to-mic bleed when [Them] is actively loud so we don't transcribe echo twice
            if (
                self.config.stt_backend != "mock"
                and (now - self._last_them_speech_at) < 0.45
                and rms < self._last_them_rms * 1.35
            ):
                samples = np.zeros_like(samples)

        return self._buffers[channel].push(samples, now=now)

    async def transcribe_utterance(self, utt: AudioUtterance) -> TranscriptEntry | None:
        """Transcribe a single segmented utterance on the dedicated Metal STT worker."""
        loop = asyncio.get_running_loop()
        try:
            text = await loop.run_in_executor(self._executor, self._transcriber.transcribe, utt.audio)
        except Exception as exc:
            logger.exception("STT transcription failed on channel %s: %s", utt.channel, exc)
            return None
        cleaned = text.strip()
        if not cleaned:
            return None
        return self.transcript.add(utt.channel, cleaned, timestamp=utt.timestamp)

    def configure_stt(
        self,
        *,
        model: str | None = None,
        language: str | None = None,
        update_language: bool = False,
        preferred_languages: list[str] | None = None,
    ) -> None:
        if model:
            self.config.stt_model = model
        if update_language:
            self.config.stt_language = None if (not language or language.strip().lower() == "auto") else language.strip().lower()
        if preferred_languages is not None:
            cleaned = [c.strip().lower() for c in preferred_languages if c.strip() and c.strip().lower() != "auto"]
            self.config.preferred_languages = cleaned or ["en"]
        if isinstance(self._transcriber, MlxWhisperTranscriber):
            self._transcriber.configure(
                model=model,
                language=language,
                update_language=update_language,
                preferred_languages=preferred_languages,
            )

    async def warmup(self) -> None:
        """Pre-load the local Whisper weights into Metal memory on startup."""
        if self.config.stt_backend == "mock":
            return
        loop = asyncio.get_running_loop()
        silence = np.zeros(TARGET_SAMPLE_RATE, dtype=np.float32)
        try:
            await loop.run_in_executor(self._executor, self._transcriber.transcribe, silence)
            logger.info("Local MLX Whisper model warmed up (%s)", self.config.stt_model)
        except Exception as exc:
            logger.warning("MLX Whisper warmup failed: %s", exc)

    async def ingest_pcm16_b64(
        self,
        channel: AudioChannel,
        pcm16_b64: str,
        sample_rate: int = TARGET_SAMPLE_RATE,
    ) -> list[TranscriptEntry]:
        utterances = self.push_pcm16_b64(channel, pcm16_b64, sample_rate=sample_rate)
        if not utterances:
            return []

        entries: list[TranscriptEntry] = []
        for utt in utterances:
            entry = await self.transcribe_utterance(utt)
            if entry is not None:
                entries.append(entry)
        return entries

    def reset(self) -> None:
        for buf in self._buffers.values():
            buf.reset()
        self.transcript.clear()

    def close(self) -> None:
        self._executor.shutdown(wait=False)
