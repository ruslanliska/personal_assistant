import AppKit
import Carbon
import SwiftUI

final class GlobalHotkeyManager {
    private var hotKeyRefs: [EventHotKeyRef?] = []
    private var eventHandlerRef: EventHandlerRef?
    private let onAnswerNow: () -> Void
    private let onToggleHUD: () -> Void
    private let onToggleLive: () -> Void

    init(
        onAnswerNow: @escaping () -> Void,
        onToggleHUD: @escaping () -> Void,
        onToggleLive: @escaping () -> Void
    ) {
        self.onAnswerNow = onAnswerNow
        self.onToggleHUD = onToggleHUD
        self.onToggleLive = onToggleLive
        installHotkeys()
    }

    deinit {
        for ref in hotKeyRefs {
            if let ref { UnregisterEventHotKey(ref) }
        }
        if let handler = eventHandlerRef {
            RemoveEventHandler(handler)
        }
    }

    private func installHotkeys() {
        var eventSpec = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()

        InstallEventHandler(
            GetApplicationEventTarget(),
            { _, eventRef, userData in
                guard let eventRef, let userData else { return noErr }
                var hotKeyID = EventHotKeyID()
                let status = GetEventParameter(
                    eventRef,
                    EventParamName(kEventParamDirectObject),
                    EventParamType(typeEventHotKeyID),
                    nil,
                    MemoryLayout<EventHotKeyID>.size,
                    nil,
                    &hotKeyID
                )
                guard status == noErr else { return noErr }
                let manager = Unmanaged<GlobalHotkeyManager>.fromOpaque(userData).takeUnretainedValue()
                DispatchQueue.main.async {
                    if hotKeyID.id == 1 {
                        manager.onAnswerNow()
                    } else if hotKeyID.id == 2 {
                        manager.onToggleHUD()
                    } else if hotKeyID.id == 3 {
                        manager.onToggleLive()
                    }
                }
                return noErr
            },
            1,
            &eventSpec,
            selfPtr,
            &eventHandlerRef
        )

        let signature: OSType = 0x42434F50 // 'BCOP'
        let modifiers = UInt32(cmdKey | shiftKey)

        // Cmd+Shift+Space -> Force Answer Now
        var ref1: EventHotKeyRef?
        let id1 = EventHotKeyID(signature: signature, id: 1)
        RegisterEventHotKey(UInt32(kVK_Space), modifiers, id1, GetApplicationEventTarget(), 0, &ref1)
        hotKeyRefs.append(ref1)

        // Cmd+Shift+H -> Show/Hide HUD
        var ref2: EventHotKeyRef?
        let id2 = EventHotKeyID(signature: signature, id: 2)
        RegisterEventHotKey(UInt32(kVK_ANSI_H), modifiers, id2, GetApplicationEventTarget(), 0, &ref2)
        hotKeyRefs.append(ref2)

        // Cmd+Shift+L -> Pause / Resume Capture
        var ref3: EventHotKeyRef?
        let id3 = EventHotKeyID(signature: signature, id: 3)
        RegisterEventHotKey(UInt32(kVK_ANSI_L), modifiers, id3, GetApplicationEventTarget(), 0, &ref3)
        hotKeyRefs.append(ref3)
    }
}

@MainActor
final class AppCoordinator: ObservableObject {
    let client = BackendClient()
    let capture = ScreenAudioCaptureService()
    private var panelController: FloatingPanelController?
    private var hotkeyManager: GlobalHotkeyManager?

    func bootstrap() {
        NSApp.setActivationPolicy(.accessory)

        capture.onAudioChunk = { [weak client] channel, data, sampleRate in
            Task { @MainActor in
                client?.sendAudioChunk(channel: channel, pcm16: data, sampleRate: sampleRate)
            }
        }
        capture.onScreenSnapshot = { [weak client] snapshot in
            Task { @MainActor in
                client?.sendScreenUpdate(snapshot)
            }
        }
        capture.onError = { [weak client] message in
            Task { @MainActor in
                client?.statusBanner = message
                client?.isCapturing = false
            }
        }

        let hudView = HUDView(
            client: client,
            onPickVault: { [weak self] in self?.pickObsidianVault() },
            onSetMinimized: { [weak self] minimized in self?.setMinimized(minimized) }
        )
        let controller = FloatingPanelController(rootView: hudView)
        controller.show()
        self.panelController = controller

        self.hotkeyManager = GlobalHotkeyManager(
            onAnswerNow: { [weak self] in
                self?.setMinimized(false)
                self?.panelController?.show()
                self?.client.sendManualAsk(prompt: nil, includeScreen: true)
            },
            onToggleHUD: { [weak self] in
                self?.panelController?.toggle()
            },
            onToggleLive: { [weak self] in
                self?.toggleCapture()
            }
        )

        client.connect()
        setLive(true)
    }

    func toggleHUD() {
        panelController?.toggle()
    }

    func setMinimized(_ minimized: Bool) {
        client.isMinimized = minimized
        if !minimized {
            client.hasUnreadAnswer = false
        }
        panelController?.setMinimized(minimized)
    }

    func toggleMinimized() {
        setMinimized(!client.isMinimized)
    }

    func toggleCapture() {
        setLive(!client.isCapturing)
    }

    func setLive(_ live: Bool) {
        if live {
            guard !capture.isRunning else {
                client.setListening(true)
                return
            }
            Task {
                await capture.start()
                client.setListening(capture.isRunning)
            }
        } else {
            capture.stop()
            client.setListening(false)
        }
    }

    func pickObsidianVault() {
        let panel = NSOpenPanel()
        panel.title = "Select Your Obsidian Vault Folder"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.level = .floating

        NSApp.activate(ignoringOtherApps: true)
        if panel.runModal() == .OK, let url = panel.url {
            client.setVaultPath(url.path)
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let coordinator = AppCoordinator()

    func applicationDidFinishLaunching(_ notification: Notification) {
        coordinator.bootstrap()
    }

    func applicationWillTerminate(_ notification: Notification) {
        coordinator.capture.stop()
        coordinator.client.disconnect()
    }
}

@main
struct BrainCopilotApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var appDelegate

    var body: some Scene {
        MenuBarExtra("Brain Copilot", systemImage: "brain.head.profile") {
            Button("Show / Hide HUD (Cmd+Shift+H)") {
                appDelegate.coordinator.toggleHUD()
            }
            Button(appDelegate.coordinator.client.isMinimized ? "Expand from Mini Dot" : "Shrink to Mini Companion Dot") {
                appDelegate.coordinator.toggleMinimized()
            }
            Button("Answer Now (Cmd+Shift+Space)") {
                appDelegate.coordinator.client.sendManualAsk(prompt: nil, includeScreen: true)
            }
            Divider()
            Button(appDelegate.coordinator.client.isCapturing ? "Pause Capture (Cmd+Shift+L)" : "Resume Capture (Cmd+Shift+L)") {
                appDelegate.coordinator.toggleCapture()
            }
            Button("Choose Obsidian Vault...") {
                appDelegate.coordinator.pickObsidianVault()
            }
            Button("Save Meeting Notes to Obsidian") {
                appDelegate.coordinator.client.saveMeetingNotes()
            }
            Button("Reset Meeting Session") {
                appDelegate.coordinator.client.resetMeeting()
            }
            Divider()
            Button("Quit Brain Copilot") {
                NSApp.terminate(nil)
            }
        }
    }
}
