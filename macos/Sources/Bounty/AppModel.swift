import AppKit
import Foundation
import WebKit

/// The app's state: which server, the one web view (kept across closing and reopening the window), and the
/// wallet and counts the menu bar shows (GET /api/summary).
@MainActor
final class AppModel: ObservableObject {
    static let shared = AppModel()

    @Published var server: URL? = Server.url
    @Published var askServer = Server.url == nil
    @Published var loadError: String?
    @Published var summary: Summary?
    @Published var signedOut = false

    struct Summary: Equatable {
        var balance: Double
        var pending: Double
        var overdue: Int
        var today: Int
        var needsYou: Int
        var doneToday: Int
        var goal: Int?
    }

    /// A task on the menu bar's checklist: what's overdue or due today.
    struct DueTask: Identifiable, Equatable {
        let id: Int
        let title: String
        let points: Double
        let overdue: Bool
    }

    /// Overdue and today's open tasks, soonest first (at most `checklistMax`).
    @Published var dueTasks: [DueTask] = []
    static let checklistMax = 8

    lazy var web: WKWebView = WebViewFactory.make(model: self)

    private init() {
        Notifier.shared.open = { [weak self] path in self?.show(path) }
        Notifier.shared.polled = { [weak self] in Task { await self?.refreshSummary() } }
    }

    func start() {
        if let server { web.load(URLRequest(url: server)) }
        Notifier.shared.start()
    }

    func setServer(_ url: URL) {
        let changed = url != server
        Server.url = url
        server = url
        askServer = false
        loadError = nil
        summary = nil
        if changed || web.url == nil { web.load(URLRequest(url: url)) }
        Task { await Notifier.shared.checkNow() }
    }

    /// Bring the window forward on `path`.
    func show(_ path: String) {
        guard let server else { askServer = true; return }
        NSApp.activate(ignoringOtherApps: true)
        WindowOpener.openMain()
        // Already on the app: change the hash route in place, without reloading the page.
        if path.hasPrefix("/#"), let current = web.url, isOwn(current), loadError == nil,
           let hash = try? String(data: JSONSerialization.data(withJSONObject: String(path.dropFirst(2)),
                                                                options: .fragmentsAllowed), encoding: .utf8) {
            web.evaluateJavaScript("location.hash = \(hash)")
            return
        }
        web.load(URLRequest(url: Server.page(path, on: server)))
    }

    func reload() {
        loadError = nil
        if web.url == nil, let server { web.load(URLRequest(url: server)) } else { web.reload() }
    }

    /// Is this URL part of the Bounty server (same scheme, host and port)? Anything else opens in the browser.
    func isOwn(_ url: URL) -> Bool {
        guard let server else { return false }
        return url.scheme == server.scheme && url.host == server.host && url.port == server.port
    }

    func refreshSummary() async {
        do {
            guard let s = try await API.call("GET", "/api/summary") as? [String: Any] else { return }
            let wallet = s["wallet"] as? [String: Any] ?? [:]
            let counts = s["counts"] as? [String: Any] ?? [:]
            let goal = s["goal"] as? [String: Any]
            summary = Summary(
                balance: (wallet["balance"] as? NSNumber)?.doubleValue ?? 0,
                pending: (wallet["pending"] as? NSNumber)?.doubleValue ?? 0,
                overdue: counts["overdue"] as? Int ?? 0,
                today: counts["today"] as? Int ?? 0,
                needsYou: counts["needsYou"] as? Int ?? 0,
                doneToday: counts["doneToday"] as? Int ?? 0,
                goal: goal?["daily"] as? Int)
            signedOut = false
            await refreshChecklist()
        } catch let f as API.Failure where f.signedOut {
            signedOut = true
            summary = nil
            dueTasks = []
        } catch {}
    }

    func refreshChecklist() async {
        guard let r = try? await API.call("GET", "/api/filter?query=overdue%20%7C%20today&limit=\(Self.checklistMax)") as? [String: Any],
              let groups = r["groups"] as? [[String: Any]], let rows = groups.first?["tasks"] as? [[String: Any]] else { return }
        dueTasks = Self.dueTasks(from: rows)
    }

    /// The checklist from /api/filter's rows: a task is overdue when its due time has passed.
    nonisolated static func dueTasks(from rows: [[String: Any]], now: Date = Date()) -> [DueTask] {
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let plain = ISO8601DateFormatter()
        return rows.compactMap { t in
            guard let id = t["id"] as? Int, let title = t["title"] as? String else { return nil }
            let due = (t["due"] as? String).flatMap { iso.date(from: $0) ?? plain.date(from: $0) }
            return DueTask(id: id, title: title, points: (t["points"] as? NSNumber)?.doubleValue ?? 0,
                           overdue: due.map { $0 < now } ?? false)
        }
    }

    /// Finish a task from the menu bar: off the list at once, back on it if the server says no.
    func finish(_ task: DueTask) async {
        let before = dueTasks
        dueTasks.removeAll { $0.id == task.id }
        do {
            _ = try await API.call("POST", "/api/tasks/\(task.id)/done")
            await refreshSummary()
        } catch let f as API.Failure where f.status == 409 {
            await refreshSummary()  // already finished somewhere else
        } catch {
            dueTasks = before
            Notifier.shared.local(title: "Bounty", body: "Couldn't finish \(task.title): \(error.localizedDescription)")
        }
    }
}

/// Points as the web app shows them: whole numbers without decimals, otherwise up to two.
func formatPoints(_ p: Double) -> String {
    let f = NumberFormatter()
    f.numberStyle = .decimal
    f.maximumFractionDigits = 2
    f.minimumFractionDigits = 0
    return f.string(from: NSNumber(value: p)) ?? String(p)
}

/// Opens the main window from places without SwiftUI's environment (notifications, the hotkey).
@MainActor
enum WindowOpener {
    static var action: (() -> Void)?

    static func openMain() {
        if let w = NSApp.windows.first(where: { $0.identifier?.rawValue.hasPrefix("main") == true }) {
            w.makeKeyAndOrderFront(nil)
        } else {
            action?()
        }
    }
}
