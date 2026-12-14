import Foundation
import WebKit

/// Calls to /api/* from outside the page (the poller, notification buttons, capture, the menu bar), signed in
/// with the web view's session cookie: you sign in once, in the window, and everything native follows it.
/// Like the Android app, no token is ever stored by the app itself.
enum API {
    struct Failure: Error, LocalizedError {
        let status: Int  // 0: unreachable
        let detail: String
        var errorDescription: String? { detail }
        var signedOut: Bool { status == 401 || status == 403 }
        /// Worth trying again later: offline, the server restarting, rate limited.
        var transient: Bool { status == 0 || status == 408 || status == 429 || status >= 500 }
    }

    private static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral  // cookies come from the web view's store, per request
        c.timeoutIntervalForRequest = 10
        c.httpShouldSetCookies = false
        return URLSession(configuration: c)
    }()

    @MainActor
    static func cookieHeader(for base: URL) async -> String? {
        let all = await WKWebsiteDataStore.default().httpCookieStore.allCookies()
        let host = base.host ?? ""
        let mine = all.filter { c in
            let d = c.domain.hasPrefix(".") ? String(c.domain.dropFirst()) : c.domain
            return host == d || host.hasSuffix("." + d)
        }
        if mine.isEmpty { return nil }
        return mine.map { "\($0.name)=\($0.value)" }.joined(separator: "; ")
    }

    /// GET or POST `path` as JSON; returns the decoded body.
    @MainActor
    static func call(_ method: String, _ path: String, body: [String: Any]? = nil) async throws -> Any {
        guard let base = Server.url else { throw Failure(status: 0, detail: "No server set") }
        guard let cookie = await cookieHeader(for: base) else { throw Failure(status: 401, detail: "Signed out") }
        var req = URLRequest(url: URL(string: base.absoluteString + path)!)
        req.httpMethod = method
        req.setValue(cookie, forHTTPHeaderField: "Cookie")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let data: Data, resp: URLResponse
        do {
            (data, resp) = try await session.data(for: req)
        } catch {
            throw Failure(status: 0, detail: "Couldn't reach Bounty")
        }
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        let json = data.isEmpty ? nil : try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed])
        guard (200..<300).contains(status) else {
            let detail = ((json as? [String: Any])?["detail"] as? String) ?? "Error \(status)"
            throw Failure(status: status, detail: detail)
        }
        return json ?? [:]
    }
}
