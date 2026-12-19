import AppKit
import CryptoKit
import Foundation
import Security

/// Updates from GitHub, like the Android app's Updater.kt. CI (.github/workflows/mac.yml) publishes each build of
/// main as a release tagged `mac-1.<build>` with `Bounty-mac.zip` and `mac-version.json`
/// ({build, version, zip, sha256, size}). Mac releases are never marked "latest": that one is Android's.
///
/// Every launch checks for a newer build. When there is one, it downloads it, checks its hash and signature,
/// puts it in place of this app and starts it again: restarting Bounty is how you update it. While running, it
/// checks every 6 hours and gets the next one ready, so the next start is already new.
@MainActor
final class Updater: ObservableObject {
    static let shared = Updater()

    struct Release: Equatable {
        let build: Int
        let version: String
        let zip: URL
        let sha256: String
    }

    enum State: Equatable {
        case idle
        case checking
        case downloading(String)
        case installing(String)
        case failed(String)
    }

    @Published private(set) var state: State = .idle
    private var timer: Timer?
    /// A new build already downloaded and checked, waiting to replace this one when the app quits.
    private var staged: (release: Release, app: URL)?

    /// "Ovation-SWE/bounty", written into Info.plist by scripts/build.sh from the git remote; empty: no updates.
    nonisolated static var repo: String {
        (Bundle.main.object(forInfoDictionaryKey: "BountyUpdateRepo") as? String ?? "")
            .trimmingCharacters(in: .whitespaces)
    }
    nonisolated static var installedBuild: Int {
        Int(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "") ?? 0
    }
    /// A mac-version.json to use instead of GitHub's newest mac-* release: `defaults write app.bounty.mac
    /// updateManifest https://…/mac-version.json` (an update source of your own; http only on this Mac).
    nonisolated static var manifestOverride: URL? {
        UserDefaults.standard.string(forKey: "updateManifest").flatMap(URL.init(string:)).flatMap { allowed($0) ? $0 : nil }
    }
    nonisolated static var enabled: Bool {
        (repo.contains("/") || manifestOverride != nil) && Bundle.main.bundleURL.pathExtension == "app"
    }

    /// Downloads only over https, except from this Mac itself.
    nonisolated static func allowed(_ url: URL) -> Bool {
        url.scheme == "https" || (url.scheme == "http" && ["localhost", "127.0.0.1"].contains(url.host ?? ""))
    }

    func start() {
        guard Self.enabled else { return }
        Task { await checkNow(installNow: true, quiet: true) }
        timer = Timer.scheduledTimer(withTimeInterval: 6 * 3600, repeats: true) { _ in
            Task { @MainActor in await Updater.shared.checkNow(installNow: false, quiet: true) }
        }
    }

    /// Look for a newer build. `installNow`: put it in place and restart (at launch, or when asked);
    /// otherwise download it and swap it in when the app quits. `quiet`: no dialog when there's nothing new.
    func checkNow(installNow: Bool, quiet: Bool) async {
        guard Self.enabled else {
            if !quiet { alert("Updates are off", "This copy of Bounty wasn't built with an update source.") }
            return
        }
        switch state { case .checking, .downloading, .installing: return; default: break }
        state = .checking
        do {
            guard let release = try await Self.latest(), release.build > Self.installedBuild else {
                state = .idle
                if !quiet { alert("Bounty is up to date", "Version \(Self.installedVersion) is the newest.") }
                return
            }
            if let staged, staged.release == release {
                if installNow { try install(staged.app, relaunch: true) }
                state = .idle
                return
            }
            state = .downloading(release.version)
            let app = try await Self.download(release)
            staged = (release, app)
            if installNow {
                state = .installing(release.version)
                try install(app, relaunch: true)
            } else {
                state = .idle
            }
        } catch {
            state = quiet ? .idle : .failed(error.localizedDescription)
            if !quiet { alert("Couldn't update Bounty", error.localizedDescription) }
        }
    }

    /// Quitting with a new build ready: it takes this one's place, so the next start is new.
    func installStagedOnQuit() {
        guard let staged else { return }
        try? install(staged.app, relaunch: false)
    }

    nonisolated static var installedVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
    }

    // MARK: finding a release

    struct UpdateError: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    private static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 20
        c.httpAdditionalHeaders = ["User-Agent": "Bounty-mac-updater", "Accept": "application/vnd.github+json"]
        return URLSession(configuration: c)
    }()

    /// The newest `mac-*` release on GitHub, from its mac-version.json.
    static func latest() async throws -> Release? {
        if let manifest = manifestOverride { return try await fetchManifest(manifest) }
        let list = URL(string: "https://api.github.com/repos/\(repo)/releases?per_page=30")!
        let (data, resp) = try await session.data(from: list)
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
            throw UpdateError(message: "GitHub answered \((resp as? HTTPURLResponse)?.statusCode ?? 0).")
        }
        guard let manifest = newestManifest(in: data) else { return nil }
        return try await fetchManifest(manifest)
    }

    static func fetchManifest(_ url: URL) async throws -> Release? {
        let (m, resp) = try await session.data(from: url)
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateError(message: "No mac-version.json.") }
        return parseManifest(m)
    }

    /// From GitHub's release list: the mac-version.json of the highest `mac-1.<build>` release (not drafts).
    static func newestManifest(in data: Data) -> URL? {
        guard let releases = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { return nil }
        var best: (Int, URL)?
        for r in releases where r["draft"] as? Bool != true {
            guard let tag = r["tag_name"] as? String, tag.hasPrefix("mac-"),
                  let build = Int(tag.split(separator: ".").last ?? ""),
                  let asset = (r["assets"] as? [[String: Any]] ?? []).first(where: { $0["name"] as? String == "mac-version.json" }),
                  let url = (asset["browser_download_url"] as? String).flatMap(URL.init(string:)) else { continue }
            if build > (best?.0 ?? -1) { best = (build, url) }
        }
        return best?.1
    }

    static func parseManifest(_ data: Data) -> Release? {
        guard let j = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let build = j["build"] as? Int, let version = j["version"] as? String,
              let zip = (j["zip"] as? String).flatMap(URL.init(string:)), allowed(zip),
              let sha = j["sha256"] as? String, sha.count == 64 else { return nil }
        return Release(build: build, version: version, zip: zip, sha256: sha.lowercased())
    }

    // MARK: download and check

    /// Download, check the hash, unzip, and check the app inside: same bundle id, a valid signature, and (when this
    /// app is signed with a real identity) the same signer. Returns the unpacked Bounty.app.
    static func download(_ r: Release) async throws -> URL {
        let (file, resp) = try await session.download(from: r.zip)
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateError(message: "The download failed.") }
        let data = try Data(contentsOf: file, options: .mappedIfSafe)
        let hash = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        guard hash == r.sha256 else { throw UpdateError(message: "The download didn't match its checksum.") }

        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("bounty-update-\(r.build)")
        try? FileManager.default.removeItem(at: dir)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try run("/usr/bin/ditto", ["-x", "-k", file.path, dir.path])
        let app = dir.appendingPathComponent("Bounty.app")
        guard let bundle = Bundle(url: app), bundle.bundleIdentifier == Bundle.main.bundleIdentifier else {
            throw UpdateError(message: "The download isn't Bounty.")
        }
        try verifySignature(of: app)
        // Downloaded by us, not a browser, so it carries no quarantine; make sure of it.
        _ = try? run("/usr/bin/xattr", ["-dr", "com.apple.quarantine", app.path])
        return app
    }

    static func verifySignature(of app: URL) throws {
        var newCode: SecStaticCode?
        guard SecStaticCodeCreateWithPath(app as CFURL, [], &newCode) == errSecSuccess, let newCode else {
            throw UpdateError(message: "The new version isn't signed.")
        }
        var requirement: SecRequirement?
        var mine: SecStaticCode?
        if SecStaticCodeCreateWithPath(Bundle.main.bundleURL as CFURL, [], &mine) == errSecSuccess, let mine,
           !isAdHoc(mine) {
            SecCodeCopyDesignatedRequirement(mine, [], &requirement)  // same signer as this copy
        }
        let flags = SecCSFlags(rawValue: kSecCSCheckAllArchitectures | kSecCSStrictValidate | kSecCSCheckNestedCode)
        guard SecStaticCodeCheckValidity(newCode, flags, requirement) == errSecSuccess else {
            throw UpdateError(message: "The new version's signature doesn't check out.")
        }
    }

    static func isAdHoc(_ code: SecStaticCode) -> Bool {
        var info: CFDictionary?
        guard SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let dict = info as? [String: Any] else { return true }
        let flags = (dict[kSecCodeInfoFlags as String] as? UInt32) ?? 0
        return flags & UInt32(SecCodeSignatureFlags.adhoc.rawValue) != 0 || dict[kSecCodeInfoCertificates as String] == nil
    }

    @discardableResult
    static func run(_ tool: String, _ args: [String]) throws -> Int32 {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: tool)
        p.arguments = args
        try p.run()
        p.waitUntilExit()
        if p.terminationStatus != 0 { throw UpdateError(message: "\(tool) failed (\(p.terminationStatus)).") }
        return p.terminationStatus
    }

    // MARK: install

    /// Swap the new app in once this process has exited, then (optionally) start it. A small shell script does it,
    /// because an app can't replace its own bundle while it runs.
    func install(_ newApp: URL, relaunch: Bool) throws {
        let target = Bundle.main.bundleURL
        let parent = target.deletingLastPathComponent()
        guard FileManager.default.isWritableFile(atPath: parent.path) else {
            throw UpdateError(message: "Bounty can't write to \(parent.path). Move it to Applications.")
        }
        let script = """
        while kill -0 "$1" 2>/dev/null; do sleep 0.2; done
        old="$2.old-$$"
        mv "$2" "$old" && /usr/bin/ditto "$3" "$2" && rm -rf "$old" || { rm -rf "$2"; mv "$old" "$2"; }
        rm -rf "$(dirname "$3")"
        if [ "$4" = 1 ]; then /usr/bin/open "$2"; fi
        """
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", script, "bounty-update", String(ProcessInfo.processInfo.processIdentifier),
                       target.path, newApp.path, relaunch ? "1" : "0"]
        try p.run()
        staged = nil
        if relaunch {
            AppDelegate.updating = true
            NSApp.terminate(nil)
        }
    }

    private func alert(_ title: String, _ text: String) {
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        a.runModal()
    }
}
