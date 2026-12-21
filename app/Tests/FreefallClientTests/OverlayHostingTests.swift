import AppKit
import SwiftUI
import Testing
@testable import FreefallClient

/// Exercise the shared overlay host without a window, display or input event.
@MainActor @Test func aFullDisplayLayerDoesNotResizeItsPanelForSafeAreaChanges() {
    let size = CGSize(width: 800, height: 600)
    let host = FirstClickHostingView(rootView: Color.clear.frame(width: size.width, height: size.height))
    host.frame = CGRect(origin: .zero, size: size)
    for top: CGFloat in [0, 40, 0] {
        host.additionalSafeAreaInsets = NSEdgeInsets(top: top, left: 0, bottom: 0, right: 0)
        host.layoutSubtreeIfNeeded()
        #expect(host.window == nil)
        #expect(host.frame.size == size)
        #expect(host.intrinsicContentSize == NSSize(width: NSView.noIntrinsicMetric, height: NSView.noIntrinsicMetric))
    }
    #expect(host.safeAreaRegions.isEmpty)
    #expect(host.sizingOptions.isEmpty)
    #expect(host.acceptsFirstMouse(for: nil))
}

/// Where a full-display layer's own top-left lands in the hosting view.
private final class OriginProbe { var global: CGRect = .null }

private struct OriginProbeView: View {
    let probe: OriginProbe
    let size: CGSize
    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.clear
            GeometryReader { g in
                Color.clear.onAppear { probe.global = g.frame(in: .global) }
                    .onChange(of: g.frame(in: .global)) { _, r in probe.global = r }
            }
        }
        .frame(width: size.width, height: size.height)
    }
}

/// On a display with a top safe area (the menu bar or camera housing), the
/// layer must still start at the panel's top-left: the buddy, the ink and the
/// pill's hit area are placed in the layer's own coordinates (public #2672).
@MainActor @Test func aFullDisplayLayerStartsAtThePanelTopLeftUnderATopSafeArea() {
    let frame = CGRect(x: 0, y: 0, width: 800, height: 600)
    let panel = NSPanel(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
    panel.isReleasedWhenClosed = false
    let probe = OriginProbe()
    let host = FirstClickHostingView(rootView: OriginProbeView(probe: probe, size: frame.size))
    panel.contentView = host
    panel.setFrame(frame, display: false)
    host.additionalSafeAreaInsets = NSEdgeInsets(top: 40, left: 0, bottom: 0, right: 0)
    host.layoutSubtreeIfNeeded()
    RunLoop.main.run(until: Date().addingTimeInterval(0.05))
    host.layoutSubtreeIfNeeded()
    #expect(probe.global.origin == .zero)
    #expect(panel.frame.size == frame.size)
    panel.close()
}
