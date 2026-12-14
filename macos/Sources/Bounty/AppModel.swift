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
        } catch let f as API.Failure where f.signedOut {
            signedOut = true
            summary = nil
        } catch {}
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
