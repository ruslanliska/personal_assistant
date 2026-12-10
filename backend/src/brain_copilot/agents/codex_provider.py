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
class CodexEvent:
    kind: str  # "thread" | "message" | "done" | "error" | "ignore"
    text: str = ""


def parse_codex_json_line(raw_line: str) -> CodexEvent:
    """Parse one JSONL line emitted by `codex exec --json` or `codex exec resume --json`."""
    line = raw_line.strip()
    if not line or not line.startswith("{"):
        return CodexEvent("ignore")
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return CodexEvent("ignore")

    ev_type = obj.get("type")
    if ev_type == "thread.started":
        tid = str(obj.get("thread_id", "")).strip()
        return CodexEvent("thread", tid) if tid else CodexEvent("ignore")

    if ev_type in ("item.updated", "item.completed"):
        item = obj.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            text = str(item.get("text", ""))
            if text:
                return CodexEvent("message", text)
        return CodexEvent("ignore")

    if ev_type == "turn.completed":
        return CodexEvent("done")

    if ev_type in ("error", "turn.failed"):
        err = obj.get("message") or obj.get("error") or "Codex CLI turn failed"
        return CodexEvent("error", str(err))

    return CodexEvent("ignore")


class CodexCLIProvider:
    """Codex CLI answering provider using `codex exec --json` and `codex exec resume`."""

    name: ProviderName = "codex"

    def __init__(
        self,
        *,
        model: str | None = None,
        vault_path: Path | None = None,
        binary: str | None = None,
    ) -> None:
        self.model = model
        self.vault_path = vault_path
        self.binary = binary or shutil.which("codex") or "codex"
        self._thread_id: str | None = None
        self._system_prompt: str = ""
        self._turn_lock = asyncio.Lock()

    def build_command(self, request: AssistantRequest) -> tuple[list[str], str]:
        if self._thread_id:
            cmd = [self.binary, "exec", "resume", self._thread_id, "--json", "--skip-git-repo-check"]
            if self.model:
                cmd.extend(["-m", self.model])
            if request.image_path and request.image_path.exists():
                cmd.extend(["-i", str(request.image_path)])
            cmd.append("-")
            return cmd, request.prompt

        cmd = [self.binary, "exec", "--json", "-s", "read-only", "--skip-git-repo-check"]
        if self.model:
            cmd.extend(["-m", self.model])
        if self.vault_path and self.vault_path.is_dir():
            cmd.extend(["-C", str(self.vault_path)])
        if request.image_path and request.image_path.exists():
            cmd.extend(["-i", str(request.image_path)])
        cmd.append("-")
        full_prompt = f"{request.system_prompt or self._system_prompt}\n\n---\n\n{request.prompt}"
        return cmd, full_prompt

    async def start_session(self, system_prompt: str) -> None:
        self._system_prompt = system_prompt

    async def ask_stream(self, request: AssistantRequest) -> AsyncIterator[str]:
        async with self._turn_lock:
            cmd, prompt_text = self.build_command(request)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT,
            )
            assert proc.stdin is not None
            assert proc.stdout is not None

            proc.stdin.write(prompt_text.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()

            emitted_len = 0
            try:
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    ev = parse_codex_json_line(raw.decode("utf-8", errors="replace"))
                    if ev.kind == "thread":
                        self._thread_id = ev.text
                    elif ev.kind == "message":
                        if len(ev.text) > emitted_len:
                            delta = ev.text[emitted_len:]
                            emitted_len = len(ev.text)
                            yield delta
                    elif ev.kind == "error":
                        raise RuntimeError(ev.text)
                    elif ev.kind == "done":
                        break
            except asyncio.CancelledError:
                if proc.returncode is None:
                    proc.terminate()
                raise
            finally:
                rc = await proc.wait()
                if rc != 0 and emitted_len == 0 and proc.stderr:
                    err = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                    raise RuntimeError(err or f"codex exec exited with status {rc}")

    async def reset_session(self) -> None:
        self._thread_id = None

    async def close(self) -> None:
        self._thread_id = None
