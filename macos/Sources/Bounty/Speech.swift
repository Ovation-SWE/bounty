import AVFoundation
import Foundation
import Speech

/// Speech to text with Apple's recognizer (on this Mac when it can, which it can for most languages).
/// WKWebView has no SpeechRecognition of its own, so the page gets one backed by this (WebView.swift's
/// `speechScript`), and the ⌃⌥B capture line uses it directly. Needs the microphone and speech-recognition
/// permissions (Info.plist explains both); macOS asks the first time.
@MainActor
final class Dictation {
    enum Failure: String {
        case notAllowed = "not-allowed"         // the person said no, in the prompt or in System Settings
        case serviceNotAllowed = "service-not-allowed"  // no recognizer for this language
        case audioCapture = "audio-capture"     // no microphone
        case noSpeech = "no-speech"
        case network
        case aborted
    }

    /// The text so far (the whole utterance, not just the newest words), and whether it's final.
    var onText: (String, Bool) -> Void = { _, _ in }
    var onError: (Failure) -> Void = { _ in }
    var onEnd: () -> Void = {}

    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var heard = false
    private var ended = false
    private var continuous = true
    private var silence: Task<Void, Never>?
    private(set) var running = false

    static func authorize() async -> Bool {
        let speech = await withCheckedContinuation { (c: CheckedContinuation<SFSpeechRecognizerAuthorizationStatus, Never>) in
            SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0) }
        }
        guard speech == .authorized else { return false }
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: return true
        case .notDetermined: return await AVCaptureDevice.requestAccess(for: .audio)
        default: return false
        }
    }

    /// `continuous: false` stops by itself after a pause, like a browser's one-shot recognition.
    func start(lang: String?, interim: Bool = true, continuous: Bool = true) {
        guard !running else { return }
        running = true
        self.continuous = continuous
        ended = false
        heard = false
        Task { [self] in
            guard await Self.authorize() else { return fail(.notAllowed) }
            guard running else { return finish() }  // stopped while the prompt was up
            let locale = lang.flatMap { $0.isEmpty ? nil : Locale(identifier: $0) } ?? Locale.current
            guard let recognizer = SFSpeechRecognizer(locale: locale) ?? SFSpeechRecognizer(), recognizer.isAvailable else {
                return fail(.serviceNotAllowed)
            }
            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = interim
            request.addsPunctuation = true
            if recognizer.supportsOnDeviceRecognition { request.requiresOnDeviceRecognition = true }
            self.request = request

            let input = engine.inputNode
            let format = input.outputFormat(forBus: 0)
            guard format.channelCount > 0, format.sampleRate > 0 else { return fail(.audioCapture) }
            input.removeTap(onBus: 0)
            input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in request.append(buffer) }
            engine.prepare()
            do { try engine.start() } catch { return fail(.audioCapture) }

            task = recognizer.recognitionTask(with: request) { [weak self] result, error in
                let text = result?.bestTranscription.formattedString
                let final = result?.isFinal ?? false
                Task { @MainActor in
                    guard let self, !self.ended else { return }
                    if let text, !text.isEmpty {
                        self.heard = true
                        self.onText(text, final)
                        self.restartSilenceTimer()
                    }
                    if final { self.finish() } else if error != nil { self.fail(self.heard ? nil : .noSpeech) }
                }
            }
        }
    }

    private func restartSilenceTimer() {
        silence?.cancel()
        guard !continuous else { return }
        silence = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_600_000_000)
            if !Task.isCancelled { self?.stop() }
        }
    }

    /// Stop listening and deliver what was heard (the recognizer sends one last, final result).
    func stop() {
        guard running else { return }
        running = false
        stopAudio()
        request?.endAudio()
        if task == nil { finish() }
        // If the recognizer never answers, end anyway.
        Task {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            finish()
        }
    }

    func abort() {
        running = false
        task?.cancel()
        fail(.aborted)
    }

    private func stopAudio() {
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
    }

    private func fail(_ f: Failure?) {
        if ended { return }
        if let f { onError(f) }
        finish()
    }

    private func finish() {
        if ended { return }
        ended = true
        running = false
        silence?.cancel()
        stopAudio()
        task?.cancel()
        task = nil
        request = nil
        onEnd()
    }
}

/// The page's `SpeechRecognition` (see WebView.swift): one Dictation per recognition the page starts, by id.
@MainActor
final class PageSpeech {
    static let shared = PageSpeech()
    private var sessions: [Int: Dictation] = [:]

    func handle(_ body: [String: Any], send: @escaping (Int, [String: Any]) -> Void) {
        guard let id = body["id"] as? Int, let op = body["op"] as? String else { return }
        switch op {
        case "start":
            sessions[id]?.abort()
            let d = Dictation()
            d.onText = { text, final in send(id, ["type": "result", "text": text, "final": final]) }
            d.onError = { f in send(id, ["type": "error", "error": f.rawValue]) }
            d.onEnd = { [weak self] in
                self?.sessions[id] = nil
                send(id, ["type": "end"])
            }
            sessions[id] = d
            send(id, ["type": "start"])
            d.start(lang: body["lang"] as? String, interim: body["interim"] as? Bool ?? true,
                    continuous: body["continuous"] as? Bool ?? false)
        case "stop": sessions[id]?.stop()
        case "abort": sessions[id]?.abort()
        default: break
        }
    }

    /// The page went away (reload, navigation): stop listening.
    func stopAll() {
        for d in sessions.values { d.abort() }
        sessions = [:]
    }
}
