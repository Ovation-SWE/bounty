import AppKit
import Carbon.HIToolbox
import SwiftUI

/// Quick capture from anywhere: ⌃⌥B opens a small floating line over whatever app is in front. Enter sends it
/// through the offline queue (CaptureQueue), Escape closes it. While you type, the server's reading of the line
/// (POST /api/parse, the same parser as everywhere else) shows underneath.
@MainActor
final class QuickCapture {
    static let shared = QuickCapture()
    private var panel: NSPanel?
    private var hotKey: EventHotKeyRef?

    func registerHotKey() {
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, _ in
            DispatchQueue.main.async { QuickCapture.shared.toggle() }
            return noErr
        }, 1, &spec, nil, nil)
        let id = EventHotKeyID(signature: OSType(0x4254_5920), id: 1)  // "BTY "
        RegisterEventHotKey(UInt32(kVK_ANSI_B), UInt32(controlKey | optionKey), id, GetApplicationEventTarget(), 0, &hotKey)
    }

    func toggle() {
        if let panel, panel.isVisible { close() } else { show() }
    }

    func show() {
        if Server.url == nil {
            AppModel.shared.askServer = true
            WindowOpener.openMain()
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        let panel = self.panel ?? make()
        self.panel = panel
        panel.contentView = NSHostingView(rootView: CaptureView(close: { [weak self] in self?.close() }))
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            panel.setFrameOrigin(NSPoint(x: f.midX - panel.frame.width / 2, y: f.maxY - f.height * 0.28))
        }
        NSApp.activate(ignoringOtherApps: true)
        panel.makeKeyAndOrderFront(nil)
    }

    func close() {
        panel?.orderOut(nil)
    }

    private func make() -> NSPanel {
        let p = CapturePanel(contentRect: NSRect(x: 0, y: 0, width: 560, height: 96),
                             styleMask: [.titled, .fullSizeContentView, .nonactivatingPanel],
                             backing: .buffered, defer: false)
        p.titleVisibility = .hidden
        p.titlebarAppearsTransparent = true
        p.isMovableByWindowBackground = true
        p.level = .floating
        p.hidesOnDeactivate = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.standardWindowButton(.closeButton)?.isHidden = true
        p.standardWindowButton(.miniaturizeButton)?.isHidden = true
        p.standardWindowButton(.zoomButton)?.isHidden = true
        return p
    }
}

private final class CapturePanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { orderOut(nil) }
    override func resignKey() {
        super.resignKey()
        orderOut(nil)  // clicking elsewhere puts it away, like Spotlight
    }
}

struct CaptureView: View {
    let close: () -> Void
    @State private var line = ""
    @State private var reading: String = ""
    @State private var parseTask: Task<Void, Never>?
    @State private var dictation: Dictation?
    @State private var problem: String?
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Diamond().frame(width: 22, height: 22)
                TextField("Add a task: gym mon wed fri 6pm 40p #health", text: $line)
                    .textFieldStyle(.plain)
                    .font(.system(size: 20))
                    .focused($focused)
                    .onSubmit(send)
                    .onChange(of: line) { _, new in preview(new) }
                Button(action: toggleMic) {
                    Image(systemName: dictation == nil ? "mic" : "mic.fill")
                        .font(.system(size: 17))
                        .foregroundStyle(dictation == nil ? Color.secondary : Color.red)
                }
                .buttonStyle(.plain)
                .keyboardShortcut("d", modifiers: .command)
                .help(dictation == nil ? "Say it (⌘D)" : "Stop listening (⌘D)")
            }
            Text(problem ?? (dictation != nil && line.isEmpty ? "Listening… say the task, e.g. \"water the plants tomorrow at 6, 10 points\""
                 : reading.isEmpty ? "Enter to add · ⌘D to say it · Esc to close · without points it waits in the Inbox" : reading))
                .font(.callout)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 14)
        .frame(width: 560)
        .onAppear { focused = true }
        .onDisappear { dictation?.abort() }
    }

    /// Speech to text into the line, with Apple's recognizer (on this Mac where it can). It stops by itself after
    /// a pause; the line stays for you to check, and Enter adds it.
    private func toggleMic() {
        if let dictation { dictation.stop(); return }
        problem = nil
        let before = line.trimmingCharacters(in: .whitespaces)
        let d = Dictation()
        d.onText = { text, _ in line = [before, text].filter { !$0.isEmpty }.joined(separator: " ") }
        d.onError = { f in
            switch f {
            case .notAllowed: problem = "Bounty may not use the microphone or speech recognition: allow it in System Settings › Privacy & Security."
            case .serviceNotAllowed: problem = "Speech recognition isn't available for this language."
            case .audioCapture: problem = "No microphone found."
            case .noSpeech, .aborted: break
            case .network: problem = "Speech recognition failed. Try again."
            }
        }
        d.onEnd = { dictation = nil; focused = true }
        dictation = d
        d.start(lang: Locale.current.identifier, interim: true, continuous: false)
    }

    private func send() {
        dictation?.abort()
        CaptureQueue.shared.add(line)
        line = ""
        close()
    }

    private func preview(_ text: String) {
        parseTask?.cancel()
        let t = text.trimmingCharacters(in: .whitespaces)
        if t.isEmpty { reading = ""; return }
        parseTask = Task {
            try? await Task.sleep(nanoseconds: 250_000_000)
            if Task.isCancelled { return }
            guard let r = try? await API.call("POST", "/api/parse", body: ["text": t]) as? [String: Any],
                  !Task.isCancelled else { return }
            reading = describe(r)
        }
    }
}

/// "gym · 40 pts · Fri 6:00 PM · repeats weekly:MO,WE,FR · @home · #health"
func describe(_ r: [String: Any]) -> String {
    var parts = [r["title"] as? String ?? ""]
    if let p = (r["points"] as? NSNumber)?.doubleValue { parts.append("\(formatPoints(p)) pts") } else { parts.append("no points yet (Inbox)") }
    if let pen = (r["penalty"] as? NSNumber)?.doubleValue { parts.append("penalty \(formatPoints(pen))") }
    if let due = r["due"] as? String, let d = ISO8601DateFormatter().date(from: due) ?? parseISO(due) {
        parts.append(d.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day().hour().minute()))
    }
    if let rep = r["repeat"] as? String { parts.append("repeats \(rep)") }
    if let pr = r["priority"] as? Int { parts.append("p\(pr)") }
    if let proj = r["project"] as? String { parts.append("@\(proj)") }
    if let sec = r["section"] as? String { parts.append("/\(sec)") }
    for tag in r["tags"] as? [String] ?? [] { parts.append("#\(tag)") }
    return parts.filter { !$0.isEmpty }.joined(separator: " · ")
}

private func parseISO(_ s: String) -> Date? {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return f.date(from: s)
}
