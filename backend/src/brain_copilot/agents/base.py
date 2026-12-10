from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from brain_copilot.config import AppConfig, ProviderName


@dataclass(slots=True)
class AssistantRequest:
    prompt: str
    system_prompt: str
    image_jpeg_b64: str | None = None
    image_path: Path | None = None


class AssistantProvider(Protocol):
    name: ProviderName

    async def start_session(self, system_prompt: str) -> None: ...

    def ask_stream(self, request: AssistantRequest) -> AsyncIterator[str]: ...

    async def reset_session(self) -> None: ...

    async def close(self) -> None: ...


def create_provider(provider: ProviderName, config: AppConfig, model_override: str | None = None) -> AssistantProvider:
    from brain_copilot.agents.claude_provider import ClaudeCLIProvider
    from brain_copilot.agents.codex_provider import CodexCLIProvider
    from brain_copilot.agents.cursor_provider import CursorCLIProvider

    if provider == "claude":
        return ClaudeCLIProvider(
            model=model_override or config.claude_model,
            effort=config.claude_effort,
            vault_path=config.obsidian_vault_path if config.claude_vault_tools else None,
        )
    if provider == "codex":
        return CodexCLIProvider(
            model=model_override or config.codex_model,
            vault_path=config.obsidian_vault_path,
        )
    if provider == "cursor":
        return CursorCLIProvider(
            model=model_override or config.cursor_model,
            vault_path=config.obsidian_vault_path,
        )
    raise ValueError(f"Unsupported provider: {provider}")
