#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
OVERLAY_DIR="$ROOT_DIR/overlay"
APP_BUNDLE="$OVERLAY_DIR/.build/BrainCopilotHUD.app"

BACKEND_PID=""
cleanup() {
    if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
        echo "[dev] Stopping Brain Copilot backend (PID $BACKEND_PID)..."
        kill "$BACKEND_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

echo "[dev] Ensuring Python backend environment is synced..."
(cd "$BACKEND_DIR" && uv sync --inexact --quiet)

echo "[dev] Building native macOS Swift HUD..."
(cd "$OVERLAY_DIR" && swift build -c release)
BIN_PATH="$OVERLAY_DIR/.build/release/BrainCopilotHUD"

# Package into a lightweight .app bundle so macOS Screen Recording & Mic TCC permissions persist cleanly
mkdir -p "$APP_BUNDLE/Contents/MacOS"
cp "$BIN_PATH" "$APP_BUNDLE/Contents/MacOS/BrainCopilotHUD"
cat > "$APP_BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleExecutable</key>
    <string>BrainCopilotHUD</string>
    <key>CFBundleIdentifier</key>
    <string>com.braincopilot.hud</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>BrainCopilotHUD</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>0.1.0</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSMicrophoneUsageDescription</key>
    <string>Brain Copilot captures your microphone locally to transcribe [Me] speech during live meetings.</string>
    <key>NSScreenCaptureUsageDescription</key>
    <string>Brain Copilot captures system meeting audio and screen text locally to provide live answers.</string>
</dict>
PLIST

# Ad-hoc sign so macOS preserves Screen Recording & Microphone grants across rebuilds
codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true

echo "[dev] Starting Brain Copilot local backend on http://127.0.0.1:8765 ..."
(cd "$BACKEND_DIR" && uv run brain-copilot-server) &
BACKEND_PID=$!

# Wait briefly for health endpoint
for _ in $(seq 1 30); do
    if curl -fsS http://127.0.0.1:8765/health >/dev/null 2>&1; then
        break
    fi
    sleep 0.3
done

echo "[dev] Launching BrainCopilotHUD (Cmd+Shift+Space = Answer Now, Cmd+Shift+H = Toggle HUD)..."
"$APP_BUNDLE/Contents/MacOS/BrainCopilotHUD"
