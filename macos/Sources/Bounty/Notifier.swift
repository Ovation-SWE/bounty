import AppKit
import Foundation
import UserNotifications

/// Notifications with the window closed: once a minute the app asks the server for
/// GET /api/notifications?since=<last seen> (with the web view's session cookie) and shows what's new as
/// macOS notifications: tasks to review, approvals, rejections, reminders, penalties. A reminder gets the
/// buttons the server names in `actions` (Complete, Snooze), which make the same calls as the web app's
/// service worker (sw.js `act()`) and the Android app (Actions.kt).
@MainActor
final class Notifier: NSObject, ObservableObject, UNUserNotificationCenterDelegate {
    static let shared = Notifier()

    /// Opens a path ("/tasks/3") in the main window. Set by the app.
    var open: (String) -> Void = { _ in }
    /// Called after each successful poll, so the menu bar can refresh with it.
    var polled: () -> Void = {}

    private var timer: Timer?
    private var categories: Set<UNNotificationCategory> = []
    private static let titles = ["done": "Complete", "snooze10": "Snooze 10 min", "snooze60": "Snooze 1 h"]

    func start() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in
            Task { @MainActor in await Notifier.shared.checkNow() }
        }
        Task { await checkNow() }
    }

    /// Poll now (the web app's "checkNow", the menu's Refresh, waking from sleep).
    func checkNow() async {
        await CaptureQueue.shared.flush()
        guard Server.url != nil,
              let items = try? await API.call("GET", "/api/notifications?since=\(Server.seen)") as? [[String: Any]]
        else { return }
        let seen = Server.seen
        let ids = items.compactMap { $0["id"] as? Int }
        // Newest first from the server. The first time, don't replay history; after a long gap, only a few.
        if Server.primed {
            for n in items.prefix(5).reversed() { post(n) }
        }
        Server.seen = max(seen, ids.max() ?? seen)
        Server.primed = true
        polled()
    }

    private func post(_ n: [String: Any]) {
        guard let id = n["id"] as? Int else { return }
        let content = UNMutableNotificationContent()
        content.title = n["title"] as? String ?? "Bounty"
        content.body = n["body"] as? String ?? ""
        content.sound = .default
        var info: [String: Any] = ["path": n["url"] as? String ?? "/"]
        let task = n["task"] as? Int ?? 0
        if task > 0 {
            info["task"] = task
            if let r = n["reminder"] as? Int, r > 0 { info["reminder"] = r }
            let actions = (n["actions"] as? [String] ?? []).filter { Self.titles[$0] != nil }
            if !actions.isEmpty {
                let id = "bounty." + actions.joined(separator: ".")
                registerCategory(id, actions)
                content.categoryIdentifier = id
            }
        }
        content.userInfo = info
        let req = UNNotificationRequest(identifier: "n\(id)", content: content, trigger: nil)
        UNUserNotificationCenter.current().add(req)
    }

    private func registerCategory(_ id: String, _ actions: [String]) {
        if categories.contains(where: { $0.identifier == id }) { return }
        let buttons = actions.map { UNNotificationAction(identifier: $0, title: Self.titles[$0]!, options: []) }
        categories.insert(UNNotificationCategory(identifier: id, actions: buttons, intentIdentifiers: []))
        UNUserNotificationCenter.current().setNotificationCategories(categories)
    }

    /// A notification of the app's own (a capture the server refused, a button that failed).
    func local(title: String, body: String, path: String = "/") {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.userInfo = ["path": path]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }

    // MARK: UNUserNotificationCenterDelegate

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound, .list])  // show them even while Bounty is in front
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler done: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        let path = info["path"] as? String ?? "/"
        let task = info["task"] as? Int ?? 0
        let reminder = info["reminder"] as? Int ?? 0
        let action = response.actionIdentifier
        let note = response.notification.request.identifier
        Task { @MainActor in
            if Self.titles[action] != nil, task > 0 {
                await Notifier.shared.act(action, task: task, reminder: reminder, path: path, note: note)
            } else {
                Notifier.shared.open(path)
            }
            done()
        }
    }

    /// Complete or Snooze, from a notification's button.
    ///  - done: POST /api/tasks/{task}/done
    ///  - snooze with a reminder: POST /api/reminders/{reminder}/snooze {minutes}
    ///  - snooze without one (the default "due soon" reminder has no row): a new absolute reminder
    func act(_ action: String, task: Int, reminder: Int, path: String, note: String) async {
        let minutes = action == "snooze60" ? 60 : 10
        let idem = "snooze-\(task)-\(Int(Date().timeIntervalSince1970 * 1000))"  // fixed at the tap: retries add one
        let call: (String, [String: Any]) = action == "done"
            ? ("/api/tasks/\(task)/done", [:])
            : reminder > 0
                ? ("/api/reminders/\(reminder)/snooze", ["minutes": minutes])
                : ("/api/tasks/\(task)/reminders", [
                    "kind": "absolute",
                    "at": ISO8601DateFormatter().string(from: Date().addingTimeInterval(Double(minutes) * 60)),
                    "idem_key": idem,
                ])
        for attempt in 0..<4 {
            do {
                _ = try await API.call("POST", call.0, body: call.1)
                UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [note])
                polled()
                return
            } catch let f as API.Failure {
                if f.status == 409 && action == "done" && attempt > 0 { return }  // a lost answer: already done
                if f.signedOut {
                    local(title: "Bounty", body: "Sign in to Bounty, then try again.")
                    open("/")
                    return
                }
                if f.transient && attempt < 3 {
                    try? await Task.sleep(nanoseconds: UInt64(5 << attempt) * 1_000_000_000)
                    continue
                }
                let verb = action == "done" ? "complete" : "snooze"
                local(title: "Bounty", body: "Couldn't \(verb) that: \(f.detail)", path: path)
                return
            } catch {
                return
            }
        }
    }
}
