from __future__ import annotations

import asyncio
import json
import logging
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from brain_copilot.agents.base import AssistantRequest
from brain_copilot.config import ProviderName

logger = logging.getLogger(__name__)

# Claude init JSON lines can exceed asyncio's default 64 KB StreamReader limit.
_STREAM_LIMIT = 10 * 1024 * 1024


@dataclass(slots=True)
class ClaudeEvent:
    kind: str  # "delta" | "done" | "error" | "ignore"
    text: str = ""


def parse_claude_stream_line(raw_line: str) -> ClaudeEvent:
    """Parse one JSONL line emitted by `claude --print --output-format stream-json --verbose --include-partial-messages`."""
    line = raw_line.strip()
    if not line or not line.startswith("{"):
        return ClaudeEvent("ignore")
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return ClaudeEvent("ignore")

    msg_type = obj.get("type")
    if msg_type == "stream_event":
        event = obj.get("event")
        if isinstance(event, dict) and event.get("type") == "content_block_delta":
            delta = event.get("delta")
            if isinstance(delta, dict) and delta.get("type") == "text_delta":
                text = delta.get("text", "")
                if text:
                    return ClaudeEvent("delta", str(text))
        return ClaudeEvent("ignore")

    if msg_type == "result":
        if obj.get("is_error") or str(obj.get("subtype", "")).startswith("error"):
            err_msg = str(obj.get("result") or obj.get("error") or "Claude CLI returned an error")
            return ClaudeEvent("error", err_msg)
        return ClaudeEvent("done", str(obj.get("result", "")))

    return ClaudeEvent("ignore")


def build_claude_user_envelope(request: AssistantRequest) -> str:
    """Serialize a stream-json user message with optional inline JPEG image block."""
    content: list[dict] = []
    if request.image_jpeg_b64:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": request.image_jpeg_b64,
                },
            }
        )
    content.append({"type": "text", "text": request.prompt})
    payload = {
        "type": "user",
        "message": {
            "role": "user",
            "content": content,
        },
    }
    return json.dumps(payload, ensure_ascii=False) + "\n"


class ClaudeCLIProvider:
    """Persistent warm Claude Code CLI subprocess using bidirectional stream-json."""

    name: ProviderName = "claude"

    def __init__(
        self,
        *,
        model: str = "sonnet",
        effort: str = "low",
        vault_path: Path | None = None,
        binary: str | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.vault_path = vault_path
        self.binary = binary or shutil.which("claude") or "claude"
        self._proc: asyncio.subprocess.Process | None = None
        self._system_prompt: str = ""
        self._turn_lock = asyncio.Lock()

    def build_command(self, system_prompt: str) -> list[str]:
        cmd = [
            self.binary,
            "--print",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--safe-mode",
            "--no-session-persistence",
            "--disable-slash-commands",
            "--model",
            self.model,
            "--effort",
            self.effort,
            "--system-prompt",
            system_prompt,
        ]
        if self.vault_path and self.vault_path.is_dir():
            cmd.extend(["--tools", "Read,Grep,Glob", "--add-dir", str(self.vault_path)])
        else:
            cmd.extend(["--tools", ""])
        return cmd

    async def start_session(self, system_prompt: str) -> None:
        self._system_prompt = system_prompt
        if self._proc is not None and self._proc.returncode is None:
            return
        cmd = self.build_command(system_prompt)
        logger.info("Starting persistent Claude CLI session (model=%s, effort=%s)", self.model, self.effort)
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=_STREAM_LIMIT,
        )

    async def warmup(self) -> None:
        """Run a minimal Turn 0 so Claude CLI init & prompt cache are hot before Turn 1."""
        if not self._system_prompt:
            return
        try:
            async for _ in self.ask_stream(
                AssistantRequest(prompt="Acknowledge ready with OK.", system_prompt=self._system_prompt)
            ):
                pass
            logger.info("Claude CLI session warmed up (model=%s)", self.model)
        except Exception as exc:
            logger.debug("Claude CLI warmup skipped: %s", exc)

    async def ask_stream(self, request: AssistantRequest) -> AsyncIterator[str]:
        async with self._turn_lock:
            if self._proc is None or self._proc.returncode is not None:
                await self.start_session(request.system_prompt or self._system_prompt)

            assert self._proc is not None
            assert self._proc.stdin is not None
            assert self._proc.stdout is not None

            envelope = build_claude_user_envelope(request).encode("utf-8")
            self._proc.stdin.write(envelope)
            await self._proc.stdin.drain()

            streamed_any = False
            while True:
                try:
                    raw = await self._proc.stdout.readline()
                except asyncio.CancelledError:
                    # Reset process on cancellation so stdout remains synchronized for the next turn
                    await self.reset_session()
                    raise

                if not raw:
                    stderr_text = ""
                    if self._proc.stderr:
                        try:
                            stderr_bytes = await asyncio.wait_for(self._proc.stderr.read(), timeout=0.5)
                            stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
                        except Exception:
                            pass
                    await self.close()
                    raise RuntimeError(stderr_text or "Claude CLI subprocess exited unexpectedly")

                ev = parse_claude_stream_line(raw.decode("utf-8", errors="replace"))
                if ev.kind == "delta":
                    streamed_any = True
                    yield ev.text
                elif ev.kind == "done":
                    if not streamed_any and ev.text:
                        yield ev.text
                    break
                elif ev.kind == "error":
                    raise RuntimeError(ev.text)

    async def reset_session(self) -> None:
        await self.close()
        if self._system_prompt:
            await self.start_session(self._system_prompt)

    async def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.is_closing():
                proc.stdin.close()
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
        except ProcessLookupError:
            pass
