import Foundation
import SwiftUI

struct TranscriptItem: Identifiable, Sendable {
    let id: String
    let channel: String
    let text: String
    let timestamp: Date
}

struct AnswerTurn: Identifiable, Sendable {
    let id: String
    let provider: String
    let triggerReason: String
    let question: String
    let citedNotes: [String]
    var text: String
    var isStreaming: Bool
    var latencyMs: Int?
}

struct VaultNoteItem: Identifiable, Sendable {
    var id: String { relPath }
    let relPath: String
    let title: String
    let tags: [String]
    let size: Int
    let mtime: Date
}

struct KnowledgeTurn: Identifiable, Sendable {
    let id: String
    let provider: String
    let prompt: String
    var text: String
    var isStreaming: Bool
    var latencyMs: Int?
}

struct TodoItemModel: Identifiable, Sendable {
    let id: String
    let text: String
    let done: Bool
    let source: String
    let date: String
}

struct ChatTurn: Identifiable, Sendable {
    let id: String
    let provider: String
    let prompt: String
    var citedNotes: [String]
    var text: String
    var isStreaming: Bool
    var latencyMs: Int?
}

@MainActor
final class BackendClient: ObservableObject {
    @Published var isConnected = false
    @Published var isCapturing = false
    @Published var isMinimized = false
    @Published var hasUnreadAnswer = false
    @Published var provider: String = "claude"
    @Published var model: String = "haiku"
    @Published var availableProviders: [String] = ["claude", "codex", "cursor"]
    @Published var availableModels: [String: [String]] = [
        "claude": ["haiku", "sonnet", "opus"],
        "codex": ["auto", "gpt-5.3-codex", "o4-mini"],
        "cursor": ["auto", "sonnet-4", "gpt-5"]
    ]
    @Published var autoAnswer: Bool = true
    @Published var sttLanguage: String = "auto"
    @Published var preferredLanguages: [String] = ["uk", "en"]
    @Published var availableLanguages: [String: String] = [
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
        "hi": "Hindi"
    ]
    @Published var sttProfile: String = "fast"
    @Published var vaultPath: String?
    @Published var indexedNotes: Int = 0
    @Published var activeScreenSummary: String = "Waiting for screen..."
    @Published var transcript: [TranscriptItem] = []
    @Published var answers: [AnswerTurn] = []
    @Published var vaultNotes: [VaultNoteItem] = []
    @Published var knowledgeTurns: [KnowledgeTurn] = []
    @Published var todos: [TodoItemModel] = []
    @Published var isExtractingTodos: Bool = false
    @Published var chatTurns: [ChatTurn] = []
    @Published var statusBanner: String?

    private let url: URL
    private let session: URLSession
    private var webSocketTask: URLSessionWebSocketTask?
    private var receiveTask: Task<Void, Never>?
    private var reconnectTask: Task<Void, Never>?
    private var shouldReconnect = true

    init(urlString: String = "ws://127.0.0.1:8765/ws") {
        self.url = URL(string: urlString)!
        let config = URLSessionConfiguration.default
        config.waitsForConnectivity = false
        self.session = URLSession(configuration: config)
    }

    func connect() {
        shouldReconnect = true
        openSocket()
    }

    func disconnect() {
        shouldReconnect = false
        reconnectTask?.cancel()
        receiveTask?.cancel()
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        webSocketTask = nil
        isConnected = false
    }

    private func openSocket() {
        receiveTask?.cancel()
        webSocketTask?.cancel(with: .goingAway, reason: nil)

        let task = session.webSocketTask(with: url)
        task.maximumMessageSize = 16 * 1024 * 1024
        self.webSocketTask = task
        task.resume()

        receiveTask = Task { [weak self] in
            await self?.receiveLoop(task: task)
        }
    }

    private func receiveLoop(task: URLSessionWebSocketTask) async {
        while !Task.isCancelled {
            do {
                let message = try await task.receive()
                if !isConnected {
                    isConnected = true
                    statusBanner = nil
                }
                switch message {
                case .string(let text):
                    handleServerJSON(text)
                case .data(let data):
                    if let text = String(data: data, encoding: .utf8) {
                        handleServerJSON(text)
                    }
                @unknown default:
                    break
                }
            } catch {
                isConnected = false
                scheduleReconnect()
                break
            }
        }
    }

    private func scheduleReconnect() {
        guard shouldReconnect else { return }
        reconnectTask?.cancel()
        reconnectTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            guard !Task.isCancelled else { return }
            self?.openSocket()
        }
    }

    // MARK: - Outbound Commands

    func sendAudioChunk(channel: CaptureAudioChannel, pcm16: Data, sampleRate: Int) {
        guard isConnected else { return }
        sendPayload([
            "type": "audio_chunk",
            "channel": channel.rawValue,
            "sample_rate": sampleRate,
            "pcm16_b64": pcm16.base64EncodedString()
        ])
    }

    func sendScreenUpdate(_ snapshot: ScreenSnapshot) {
        guard isConnected else { return }
        var payload: [String: Any] = [
            "type": "screen_update",
            "app_name": snapshot.appName,
            "window_title": snapshot.windowTitle,
            "ocr_text": snapshot.ocrText,
            "frame_hash": snapshot.frameHash
        ]
        if let jpeg = snapshot.jpegBase64 {
            payload["image_jpeg_b64"] = jpeg
        }
        sendPayload(payload)
    }

    func sendManualAsk(prompt: String? = nil, includeScreen: Bool = true, action: String = "answer") {
        var payload: [String: Any] = [
            "type": "manual_ask",
            "include_screen": includeScreen,
            "action": action
        ]
        if let prompt, !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            payload["prompt"] = prompt
        }
        sendPayload(payload)
    }

    func setProvider(_ provider: String, model: String? = nil) {
        self.provider = provider
        var payload: [String: Any] = [
            "type": "set_provider",
            "provider": provider
        ]
        if let model {
            self.model = model
            payload["model"] = model
        }
        sendPayload(payload)
    }

    func setModel(_ model: String) {
        setProvider(self.provider, model: model)
    }

    func setAutoAnswer(_ enabled: Bool) {
        self.autoAnswer = enabled
        sendPayload([
            "type": "set_auto_answer",
            "enabled": enabled
        ])
    }

    func setListening(_ live: Bool) {
        self.isCapturing = live
        sendPayload([
            "type": "set_listening",
            "live": live
        ])
    }

    func setSttConfig(language: String? = nil, preferredLanguages: [String]? = nil, profile: String? = nil) {
        var payload: [String: Any] = ["type": "set_stt_config"]
        if let language {
            self.sttLanguage = language
            payload["language"] = language
        }
        if let preferredLanguages {
            self.preferredLanguages = preferredLanguages
            payload["preferred_languages"] = preferredLanguages
        }
        if let profile {
            self.sttProfile = profile
            payload["profile"] = profile
        }
        sendPayload(payload)
    }

    func setVaultPath(_ path: String) {
        sendPayload([
            "type": "set_vault_path",
            "path": path
        ])
    }

    func resetMeeting() {
        transcript.removeAll()
        answers.removeAll()
        statusBanner = nil
        sendPayload(["type": "reset_meeting"])
    }

    func saveMeetingNotes(title: String? = nil) {
        var payload: [String: Any] = ["type": "save_meeting_notes"]
        if let title, !title.isEmpty {
            payload["title"] = title
        }
        sendPayload(payload)
    }

    func sendKnowledgeAsk(prompt: String, includeMeeting: Bool = false) {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        sendPayload([
            "type": "knowledge_ask",
            "prompt": trimmed,
            "include_meeting": includeMeeting
        ])
    }

    func requestNotesList() {
        sendPayload(["type": "list_notes"])
    }

    func deleteNote(relPath: String) {
        sendPayload([
            "type": "delete_note",
            "rel_path": relPath
        ])
    }

    func requestTodosList() {
        sendPayload(["type": "list_todos"])
    }

    func addTodo(_ text: String, source: String = "manual") {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        sendPayload([
            "type": "add_todo",
            "text": trimmed,
            "source": source
        ])
    }

    func toggleTodo(id: String) {
        sendPayload([
            "type": "toggle_todo",
            "id": id
        ])
    }

    func deleteTodo(id: String) {
        sendPayload([
            "type": "delete_todo",
            "id": id
        ])
    }

    func clearCompletedTodos() {
        sendPayload(["type": "clear_completed_todos"])
    }

    func extractMeetingTodos() {
        isExtractingTodos = true
        sendPayload(["type": "extract_meeting_todos"])
    }

    func sendChatMessage(_ prompt: String, useBrain: Bool = true, includeScreen: Bool = false) {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        sendPayload([
            "type": "chat_send",
            "prompt": trimmed,
            "use_brain": useBrain,
            "include_screen": includeScreen
        ])
    }

    func resetChat() {
        chatTurns.removeAll()
        sendPayload(["type": "chat_reset"])
    }

    private func sendPayload(_ dict: [String: Any]) {
        guard let task = webSocketTask,
              let data = try? JSONSerialization.data(withJSONObject: dict),
              let str = String(data: data, encoding: .utf8)
        else {
            return
        }
        task.send(.string(str)) { _ in }
    }

    // MARK: - Inbound Parsing

    private func handleServerJSON(_ text: String) {
        guard let data = text.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let type = obj["type"] as? String
        else {
            return
        }

        switch type {
        case "status":
            if let p = obj["provider"] as? String { self.provider = p }
            if let m = obj["model"] as? String { self.model = m }
            if let avail = obj["available_providers"] as? [String], !avail.isEmpty {
                self.availableProviders = avail
            }
            if let models = obj["available_models"] as? [String: [String]], !models.isEmpty {
                self.availableModels = models
            }
            if let auto = obj["auto_answer"] as? Bool { self.autoAnswer = auto }
            if let lang = obj["stt_language"] as? String { self.sttLanguage = lang }
            if let pref = obj["preferred_languages"] as? [String], !pref.isEmpty {
                self.preferredLanguages = pref
            }
            if let availLangs = obj["available_languages"] as? [String: String], !availLangs.isEmpty {
                self.availableLanguages = availLangs
            }
            if let prof = obj["stt_profile"] as? String { self.sttProfile = prof }
            self.vaultPath = obj["vault_path"] as? String
            if let count = obj["indexed_notes"] as? Int { self.indexedNotes = count }

        case "transcript":
            let id = (obj["id"] as? String) ?? UUID().uuidString
            let channel = (obj["channel"] as? String) ?? "them"
            let line = (obj["text"] as? String) ?? ""
            let ts = (obj["timestamp"] as? Double).map { Date(timeIntervalSince1970: $0) } ?? Date()
            if !line.isEmpty {
                transcript.append(TranscriptItem(id: id, channel: channel, text: line, timestamp: ts))
                if transcript.count > 80 {
                    transcript.removeFirst(transcript.count - 80)
                }
            }

        case "screen_ack":
            let app = (obj["app_name"] as? String) ?? ""
            let title = (obj["window_title"] as? String) ?? ""
            let chars = (obj["ocr_chars"] as? Int) ?? 0
            let header = [app, title].filter { !$0.isEmpty }.joined(separator: " - ")
            activeScreenSummary = header.isEmpty ? "Screen synced (\(chars) chars)" : "\(header) (\(chars) chars)"

        case "answer_start":
            let turnId = (obj["turn_id"] as? String) ?? UUID().uuidString
            let prov = (obj["provider"] as? String) ?? provider
            let reason = (obj["trigger_reason"] as? String) ?? ""
            let question = (obj["question"] as? String) ?? ""
            let notes = (obj["cited_notes"] as? [String]) ?? []
            if isMinimized {
                hasUnreadAnswer = true
            }
            answers.append(
                AnswerTurn(
                    id: turnId,
                    provider: prov,
                    triggerReason: reason,
                    question: question,
                    citedNotes: notes,
                    text: "",
                    isStreaming: true,
                    latencyMs: nil
                )
            )
            if answers.count > 25 {
                answers.removeFirst(answers.count - 25)
            }

        case "answer_delta":
            guard let turnId = obj["turn_id"] as? String,
                  let delta = obj["delta"] as? String,
                  let idx = answers.firstIndex(where: { $0.id == turnId })
            else { return }
            answers[idx].text += delta

        case "answer_done":
            guard let turnId = obj["turn_id"] as? String,
                  let idx = answers.firstIndex(where: { $0.id == turnId })
            else { return }
            if let full = obj["full_text"] as? String, !full.isEmpty {
                answers[idx].text = full
            }
            answers[idx].isStreaming = false
            answers[idx].latencyMs = obj["latency_ms"] as? Int

        case "answer_cancelled":
            guard let turnId = obj["turn_id"] as? String,
                  let idx = answers.firstIndex(where: { $0.id == turnId })
            else { return }
            answers[idx].isStreaming = false
            if answers[idx].text.isEmpty {
                answers.remove(at: idx)
            }

        case "notes_saved":
            if let path = obj["path"] as? String {
                let filename = URL(fileURLWithPath: path).lastPathComponent
                statusBanner = "Saved to Obsidian: \(filename)"
            }

        case "knowledge_notes":
            if let rawNotes = obj["notes"] as? [[String: Any]] {
                vaultNotes = rawNotes.compactMap { item in
                    guard let rel = item["rel_path"] as? String,
                          let title = item["title"] as? String
                    else { return nil }
                    let tags = (item["tags"] as? [String]) ?? []
                    let size = (item["size"] as? Int) ?? 0
                    let mtime = (item["mtime"] as? Double).map { Date(timeIntervalSince1970: $0) } ?? Date()
                    return VaultNoteItem(relPath: rel, title: title, tags: tags, size: size, mtime: mtime)
                }
            }

        case "knowledge_start":
            let turnId = (obj["turn_id"] as? String) ?? UUID().uuidString
            let prov = (obj["provider"] as? String) ?? provider
            let prompt = (obj["prompt"] as? String) ?? ""
            knowledgeTurns.append(
                KnowledgeTurn(
                    id: turnId,
                    provider: prov,
                    prompt: prompt,
                    text: "",
                    isStreaming: true,
                    latencyMs: nil
                )
            )
            if knowledgeTurns.count > 25 {
                knowledgeTurns.removeFirst(knowledgeTurns.count - 25)
            }

        case "knowledge_delta":
            guard let turnId = obj["turn_id"] as? String,
                  let delta = obj["delta"] as? String,
                  let idx = knowledgeTurns.firstIndex(where: { $0.id == turnId })
            else { return }
            knowledgeTurns[idx].text += delta

        case "knowledge_done":
            guard let turnId = obj["turn_id"] as? String,
                  let idx = knowledgeTurns.firstIndex(where: { $0.id == turnId })
            else { return }
            if let full = obj["full_text"] as? String, !full.isEmpty {
                knowledgeTurns[idx].text = full
            }
            knowledgeTurns[idx].isStreaming = false
            knowledgeTurns[idx].latencyMs = obj["latency_ms"] as? Int

        case "todos_update":
            if let extracting = obj["extracting"] as? Bool {
                isExtractingTodos = extracting
            }
            if let rawTodos = obj["todos"] as? [[String: Any]] {
                todos = rawTodos.compactMap { item in
                    guard let id = item["id"] as? String,
                          let text = item["text"] as? String
                    else { return nil }
                    return TodoItemModel(
                        id: id,
                        text: text,
                        done: (item["done"] as? Bool) ?? false,
                        source: (item["source"] as? String) ?? "manual",
                        date: (item["date"] as? String) ?? ""
                    )
                }
            }
            if let added = obj["added_count"] as? Int, added > 0 {
                statusBanner = added == 1 ? "Added 1 task to Tasks.md" : "Added \(added) tasks to Tasks.md"
            }

        case "chat_start":
            guard let turnId = obj["turn_id"] as? String else { return }
            let turn = ChatTurn(
                id: turnId,
                provider: (obj["provider"] as? String) ?? provider,
                prompt: (obj["prompt"] as? String) ?? "",
                citedNotes: (obj["cited_notes"] as? [String]) ?? [],
                text: "",
                isStreaming: true,
                latencyMs: nil
            )
            chatTurns.append(turn)

        case "chat_delta":
            guard let turnId = obj["turn_id"] as? String,
                  let delta = obj["delta"] as? String,
                  let idx = chatTurns.firstIndex(where: { $0.id == turnId })
            else { return }
            chatTurns[idx].text += delta

        case "chat_done":
            guard let turnId = obj["turn_id"] as? String,
                  let idx = chatTurns.firstIndex(where: { $0.id == turnId })
            else { return }
            if let full = obj["full_text"] as? String, !full.isEmpty {
                chatTurns[idx].text = full
            }
            chatTurns[idx].isStreaming = false
            chatTurns[idx].latencyMs = obj["latency_ms"] as? Int

        case "chat_cleared":
            chatTurns.removeAll()

        case "error":
            if let msg = obj["message"] as? String {
                statusBanner = msg
            }

        default:
            break
        }
    }
}
