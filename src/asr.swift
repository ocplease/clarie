// asr: macOS built-in speech recognition for Clarie (used when the Mac can't run Whisper, or when chosen in Settings).
//
//   asr --check  --lang en              -> one JSON line: {"engine": "...", "locale": "en-US", "available": true}
//   asr --stream --lang en [--terms f]  -> reads raw PCM (s16le, 16 kHz, mono) on stdin until EOF
//   asr --file x.wav --lang en [--terms f]
//
// Output: one JSON object per line on stdout
//   {"t":"status","msg":"..."}  {"t":"ready","engine":"...","locale":"..."}
//   {"t":"partial","text":"..."}  {"t":"final","text":"...","t0":1.2,"t1":4.8}  {"t":"done"}  {"t":"error","msg":"..."}
//
// Engines, best first: SpeechTranscriber (macOS 26, capable Macs) -> DictationTranscriber (macOS 26) -> SFSpeechRecognizer (macOS 13+,
// Intel and Apple Silicon). Language assets are downloaded by macOS itself; nothing is bundled with the app.
import AVFoundation
import Foundation
import NaturalLanguage
import Speech

setvbuf(stdout, nil, _IOLBF, 0)
let outLock = NSLock()
func out(_ d: [String: Any]) {
    guard let j = try? JSONSerialization.data(withJSONObject: d), let s = String(data: j, encoding: .utf8) else { return }
    outLock.lock(); print(s); fflush(stdout); outLock.unlock()
}
func fail(_ m: String) -> Never { out(["t": "error", "msg": m]); exit(1) }

// ---------------------------------------------------------------- arguments
var mode = "", lang = "en", filePath = "", termsPath = ""
var it = CommandLine.arguments.dropFirst().makeIterator()
while let a = it.next() {
    switch a {
    case "--check": mode = "check"
    case "--stream": mode = "stream"
    case "--file": mode = "file"; filePath = it.next() ?? ""
    case "--lang": lang = it.next() ?? "en"
    case "--terms": termsPath = it.next() ?? ""
    default: fail("unknown argument \(a)")
    }
}
if mode.isEmpty { fail("usage: asr --check|--stream|--file <path> --lang en|zh|ja [--terms file]") }
let localeId = ["en": "en-US", "zh": "zh-CN", "ja": "ja-JP", "auto": "en-US"][lang] ?? lang
let wanted = Locale(identifier: localeId)
let terms: [String] = termsPath.isEmpty ? [] :
    ((try? String(contentsOfFile: termsPath, encoding: .utf8)) ?? "").split(separator: "\n")
        .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty && !$0.hasPrefix("#") }.prefix(100).map { String($0) }

let SR = 16000.0
let inFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: SR, channels: 1, interleaved: true)!

func pcm(_ data: Data) -> AVAudioPCMBuffer? {
    let frames = AVAudioFrameCount(data.count / 2)
    guard frames > 0, let b = AVAudioPCMBuffer(pcmFormat: inFormat, frameCapacity: frames) else { return nil }
    b.frameLength = frames
    data.withUnsafeBytes { raw in memcpy(b.int16ChannelData![0], raw.baseAddress!, data.count) }
    return b
}

/// Blocking stdin reader: calls `chunk` with ~0.1 s of PCM at a time, returns at EOF.
func readStdin(_ chunk: (Data) -> Void) {
    var buf = [UInt8](repeating: 0, count: 3200)
    while true {
        let n = read(0, &buf, buf.count)
        if n <= 0 { return }
        chunk(Data(buf[0..<n]))
    }
}

// ---------------------------------------------------------------- macOS 26: SpeechAnalyzer
@available(macOS 26.0, *)
enum Modern {
    /// Returns the best module for the language, or nil if macOS 26 engines can't handle it.
    static func pickModule(volatile: Bool) async -> (module: any SpeechModule, engine: String, locale: Locale)? {
        let reporting: Set<SpeechTranscriber.ReportingOption> = volatile ? [.volatileResults] : []
        if SpeechTranscriber.isAvailable, let loc = await SpeechTranscriber.supportedLocale(equivalentTo: wanted) {
            let m = SpeechTranscriber(locale: loc, transcriptionOptions: [], reportingOptions: reporting, attributeOptions: [.audioTimeRange, .transcriptionConfidence])
            return (m, "speechtranscriber", loc)
        }
        if let loc = await DictationTranscriber.supportedLocale(equivalentTo: wanted) {
            let m = DictationTranscriber(locale: loc, contentHints: [], transcriptionOptions: [.punctuation],
                                         reportingOptions: volatile ? [.volatileResults] : [], attributeOptions: [.audioTimeRange, .transcriptionConfidence])
            return (m, "dictation", loc)
        }
        return nil
    }

    static func ensureAssets(_ modules: [any SpeechModule]) async throws {
        if await AssetInventory.status(forModules: modules) == .installed { return }
        if let req = try await AssetInventory.assetInstallationRequest(supporting: modules) {
            out(["t": "status", "msg": "downloading macOS speech model for \(localeId)"])
            try await req.downloadAndInstall()
        }
    }

    static func context() -> AnalysisContext {
        let c = AnalysisContext()
        if !terms.isEmpty { c.contextualStrings[.general] = terms }
        return c
    }

    /// Forwards results of either transcriber type as partial / final lines.
    static func pump(_ module: any SpeechModule) async throws {
        func emit(_ text: AttributedString, _ range: CMTimeRange, _ isFinal: Bool) {
            let s = String(text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
            if isFinal {
                if s.isEmpty { return }
                // Long results (macOS often returns 15 s of unpunctuated Chinese) are split into subtitle-sized pieces at real word
                // boundaries (NLTokenizer), timed with the recognizer's per-character / per-word time ranges. Each piece carries its
                // character-weighted mean confidence, which Clarie also uses to auto-detect the meeting language.
                let isCJK = s.unicodeScalars.filter { (0x3040...0x9FFF).contains($0.value) || (0xAC00...0xD7AF).contains($0.value) }.count * 3 > s.count
                let maxLen = isCJK ? 26 : 80
                // per-character time + confidence, from the attributed runs
                var chars: [Character] = [], times: [(Double, Double)] = [], confs: [Double] = []
                for run in text.runs {
                    let piece = Array(String(text[run.range].characters))
                    let tr = run.attributes[AttributeScopes.SpeechAttributes.TimeRangeAttribute.self]
                    let c = run.attributes[AttributeScopes.SpeechAttributes.ConfidenceAttribute.self] ?? 0.5
                    for ch in piece {
                        chars.append(ch); confs.append(c)
                        times.append(tr.map { ($0.start.seconds, $0.end.seconds) } ?? (range.start.seconds, range.end.seconds))
                    }
                }
                let full = String(chars)
                func emitPiece(_ a: Int, _ b: Int) {      // characters [a, b)
                    let piece = String(chars[a..<b]).trimmingCharacters(in: .whitespacesAndNewlines)
                    if piece.isEmpty { return }
                    let c = confs[a..<b].reduce(0, +) / Double(b - a)
                    out(["t": "final", "text": piece, "t0": times[a].0, "t1": times[b - 1].1, "conf": c])
                }
                if full.isEmpty || full.count <= maxLen { if !full.isEmpty { emitPiece(0, chars.count) }; return }
                // word boundaries as character offsets
                let tok = NLTokenizer(unit: .word); tok.string = full
                var cuts: [Int] = []
                tok.enumerateTokens(in: full.startIndex..<full.endIndex) { r, _ in cuts.append(full.distance(from: full.startIndex, to: r.upperBound)); return true }
                var a = 0, lastCut = 0
                for cut in cuts {
                    let len = cut - a
                    let punct = cut < chars.count && ".?!,;。？！，；、".contains(chars[cut])
                    if len >= maxLen && lastCut > a && chars.count - lastCut >= maxLen / 4 { emitPiece(a, lastCut); a = lastCut }   // no tiny leftovers
                    if (punct && cut - a >= maxLen / 2) { emitPiece(a, min(chars.count, cut + 1)); a = min(chars.count, cut + 1) }
                    lastCut = cut
                }
                if a < chars.count { emitPiece(a, chars.count) }
            } else { out(["t": "partial", "text": s]) }
        }
        if let st = module as? SpeechTranscriber {
            for try await r in st.results { emit(r.text, r.range, r.isFinal) }
        } else if let dt = module as? DictationTranscriber {
            for try await r in dt.results { emit(r.text, r.range, r.isFinal) }
        }
    }

    static func stream() async -> Bool {
        guard let (module, engine, loc) = await pickModule(volatile: true) else { return false }
        do {
            try await ensureAssets([module])
            let analyzer = SpeechAnalyzer(modules: [module])
            try await analyzer.setContext(context())
            guard let fmt = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [module]) else { fail("no compatible audio format") }
            try await analyzer.prepareToAnalyze(in: fmt)
            guard let conv = AVAudioConverter(from: inFormat, to: fmt) else { fail("cannot convert audio to \(fmt)") }
            let (input, feed) = AsyncStream<AnalyzerInput>.makeStream()
            let results = Task { try await pump(module) }
            try await analyzer.start(inputSequence: input)
            out(["t": "ready", "engine": engine, "locale": loc.identifier])
            await Task.detached {
                readStdin { data in
                    guard let src = pcm(data) else { return }
                    let cap = AVAudioFrameCount(Double(src.frameLength) * fmt.sampleRate / SR) + 64
                    guard let dst = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: cap) else { return }
                    var given = false
                    var err: NSError?
                    conv.convert(to: dst, error: &err) { _, status in
                        if given { status.pointee = .noDataNow; return nil }
                        given = true; status.pointee = .haveData; return src
                    }
                    if err == nil, dst.frameLength > 0 { feed.yield(AnalyzerInput(buffer: dst)) }
                }
                feed.finish()
            }.value
            try await analyzer.finalizeAndFinishThroughEndOfInput()
            try await results.value
            out(["t": "done"])
        } catch { fail("speech analyzer: \(error.localizedDescription)") }
        return true
    }

    static func file(_ path: String) async -> Bool {
        guard let (module, engine, loc) = await pickModule(volatile: false) else { return false }
        do {
            try await ensureAssets([module])
            let f = try AVAudioFile(forReading: URL(fileURLWithPath: path))
            out(["t": "ready", "engine": engine, "locale": loc.identifier])
            let results = Task { try await pump(module) }
            let analyzer = try await SpeechAnalyzer(inputAudioFile: f, modules: [module], analysisContext: context(), finishAfterFile: true)
            _ = analyzer
            try await results.value
            out(["t": "done"])
        } catch { fail("speech analyzer: \(error.localizedDescription)") }
        return true
    }

    static func check() async -> [String: Any]? {
        guard let (module, engine, loc) = await pickModule(volatile: false) else { return nil }
        let st = await AssetInventory.status(forModules: [module])
        return ["engine": engine, "locale": loc.identifier, "available": true, "assets": st == .installed ? "installed" : "download"]
    }
}

// ---------------------------------------------------------------- macOS 13+: SFSpeechRecognizer (also Intel Macs)
enum Legacy {
    static func recognizer() -> SFSpeechRecognizer {
        let sem = DispatchSemaphore(value: 0)
        var status = SFSpeechRecognizer.authorizationStatus()
        if status == .notDetermined {
            SFSpeechRecognizer.requestAuthorization { s in status = s; sem.signal() }
            sem.wait()
        }
        guard status == .authorized else { fail("speech recognition permission denied: allow Clarie in System Settings → Privacy & Security → Speech Recognition") }
        guard let r = SFSpeechRecognizer(locale: wanted), r.isAvailable else { fail("macOS speech recognition is not available for \(localeId)") }
        return r
    }

    static func newRequest(_ r: SFSpeechRecognizer) -> SFSpeechAudioBufferRecognitionRequest {
        let q = SFSpeechAudioBufferRecognitionRequest()
        q.shouldReportPartialResults = true
        q.requiresOnDeviceRecognition = r.supportsOnDeviceRecognition
        q.addsPunctuation = true
        q.contextualStrings = terms
        return q
    }

    /// SFSpeechRecognizer has no sentence finalization for a continuous stream, so a phrase is closed when its text has been stable
    /// for ~1 s (speaker paused) or the request is getting long; then a fresh request starts.
    static func stream() {
        let r = recognizer()
        let q = DispatchQueue(label: "asr.legacy")
        var req = newRequest(r), task: SFSpeechRecognitionTask?, gen = 0
        var text = "", changed = Date(), fed = 0.0, reqStart = 0.0
        func start() {
            gen += 1; let g = gen
            req = newRequest(r); reqStart = fed; text = ""; changed = Date()
            task = r.recognitionTask(with: req) { res, _ in
                q.async {
                    guard g == gen, let res = res else { return }
                    let s = res.bestTranscription.formattedString
                    if s != text { text = s; changed = Date(); out(["t": "partial", "text": s]) }
                }
            }
        }
        func close() {
            let s = text.trimmingCharacters(in: .whitespaces)
            if !s.isEmpty { out(["t": "final", "text": s, "t0": reqStart, "t1": fed]) }
            req.endAudio(); task?.cancel(); start()
        }
        q.sync { start() }
        let timer = DispatchSource.makeTimerSource(queue: q)
        timer.schedule(deadline: .now() + 0.3, repeating: 0.3)
        timer.setEventHandler {
            if !text.isEmpty && (Date().timeIntervalSince(changed) >= 1.0 || fed - reqStart >= 50) { close() }
        }
        timer.resume()
        out(["t": "ready", "engine": "sfspeech", "locale": localeId])
        readStdin { data in
            guard let b = pcm(data) else { return }
            q.sync { req.append(b); fed += Double(b.frameLength) / SR }
        }
        q.sync { timer.cancel(); close(); task?.cancel() }
        out(["t": "done"])
    }

    static func file(_ path: String) {
        let r = recognizer()
        let req = SFSpeechURLRecognitionRequest(url: URL(fileURLWithPath: path))
        req.shouldReportPartialResults = false
        req.requiresOnDeviceRecognition = r.supportsOnDeviceRecognition
        req.addsPunctuation = true
        req.contextualStrings = terms
        let sem = DispatchSemaphore(value: 0)
        out(["t": "ready", "engine": "sfspeech", "locale": localeId])
        r.recognitionTask(with: req) { res, err in
            if let err = err { fail("speech recognition: \(err.localizedDescription)") }
            guard let res = res, res.isFinal else { return }
            // group word segments into phrases at pauses >= 0.8 s or sentence punctuation
            var words: [String] = [], t0 = 0.0, t1 = 0.0
            func flush() { if !words.isEmpty { out(["t": "final", "text": words.joined(separator: " "), "t0": t0, "t1": t1]) }; words = [] }
            for s in res.bestTranscription.segments {
                if !words.isEmpty && s.timestamp - t1 >= 0.8 { flush() }
                if words.isEmpty { t0 = s.timestamp }
                words.append(s.substring); t1 = s.timestamp + s.duration
                if let c = s.substring.last, ".?!。？！".contains(c) { flush() }
            }
            flush(); sem.signal()
        }
        sem.wait()
        out(["t": "done"])
    }
}

// ---------------------------------------------------------------- main
let done = DispatchSemaphore(value: 0)
Task.detached {
    switch mode {
    case "check":
        if #available(macOS 26.0, *), let c = await Modern.check() { out(c) }
        else if let r = SFSpeechRecognizer(locale: wanted), r.isAvailable {
            out(["engine": "sfspeech", "locale": localeId, "available": true, "onDevice": r.supportsOnDeviceRecognition])
        } else { out(["available": false, "locale": localeId]) }
    case "stream":
        if #available(macOS 26.0, *), await Modern.stream() {} else { Legacy.stream() }
    default:
        if #available(macOS 26.0, *), await Modern.file(filePath) {} else { Legacy.file(filePath) }
    }
    done.signal()
}
done.wait()
exit(0)
