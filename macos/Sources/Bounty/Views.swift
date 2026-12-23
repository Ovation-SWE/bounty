import SwiftUI

/// The main window: the web app, with the server sheet on first launch and a native page when the server
/// can't be reached (the web app's own offline view needs the page to have loaded once).
struct MainView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var updater = Updater.shared

    var body: some View {
        ZStack {
            WebView(web: model.web)
                .opacity(model.loadError == nil && model.server != nil ? 1 : 0)
            if let error = model.loadError {
                Unreachable(server: model.server, error: error, retry: model.reload, change: { model.askServer = true })
            } else if model.server == nil {
                Color(nsColor: .windowBackgroundColor)
            }
        }
        .overlay(alignment: .bottom) {
            switch updater.state {
            case .downloading(let v), .installing(let v):
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(updater.state == .installing(v) ? "Installing Bounty \(v)… it restarts by itself"
                                                          : "Updating to Bounty \(v)…")
                }
                .padding(.horizontal, 14).padding(.vertical, 8)
                .background(.regularMaterial, in: Capsule())
                .padding(.bottom, 16)
            default:
                EmptyView()
            }
        }
        .frame(minWidth: 380, minHeight: 480)
        .sheet(isPresented: $model.askServer) {
            ServerSheet(model: model)
        }
    }
}

struct Unreachable: View {
    let server: URL?
    let error: String
    let retry: () -> Void
    let change: () -> Void

    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: "wifi.exclamationmark").font(.system(size: 40)).foregroundStyle(.secondary)
            Text("Can't reach Bounty").font(.title2.weight(.semibold))
            Text(server?.absoluteString ?? "").font(.callout.monospaced()).foregroundStyle(.secondary)
            Text(error).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 360)
            Text("Is the server running, and is Tailscale connected? Captured tasks wait on this Mac until it's back.")
                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 360)
            HStack {
                Button("Change Server…", action: change)
                Button("Try Again", action: retry).keyboardShortcut(.defaultAction)
            }
        }
        .padding(32)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(nsColor: .windowBackgroundColor))
    }
}

/// Link the app to a server: type its address, the app checks a Bounty answers there, then opens it.
struct ServerSheet: View {
    @ObservedObject var model: AppModel
    @State private var text = ""
    @State private var checking = false
    @State private var problem: String?
    @State private var unsure: URL?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Diamond().frame(width: 28, height: 28)
                Text("Your Bounty server").font(.title2.weight(.semibold))
            }
            Text("The address Bounty runs at, over Tailscale or your home network. You'll sign in on the next screen.")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            TextField("http://nas.tailnet.ts.net:8777", text: $text)
                .textFieldStyle(.roundedBorder)
                .font(.body.monospaced())
                .onSubmit(connect)
                .disabled(checking)
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange).font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                if checking { ProgressView().controlSize(.small) }
                Spacer()
                if model.server != nil {
                    Button("Cancel") { model.askServer = false }.keyboardShortcut(.cancelAction)
                }
                if let unsure {
                    Button("Use Anyway") { model.setServer(unsure) }
                }
                Button("Connect", action: connect).keyboardShortcut(.defaultAction).disabled(checking || text.isEmpty)
            }
        }
        .padding(24)
        .frame(width: 440)
        .onAppear { text = model.server?.absoluteString ?? "http://" }
        .interactiveDismissDisabled(model.server == nil)
    }

    private func connect() {
        guard let url = Server.normalize(text) else {
            problem = "That isn't an address. Try http://nas:8777"
            return
        }
        text = url.absoluteString
        checking = true
        problem = nil
        unsure = nil
        Task {
            let result = await Server.check(url)
            checking = false
            switch result {
            case .ok:
                model.setServer(url)
            case .notBounty:
                problem = "Something answered at \(url.absoluteString), but it doesn't look like Bounty."
                unsure = url
            case .unreachable(let why):
                problem = "Couldn't reach \(url.absoluteString): \(why)"
                unsure = url
            }
        }
    }
}

/// The Bounty mark (icon.svg): a gold diamond.
struct Diamond: View {
    var body: some View {
        GeometryReader { g in
            let s = min(g.size.width, g.size.height)
            ZStack {
                RoundedRectangle(cornerRadius: s * 0.22).fill(Color(red: 0.08, green: 0.086, blue: 0.11))
                DiamondShape().fill(Color(red: 0.91, green: 0.64, blue: 0.23)).padding(s * 0.18)
            }
        }
        .aspectRatio(1, contentMode: .fit)
    }
}

struct DiamondShape: Shape {
    func path(in r: CGRect) -> Path {
        Path { p in
            p.move(to: CGPoint(x: r.midX, y: r.minY))
            p.addLine(to: CGPoint(x: r.maxX, y: r.midY))
            p.addLine(to: CGPoint(x: r.midX, y: r.maxY))
            p.addLine(to: CGPoint(x: r.minX, y: r.midY))
            p.closeSubpath()
        }
    }
}

/// The menu bar: the wallet, today's counts, a capture line, and the way back to the window.
struct MenuBarView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var queue = CaptureQueue.shared
    @State private var line = ""
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if model.server == nil {
                Text("Bounty isn't linked to a server yet.").foregroundStyle(.secondary)
                Button("Link to a Server…") { open("/"); model.askServer = true }
            } else if model.signedOut {
                Text("Signed out").font(.headline)
                Button("Sign In…") { open("/") }
            } else if let s = model.summary {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Balance").font(.caption).foregroundStyle(.secondary)
                    Text("\(formatPoints(s.balance)) pts")
                        .font(.system(size: 26, weight: .semibold, design: .rounded))
                        .foregroundStyle(s.balance > 0 ? Color.primary : Color.red)
                    if s.pending > 0 {
                        Text("\(formatPoints(s.pending)) pts awaiting review").font(.caption).foregroundStyle(.secondary)
                    }
                }
                HStack(spacing: 8) {
                    Stat(label: "Overdue", value: s.overdue, alert: s.overdue > 0) { open("/#today") }
                    Stat(label: "Today", value: s.today, alert: false) { open("/#today") }
                    Stat(label: "Needs you", value: s.needsYou, alert: s.needsYou > 0) { open("/#needs") }
                }
                if !model.dueTasks.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(model.dueTasks) { t in
                            HStack(spacing: 8) {
                                Button { Task { await model.finish(t) } } label: {
                                    Image(systemName: "circle").foregroundStyle(t.overdue ? Color.red : Color.secondary)
                                }
                                .buttonStyle(.plain)
                                .help("Finish \(t.title)")
                                .accessibilityLabel("Finish \(t.title)")
                                Button { open("/#task-\(t.id)") } label: {
                                    Text(t.title).lineLimit(1).truncationMode(.tail)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                }
                                .buttonStyle(.plain)
                                .help(t.overdue ? "Overdue. Open it" : "Open it")
                                if t.points > 0 {
                                    Text("\(formatPoints(t.points)) pts").font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                        if s.overdue + s.today > model.dueTasks.count {
                            Button("\(s.overdue + s.today - model.dueTasks.count) more…") { open("/#today") }
                                .buttonStyle(.link).font(.caption)
                        }
                    }
                }
                if let goal = s.goal, goal > 0 {
                    ProgressView(value: Double(min(s.doneToday, goal)), total: Double(goal)) {
                        Text("Daily goal: \(s.doneToday) of \(goal)").font(.caption)
                    }
                }
            } else {
                HStack { ProgressView().controlSize(.small); Text("Connecting…").foregroundStyle(.secondary) }
            }

            if model.server != nil {
                Divider()
                TextField("Capture: gym mon wed 6pm 40p", text: $line)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit {
                        queue.add(line)
                        line = ""
                    }
                if !queue.pending.isEmpty {
                    Text(queue.signedOut
                         ? "\(queue.pending.count) waiting: sign in to send them"
                         : "\(queue.pending.count) waiting to send")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }

            Divider()
            HStack {
                Button("Open Bounty") { open(nil) }
                Spacer()
                Button {
                    Task { await Notifier.shared.checkNow(); await model.refreshSummary() }
                } label: { Image(systemName: "arrow.clockwise") }.help("Refresh")
                Button { NSApp.terminate(nil) } label: { Image(systemName: "power") }.help("Quit Bounty")
            }
        }
        .padding(14)
        .frame(width: 280)
        .task { await model.refreshSummary() }
    }

    private func open(_ path: String?) {
        NSApp.activate(ignoringOtherApps: true)
        openWindow(id: "main")
        if let path { model.show(path) }
    }

    struct Stat: View {
        let label: String
        let value: Int
        let alert: Bool
        let action: () -> Void

        var body: some View {
            Button(action: action) {
                VStack(spacing: 2) {
                    Text("\(value)").font(.title3.weight(.semibold)).foregroundStyle(alert ? Color.orange : Color.primary)
                    Text(label).font(.caption2).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 6)
                .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.06)))
            }
            .buttonStyle(.plain)
        }
    }
}

struct MenuBarLabel: View {
    @ObservedObject var model: AppModel

    var body: some View {
        if let s = model.summary {
            Label("\(formatPoints(s.balance))", systemImage: s.overdue > 0 ? "diamond.bottomhalf.filled" : "diamond.fill")
                .labelStyle(.titleAndIcon)
        } else {
            Image(systemName: "diamond")
        }
    }
}
