import AppKit
import SwiftUI

enum HUDTab: String {
    case live
    case chat
    case todos
    case knowledge
    case settings
}

struct HUDView: View {
    @ObservedObject var client: BackendClient
    let onPickVault: () -> Void
    let onSetMinimized: (Bool) -> Void

    @State private var selectedTab: HUDTab = .live
    @State private var manualPrompt: String = ""
    @State private var chatPrompt: String = ""
    @State private var chatUseBrain: Bool = true
    @State private var chatIncludeScreen: Bool = false
    @State private var knowledgePrompt: String = ""
    @State private var newTodoText: String = ""
    @State private var noteSearch: String = ""
    @State private var customLangCode: String = ""
    @State private var showTranscript: Bool = true
    @State private var showNotesBrowser: Bool = true

    var body: some View {
        Group {
            if client.isMinimized {
                minimizedDotView
            } else {
                expandedHUDView
            }
        }
        .preferredColorScheme(.dark)
    }

    private var isStreamingAny: Bool {
        client.answers.contains(where: { $0.isStreaming })
            || client.chatTurns.contains(where: { $0.isStreaming })
            || client.knowledgeTurns.contains(where: { $0.isStreaming })
    }

    private var dotAccentColor: Color {
        if isStreamingAny || client.hasUnreadAnswer {
            return .cyan
        }
        return client.isCapturing ? .green : .gray
    }

    private var minimizedDotView: some View {
        Button {
            onSetMinimized(false)
        } label: {
            ZStack {
                Circle()
                    .fill(.ultraThinMaterial)
                    .background(Circle().fill(Color.black.opacity(0.68)))
                    .overlay(
                        Circle()
                            .stroke(dotAccentColor.opacity(0.85), lineWidth: 2)
                    )
                    .shadow(color: dotAccentColor.opacity(0.4), radius: 6)

                Image(systemName: "cat.fill")
                    .font(.system(size: 18, weight: .semibold))
                    .foregroundColor(client.isCapturing ? .white : .secondary)

                // Status / unread dot badge in top-right of the orb
                Circle()
                    .fill(dotAccentColor)
                    .frame(width: 9, height: 9)
                    .overlay(Circle().stroke(Color.black.opacity(0.8), lineWidth: 1.5))
                    .offset(x: 13, y: -13)
            }
            .frame(width: 44, height: 44)
        }
        .buttonStyle(.plain)
        .frame(width: 50, height: 50)
        .help("Click to open Brain Copilot")
    }

    private var expandedHUDView: some View {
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
            } else if selectedTab == .chat {
                chatTabBody
            } else if selectedTab == .todos {
                todosTabBody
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
    }

    private var openTodosCount: Int {
        client.todos.filter { !$0.done }.count
    }

    private var tabBar: some View {
        HStack(spacing: 4) {
            tabButton(tab: .live, title: "Live", icon: "waveform")
            tabButton(tab: .chat, title: "Chat", icon: "bubble.left.and.bubble.right")
            tabButton(
                tab: .todos,
                title: openTodosCount > 0 ? "To-Do (\(openTodosCount))" : "To-Do",
                icon: "checklist"
            )
            tabButton(tab: .knowledge, title: "Brain", icon: "books.vertical")
            Spacer()
            Button {
                selectedTab = .settings
            } label: {
                Image(systemName: "gearshape")
                    .font(.system(size: 11.5, weight: selectedTab == .settings ? .semibold : .regular))
                    .padding(6)
                    .background(selectedTab == .settings ? Color.white.opacity(0.16) : Color.clear)
                    .foregroundColor(selectedTab == .settings ? .white : .secondary)
                    .clipShape(Circle())
            }
            .buttonStyle(.plain)
            .help("Settings")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(Color.white.opacity(0.03))
    }

    private func tabButton(tab: HUDTab, title: String, icon: String) -> some View {
        let active = selectedTab == tab
        return Button {
            selectedTab = tab
            if tab == .knowledge {
                client.requestNotesList()
            } else if tab == .todos {
                client.requestTodosList()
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
    private var chatTabBody: some View {
        // Compact options bar
        HStack(spacing: 6) {
            Button {
                chatUseBrain.toggle()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "books.vertical")
                        .font(.system(size: 9.5))
                    Text("Brain")
                        .font(.system(size: 10.5, weight: .medium))
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(chatUseBrain ? Color.mint.opacity(0.2) : Color.white.opacity(0.06))
                .foregroundColor(chatUseBrain ? .mint : .secondary)
                .clipShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Include relevant Obsidian vault notes when helpful")

            Button {
                chatIncludeScreen.toggle()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "macwindow")
                        .font(.system(size: 9.5))
                    Text("Screen")
                        .font(.system(size: 10.5, weight: .medium))
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(chatIncludeScreen ? Color.cyan.opacity(0.2) : Color.white.opacity(0.06))
                .foregroundColor(chatIncludeScreen ? .cyan : .secondary)
                .clipShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Attach your current screen context to the next message")

            Spacer()

            if !client.chatTurns.isEmpty {
                Button {
                    client.resetChat()
                } label: {
                    HStack(spacing: 3) {
                        Image(systemName: "arrow.counterclockwise")
                            .font(.system(size: 9.5))
                        Text("Clear")
                            .font(.system(size: 10))
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(Color.white.opacity(0.07))
                    .foregroundColor(.secondary)
                    .clipShape(Capsule())
                }
                .buttonStyle(.plain)
                .help("Clear personal chat history")
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(Color.black.opacity(0.16))

        Divider().opacity(0.2)

        // Conversation feed (chronological, auto-scrolling to newest message)
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    if client.chatTurns.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("Personal Chat")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundColor(.white.opacity(0.9))
                            Text("Private 1-on-1 chat using **\(client.provider.capitalized) (\(client.model))**.\n\n• Ask questions, brainstorm, draft messages, or debug code.\n• Toggle **Brain** to pull context from your Obsidian vault, or **Screen** to ask about what's on screen.\n• Type `todo: ...` / `remind me to ...` / `додай задачу ...` to add directly to your To-Do list.")
                                .font(.system(size: 11.5))
                                .foregroundColor(.secondary)
                        }
                        .padding(14)
                    } else {
                        ForEach(client.chatTurns) { turn in
                            chatTurnView(turn)
                                .id(turn.id)
                        }
                    }
                    Color.clear
                        .frame(height: 1)
                        .id("chat-bottom")
                }
                .padding(10)
            }
            .onChange(of: client.chatTurns.count) { _, _ in
                withAnimation(.easeOut(duration: 0.18)) {
                    proxy.scrollTo("chat-bottom", anchor: .bottom)
                }
            }
            .onChange(of: client.chatTurns.last?.text) { _, _ in
                proxy.scrollTo("chat-bottom", anchor: .bottom)
            }
        }
        .frame(maxHeight: .infinity)

        Divider().opacity(0.25)

        // Chat composer
        HStack(spacing: 8) {
            TextField("Message your assistant...", text: $chatPrompt)
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .padding(.horizontal, 9)
                .padding(.vertical, 6)
                .background(Color.white.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                .onSubmit {
                    submitPersonalChat()
                }

            Button {
                submitPersonalChat()
            } label: {
                Text("Send")
                    .font(.system(size: 11.5, weight: .semibold))
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .background(Color.accentColor.opacity(0.85))
                    .foregroundColor(.white)
                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    private func chatTurnView(_ turn: ChatTurn) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            // User bubble (right-aligned)
            HStack {
                Spacer(minLength: 44)
                Text(turn.prompt)
                    .font(.system(size: 12.5))
                    .foregroundColor(.white)
                    .textSelection(.enabled)
                    .padding(.horizontal, 11)
                    .padding(.vertical, 7)
                    .background(Color.accentColor.opacity(0.38))
                    .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
            }

            // Assistant bubble (left-aligned)
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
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
                    Spacer()
                    if !turn.text.isEmpty && !turn.isStreaming {
                        Button {
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(turn.text, forType: .string)
                            client.statusBanner = "Copied reply to clipboard"
                        } label: {
                            Image(systemName: "doc.on.doc")
                                .font(.system(size: 9.5))
                                .foregroundColor(.secondary)
                        }
                        .buttonStyle(.plain)
                        .help("Copy reply")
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
            .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
        }
    }

    private func submitPersonalChat() {
        let trimmed = chatPrompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        client.sendChatMessage(trimmed, useBrain: chatUseBrain, includeScreen: chatIncludeScreen)
        chatPrompt = ""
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

    @ViewBuilder
    private var todosTabBody: some View {
        let openItems = client.todos.filter { !$0.done }
        let doneItems = client.todos.filter { $0.done }

        // Action bar
        HStack(spacing: 6) {
            Button {
                client.extractMeetingTodos()
            } label: {
                HStack(spacing: 5) {
                    if client.isExtractingTodos {
                        ProgressView()
                            .controlSize(.mini)
                    } else {
                        Image(systemName: "sparkles")
                            .font(.system(size: 10))
                    }
                    Text(client.isExtractingTodos ? "Extracting..." : "Extract from meeting")
                        .font(.system(size: 11, weight: .medium))
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(Color.cyan.opacity(0.22))
                .foregroundColor(.cyan)
                .clipShape(Capsule())
            }
            .buttonStyle(.plain)
            .disabled(client.isExtractingTodos)

            if !doneItems.isEmpty {
                Button {
                    client.clearCompletedTodos()
                } label: {
                    Text("Clear done (\(doneItems.count))")
                        .font(.system(size: 10.5))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5)
                        .background(Color.white.opacity(0.08))
                        .foregroundColor(.secondary)
                        .clipShape(Capsule())
                }
                .buttonStyle(.plain)
            }

            Spacer()

            if let vaultPath = client.vaultPath, !vaultPath.isEmpty {
                Button {
                    let tasksURL = URL(fileURLWithPath: vaultPath).appendingPathComponent("Tasks.md")
                    if FileManager.default.fileExists(atPath: tasksURL.path) {
                        NSWorkspace.shared.open(tasksURL)
                    } else {
                        NSWorkspace.shared.open(URL(fileURLWithPath: vaultPath))
                    }
                } label: {
                    HStack(spacing: 3) {
                        Image(systemName: "doc.text")
                            .font(.system(size: 9.5))
                        Text("Tasks.md")
                            .font(.system(size: 10))
                    }
                    .foregroundColor(.secondary)
                }
                .buttonStyle(.plain)
                .help("Open Tasks.md in your default Markdown/Obsidian app")
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(Color.black.opacity(0.16))

        Divider().opacity(0.2)

        // To-Do items list
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 6) {
                if client.todos.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("No to-do items yet")
                            .font(.system(size: 12.5, weight: .semibold))
                            .foregroundColor(.white.opacity(0.85))
                        Text("• Add tasks below or type `todo: ...` / `remind me to ...` / `додай задачу ...` in Live or Brain chat.\n• Click **Extract from meeting** to pull action items from the live transcript.\n• Everything is saved as native Obsidian checkboxes in `Tasks.md`.")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                    }
                    .padding(14)
                } else {
                    ForEach(openItems) { item in
                        todoRow(item)
                    }
                    if !doneItems.isEmpty {
                        Text("COMPLETED (\(doneItems.count))")
                            .font(.system(size: 9, weight: .bold))
                            .foregroundColor(.secondary)
                            .padding(.top, openItems.isEmpty ? 2 : 8)
                            .padding(.leading, 4)
                        ForEach(doneItems) { item in
                            todoRow(item)
                        }
                    }
                }
            }
            .padding(10)
        }
        .frame(maxHeight: .infinity)

        Divider().opacity(0.25)

        // Quick-add footer
        HStack(spacing: 8) {
            TextField("Add a to-do item...", text: $newTodoText)
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .padding(.horizontal, 9)
                .padding(.vertical, 6)
                .background(Color.white.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                .onSubmit {
                    submitNewTodo()
                }

            Button {
                submitNewTodo()
            } label: {
                Text("Add")
                    .font(.system(size: 11.5, weight: .semibold))
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .background(Color.accentColor.opacity(0.85))
                    .foregroundColor(.white)
                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    private func todoRow(_ item: TodoItemModel) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Button {
                client.toggleTodo(id: item.id)
            } label: {
                Image(systemName: item.done ? "checkmark.circle.fill" : "circle")
                    .font(.system(size: 14))
                    .foregroundColor(item.done ? .mint : .white.opacity(0.75))
            }
            .buttonStyle(.plain)
            .padding(.top, 1)

            VStack(alignment: .leading, spacing: 3) {
                Text(item.text)
                    .font(.system(size: 12.5))
                    .foregroundColor(item.done ? .secondary : .white.opacity(0.95))
                    .strikethrough(item.done, color: .secondary)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)

                HStack(spacing: 6) {
                    Text(item.source)
                        .font(.system(size: 9, weight: .medium))
                        .foregroundColor(todoSourceColor(item.source))
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(todoSourceColor(item.source).opacity(0.15))
                        .clipShape(Capsule())

                    if !item.date.isEmpty {
                        Text(item.date)
                            .font(.system(size: 9))
                            .foregroundColor(.secondary.opacity(0.8))
                    }
                }
            }

            Button {
                client.deleteTodo(id: item.id)
            } label: {
                Image(systemName: "trash")
                    .font(.system(size: 10))
                    .foregroundColor(.red.opacity(0.7))
                    .padding(4)
            }
            .buttonStyle(.plain)
            .help("Remove task")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(Color.white.opacity(item.done ? 0.035 : 0.07))
        .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
    }

    private func todoSourceColor(_ source: String) -> Color {
        switch source.lowercased() {
        case "meeting": return .cyan
        case "chat": return .purple
        case "obsidian": return .mint
        default: return .secondary
        }
    }

    private func submitNewTodo() {
        let trimmed = newTodoText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        client.addTodo(trimmed, source: "manual")
        newTodoText = ""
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

                // Speech & Language Section
                VStack(alignment: .leading, spacing: 9) {
                    Text("SPEECH & LANGUAGES")
                        .font(.system(size: 9.5, weight: .bold))
                        .foregroundColor(.secondary)

                    // Dynamic active language picker (Auto + any supported language)
                    HStack {
                        Text("Active Mode")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundColor(.white.opacity(0.85))
                        Spacer()
                        Menu {
                            ForEach(sortedLanguageCodes, id: \.self) { code in
                                Button {
                                    client.setSttConfig(language: code)
                                } label: {
                                    let label = languageDisplayName(code)
                                    if client.sttLanguage == code {
                                        Label(label, systemImage: "checkmark")
                                    } else {
                                        Text(label)
                                    }
                                }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Text(languageDisplayName(client.sttLanguage))
                                    .font(.system(size: 11, weight: .semibold))
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 8.5, weight: .semibold))
                            }
                            .padding(.horizontal, 9)
                            .padding(.vertical, 5)
                            .background(Color.accentColor.opacity(0.32))
                            .foregroundColor(.white)
                            .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                        }
                        .menuStyle(.borderlessButton)
                        .fixedSize()
                    }

                    // Dynamic Preferred Languages list (used for Auto-detect bias & reply guidance)
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Preferred Languages (for Auto-detect)")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundColor(.secondary)

                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 5) {
                                ForEach(client.preferredLanguages, id: \.self) { code in
                                    HStack(spacing: 4) {
                                        Text(languageDisplayName(code))
                                            .font(.system(size: 10.5, weight: .medium))
                                        if client.preferredLanguages.count > 1 {
                                            Button {
                                                let updated = client.preferredLanguages.filter { $0 != code }
                                                client.setSttConfig(preferredLanguages: updated)
                                            } label: {
                                                Image(systemName: "xmark")
                                                    .font(.system(size: 8, weight: .bold))
                                                    .foregroundColor(.secondary)
                                            }
                                            .buttonStyle(.plain)
                                        }
                                    }
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 4)
                                    .background(Color.mint.opacity(0.18))
                                    .foregroundColor(.mint)
                                    .clipShape(Capsule())
                                }

                                Menu {
                                    ForEach(sortedLanguageCodes.filter { $0 != "auto" && !client.preferredLanguages.contains($0) }, id: \.self) { code in
                                        Button(languageDisplayName(code)) {
                                            client.setSttConfig(preferredLanguages: client.preferredLanguages + [code])
                                        }
                                    }
                                } label: {
                                    HStack(spacing: 3) {
                                        Image(systemName: "plus")
                                            .font(.system(size: 9, weight: .bold))
                                        Text("Add")
                                            .font(.system(size: 10, weight: .medium))
                                    }
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 4)
                                    .background(Color.white.opacity(0.09))
                                    .foregroundColor(.white.opacity(0.85))
                                    .clipShape(Capsule())
                                }
                                .menuStyle(.borderlessButton)
                                .fixedSize()
                            }
                        }

                        // Optional custom ISO code input (e.g. "sv", "ro", "he")
                        HStack(spacing: 5) {
                            TextField("Custom ISO code (e.g. de, pl, sv)...", text: $customLangCode)
                                .textFieldStyle(.plain)
                                .font(.system(size: 10.5))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 4)
                                .background(Color.white.opacity(0.07))
                                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                                .onSubmit { addCustomLanguage() }
                            Button("Add") { addCustomLanguage() }
                                .buttonStyle(.plain)
                                .font(.system(size: 10, weight: .semibold))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(Color.white.opacity(0.1))
                                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                        }
                    }

                    VStack(alignment: .leading, spacing: 6) {
                        Text("Whisper STT Profile")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundColor(.white.opacity(0.85))
                        HStack(spacing: 4) {
                            sttProfilePill(code: "fast", label: "Fast (small)")
                            sttProfilePill(code: "accurate", label: "Accurate (v3-turbo)")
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
                    shortcutRow("Cmd + Shift + L", "Pause / Resume Capture")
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

    private var sortedLanguageCodes: [String] {
        let others = client.availableLanguages.keys
            .filter { $0 != "auto" }
            .sorted { languageDisplayName($0) < languageDisplayName($1) }
        return ["auto"] + others
    }

    private func languageDisplayName(_ code: String) -> String {
        if let name = client.availableLanguages[code] {
            return code == "auto" ? name : "\(name) (\(code))"
        }
        return code.uppercased()
    }

    private func addCustomLanguage() {
        let code = customLangCode.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !code.isEmpty, code.count <= 8 else { return }
        if !client.preferredLanguages.contains(code) {
            client.setSttConfig(preferredLanguages: client.preferredLanguages + [code])
        }
        customLangCode = ""
    }

    private func sttProfilePill(code: String, label: String) -> some View {
        let active = client.sttProfile == code
        return Button {
            client.setSttConfig(profile: code)
        } label: {
            Text(label)
                .font(.system(size: 10.5, weight: active ? .semibold : .regular))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 6)
                .background(active ? Color.mint.opacity(0.28) : Color.white.opacity(0.07))
                .foregroundColor(active ? .mint : .secondary)
                .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
        }
        .buttonStyle(.plain)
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
            || trimmed.lowercased().contains("зустріч")
            || trimmed.lowercased().contains("дзвінок")
            || trimmed.lowercased().contains("встреч")
            || trimmed.lowercased().contains("созвон")
        client.sendKnowledgeAsk(prompt: trimmed, includeMeeting: mentionsMeeting)
        knowledgePrompt = ""
    }

    private var headerBar: some View {
        HStack(spacing: 8) {
            HStack(spacing: 6) {
                Circle()
                    .fill(!client.isConnected ? Color.red : (client.isCapturing ? Color.green : Color.gray))
                    .frame(width: 7, height: 7)
                Text("Brain Copilot")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundColor(.white.opacity(0.95))
            }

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

            Button {
                onSetMinimized(true)
            } label: {
                Image(systemName: "cat.fill")
                    .font(.system(size: 10.5))
                    .padding(5)
                    .background(Color.white.opacity(0.1))
                    .clipShape(Circle())
            }
            .buttonStyle(.plain)
            .help("Shrink to floating mini-companion dot")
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
                    : (client.isCapturing ? client.activeScreenSummary : "Capture paused (Cmd+Shift+L to resume)")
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
                            Text(client.isCapturing ? "Listening — hidden from screen share." : "Capture paused — press Cmd+Shift+L to resume.")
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
            quickChip(title: "Risks", icon: "exclamationmark.triangle", action: "risks_clarify")
            Button {
                client.extractMeetingTodos()
                selectedTab = .todos
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "checklist")
                        .font(.system(size: 10))
                    Text("+ To-Dos")
                        .font(.system(size: 10.5, weight: .medium))
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(Color.cyan.opacity(0.16))
                .foregroundColor(.cyan)
                .clipShape(Capsule())
            }
            .buttonStyle(.plain)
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
