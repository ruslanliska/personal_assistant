import AppKit
import SwiftUI

struct HUDView: View {
    @ObservedObject var client: BackendClient
    let onToggleCapture: () -> Void
    let onPickVault: () -> Void

    @State private var manualPrompt: String = ""
    @State private var showTranscript: Bool = true

    var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider().opacity(0.25)
            contextStrip
            if let banner = client.statusBanner {
                bannerBar(banner)
            }
            answersFeed
            if showTranscript {
                Divider().opacity(0.25)
                transcriptStrip
            }
            Divider().opacity(0.25)
            quickActionsBar
            footerControls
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

    private var headerBar: some View {
        HStack(spacing: 8) {
            Button(action: onToggleCapture) {
                HStack(spacing: 5) {
                    Circle()
                        .fill(client.isCapturing ? Color.green : Color.orange)
                        .frame(width: 8, height: 8)
                    Text(client.isCapturing ? "Live" : "Paused")
                        .font(.system(size: 11, weight: .semibold))
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(Color.white.opacity(0.1))
                .clipShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Toggle live system audio + mic + screen capture")

            Spacer()

            // CLI Agent Provider Picker: Claude | Codex | Cursor
            HStack(spacing: 2) {
                ForEach(client.availableProviders, id: \.self) { prov in
                    Button {
                        client.setProvider(prov)
                    } label: {
                        Text(prov.capitalized)
                            .font(.system(size: 11, weight: client.provider == prov ? .semibold : .regular))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(client.provider == prov ? Color.accentColor.opacity(0.85) : Color.clear)
                            .foregroundColor(client.provider == prov ? .white : .secondary)
                            .clipShape(Capsule())
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(2)
            .background(Color.white.opacity(0.08))
            .clipShape(Capsule())

            Button {
                client.setAutoAnswer(!client.autoAnswer)
            } label: {
                Image(systemName: client.autoAnswer ? "bolt.fill" : "bolt.slash")
                    .font(.system(size: 11))
                    .foregroundColor(client.autoAnswer ? .yellow : .secondary)
                    .padding(5)
                    .background(Color.white.opacity(0.08))
                    .clipShape(Circle())
            }
            .buttonStyle(.plain)
            .help(client.autoAnswer ? "Auto-answer ON" : "Auto-answer OFF")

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
                .fill(client.isConnected ? Color.mint : Color.red)
                .frame(width: 6, height: 6)
            Text(client.isConnected ? client.activeScreenSummary : "Connecting to local brain (127.0.0.1:8765)...")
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
                            Text("Listening quietly — hidden from screen share.")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundColor(.primary.opacity(0.85))
                            Text("Questions from meeting audio auto-stream here, or press Cmd+Shift+Space anytime for an instant answer grounded in your Obsidian vault and screen.")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color.white.opacity(0.05))
                        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    } else {
                        ForEach(client.answers) { turn in
                            answerCard(turn)
                                .id(turn.id)
                        }
                    }
                }
                .padding(12)
            }
            .onChange(of: client.answers.last?.text) { _, _ in
                if let lastId = client.answers.last?.id {
                    withAnimation(.easeOut(duration: 0.15)) {
                        proxy.scrollTo(lastId, anchor: .bottom)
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
