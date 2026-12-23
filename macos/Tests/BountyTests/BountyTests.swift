import XCTest
@testable import Bounty

final class ServerTests: XCTestCase {
    func testNormalize() {
        XCTAssertEqual(Server.normalize("nas:8777")?.absoluteString, "http://nas:8777")
        XCTAssertEqual(Server.normalize("  https://nas.tailnet.ts.net/ ")?.absoluteString, "https://nas.tailnet.ts.net")
        XCTAssertEqual(Server.normalize("HTTP://nas:8777/#today?x=1")?.absoluteString, "http://nas:8777")
        XCTAssertEqual(Server.normalize("http://u:p@nas:8777/x")?.absoluteString, "http://nas:8777")
        XCTAssertNil(Server.normalize(""))
        XCTAssertNil(Server.normalize("http://"))
    }

    func testPageStaysOnTheServer() {
        let base = URL(string: "http://nas:8777")!
        XCTAssertEqual(Server.page("/#task-3", on: base).absoluteString, "http://nas:8777/#task-3")
        XCTAssertEqual(Server.page("//evil.example/x", on: base).absoluteString, "http://nas:8777/")
        XCTAssertEqual(Server.page("https://evil.example", on: base).absoluteString, "http://nas:8777/")
    }

    func testDescribe() {
        let s = describe(["title": "gym", "points": 40, "repeat": "weekly:MO", "tags": ["health"], "project": "home"])
        XCTAssertEqual(s, "gym · 40 pts · repeats weekly:MO · @home · #health")
        XCTAssertEqual(describe(["title": "call mom"]), "call mom · no points yet (Inbox)")
    }

    func testCaptureLines() {
        XCTAssertEqual(CaptureQueue.lines(from: "- milk\n2. eggs\n\n[x] bread\n  * [ ] jam  "), ["milk", "eggs", "bread", "jam"])
        XCTAssertEqual(CaptureQueue.lines(from: "call mom tomorrow 6pm 10p"), ["call mom tomorrow 6pm 10p"])
        XCTAssertEqual(CaptureQueue.lines(from: " \n "), [])
        XCTAssertEqual(CaptureQueue.lines(from: (1...150).map(String.init).joined(separator: "\n")).count, 100)
    }

    func testChecklistRows() {
        let now = ISO8601DateFormatter().date(from: "2026-12-21T18:00:00Z")!
        let rows: [[String: Any]] = [
            ["id": 1, "title": "Pay rent", "points": 20, "due": "2026-12-20T17:00:00+00:00"],
            ["id": 2, "title": "Gym", "points": 12.5, "due": "2026-12-21T23:00:00Z"],
            ["id": 3, "title": "No points", "due": NSNull()],
            ["title": "no id"],
        ]
        let list = AppModel.dueTasks(from: rows, now: now)
        XCTAssertEqual(list.map(\.id), [1, 2, 3])
        XCTAssertEqual(list.map(\.overdue), [true, false, false])
        XCTAssertEqual(list[1].points, 12.5)
    }

    func testPoints() {
        XCTAssertEqual(formatPoints(40), "40")
        XCTAssertEqual(formatPoints(12.5), "12.5")
        XCTAssertEqual(formatPoints(-3.25), "-3.25")
    }
}

@MainActor
final class CaptureQueueTests: XCTestCase {
    private func temp() -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("bounty-queue-\(UUID().uuidString).json")
    }

    func testKeepsLinesUntilSentAndSurvivesRestart() async {
        let file = temp()
        let q = CaptureQueue(file: file, autoFlush: false)
        q.add("one 5p")
        q.add("two")
        // offline: nothing goes, nothing is lost, the order stays
        await q.flush { _ in throw API.Failure(status: 0, detail: "offline") }
        XCTAssertEqual(q.pending.map(\.text), ["one 5p", "two"])
        let again = CaptureQueue(file: file, autoFlush: false)
        XCTAssertEqual(again.pending.map(\.text), ["one 5p", "two"])
        // each line keeps its idem_key across retries
        let keys = again.pending.map(\.key)
        var sent: [String] = []
        await again.flush { line in sent.append(line.key) }
        XCTAssertEqual(sent, keys)
        XCTAssertTrue(again.pending.isEmpty)
        XCTAssertTrue(CaptureQueue(file: file, autoFlush: false).pending.isEmpty)
    }

    func testSignedOutWaits() async {
        let q = CaptureQueue(file: temp(), autoFlush: false)
        q.add("x")
        await q.flush { _ in throw API.Failure(status: 401, detail: "Signed out") }
        XCTAssertTrue(q.signedOut)
        XCTAssertEqual(q.pending.count, 1)
    }

    func testBlankLinesAreIgnored() {
        let q = CaptureQueue(file: temp(), autoFlush: false)
        q.add("   ")
        XCTAssertTrue(q.pending.isEmpty)
    }
}

@MainActor
final class UpdaterTests: XCTestCase {
    func testPicksTheNewestMacRelease() throws {
        let json = """
        [
          {"tag_name": "android-1.9", "draft": false, "assets": [{"name": "version.json", "browser_download_url": "https://x/a"}]},
          {"tag_name": "mac-1.52", "draft": false, "assets": [{"name": "mac-version.json", "browser_download_url": "https://x/52"}]},
          {"tag_name": "mac-1.60", "draft": true, "assets": [{"name": "mac-version.json", "browser_download_url": "https://x/60"}]},
          {"tag_name": "mac-1.57", "draft": false, "assets": [{"name": "mac-version.json", "browser_download_url": "https://x/57"}]},
          {"tag_name": "mac-1.58", "draft": false, "assets": []}
        ]
        """
        XCTAssertEqual(Updater.newestManifest(in: Data(json.utf8))?.absoluteString, "https://x/57")
        XCTAssertNil(Updater.newestManifest(in: Data("[]".utf8)))
        XCTAssertNil(Updater.newestManifest(in: Data(#"{"message": "rate limited"}"#.utf8)))
    }

    func testManifest() {
        let sha = String(repeating: "a", count: 64)
        let ok = #"{"build": 57, "version": "1.57", "zip": "https://github.com/o/r/releases/download/mac-1.57/Bounty-mac.zip", "sha256": "\#(sha)", "size": 1}"#
        XCTAssertEqual(Updater.parseManifest(Data(ok.utf8))?.build, 57)
        let http = ok.replacingOccurrences(of: "https://github.com", with: "http://evil.example")
        XCTAssertNil(Updater.parseManifest(Data(http.utf8)), "downloads only over https")
        let local = ok.replacingOccurrences(of: "https://github.com", with: "http://localhost:8000")
        XCTAssertNotNil(Updater.parseManifest(Data(local.utf8)))
        XCTAssertNil(Updater.parseManifest(Data(#"{"build": 57}"#.utf8)))
    }
}
