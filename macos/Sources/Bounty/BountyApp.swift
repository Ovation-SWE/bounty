import AppKit
import SwiftUI

/// Bounty for the Mac: the web app in a window, plus what a browser tab can't do: notifications with the
/// window closed (Notifier), the wallet in the menu bar, and quick capture from anywhere (⌃⌥B), queued
/// offline. Link it to your server once (the sheet on first launch, or Bounty › Change Server…).
@main
struct BountyApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @ObservedObject private var model = AppModel.shared

    var body: some Scene {
        Window("Bounty", id: "main") {
            MainView(model: model)
                .background(OpenWindowHook())
        }
        .defaultSize(width: 1100, height: 760)
        .commands {
            CommandGroup(after: .appInfo) {
                Button("Check for Updates…") {
                    Task { await Updater.shared.checkNow(installNow: true, quiet: false) }
                }
                .disabled(!Updater.enabled)
                Button("Change Server…") {
                    WindowOpener.openMain()
                    model.askServer = true
                }
            }
            CommandGroup(replacing: .newItem) {
                Button("Quick Capture") { QuickCapture.shared.show() }
                    .keyboardShortcut("b", modifiers: [.control, .option])
                Button("Add Task") { model.show("/#capture") }
                    .keyboardShortcut("n")
            }
            CommandGroup(after: .toolbar) {
                Button("Reload") { model.reload() }.keyboardShortcut("r")
                Button("Back") { model.web.goBack() }.keyboardShortcut("[")
                Button("Forward") { model.web.goForward() }.keyboardShortcut("]")
                Divider()
                Button("Actual Size") { model.web.pageZoom = 1 }.keyboardShortcut("0")
                Button("Zoom In") { model.web.pageZoom = min(model.web.pageZoom + 0.1, 3) }.keyboardShortcut("+")
                Button("Zoom Out") { model.web.pageZoom = max(model.web.pageZoom - 0.1, 0.5) }.keyboardShortcut("-")
            }
            CommandMenu("Go") {
                Button("Today") { model.show("/#today") }.keyboardShortcut("1")
                Button("Upcoming") { model.show("/#upcoming") }.keyboardShortcut("2")
                Button("Inbox") { model.show("/#inbox") }.keyboardShortcut("3")
                Button("Needs You") { model.show("/#needs") }.keyboardShortcut("4")
                Button("Points") { model.show("/#points") }.keyboardShortcut("5")
                Divider()
                Button("Settings") { model.show("/#settings") }.keyboardShortcut(",")
            }
        }

        MenuBarExtra {
            MenuBarView(model: model)
        } label: {
            MenuBarLabel(model: model)
        }
        .menuBarExtraStyle(.window)
    }
}

/// Lets code outside SwiftUI (notifications, the hotkey) reopen the window after it was closed.
private struct OpenWindowHook: View {
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Color.clear.onAppear { WindowOpener.action = { openWindow(id: "main") } }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    /// Quitting to install an update right now (no need to install a staged one on the way out).
    @MainActor static var updating = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        MainActor.assumeIsolated {
            Updater.shared.start()  // first: a new build replaces this one and restarts before much else happens
            AppModel.shared.start()
            QuickCapture.shared.registerHotKey()
        }
        NSApp.servicesProvider = CaptureService.shared  // "Add to Bounty" in Services, and text dropped on the Dock icon
        NSUpdateDynamicServices()
        // Catch up after sleep: reminders that came due meanwhile, captures typed offline.
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil,
                                                          queue: .main) { _ in
            Task { @MainActor in await Notifier.shared.checkNow() }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated {
            if !Self.updating { Updater.shared.installStagedOnQuit() }
        }
    }

    /// Closing the window keeps Bounty in the menu bar, polling for notifications.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}
