import AppKit

/// "Add to Bounty" in the Services menu (select text in any app, then app menu › Services, or right-click), and
/// text dropped on Bounty's Dock icon, which macOS sends through the same service. Each line becomes a capture
/// (a list: one task per line), queued like ⌃⌥B's, so it waits through being offline.
final class CaptureService: NSObject {
    static let shared = CaptureService()

    @objc func capture(_ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard let text = pboard.string(forType: .string), !CaptureQueue.lines(from: text).isEmpty else {
            error.pointee = "There's no text to add." as NSString
            return
        }
        let lines = CaptureQueue.lines(from: text)
        MainActor.assumeIsolated {
            for line in lines { CaptureQueue.shared.add(line) }
            Notifier.shared.local(title: lines.count == 1 ? "Added to your Inbox" : "Added \(lines.count) lines to your Inbox",
                                  body: lines.count == 1 ? lines[0] : "Give them points to make them tasks.")
        }
    }
}
