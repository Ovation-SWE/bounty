import WebKit
import XCTest
@testable import Bounty

/// Against a real server, signed in the way the app is: a session cookie in the web view's store.
/// Skipped unless BOUNTY_TEST_SERVER and BOUNTY_TEST_TOKEN (a bty_usr_ token, which is also a session) are set:
///   BOUNTY_TEST_SERVER=http://localhost:8799 BOUNTY_TEST_TOKEN=bty_usr_... swift test
@MainActor
final class LiveServerTests: XCTestCase {
    override func setUp() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let s = env["BOUNTY_TEST_SERVER"], let base = URL(string: s), let token = env["BOUNTY_TEST_TOKEN"] else {
            throw XCTSkip("set BOUNTY_TEST_SERVER and BOUNTY_TEST_TOKEN")
        }
        let check = await Server.check(base)
        XCTAssertEqual(check, .ok)
        Server.url = base
        let cookie = HTTPCookie(properties: [.name: "bounty_session", .value: token, .domain: base.host!, .path: "/"])!
        await WKWebsiteDataStore.default().httpCookieStore.setCookie(cookie)
    }

    func testSummaryCaptureAndNotifications() async throws {
        let s = try await API.call("GET", "/api/summary") as? [String: Any]
        XCTAssertNotNil((s?["wallet"] as? [String: Any])?["balance"])

        let q = CaptureQueue(file: FileManager.default.temporaryDirectory
            .appendingPathComponent("live-\(UUID().uuidString).json"), autoFlush: false)
        q.add("mac app smoke test tomorrow 5p")
        await q.flush()
        XCTAssertTrue(q.pending.isEmpty)
        XCTAssertFalse(q.signedOut)

        let parsed = try await API.call("POST", "/api/parse", body: ["text": "gym fri 6pm 40p"]) as? [String: Any]
        XCTAssertTrue(describe(parsed ?? [:]).hasPrefix("gym · 40 pts · "))

        let notes = try await API.call("GET", "/api/notifications?since=0")
        XCTAssertTrue(notes is [[String: Any]])
    }

    func testNotBountyAndUnreachable() async {
        let check = await Server.check(URL(string: "http://127.0.0.1:9")!)
        XCTAssertNotEqual(check, .ok)
    }
}
