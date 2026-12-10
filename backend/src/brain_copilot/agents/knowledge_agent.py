from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

from brain_copilot.agents.claude_provider import parse_claude_stream_line
from brain_copilot.agents.codex_provider import parse_codex_json_line
from brain_copilot.agents.cursor_provider import parse_cursor_stream_line
from brain_copilot.config import AppConfig, ProviderName

logger = logging.getLogger(__name__)

_STREAM_LIMIT = 10 * 1024 * 1024


def build_knowledge_system_prompt(
    vault_path: Path,
    user_name: str = "",
    preferred_languages: list[str] | None = None,
) -> str:
    from brain_copilot.config import STT_LANGUAGE_LABELS

    owner = f" for {user_name}" if user_name else ""
    lang_names = [
        STT_LANGUAGE_LABELS.get(code.lower(), code)
        for code in (preferred_languages or [])
        if code and code.lower() != "auto"
    ]
    lang_note = f" (user's preferred languages: {', '.join(lang_names)})" if lang_names else ""
    return (
        f"You are the Obsidian Brain Curator{owner}.\n"
        f"Your working directory is the user's Obsidian vault: {vault_path}\n\n"
        "Your job is to help the user teach, expand, update, clean, deduplicate, and organize their Obsidian Markdown vault.\n"
        "Rules:\n"
        f"1. Always reply and write notes in the SAME language the user writes in{lang_note}.\n"
        "2. Directly create, edit, and organize `.md` files inside this vault using your file tools. Never touch files outside this vault.\n"
        "3. Use clean Obsidian conventions: concise YAML frontmatter (`tags: [...]`), clear H1/H2 headings, bullet lists, and `[[Wikilinks]]` between related notes.\n"
        "4. To safely delete/remove an obsolete or duplicate note, replace its entire contents with a single line: `<!-- DELETE_NOTE -->` (the system will automatically move it into `.trash/`).\n"
        "5. Never modify `.obsidian/` or `.trash/`.\n"
        "6. After completing the edits, respond with a short bullet summary of what notes were added, updated, cleaned, or removed."
    )


class KnowledgeVaultAgent:
    """Runs file-editing vault curation turns via Claude, Codex, or Cursor scoped to the Obsidian vault."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._lock = asyncio.Lock()

    def build_command(
        self,
        *,
        provider: ProviderName,
        vault_path: Path,
        prompt: str,
        system_prompt: str,
    ) -> tuple[list[str], str | None]:
        """Return (command_args, optional_stdin_text) for the requested CLI provider."""
        if provider == "claude":
            binary = shutil.which("claude") or "claude"
            cmd = [
                binary,
                "--print",
                "--output-format",
                "stream-json",
                "--verbose",
                "--include-partial-messages",
                "--safe-mode",
                "--no-session-persistence",
                "--disable-slash-commands",
                "--model",
                self.config.claude_model,
                "--tools",
                "Read,Edit,Write,Glob,Grep",
                "--permission-mode",
                "acceptEdits",
                "--add-dir",
                str(vault_path),
                "--system-prompt",
                system_prompt,
                prompt,
            ]
            return cmd, None

        if provider == "codex":
            binary = shutil.which("codex") or "codex"
            cmd = [
                binary,
                "exec",
                "--json",
                "-s",
                "workspace-write",
                "--skip-git-repo-check",
                "-C",
                str(vault_path),
            ]
            if self.config.codex_model:
                cmd.extend(["-m", self.config.codex_model])
            cmd.append("-")
            return cmd, f"{system_prompt}\n\n---\n\n{prompt}"

        if provider == "cursor":
            binary = shutil.which("cursor") or "cursor"
            cmd = [
                binary,
                "agent",
                "-p",
                "--output-format",
                "stream-json",
                "--stream-partial-output",
            ]
            if self.config.cursor_model:
                cmd.extend(["--model", self.config.cursor_model])
            cmd.append(f"{system_prompt}\n\n---\n\n{prompt}")
            return cmd, None

        raise ValueError(f"Unsupported provider: {provider}")

    async def run_stream(
        self,
        *,
        provider: ProviderName,
        vault_path: Path,
        instruction: str,
        meeting_context: str | None = None,
    ) -> AsyncIterator[str]:
        async with self._lock:
            sys_prompt = build_knowledge_system_prompt(
                vault_path,
                self.config.user_name,
                self.config.preferred_languages,
            )
            user_prompt = instruction.strip()
            if meeting_context:
                user_prompt = (
                    f"{user_prompt}\n\n"
                    f"[CURRENT MEETING CONTEXT]\n{meeting_context.strip()}"
                )

            cmd, stdin_text = self.build_command(
                provider=provider,
                vault_path=vault_path,
                prompt=user_prompt,
                system_prompt=sys_prompt,
            )

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(vault_path),
                limit=_STREAM_LIMIT,
            )

            if stdin_text is not None and proc.stdin is not None:
                proc.stdin.write(stdin_text.encode("utf-8"))
                await proc.stdin.drain()
                proc.stdin.close()

            assert proc.stdout is not None
            streamed_any = False
            codex_emitted_len = 0

            try:
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace")

                    if provider == "claude":
                        ev = parse_claude_stream_line(line)
                        if ev.kind == "delta":
                            streamed_any = True
                            yield ev.text
                        elif ev.kind == "done":
                            if not streamed_any and ev.text:
                                streamed_any = True
                                yield ev.text
                            break
                        elif ev.kind == "error":
                            raise RuntimeError(ev.text)
                    elif provider == "codex":
                        ev = parse_codex_json_line(line)
                        if ev.kind == "message":
                            if len(ev.text) > codex_emitted_len:
                                delta = ev.text[codex_emitted_len:]
                                codex_emitted_len = len(ev.text)
                                streamed_any = True
                                yield delta
                        elif ev.kind == "error":
                            raise RuntimeError(ev.text)
                        elif ev.kind == "done":
                            break
                    elif provider == "cursor":
                        ev = parse_cursor_stream_line(line)
                        if ev.kind == "delta":
                            streamed_any = True
                            yield ev.text
                        elif ev.kind == "done":
                            if not streamed_any and ev.text:
                                streamed_any = True
                                yield ev.text
                            break
                        elif ev.kind == "error":
                            raise RuntimeError(ev.text)
            except asyncio.CancelledError:
                if proc.returncode is None:
                    proc.terminate()
                raise
            finally:
                rc = await proc.wait()
                if rc != 0 and not streamed_any and proc.stderr:
                    err = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                    raise RuntimeError(err or f"{provider} knowledge agent exited with status {rc}")
