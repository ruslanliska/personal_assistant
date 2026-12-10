from __future__ import annotations

import json
import os
import shutil
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ProviderName = Literal["claude", "codex", "cursor"]
SttBackend = Literal["mlx_whisper", "mock"]

PROVIDER_MODELS: dict[ProviderName, list[str]] = {
    "claude": ["haiku", "sonnet", "opus"],
    "codex": ["auto", "gpt-5.3-codex", "o4-mini"],
    "cursor": ["auto", "sonnet-4", "gpt-5"],
}

STT_LANGUAGE_LABELS: dict[str, str] = {
    "auto": "Auto-detect",
    "uk": "Ukrainian",
    "en": "English",
    "de": "German",
    "pl": "Polish",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "cs": "Czech",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "tr": "Turkish",
    "ar": "Arabic",
    "hi": "Hindi",
}
STT_MODELS: dict[str, str] = {
    "fast": "mlx-community/whisper-small-mlx-q4",
    "accurate": "mlx-community/whisper-large-v3-turbo-q4",
}

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "brain-copilot" / "config.toml"
DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / "brain-copilot"
DEFAULT_VAULT_PATH = Path.home() / "Documents" / "BrainVault"
OBSIDIAN_APP_CONFIG = Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"


def ensure_default_vault(vault_path: Path = DEFAULT_VAULT_PATH) -> Path:
    """Create a starter Obsidian-compatible vault folder if none exists yet."""
    vault = vault_path.expanduser().resolve()
    vault.mkdir(parents=True, exist_ok=True)
    (vault / "Meetings").mkdir(exist_ok=True)

    starter = vault / "About Me.md"
    if not any(vault.rglob("*.md")):
        starter.write_text(
            "---\n"
            "tags: [profile, brain-copilot]\n"
            "---\n\n"
            "# About Me\n\n"
            "Add notes about your role, current projects, key numbers, and decisions here.\n"
            "Open this folder as a vault in Obsidian (`Open folder as vault`) — Brain Copilot indexes every `.md` file live.\n",
            encoding="utf-8",
        )
    return vault


def persist_config_values(updates: dict[str, str | list[str]], config_path: Path = DEFAULT_CONFIG_PATH) -> None:
    """Upsert simple key = value entries into ~/.config/brain-copilot/config.toml."""
    cfg_file = config_path.expanduser()
    cfg_file.parent.mkdir(parents=True, exist_ok=True)

    def _fmt(val: str | list[str]) -> str:
        if isinstance(val, list):
            inner = ", ".join('"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"' for s in val)
            return f"[{inner}]"
        escaped = val.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'

    lines = cfg_file.read_text(encoding="utf-8").splitlines() if cfg_file.exists() else []
    for key, val in updates.items():
        new_line = f"{key} = {_fmt(val)}"
        updated = False
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith(f"{key} ") or stripped.startswith(f"{key}="):
                lines[i] = new_line
                updated = True
                break
        if not updated:
            lines.append(new_line)
    cfg_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def persist_vault_path(vault_path: Path, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
    """Persist `obsidian_vault_path` into ~/.config/brain-copilot/config.toml."""
    persist_config_values({"obsidian_vault_path": str(vault_path.expanduser().resolve())}, config_path=config_path)


def discover_obsidian_vault(obsidian_json_path: Path = OBSIDIAN_APP_CONFIG) -> Path | None:
    """Auto-discover the most recently active Obsidian vault on macOS."""
    if not obsidian_json_path.exists():
        return None
    try:
        raw = json.loads(obsidian_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    vaults = raw.get("vaults", {})
    if not isinstance(vaults, dict) or not vaults:
        return None

    candidates: list[tuple[bool, int, Path]] = []
    for meta in vaults.values():
        if not isinstance(meta, dict):
            continue
        path_str = meta.get("path")
        if not path_str:
            continue
        vault_path = Path(path_str).expanduser()
        if vault_path.is_dir():
            is_open = bool(meta.get("open", False))
            ts = int(meta.get("ts", 0) or 0)
            candidates.append((is_open, ts, vault_path))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def detect_available_providers() -> list[ProviderName]:
    """Check which supported CLI answering agents are installed in PATH."""
    found: list[ProviderName] = []
    for name in ("claude", "codex", "cursor"):
        if shutil.which(name):
            found.append(name)  # type: ignore[arg-type]
    return found


class AppConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765

    provider: ProviderName = "claude"
    claude_model: str = "haiku"
    claude_effort: str = "low"
    claude_vault_tools: bool = False
    codex_model: str | None = None
    cursor_model: str | None = None

    obsidian_vault_path: Path | None = None
    obsidian_meetings_folder: str = "Meetings"
    obsidian_top_k: int = 5

    stt_backend: SttBackend = "mlx_whisper"
    stt_model: str = "mlx-community/whisper-small-mlx-q4"
    stt_language: str | None = None
    preferred_languages: list[str] = Field(default_factory=lambda: ["uk", "en"])

    vad_rms_threshold: float = 0.005
    vad_silence_ms: int = 450
    vad_min_speech_ms: int = 350
    vad_max_utterance_s: float = 15.0

    trigger_cooldown_s: float = 3.5
    auto_answer: bool = True
    transcript_window_s: float = 120.0

    user_name: str = ""
    user_bio: str = ""

    data_dir: Path = Field(default=DEFAULT_DATA_DIR)
    config_path: Path = Field(default=DEFAULT_CONFIG_PATH)

    def resolved_index_db_path(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / "obsidian_index.sqlite"

    def resolved_frame_dir(self) -> Path:
        frame_dir = self.data_dir / "frames"
        frame_dir.mkdir(parents=True, exist_ok=True)
        return frame_dir


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load config from TOML file, environment overrides, and Obsidian auto-discovery."""
    path = config_path or Path(os.environ.get("BRAIN_COPILOT_CONFIG", str(DEFAULT_CONFIG_PATH))).expanduser()
    data: dict = {}

    if path.exists():
        try:
            with path.open("rb") as f:
                raw = tomllib.load(f)
            if isinstance(raw, dict):
                data.update(raw)
        except (OSError, tomllib.TOMLDecodeError):
            pass

    # Environment variable overrides (BRAIN_COPILOT_<FIELD>)
    env_map: dict[str, tuple[str, type]] = {
        "BRAIN_COPILOT_HOST": ("host", str),
        "BRAIN_COPILOT_PORT": ("port", int),
        "BRAIN_COPILOT_PROVIDER": ("provider", str),
        "BRAIN_COPILOT_CLAUDE_MODEL": ("claude_model", str),
        "BRAIN_COPILOT_CLAUDE_EFFORT": ("claude_effort", str),
        "BRAIN_COPILOT_CODEX_MODEL": ("codex_model", str),
        "BRAIN_COPILOT_CURSOR_MODEL": ("cursor_model", str),
        "BRAIN_COPILOT_OBSIDIAN_VAULT": ("obsidian_vault_path", Path),
        "BRAIN_COPILOT_STT_BACKEND": ("stt_backend", str),
        "BRAIN_COPILOT_STT_MODEL": ("stt_model", str),
        "BRAIN_COPILOT_STT_LANGUAGE": ("stt_language", str),
        "BRAIN_COPILOT_USER_NAME": ("user_name", str),
        "BRAIN_COPILOT_USER_BIO": ("user_bio", str),
        "BRAIN_COPILOT_DATA_DIR": ("data_dir", Path),
    }
    for env_key, (field_name, caster) in env_map.items():
        val = os.environ.get(env_key)
        if val:
            data[field_name] = caster(val).expanduser() if caster is Path else caster(val)

    if "obsidian_vault_path" in data and isinstance(data["obsidian_vault_path"], str):
        data["obsidian_vault_path"] = Path(data["obsidian_vault_path"]).expanduser()
    if "data_dir" in data and isinstance(data["data_dir"], str):
        data["data_dir"] = Path(data["data_dir"]).expanduser()

    data["config_path"] = path

    cfg = AppConfig(**data)
    if cfg.obsidian_vault_path is None:
        cfg.obsidian_vault_path = discover_obsidian_vault() or ensure_default_vault()
    return cfg
