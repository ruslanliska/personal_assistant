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

_STREAM_LIMIT = 4 * 1024 * 1024


@dataclass(slots=True)
class CursorEvent:
    kind: str  # "session" | "delta" | "done" | "error" | "ignore"
    text: str = ""


def parse_cursor_stream_line(raw_line: str) -> CursorEvent:
    """Parse one JSONL line emitted by `cursor agent -p --mode ask --output-format stream-json --stream-partial-output`."""
    line = raw_line.strip()
    if not line:
        return CursorEvent("ignore")
    if not line.startswith("{"):
        if "Authentication required" in line:
            return CursorEvent(
                "error",
                "Cursor Agent needs login. Run `cursor agent login` in Terminal or set CURSOR_API_KEY.",
            )
        return CursorEvent("ignore")

    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return CursorEvent("ignore")

    ev_type = obj.get("type")
    if ev_type == "system" and obj.get("session_id"):
        return CursorEvent("session", str(obj["session_id"]))

    if ev_type == "assistant":
        msg = obj.get("message")
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, list):
                pieces = [
                    str(block.get("text", ""))
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                ]
                joined = "".join(pieces)
                if joined:
                    return CursorEvent("delta", joined)
            elif isinstance(content, str) and content:
                return CursorEvent("delta", content)
        delta = obj.get("delta")
        if isinstance(delta, str) and delta:
            return CursorEvent("delta", delta)
        return CursorEvent("ignore")

    if ev_type == "result":
        if obj.get("is_error"):
            return CursorEvent("error", str(obj.get("result") or "Cursor Agent returned an error"))
        sid = obj.get("session_id") or obj.get("chat_id")
        if sid:
            return CursorEvent("done", str(obj.get("result", "")))
        return CursorEvent("done", str(obj.get("result", "")))

    return CursorEvent("ignore")


class CursorCLIProvider:
    """Cursor CLI answering provider using `cursor agent -p --mode ask --output-format stream-json`."""

    name: ProviderName = "cursor"

    def __init__(
        self,
        *,
        model: str | None = None,
        vault_path: Path | None = None,
        binary: str | None = None,
    ) -> None:
        self.model = model
        self.vault_path = vault_path
        self.binary = binary or shutil.which("cursor") or "cursor"
        self._chat_id: str | None = None
        self._system_prompt: str = ""
        self._turn_lock = asyncio.Lock()

    def build_command(self, request: AssistantRequest) -> list[str]:
        cmd = [
            self.binary,
            "agent",
            "-p",
            "--mode",
            "ask",
            "--output-format",
            "stream-json",
            "--stream-partial-output",
        ]
        if self.model:
            cmd.extend(["--model", self.model])
        if self._chat_id:
            cmd.extend(["--resume", self._chat_id])
            prompt = request.prompt
        else:
            prompt = f"{request.system_prompt or self._system_prompt}\n\n---\n\n{request.prompt}"
        if request.image_path and request.image_path.exists():
            prompt = f"{prompt}\n\n[Screen snapshot saved locally at: {request.image_path}]"
        cmd.append(prompt)
        return cmd

    async def start_session(self, system_prompt: str) -> None:
        self._system_prompt = system_prompt

    async def ask_stream(self, request: AssistantRequest) -> AsyncIterator[str]:
        async with self._turn_lock:
            cmd = self.build_command(request)
            cwd = str(self.vault_path) if (self.vault_path and self.vault_path.is_dir()) else None
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                limit=_STREAM_LIMIT,
            )
            assert proc.stdout is not None

            streamed_any = False
            try:
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace")
                    ev = parse_cursor_stream_line(line)
                    if ev.kind == "session":
                        self._chat_id = ev.text
                    elif ev.kind == "delta":
                        streamed_any = True
                        yield ev.text
                    elif ev.kind == "error":
                        raise RuntimeError(ev.text)
                    elif ev.kind == "done":
                        if not streamed_any and ev.text:
                            yield ev.text
                        break
            except asyncio.CancelledError:
                if proc.returncode is None:
                    proc.terminate()
                raise
            finally:
                rc = await proc.wait()
                if rc != 0 and not streamed_any and proc.stderr:
                    err = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                    if "Authentication required" in err:
                        raise RuntimeError(
                            "Cursor Agent needs login. Run `cursor agent login` in Terminal or set CURSOR_API_KEY."
                        )
                    raise RuntimeError(err or f"cursor agent exited with status {rc}")

    async def reset_session(self) -> None:
        self._chat_id = None

    async def close(self) -> None:
        self._chat_id = None
