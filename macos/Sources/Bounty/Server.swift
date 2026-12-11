import Foundation

/// The Bounty server this app talks to: asked for once, kept in UserDefaults, changeable any time
/// (Bounty › Change Server…, or Settings › Notifications in the web app).
enum Server {
    private static let key = "server"
    private static let seenKey = "seen"

    static var url: URL? {
        get { UserDefaults.standard.string(forKey: key).flatMap(URL.init(string:)) }
        set {
            UserDefaults.standard.set(newValue?.absoluteString, forKey: key)
            seen = 0  // another server: its notification ids mean nothing here
            primed = false
        }
    }

    /// Whether the poller has caught up once with this server (the first poll shows nothing: no replay of history).
    static var primed: Bool {
        get { UserDefaults.standard.bool(forKey: "primed") }
        set { UserDefaults.standard.set(newValue, forKey: "primed") }
    }

    /// The newest notification id already shown, so the poller shows each one once.
    static var seen: Int {
        get { UserDefaults.standard.integer(forKey: seenKey) }
        set { UserDefaults.standard.set(newValue, forKey: seenKey) }
    }

    /// "nas:8777" → http://nas:8777. Drops a trailing slash, a path, a query; nil when it isn't an address.
    static func normalize(_ text: String) -> URL? {
        var s = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return nil }
        if !s.lowercased().hasPrefix("http://") && !s.lowercased().hasPrefix("https://") { s = "http://" + s }
        guard var c = URLComponents(string: s), let host = c.host, !host.isEmpty, !host.contains(" ") else { return nil }
        c.scheme = c.scheme?.lowercased()
        c.path = ""
        c.query = nil
        c.fragment = nil
        c.user = nil
        c.password = nil
        return c.url
    }

    /// `path` ("/tasks/3", "/") on [base]; anything that isn't a local path opens the start page.
    static func page(_ path: String, on base: URL) -> URL {
        let p = path.hasPrefix("/") && !path.hasPrefix("//") ? path : "/"
        return URL(string: base.absoluteString + p) ?? base
    }

    enum Check: Equatable {
        case ok
        case notBounty
        case unreachable(String)
    }

    /// Is a Bounty server answering at [base]? GET /api/hello needs no sign-in and says {"app": "bounty"}.
    static func check(_ base: URL, session: URLSession = .shared) async -> Check {
        var req = URLRequest(url: base.appendingPathComponent("api/hello"), timeoutInterval: 8)
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        do {
            let (data, resp) = try await session.data(for: req)
            guard (resp as? HTTPURLResponse)?.statusCode == 200,
                  let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  json["app"] as? String == "bounty" else { return .notBounty }
            return .ok
        } catch {
            return .unreachable(error.localizedDescription)
        }
    }
}
