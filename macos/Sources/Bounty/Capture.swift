import Foundation

/// Offline capture, like the Android app's: a captured line is saved to disk first, then posted to
/// /api/capture with an idem_key (a retry counts once) and the time it was typed (so "tomorrow" means the
/// day after that). Lines wait through being offline, signed out, and quitting the app.
@MainActor
final class CaptureQueue: ObservableObject {
    struct Line: Codable, Equatable {
        let text: String
        let key: String
        let at: String
    }

    static let shared = CaptureQueue()

    @Published private(set) var pending: [Line] = []
    @Published private(set) var signedOut = false
    private var flushing = false
    private let file: URL
    private let autoFlush: Bool

    init(file: URL? = nil, autoFlush: Bool = true) {
        self.file = file ?? CaptureQueue.defaultFile()
        self.autoFlush = autoFlush
        if let data = try? Data(contentsOf: self.file), let lines = try? JSONDecoder().decode([Line].self, from: data) {
            pending = lines
        }
    }

    private static func defaultFile() -> URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Bounty", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("capture-queue.json")
    }

    /// A list as lines: one task each, without bullets, numbers or checkboxes (the web app's `listLines`).
    nonisolated static func lines(from text: String, max: Int = 100) -> [String] {
        let marks = try! NSRegularExpression(pattern: #"^\s*(?:[-*•‣◦+]\s+|\d{1,3}[.)]\s+|\[[ xX]?\]\s+|[-*]\s+\[[ xX]?\]\s+)+"#)
        let found = text.components(separatedBy: .newlines).compactMap { line -> String? in
            let ns = line as NSString
            let bare = marks.stringByReplacingMatches(in: line, range: NSRange(location: 0, length: ns.length), withTemplate: "")
            let t = bare.trimmingCharacters(in: .whitespaces)
            return t.isEmpty ? nil : t
        }
        return Array(found.prefix(max))
    }

    func add(_ text: String, at date: Date = Date()) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        pending.append(Line(text: t, key: UUID().uuidString, at: ISO8601DateFormatter().string(from: date)))
        save()
        if autoFlush { Task { await flush() } }
    }

    /// Send what's waiting, oldest first. Stops at the first line that can't go yet, to keep the order.
    func flush(send: ((Line) async throws -> Void)? = nil) async {
        if flushing { return }
        flushing = true
        defer { flushing = false }
        let send = send ?? { line in
            _ = try await API.call("POST", "/api/capture", body: ["text": line.text, "idem_key": line.key, "at": line.at])
        }
        while let line = pending.first {
            do {
                try await send(line)
                signedOut = false
            } catch let f as API.Failure where f.signedOut {
                signedOut = true
                return
            } catch let f as API.Failure where f.transient {
                return
            } catch {
                // The server refused this line for good (a 4xx): say so, and don't block the rest.
                Notifier.shared.local(title: "Couldn't add a task", body: "\(line.text): \(error.localizedDescription)")
            }
            pending.removeFirst()
            save()
        }
    }

    private func save() {
        if let data = try? JSONEncoder().encode(pending) { try? data.write(to: file, options: .atomic) }
    }
}
