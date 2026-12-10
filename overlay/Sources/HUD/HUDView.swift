import AppKit
import SwiftUI

enum HUDTab: String {
    case live
    case knowledge
    case settings
}

struct HUDView: View {
    @ObservedObject var client: BackendClient
    let onSetLive: (Bool) -> Void
    let onPickVault: () -> Void

    @State private var selectedTab: HUDTab = .live
    @State private var manualPrompt: String = ""
    @State private var knowledgePrompt: String = ""
    @State private var noteSearch: String = ""
    @State private var showTranscript: Bool = true
    @State private var showNotesBrowser: Bool = true

    var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider().opacity(0.25)
            tabBar
            Divider().opacity(0.2)
            contextStrip
            if let banner = client.statusBanner {
                bannerBar(banner)
            }
            if selectedTab == .live {
                liveTabBody
            } else if selectedTab == .knowledge {
                knowledgeTabBody
            } else {
                settingsTabBody
            }
        }
        .background(.ultraThinMaterial)
        .background(Color.black.opacity(0.55))
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(Color.white.opacity(0.14), lineWidth: 1)
        )
        .preferredColorScheme(.dark)
    }

    private var tabBar: some View {
        HStack(spacing: 6) {
            tabButton(tab: .live, title: "Live", icon: "waveform")
            tabButton(tab: .knowledge, title: "Knowledge (\(client.indexedNotes))", icon: "books.vertical")
            tabButton(tab: .settings, title: "Settings", icon: "gearshape")
            Spacer()
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(Color.white.opacity(0.03))
    }

    private func tabButton(tab: HUDTab, title: String, icon: String) -> some View {
        let active = selectedTab == tab
        return Button {
            selectedTab = tab
            if tab == .knowledge {
                client.requestNotesList()
            }
        } label: {
            HStack(spacing: 5) {
                Image(systemName: icon)
                    .font(.system(size: 10))
                Text(title)
                    .font(.system(size: 11, weight: active ? .semibold : .regular))
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(active ? Color.white.opacity(0.16) : Color.clear)
            .foregroundColor(active ? .white : .secondary)
            .clipShape(Capsule())
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private var liveTabBody: some View {
        answersFeed
        if showTranscript {
            Divider().opacity(0.25)
            transcriptStrip
        }
        Divider().opacity(0.25)
        quickActionsBar
        footerControls
    }

    @ViewBuilder
    private var knowledgeTabBody: some View {
        knowledgeNotesDrawer
        Divider().opacity(0.25)
        knowledgeFeed
        Divider().opacity(0.25)
        knowledgeQuickActionsBar
        knowledgeFooterControls
    }

    private var settingsTabBody: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                // Provider & Model Section
                VStack(alignment: .leading, spacing: 8) {
                    Text("AI ASSISTANT")
                        .font(.system(size: 9.5, weight: .bold))
                        .foregroundColor(.secondary)

                    VStack(alignment: .leading, spacing: 6) {
                        Text("Provider")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundColor(.white.opacity(0.85))
                        HStack(spacing: 4) {
                            ForEach(client.availableProviders, id: \.self) { prov in
                                Button {
                                    client.setProvider(prov)
                                } label: {
                                    Text(prov.capitalized)
                                        .font(.system(size: 11.5, weight: client.provider == prov ? .semibold : .regular))
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 6)
                                        .background(client.provider == prov ? Color.accentColor.opacity(0.85) : Color.white.opacity(0.07))
                                        .foregroundColor(client.provider == prov ? .white : .secondary)
                                        .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }

                    VStack(alignment: .leading, spacing: 6) {
                        Text("Model (\(client.provider.capitalized))")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundColor(.white.opacity(0.85))
                        HStack(spacing: 4) {
                            ForEach(client.availableModels[client.provider] ?? [client.model], id: \.self) { candidate in
                                Button {
                                    client.setModel(candidate)
                                } label: {
                                    Text(candidate)
                                        .font(.system(size: 11, weight: client.model == candidate ? .semibold : .regular))
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 6)
                                        .background(client.model == candidate ? Color.mint.opacity(0.28) : Color.white.opacity(0.07))
                                        .foregroundColor(client.model == candidate ? .mint : .secondary)
                                        .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }
                .padding(11)
                .background(Color.white.opacity(0.05))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))

                // Live Behavior Section
                VStack(alignment: .leading, spacing: 8) {
                    Text("LIVE BEHAVIOR")
                        .font(.system(size: 9.5, weight: .bold))
                        .foregroundColor(.secondary)

                    Toggle(isOn: Binding(
                        get: { client.autoAnswer },
                        set: { client.setAutoAnswer($0) }
                    )) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Auto-Answer & Proactive Coach")
                                .font(.system(size: 12, weight: .medium))
                            Text("Automatically answer questions and generate periodic AI notes & follow-up questions.")
                                .font(.system(size: 10))
                                .foregroundColor(.secondary)
                        }
                    }
                    .toggleStyle(.switch)
                }
                .padding(11)
                .background(Color.white.opacity(0.05))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))

                // Obsidian Vault Section
                VStack(alignment: .leading, spacing: 8) {
                    Text("OBSIDIAN BRAIN VAULT")
                        .font(.system(size: 9.5, weight: .bold))
                        .foregroundColor(.secondary)

                    Text(client.vaultPath ?? "No vault configured")
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundColor(.white.opacity(0.85))
                        .lineLimit(2)
                        .truncationMode(.middle)

                    HStack(spacing: 8) {
                        Button(action: onPickVault) {
                            Label("Change Vault...", systemImage: "folder.badge.gearshape")
                                .font(.system(size: 11, weight: .medium))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5)
                                .background(Color.white.opacity(0.1))
                                .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                        }
                        .buttonStyle(.plain)

                        if let path = client.vaultPath {
                            Button {
                                NSWorkspace.shared.open(URL(fileURLWithPath: path))
                            } label: {
                                Label("Open Folder", systemImage: "arrow.up.right.square")
                                    .font(.system(size: 11, weight: .medium))
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 5)
                                    .background(Color.white.opacity(0.08))
                                    .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                .padding(11)
                .background(Color.white.opacity(0.05))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))

                // Shortcuts Section
                VStack(alignment: .leading, spacing: 5) {
                    Text("SHORTCUTS")
                        .font(.system(size: 9.5, weight: .bold))
                        .foregroundColor(.secondary)
                    shortcutRow("Cmd + Shift + Space", "Answer now")
                    shortcutRow("Cmd + Shift + L", "Toggle Live / Offline")
                    shortcutRow("Cmd + Shift + H", "Show / Hide HUD")
                }
                .padding(11)
                .background(Color.white.opacity(0.05))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
            .padding(12)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func shortcutRow(_ keys: String, _ label: String) -> some View {
        HStack {
            Text(label)
                .font(.system(size: 11))
                .foregroundColor(.white.opacity(0.85))
            Spacer()
            Text(keys)
                .font(.system(size: 10, design: .monospaced))
                .foregroundColor(.secondary)
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(Color.white.opacity(0.07))
                .clipShape(RoundedRectangle(cornerRadius: 5, style: .continuous))
        }
    }

    private var filteredNotes: [VaultNoteItem] {
        let q = noteSearch.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return client.vaultNotes }
        return client.vaultNotes.filter { note in
            note.title.lowercased().contains(q)
                || note.relPath.lowercased().contains(q)
                || note.tags.contains(where: { $0.lowercased().contains(q) })
        }
    }

    private var knowledgeNotesDrawer: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text("OBSIDIAN VAULT NOTES")
                    .font(.system(size: 9, weight: .bold))
                    .foregroundColor(.secondary)
                Spacer()
                Button {
                    client.requestNotesList()
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 9.5))
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.plain)
                .help("Refresh note list")
                Button {
                    showNotesBrowser.toggle()
                } label: {
                    Text(showNotesBrowser ? "Hide" : "Show (\(client.vaultNotes.count))")
                        .font(.system(size: 9.5))
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.plain)
            }

            if showNotesBrowser {
                TextField("Filter notes...", text: $noteSearch)
                    .textFieldStyle(.plain)
                    .font(.system(size: 10.5))
                    .padding(.horizontal, 7)
                    .padding(.vertical, 4)
                    .background(Color.white.opacity(0.07))
                    .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))

                if filteredNotes.isEmpty {
                    Text(client.vaultNotes.isEmpty ? "No Markdown notes in vault yet." : "No matching notes.")
                        .font(.system(size: 10))
                        .foregroundColor(.secondary)
                } else {
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 4) {
                            ForEach(filteredNotes.prefix(20)) { note in
                                HStack(spacing: 6) {
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(note.title)
                                            .font(.system(size: 11, weight: .medium))
                                            .foregroundColor(.white.opacity(0.92))
                                            .lineLimit(1)
                                        Text(note.relPath)
                                            .font(.system(size: 9))
                                            .foregroundColor(.secondary)
                                            .lineLimit(1)
                                    }
                                    Spacer()
                                    if let vault = client.vaultPath {
                                        Button {
                                            let url = URL(fileURLWithPath: vault).appendingPathComponent(note.relPath)
                                            NSWorkspace.shared.open(url)
                                        } label: {
                                            Image(systemName: "arrow.up.right.square")
                                                .font(.system(size: 10))
                                                .foregroundColor(.secondary)
                                        }
                                        .buttonStyle(.plain)
                                        .help("Open note")
                                    }
                                    Button {
                                        client.deleteNote(relPath: note.relPath)
                                    } label: {
                                        Image(systemName: "trash")
                                            .font(.system(size: 10))
                                            .foregroundColor(.red.opacity(0.8))
                                    }
                                    .buttonStyle(.plain)
                                    .help("Move note to .trash")
                                }
                                .padding(.horizontal, 7)
                                .padding(.vertical, 4)
                                .background(Color.white.opacity(0.05))
                                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                            }
                        }
                    }
                    .frame(maxHeight: 110)
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(Color.black.opacity(0.18))
    }

    private var knowledgeFeed: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    if client.knowledgeTurns.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("Teach & curate your Obsidian brain.")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundColor(.primary.opacity(0.9))
                            Text("Ask in plain language to add notes, capture facts from this meeting, clean duplicates, update your bio, or organize [[wikilinks]]. Changes write directly to your vault and re-index live.")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color.white.opacity(0.05))
                        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    } else {
                        ForEach(Array(client.knowledgeTurns.reversed())) { turn in
                            knowledgeCard(turn)
                                .id(turn.id)
                        }
                    }
                }
                .padding(12)
            }
            .onChange(of: client.knowledgeTurns.count) { _, _ in
                if let newestId = client.knowledgeTurns.last?.id {
                    withAnimation(.easeOut(duration: 0.15)) {
                        proxy.scrollTo(newestId, anchor: .top)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func knowledgeCard(_ turn: KnowledgeTurn) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 6) {
                Text(turn.prompt)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(.mint)
                    .lineLimit(2)
                Spacer()
                Text(turn.provider.capitalized)
                    .font(.system(size: 9, weight: .semibold))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Color.white.opacity(0.1))
                    .clipShape(Capsule())
                if let ms = turn.latencyMs {
                    Text(String(format: "%.1fs", Double(ms) / 1000.0))
                        .font(.system(size: 9))
                        .foregroundColor(.secondary)
                } else if turn.isStreaming {
                    ProgressView()
                        .controlSize(.mini)
                }
            }

            Text(markdownText(turn.text.isEmpty ? "Updating Obsidian vault..." : turn.text))
                .font(.system(size: 12.5))
                .foregroundColor(.white.opacity(0.95))
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(10)
        .background(Color.white.opacity(0.07))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private var knowledgeQuickActionsBar: some View {
        HStack(spacing: 6) {
            knowledgeChip(
                title: "Learn from meeting",
                icon: "sparkles",
                prompt: "Extract the durable facts, projects, people, decisions, and action items from the current meeting context and save or update well-structured Obsidian notes with [[wikilinks]] and #tags.",
                includeMeeting: true
            )
            knowledgeChip(
                title: "Clean & organize",
                icon: "wand.and.stars",
                prompt: "Review all notes in the vault, clean up clutter or duplicates, improve structure and #tags, add helpful [[wikilinks]], and remove obsolete empty/duplicate files.",
                includeMeeting: false
            )
            knowledgeChip(
                title: "Vault summary",
                icon: "doc.text.magnifyingglass",
                prompt: "Summarize what my Obsidian brain currently knows across all notes and suggest 3 high-value notes I should add next.",
                includeMeeting: false
            )
            Spacer()
        }
        .padding(.horizontal, 10)
        .padding(.top, 7)
        .padding(.bottom, 2)
    }

    private func knowledgeChip(title: String, icon: String, prompt: String, includeMeeting: Bool) -> some View {
        Button {
            client.sendKnowledgeAsk(prompt: prompt, includeMeeting: includeMeeting)
        } label: {
            HStack(spacing: 4) {
                Image(systemName: icon)
                    .font(.system(size: 9.5))
                Text(title)
                    .font(.system(size: 10, weight: .medium))
            }
            .padding(.horizontal, 7)
            .padding(.vertical, 4)
            .background(Color.mint.opacity(0.14))
            .foregroundColor(.mint)
            .clipShape(Capsule())
        }
        .buttonStyle(.plain)
    }

    private var knowledgeFooterControls: some View {
        HStack(spacing: 6) {
            TextField("Add, update, or clean notes in your brain...", text: $knowledgePrompt)
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .padding(.horizontal, 8)
                .padding(.vertical, 6)
                .background(Color.white.opacity(0.09))
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                .onSubmit {
                    submitKnowledge()
                }

            Button {
                submitKnowledge()
            } label: {
                Text("Teach")
                    .font(.system(size: 11, weight: .semibold))
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Color.mint.opacity(0.85))
                    .foregroundColor(.black)
                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    private func submitKnowledge() {
        let trimmed = knowledgePrompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let mentionsMeeting = trimmed.lowercased().contains("meeting")
            || trimmed.lowercased().contains("call")
            || trimmed.lowercased().contains("встреч")
            || trimmed.lowercased().contains("созвон")
        client.sendKnowledgeAsk(prompt: trimmed, includeMeeting: mentionsMeeting)
        knowledgePrompt = ""
    }

    private var headerBar: some View {
        HStack(spacing: 8) {
            // Live / Offline segmented switch
            HStack(spacing: 2) {
                Button {
                    onSetLive(true)
                } label: {
                    HStack(spacing: 4) {
                        Circle()
                            .fill(client.isCapturing ? Color.green : Color.gray.opacity(0.6))
                            .frame(width: 6, height: 6)
                        Text("Live")
                            .font(.system(size: 11, weight: client.isCapturing ? .semibold : .regular))
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(client.isCapturing ? Color.green.opacity(0.28) : Color.clear)
                    .foregroundColor(client.isCapturing ? .white : .secondary)
                    .clipShape(Capsule())
                }
                .buttonStyle(.plain)

                Button {
                    onSetLive(false)
                } label: {
                    HStack(spacing: 4) {
                        Circle()
                            .fill(!client.isCapturing ? Color.red.opacity(0.85) : Color.gray.opacity(0.5))
                            .frame(width: 6, height: 6)
                        Text("Offline")
                            .font(.system(size: 11, weight: !client.isCapturing ? .semibold : .regular))
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(!client.isCapturing ? Color.red.opacity(0.28) : Color.clear)
                    .foregroundColor(!client.isCapturing ? .white : .secondary)
                    .clipShape(Capsule())
                }
                .buttonStyle(.plain)
            }
            .padding(2)
            .background(Color.white.opacity(0.08))
            .clipShape(Capsule())
            .help("Switch between Live capture and Offline mode (Cmd+Shift+L)")

            Spacer()

            // Compact active provider/model pill — click to open Settings
            Button {
                selectedTab = .settings
            } label: {
                HStack(spacing: 4) {
                    Text("\(client.provider.capitalized) · \(client.model)")
                        .font(.system(size: 10.5, weight: .medium))
                    if !client.autoAnswer {
                        Image(systemName: "bolt.slash")
                            .font(.system(size: 9))
                            .foregroundColor(.orange)
                    }
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(Color.white.opacity(0.08))
                .foregroundColor(.white.opacity(0.88))
                .clipShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Open Settings to change provider, model, or auto-answer")

            Button {
                client.saveMeetingNotes()
            } label: {
                Image(systemName: "square.and.arrow.down")
                    .font(.system(size: 11))
                    .padding(5)
                    .background(Color.white.opacity(0.08))
                    .clipShape(Circle())
            }
            .buttonStyle(.plain)
            .help("Save meeting notes to Obsidian")

            Button {
                client.resetMeeting()
            } label: {
                Image(systemName: "arrow.counterclockwise")
                    .font(.system(size: 11))
                    .padding(5)
                    .background(Color.white.opacity(0.08))
                    .clipShape(Circle())
            }
            .buttonStyle(.plain)
            .help("Reset meeting session")
        }
        .padding(.horizontal, 12)
        .padding(.top, 10)
        .padding(.bottom, 8)
    }

    private var contextStrip: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(!client.isConnected ? Color.red : (client.isCapturing ? Color.mint : Color.gray))
                .frame(width: 6, height: 6)
            Text(
                !client.isConnected
                    ? "Connecting to local brain (127.0.0.1:8765)..."
                    : (client.isCapturing ? client.activeScreenSummary : "Offline — mic, audio & screen capture stopped")
            )
                .font(.system(size: 10))
                .foregroundColor(.secondary)
                .lineLimit(1)
                .truncationMode(.tail)

            Spacer()

            Button(action: onPickVault) {
                HStack(spacing: 4) {
                    Image(systemName: "brain.head.profile")
                        .font(.system(size: 10))
                    Text(client.vaultPath != nil ? "\(client.indexedNotes) notes" : "Set Vault")
                        .font(.system(size: 10, weight: .medium))
                }
                .foregroundColor(client.vaultPath != nil ? .mint : .orange)
            }
            .buttonStyle(.plain)
            .help(client.vaultPath ?? "Choose your Obsidian vault folder")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 5)
        .background(Color.white.opacity(0.04))
    }

    private func bannerBar(_ text: String) -> some View {
        HStack(spacing: 6) {
            Text(text)
                .font(.system(size: 11))
                .foregroundColor(.white)
                .lineLimit(2)
            Spacer()
            Button {
                client.statusBanner = nil
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 9, weight: .bold))
                    .foregroundColor(.secondary)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(Color.orange.opacity(0.22))
    }

    private var answersFeed: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    if client.answers.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(client.isCapturing ? "Live — hidden from screen share." : "Offline — audio & screen capture are off.")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundColor(.primary.opacity(0.85))
                            Text(
                                client.isCapturing
                                    ? "Questions & live AI notes stream here automatically, or press Cmd+Shift+Space anytime."
                                    : "Switch to Live (or press Cmd+Shift+L) when you join a meeting. You can still type questions or save notes while offline."
                            )
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color.white.opacity(0.05))
                        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    } else {
                        ForEach(Array(client.answers.reversed())) { turn in
                            answerCard(turn)
                                .id(turn.id)
                        }
                    }
                }
                .padding(12)
            }
            .onChange(of: client.answers.count) { _, _ in
                if let newestId = client.answers.last?.id {
                    withAnimation(.easeOut(duration: 0.15)) {
                        proxy.scrollTo(newestId, anchor: .top)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func answerCard(_ turn: AnswerTurn) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 6) {
                Text(turn.question)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(.cyan.opacity(0.95))
                    .lineLimit(2)
                Spacer()
                Text(turn.provider.capitalized)
                    .font(.system(size: 9, weight: .semibold))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Color.white.opacity(0.1))
                    .clipShape(Capsule())
                if let ms = turn.latencyMs {
                    Text(String(format: "%.1fs", Double(ms) / 1000.0))
                        .font(.system(size: 9))
                        .foregroundColor(.secondary)
                } else if turn.isStreaming {
                    ProgressView()
                        .controlSize(.mini)
                }
            }

            if !turn.citedNotes.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        ForEach(turn.citedNotes, id: \.self) { note in
                            Text("[[\(note)]]")
                                .font(.system(size: 9, weight: .medium))
                                .foregroundColor(.mint)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Color.mint.opacity(0.14))
                                .clipShape(Capsule())
                        }
                    }
                }
            }

            Text(markdownText(turn.text.isEmpty ? "Thinking..." : turn.text))
                .font(.system(size: 13))
                .foregroundColor(.white.opacity(0.95))
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(10)
        .background(Color.white.opacity(0.07))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private var transcriptStrip: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("LIVE TRANSCRIPT")
                    .font(.system(size: 9, weight: .bold))
                    .foregroundColor(.secondary)
                Spacer()
                Button {
                    showTranscript.toggle()
                } label: {
                    Text("Hide")
                        .font(.system(size: 9))
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.plain)
            }
            if client.transcript.isEmpty {
                Text("No speech transcribed yet.")
                    .font(.system(size: 10))
                    .foregroundColor(.secondary.opacity(0.75))
            } else {
                ForEach(client.transcript.suffix(3)) { item in
                    HStack(alignment: .top, spacing: 5) {
                        Text(item.channel == "them" ? "Them" : "Me")
                            .font(.system(size: 9, weight: .bold))
                            .foregroundColor(item.channel == "them" ? .orange : .mint)
                            .frame(width: 28, alignment: .leading)
                        Text(item.text)
                            .font(.system(size: 10.5))
                            .foregroundColor(.white.opacity(0.85))
                            .lineLimit(2)
                    }
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(Color.black.opacity(0.22))
    }

    private var quickActionsBar: some View {
        HStack(spacing: 6) {
            quickChip(title: "What to ask?", icon: "questionmark.bubble", action: "suggest_questions")
            quickChip(title: "AI Notes", icon: "list.bullet.rectangle", action: "live_notes")
            quickChip(title: "Risks / Clarify", icon: "exclamationmark.triangle", action: "risks_clarify")
            Spacer()
        }
        .padding(.horizontal, 10)
        .padding(.top, 7)
        .padding(.bottom, 2)
    }

    private func quickChip(title: String, icon: String, action: String) -> some View {
        Button {
            client.sendManualAsk(prompt: nil, includeScreen: true, action: action)
        } label: {
            HStack(spacing: 4) {
                Image(systemName: icon)
                    .font(.system(size: 10))
                Text(title)
                    .font(.system(size: 10.5, weight: .medium))
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(Color.white.opacity(0.09))
            .foregroundColor(.white.opacity(0.9))
            .clipShape(Capsule())
        }
        .buttonStyle(.plain)
    }

    private var footerControls: some View {
        HStack(spacing: 6) {
            if !showTranscript {
                Button {
                    showTranscript = true
                } label: {
                    Image(systemName: "text.bubble")
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.plain)
                .help("Show live transcript")
            }

            TextField("Ask follow-up or hit Answer Now...", text: $manualPrompt)
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .padding(.horizontal, 8)
                .padding(.vertical, 6)
                .background(Color.white.opacity(0.09))
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                .onSubmit {
                    submitPrompt()
                }

            Button {
                submitPrompt()
            } label: {
                Text("Answer")
                    .font(.system(size: 11, weight: .semibold))
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Color.accentColor)
                    .foregroundColor(.white)
                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
            .buttonStyle(.plain)
            .help("Trigger answer now (Cmd+Shift+Space)")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    private func submitPrompt() {
        let trimmed = manualPrompt.trimmingCharacters(in: .whitespacesAndNewlines)
        client.sendManualAsk(prompt: trimmed.isEmpty ? nil : trimmed, includeScreen: true)
        manualPrompt = ""
    }

    private func markdownText(_ raw: String) -> AttributedString {
        (try? AttributedString(
            markdown: raw,
            options: AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        )) ?? AttributedString(raw)
    }
}
