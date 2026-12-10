import AppKit
import SwiftUI

final class StealthHUDPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

@MainActor
final class FloatingPanelController {
    private let panel: StealthHUDPanel
    private var expandedSize = NSSize(width: 440, height: 560)
    private let dotSize = NSSize(width: 50, height: 50)
    private(set) var isMinimized = false

    init<Content: View>(rootView: Content) {
        let initialRect = NSRect(x: 0, y: 0, width: 440, height: 560)
        let panel = StealthHUDPanel(
            contentRect: initialRect,
            styleMask: [.nonactivatingPanel, .titled, .closable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )

        // Invisible to Zoom, Google Meet, Slack, and macOS screen sharing
        panel.sharingType = .none
        panel.isFloatingPanel = true
        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        panel.titleVisibility = .hidden
        panel.titlebarAppearsTransparent = true
        panel.standardWindowButton(.closeButton)?.isHidden = true
        panel.standardWindowButton(.miniaturizeButton)?.isHidden = true
        panel.standardWindowButton(.zoomButton)?.isHidden = true
        panel.isMovableByWindowBackground = true
        panel.backgroundColor = .clear
        panel.isOpaque = false
        panel.hasShadow = true
        panel.minSize = NSSize(width: 360, height: 360)

        let hostingView = NSHostingView(rootView: rootView)
        hostingView.translatesAutoresizingMaskIntoConstraints = false
        panel.contentView = hostingView

        // Position neatly near the top-right edge of the active screen
        if let screen = NSScreen.main {
            let visible = screen.visibleFrame
            let origin = NSPoint(
                x: visible.maxX - initialRect.width - 20,
                y: visible.maxY - initialRect.height - 20
            )
            panel.setFrameOrigin(origin)
        }

        self.panel = panel
    }

    var isVisible: Bool {
        panel.isVisible
    }

    func setMinimized(_ minimized: Bool) {
        guard minimized != isMinimized else { return }
        isMinimized = minimized
        let current = panel.frame

        if minimized {
            expandedSize = current.size
            panel.minSize = dotSize
            panel.maxSize = dotSize
            panel.styleMask.remove(.resizable)
            let newOrigin = NSPoint(
                x: current.maxX - dotSize.width,
                y: current.maxY - dotSize.height
            )
            panel.setFrame(NSRect(origin: newOrigin, size: dotSize), display: true, animate: true)
        } else {
            panel.minSize = NSSize(width: 360, height: 360)
            panel.maxSize = NSSize(width: 1400, height: 1400)
            panel.styleMask.insert(.resizable)
            var origin = NSPoint(
                x: current.maxX - expandedSize.width,
                y: current.maxY - expandedSize.height
            )
            if let visible = (panel.screen ?? NSScreen.main)?.visibleFrame {
                origin.x = max(visible.minX + 12, min(origin.x, visible.maxX - expandedSize.width - 12))
                origin.y = max(visible.minY + 12, min(origin.y, visible.maxY - expandedSize.height - 12))
            }
            panel.setFrame(NSRect(origin: origin, size: expandedSize), display: true, animate: true)
            panel.orderFrontRegardless()
        }
    }

    func show() {
        panel.orderFrontRegardless()
    }

    func hide() {
        panel.orderOut(nil)
    }

    func toggle() {
        if panel.isVisible {
            hide()
        } else {
            show()
        }
    }
}
