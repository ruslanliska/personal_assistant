# Brain Copilot — Personal Live Meeting & Second-Brain Assistant

Brain Copilot is a macOS live meeting & interview copilot powered by your local **Obsidian** vault and your installed **Claude Code**, **Codex**, or **Cursor** CLI agents.

Audio capture, speech-to-text, screen OCR, and Obsidian indexing all run **100% locally on Apple Silicon**, while answers stream into a private floating HUD that stays **hidden during Zoom, Google Meet, Slack, and macOS screen sharing**.

---

## Features

- **Screen-share-invisible floating HUD**: Native macOS `NSPanel` (`sharingType = .none`, `.statusBar` level) stays pinned above full-screen meetings while remaining invisible in screen shares and recordings.
- **Zero-driver audio & screen perception**: Uses Apple's native `ScreenCaptureKit` for system audio (`[Them]`) and display frames (no BlackHole required), `AVAudioEngine` for your microphone (`[Me]`), and Apple `Vision` OCR with perceptual frame diffing.
- **Fast local Apple Silicon STT**: Runs `mlx-whisper` (`mlx-community/whisper-small-mlx-q4`) locally on Metal GPU with cross-channel speaker echo suppression and 450ms VAD segmentation.
- **Pluggable CLI answering agents**: Switch live between **Claude** (default, warm persistent `stream-json` session on `haiku` for low latency, switchable to `sonnet`/`opus`), **Codex** (`codex exec --json` + `resume`), and **Cursor** (`cursor agent -p --mode ask`).
- **Smart Knowledge Gating + Rich Answers**: Automatically detects whether a question needs your personal Obsidian notes (CV, projects, team decisions) or is a general/technical question — omitting unrelated notes on technical topics and providing structured, thorough answers starting with a 1–2 sentence TL;DR.
- **Live AI Meeting Coach**: Auto-generates periodic **Notes + What to Ask** cards as a conversation flows, plus one-click **`What to ask?`**, **`AI Notes`**, and **`Risks / Clarify`** chips (works in English, Russian, and multilingual calls).
- **Knowledge Tab (Obsidian Brain Curator)**: Browse, search, open, or safely trash notes (`.trash/`), and ask your active CLI agent in plain language to add notes, extract facts from the current meeting (`Learn from meeting`), clean duplicates, and link notes with `[[wikilinks]]`.
- **Live / Offline Mode**: One click or `Cmd+Shift+L` immediately shuts off microphone, system audio, and screen capture.

---

## Architecture

```text
+-----------------------------------+        ws://127.0.0.1:8765/ws        +-----------------------------------------+
|   Native macOS Swift HUD App      | <----------------------------------> |   Local Python (uv) Brain Backend       |
|                                   |                                      |                                         |
| - ScreenCaptureKit (Audio+Screen) |                                      | - Dual-channel VAD + MLX Whisper STT    |
| - AVAudioEngine (Mic)             |                                      | - Echo suppression ([Them] vs [Me])     |
| - Apple Vision OCR + Frame Diff   |                                      | - Obsidian SQLite FTS5 + Watchdog sync  |
| - Floating NSPanel (sharing=.none)|                                      | - Smart relevance gating & Live Coach   |
| - Tabs: Live | Knowledge | Config |                                      | - CLI Router: Claude / Codex / Cursor   |
+-----------------------------------+                                      +-----------------------------------------+
```

---

## Prerequisites

- **macOS 14+** on **Apple Silicon** (M1 / M2 / M3 / M4)
- **[uv](https://docs.astral.sh/uv/)** (Python package manager; automatically manages Python 3.12/3.13)
- **Xcode / Swift toolchain** (`swift build`)
- At least one installed & authenticated CLI agent:
  - **Claude Code** (`claude`, default)
  - **Codex CLI** (`codex`)
  - **Cursor CLI** (`cursor agent` — run `cursor agent login` or export `CURSOR_API_KEY`)
- *(Recommended)* **[Obsidian](https://obsidian.md/)** to view and edit your vault alongside Brain Copilot.

---

## Quick Start

1. **Clone & launch**:
   ```bash
   git clone git@github.com:ruslanliska/personal_assistant.git
   cd personal_assistant
   ./scripts/dev.sh
   ```
   `scripts/dev.sh` syncs Python dependencies, builds and ad-hoc signs `BrainCopilotHUD.app`, starts the local FastAPI backend on `http://127.0.0.1:8765`, and launches the floating HUD + menu bar icon.

2. **Grant macOS permissions (first run)**:
   - Open **System Settings > Privacy & Security > Screen & System Audio Recording** and enable **BrainCopilotHUD**.
   - Open **System Settings > Privacy & Security > Microphone** and enable **BrainCopilotHUD**.
   - Click **Live** in the HUD header (or restart `./scripts/dev.sh`).

3. **Connect Obsidian**:
   - By default, Brain Copilot creates and indexes **`~/Documents/BrainVault`** (or auto-discovers your active Obsidian vault).
   - In Obsidian, choose **Open folder as vault** and select `~/Documents/BrainVault`.
   - Or open **Settings -> Change Vault...** inside the HUD to point to any existing Obsidian vault (persisted automatically to `~/.config/brain-copilot/config.toml`).

---

## Using the HUD

### Global Keyboard Shortcuts

- **`Cmd + Shift + Space`** — Force an instant answer from the latest transcript + current screen + relevant Obsidian notes.
- **`Cmd + Shift + L`** — Toggle **Live** / **Offline** mode (turns mic, system audio, and screen capture off immediately).
- **`Cmd + Shift + H`** — Show or hide the floating HUD.

### Tabs

1. **`Live`**:
   - Newest answers and AI Coach cards always appear **at the top** so the opening takeaway stays in view.
   - Quick chips: **`What to ask?`**, **`AI Notes`**, and **`Risks / Clarify`**.
   - Collapsible **Live Transcript** strip showing `[Them]` and `[Me]` utterances.
   - Click the **Save** icon in the header anytime to export Q&A highlights and the full transcript to `<vault>/Meetings/YYYY-MM-DD-HHMM-*.md`.
2. **`Knowledge`**:
   - Search and filter notes in your vault, open any note directly, or move notes to `<vault>/.trash/`.
   - Type natural-language instructions to teach or curate your brain (e.g., *"Add my recent project experience..."*, *"Clean up duplicates and connect notes with wikilinks"*), or use **`Learn from meeting`**, **`Clean & organize`**, and **`Vault summary`**.
3. **`Settings`**:
   - Switch active CLI provider (**Claude** / **Codex** / **Cursor**) and model (`haiku`, `sonnet`, `opus`, etc.).
   - Toggle **Auto-Answer & Proactive Coach**.
   - Change or open your Obsidian vault folder.

---

## Configuration

Optional persistent config lives at `~/.config/brain-copilot/config.toml` (see `[backend/config.example.toml](backend/config.example.toml)` for all options):

```toml
host = "127.0.0.1"
port = 8765

provider = "claude"
claude_model = "haiku"          # "haiku" (fastest) | "sonnet" | "opus"
claude_effort = "low"
claude_vault_tools = false      # set true to let live Claude Read/Grep vault directly

obsidian_vault_path = "/Users/you/Documents/BrainVault"
obsidian_meetings_folder = "Meetings"
obsidian_top_k = 5

stt_backend = "mlx_whisper"
stt_model = "mlx-community/whisper-small-mlx-q4"
vad_rms_threshold = 0.005
vad_silence_ms = 450

auto_answer = true
user_name = ""
user_bio = ""
```

Any field can also be overridden via `BRAIN_COPILOT_*` environment variables (e.g., `BRAIN_COPILOT_CLAUDE_MODEL=sonnet`).

---

## Development & Testing

### Backend tests

```bash
cd backend
uv sync --extra dev
uv run --extra dev pytest -v
```

### Build native Swift HUD manually

```bash
cd overlay
swift build -c release
```

### Health check

```bash
curl http://127.0.0.1:8765/health
```

---

## Troubleshooting

- **HUD says `Offline` or doesn't capture screen/audio**: Check **System Settings > Privacy & Security** for both **Screen & System Audio Recording** and **Microphone**, toggle **BrainCopilotHUD** on, then restart `./scripts/dev.sh`.
- **Verify screen-share invisibility**: Start a Zoom/Meet test call or QuickTime Screen Recording and share your full desktop — the floating HUD (`sharingType = .none`) stays visible to you and absent from the shared feed.
- **Cursor provider asks for authentication**: Run `cursor agent login` in Terminal or export `CURSOR_API_KEY`.
- **Higher STT accuracy vs. lower latency**: Default `mlx-community/whisper-small-mlx-q4` prioritizes speed (~0.5s/utterance). For maximum multilingual accuracy on slower pacing, set `stt_model = "mlx-community/whisper-large-v3-turbo-q4"` in `~/.config/brain-copilot/config.toml`.
