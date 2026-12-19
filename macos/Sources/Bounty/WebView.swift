import AppKit
import SwiftUI
import UniformTypeIdentifiers
import WebKit

/// The Bounty web app, in a WKWebView with the default (persistent) data store, so the session cookie
/// survives restarts and API.swift can read it. Links to other sites open in the default browser; files the
/// server serves as downloads go to ~/Downloads.
@MainActor
enum WebViewFactory {
    static let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
    static let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "0"

    static func make(model: AppModel) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        let bridge = Bridge(model: model)
        config.userContentController.add(bridge, name: "bounty")
        config.userContentController.addUserScript(WKUserScript(source: bridgeScript, injectionTime: .atDocumentStart,
                                                                forMainFrameOnly: true))
        let web = WKWebView(frame: .zero, configuration: config)
        web.allowsBackForwardNavigationGestures = true
        web.isInspectable = true
        web.customUserAgent = nil
        let delegate = Delegate(model: model)
        objc_setAssociatedObject(web, &Delegate.key, delegate, .OBJC_ASSOCIATION_RETAIN)
        web.navigationDelegate = delegate
        web.uiDelegate = delegate
        return web
    }

    /// window.BountyMac in the page: what the web app's Settings uses (like window.BountyAndroid).
    static var bridgeScript: String {
        let v = #"{"name":"\#(version)","code":\#(Int(build) ?? 0),"updates":\#(Updater.enabled),"platform":"mac"}"#
        return """
        window.BountyMac = {
          platform: "mac",
          appVersion: () => '\(v)',
          changeServer: () => window.webkit.messageHandlers.bounty.postMessage({ cmd: "changeServer" }),
          checkNow: () => window.webkit.messageHandlers.bounty.postMessage({ cmd: "checkNow" }),
          checkForUpdate: () => window.webkit.messageHandlers.bounty.postMessage({ cmd: "checkForUpdate" }),
        };
        """ + speechScript
    }

    /// The Web Speech API's SpeechRecognition, for the web app's microphone. WKWebView has none that works, so
    /// this one hands the audio to Apple's recognizer in the app (Speech.swift) and gets the text back through
    /// window.__bountySpeech. Results come as one cumulative transcript, as with `continuous` in a browser.
    static let speechScript = """
    (() => {
      const post = (m) => window.webkit.messageHandlers.bounty.postMessage({ cmd: "speech", ...m });
      const live = new Map();
      let next = 1;
      class SpeechRecognition extends EventTarget {
        constructor() {
          super();
          this.lang = ""; this.interimResults = false; this.continuous = false; this.maxAlternatives = 1;
          this._id = 0;
        }
        start() {
          if (this._id) throw new DOMException("Recognition has already started.", "InvalidStateError");
          this._id = next++;
          live.set(this._id, this);
          post({ op: "start", id: this._id, lang: this.lang || navigator.language,
                 interim: !!this.interimResults, continuous: !!this.continuous });
        }
        stop() { if (this._id) post({ op: "stop", id: this._id }); }
        abort() { if (this._id) post({ op: "abort", id: this._id }); }
        _emit(type, init) {
          const e = new Event(type);
          Object.assign(e, init || {});
          this.dispatchEvent(e);
          const h = this["on" + type];
          if (typeof h === "function") h.call(this, e);
        }
      }
      window.__bountySpeech = (id, m) => {
        const r = live.get(id);
        if (!r) return;
        if (m.type === "start") { r._emit("start"); r._emit("audiostart"); }
        else if (m.type === "result") {
          const result = [{ transcript: m.text, confidence: 1 }];
          result.isFinal = m.final;
          result.item = (i) => result[i];
          const results = [result];
          results.item = (i) => results[i];
          r._emit("result", { results, resultIndex: 0 });
        } else if (m.type === "error") r._emit("error", { error: m.error, message: m.error });
        else if (m.type === "end") { live.delete(id); r._id = 0; r._emit("end"); }
      };
      window.SpeechRecognition = SpeechRecognition;
      window.webkitSpeechRecognition = SpeechRecognition;
    })();
    """

    final class Bridge: NSObject, WKScriptMessageHandler {
        weak var model: AppModel?
        init(model: AppModel) { self.model = model }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any], let cmd = body["cmd"] as? String else { return }
            MainActor.assumeIsolated {
                switch cmd {
                case "changeServer": model?.askServer = true
                case "checkNow": Task { await Notifier.shared.checkNow() }
                case "checkForUpdate": Task { await Updater.shared.checkNow(installNow: true, quiet: false) }
                case "speech":
                    let web = message.webView
                    PageSpeech.shared.handle(body) { id, event in
                        guard let data = try? JSONSerialization.data(withJSONObject: event),
                              let json = String(data: data, encoding: .utf8) else { return }
                        web?.evaluateJavaScript("window.__bountySpeech && window.__bountySpeech(\(id), \(json))")
                    }
                default: break
                }
            }
        }
    }

    final class Delegate: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
        static var key = 0
        weak var model: AppModel?
        init(model: AppModel) { self.model = model }

        // MARK: navigation

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url else { return decisionHandler(.allow) }
            if action.shouldPerformDownload { return decisionHandler(.download) }
            let own = MainActor.assumeIsolated { model?.isOwn(url) ?? false }
            if own || url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" {
                return decisionHandler(.allow)
            }
            if action.targetFrame?.isMainFrame == false && url.scheme?.hasPrefix("http") == true {
                return decisionHandler(.allow)  // an embedded frame (none today); don't bounce it to the browser
            }
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        }

        func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                     decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
            let disposition = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
            if !response.canShowMIMEType || disposition.lowercased().hasPrefix("attachment") {
                return decisionHandler(.download)
            }
            decisionHandler(.allow)
        }

        func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
            download.delegate = self
        }

        func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
            download.delegate = self
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            MainActor.assumeIsolated { PageSpeech.shared.stopAll() }  // the page that was listening is going
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            MainActor.assumeIsolated {
                model?.loadError = nil
                Task { await model?.refreshSummary() }
            }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            failed(error)
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            failed(error)
        }

        private func failed(_ error: Error) {
            let e = error as NSError
            if e.domain == NSURLErrorDomain && e.code == NSURLErrorCancelled { return }
            if e.domain == "WebKitErrorDomain" && e.code == 102 { return }  // frame load interrupted: a download
            MainActor.assumeIsolated { model?.loadError = e.localizedDescription }
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            webView.reload()
        }

        // MARK: downloads (exports, attachments)

        func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                      completionHandler: @escaping @MainActor (URL?) -> Void) {
            let dir = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
            let name = (suggestedFilename as NSString).lastPathComponent
            completionHandler(Self.unique(name.isEmpty ? "download" : name, in: dir))
        }

        func downloadDidFinish(_ download: WKDownload) {
            // Show it in Finder, as a browser would.
            if let url = download.progress.fileURL { NSWorkspace.shared.activateFileViewerSelecting([url]) }
        }

        func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
            MainActor.assumeIsolated {
                Notifier.shared.local(title: "Download failed", body: error.localizedDescription)
            }
        }

        static func unique(_ name: String, in dir: URL) -> URL {
            var url = dir.appendingPathComponent(name)
            let base = (name as NSString).deletingPathExtension
            let ext = (name as NSString).pathExtension
            var i = 2
            while FileManager.default.fileExists(atPath: url.path) {
                url = dir.appendingPathComponent(ext.isEmpty ? "\(base) \(i)" : "\(base) \(i).\(ext)")
                i += 1
            }
            return url
        }

        // MARK: UI: new windows, file pickers, alerts

        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = action.request.url {
                if MainActor.assumeIsolated({ model?.isOwn(url) ?? false }) {
                    webView.load(action.request)
                } else {
                    NSWorkspace.shared.open(url)
                }
            }
            return nil
        }

        func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor ([URL]?) -> Void) {
            let panel = NSOpenPanel()
            panel.allowsMultipleSelection = parameters.allowsMultipleSelection
            panel.canChooseDirectories = parameters.allowsDirectories
            panel.canChooseFiles = true
            if let window = webView.window {
                panel.beginSheetModal(for: window) { r in completionHandler(r == .OK ? panel.urls : nil) }
            } else {
                completionHandler(panel.runModal() == .OK ? panel.urls : nil)
            }
        }

        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor () -> Void) {
            let a = NSAlert()
            a.messageText = message
            a.runModal()
            completionHandler()
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (Bool) -> Void) {
            let a = NSAlert()
            a.messageText = message
            a.addButton(withTitle: "OK")
            a.addButton(withTitle: "Cancel")
            completionHandler(a.runModal() == .alertFirstButtonReturn)
        }

        func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (String?) -> Void) {
            let a = NSAlert()
            a.messageText = prompt
            let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
            field.stringValue = defaultText ?? ""
            a.accessoryView = field
            a.addButton(withTitle: "OK")
            a.addButton(withTitle: "Cancel")
            completionHandler(a.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
        }
    }
}

/// The shared web view in SwiftUI. Reparents it when the window is closed and opened again.
struct WebView: NSViewRepresentable {
    let web: WKWebView

    func makeNSView(context: Context) -> NSView {
        let box = NSView()
        attach(to: box)
        return box
    }

    func updateNSView(_ box: NSView, context: Context) {
        if web.superview !== box { attach(to: box) }
    }

    private func attach(to box: NSView) {
        web.removeFromSuperview()
        web.translatesAutoresizingMaskIntoConstraints = false
        box.addSubview(web)
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: box.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: box.trailingAnchor),
            web.topAnchor.constraint(equalTo: box.topAnchor),
            web.bottomAnchor.constraint(equalTo: box.bottomAnchor),
        ])
    }
}
