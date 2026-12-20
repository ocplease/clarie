// capture.swift - ScreenCaptureKit helper.
//   capture --list-windows                      -> JSON list of on-screen windows
//   capture [--app <bundleId>|--all]            -> stream audio only
//   capture --front <id>                        -> bring that window (and its app) to the front, then exit
//   capture --window <id> [--record out.mp4]    -> stream audio of that window's app (+ record the window's video+audio)
// Raw PCM (s16le, 16 kHz, mono) goes to stdout for speech recognition. SIGINT/SIGTERM finalize the recording.
import Foundation
import ScreenCaptureKit
import CoreMedia
import AVFoundation
import AppKit
import ImageIO
import UniformTypeIdentifiers

setvbuf(stderr, nil, _IONBF, 0)
_ = NSApplication.shared      // initializes CoreGraphics (needed for window screenshots)
var targetBundle = "us.zoom.xos", allAudio = false, listWindows = false
var windowID: UInt32 = 0
var recordPath: String? = nil
var useMic = false, wantThumbs = false
var frontID: UInt32 = 0
var args = Array(CommandLine.arguments.dropFirst())
while let a = args.first {
    args.removeFirst()
    if a == "--all" { allAudio = true }
    else if a == "--mic" { useMic = true }
    else if a == "--thumbs" { wantThumbs = true }
    else if a == "--list-windows" { listWindows = true }
    else if a == "--app", let v = args.first { targetBundle = v; args.removeFirst() }
    else if a == "--window", let v = args.first { windowID = UInt32(v) ?? 0; args.removeFirst() }
    else if a == "--front", let v = args.first { frontID = UInt32(v) ?? 0; args.removeFirst() }
    else if a == "--record", let v = args.first { recordPath = v; args.removeFirst() }
}

final class Recorder {
    let writer: AVAssetWriter, vin: AVAssetWriterInput, ain: AVAssetWriterInput
    var min: AVAssetWriterInput?
    var started = false
    init(path: String, w: Int, h: Int, mic: Bool) throws {
        try? FileManager.default.removeItem(atPath: path)
        writer = try AVAssetWriter(outputURL: URL(fileURLWithPath: path), fileType: .mp4)
        vin = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: w, AVVideoHeightKey: h,
            AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 4_000_000, AVVideoExpectedSourceFrameRateKey: 30]])
        vin.expectsMediaDataInRealTime = true
        ain = AVAssetWriterInput(mediaType: .audio, outputSettings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48000, AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: 128000])
        ain.expectsMediaDataInRealTime = true
        writer.add(vin); writer.add(ain)
        if mic {
            let m = AVAssetWriterInput(mediaType: .audio, outputSettings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48000, AVNumberOfChannelsKey: 1, AVEncoderBitRateKey: 96000])
            m.expectsMediaDataInRealTime = true; writer.add(m); min = m
        }
        writer.startWriting()
    }
    func append(_ sb: CMSampleBuffer, video: Bool, mic: Bool = false) {
        if !started { writer.startSession(atSourceTime: sb.presentationTimeStamp); started = true }
        guard let inp = mic ? min : (video ? vin : ain) else { return }
        if inp.isReadyForMoreMediaData && writer.status == .writing { inp.append(sb) }
    }
    func finish() {
        guard started else { return }
        vin.markAsFinished(); ain.markAsFinished(); min?.markAsFinished()
        let sem = DispatchSemaphore(value: 0)
        writer.finishWriting { sem.signal() }
        _ = sem.wait(timeout: .now() + 20)
    }
}
var recorder: Recorder?

final class Tap: NSObject, SCStreamOutput, SCStreamDelegate {
    let out = FileHandle.standardOutput
    func stream(_ s: SCStream, didStopWithError error: Error) {
        fputs("capture: stream stopped: \(error.localizedDescription)\n", stderr)
        recorder?.finish(); exit(3)
    }
    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard sb.isValid else { return }
        if type == .screen {
            guard let r = recorder, let arr = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
                  let st = arr.first?[.status] as? Int, st == SCFrameStatus.complete.rawValue else { return }
            r.append(sb, video: true); return
        }
        guard (type == .audio || type == .microphone), sb.numSamples > 0 else { return }
        let isMic = (type == .microphone)
        recorder?.append(sb, video: false, mic: isMic)
        let f = toMono16k(sb)
        if f.isEmpty { return }
        if !useMic { emit(f); return }
        lock.lock(); if isMic { micQ += f } else { sysQ += f }; lock.unlock()
    }
    var sysQ = [Float](), micQ = [Float]()
    let lock = NSLock()
    func startMixer() {
        let t = DispatchSource.makeTimerSource(queue: DispatchQueue(label: "mix"))
        t.schedule(deadline: .now() + 0.1, repeating: 0.1)
        t.setEventHandler { [self] in
            lock.lock()
            let n = max(sysQ.count, micQ.count)
            if n == 0 { lock.unlock(); return }
            var mixed = [Float](repeating: 0, count: n)
            for i in 0..<sysQ.count { mixed[i] += sysQ[i] }
            for i in 0..<micQ.count { mixed[i] += micQ[i] }
            sysQ.removeAll(keepingCapacity: true); micQ.removeAll(keepingCapacity: true)
            lock.unlock()
            emit(mixed)
        }
        t.resume(); mixTimer = t
    }
    var mixTimer: DispatchSourceTimer?
    func emit(_ f: [Float]) {
        let pcm = f.map { Int16(max(-1, min(1, $0)) * 32767) }
        pcm.withUnsafeBytes { out.write(Data($0)) }
    }
    func toMono16k(_ sb: CMSampleBuffer) -> [Float] {
        guard let fd = sb.formatDescription, let p = CMAudioFormatDescriptionGetStreamBasicDescription(fd) else { return [] }
        let asbd = p.pointee
        let isFloat = (asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0
        let chans = max(1, Int(asbd.mChannelsPerFrame))
        let nonInter = (asbd.mFormatFlags & kAudioFormatFlagIsNonInterleaved) != 0
        let ratio = max(1, Int((asbd.mSampleRate / 16000).rounded()))
        var mono = [Float]()
        do {
            try sb.withAudioBufferList { abl, _ in
                let bufs = Array(abl)
                func sample(_ b: AudioBuffer, _ i: Int) -> Float {
                    guard let d = b.mData else { return 0 }
                    if isFloat { return d.assumingMemoryBound(to: Float.self)[i] }
                    return Float(d.assumingMemoryBound(to: Int16.self)[i]) / 32768.0
                }
                let bytes = isFloat ? 4 : 2
                if nonInter {
                    let n = Int(bufs[0].mDataByteSize) / bytes
                    for i in 0..<n { var acc: Float = 0; for b in bufs { acc += sample(b, i) }; mono.append(acc / Float(bufs.count)) }
                } else if let b = bufs.first {
                    let n = Int(b.mDataByteSize) / bytes / chans
                    for i in 0..<n { var acc: Float = 0; for c in 0..<chans { acc += sample(b, i * chans + c) }; mono.append(acc / Float(chans)) }
                }
            }
        } catch { return [] }
        var o = [Float](); o.reserveCapacity(mono.count / ratio + 1)
        var i = 0
        while i + ratio <= mono.count {
            var acc: Float = 0; for k in 0..<ratio { acc += mono[i + k] }
            o.append(acc / Float(ratio)); i += ratio
        }
        return o
    }
}
final class Dummy: NSObject, SCStreamOutput {
    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {}
}
let tap = Tap(), dummy = Dummy()
var keep: SCStream?

func shutdown() {
    Task {
        try? await keep?.stopCapture()
        recorder?.finish()
        fputs("capture: stopped\n", stderr)
        exit(0)
    }
}
signal(SIGINT, SIG_IGN); signal(SIGTERM, SIG_IGN)
let srcInt = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main), srcTerm = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
srcInt.setEventHandler(handler: shutdown); srcTerm.setEventHandler(handler: shutdown)
srcInt.resume(); srcTerm.resume()

/// Activate the window's app; with Accessibility access, also raise that exact window above the app's others.
func bringToFront(_ w: SCWindow) {
    guard let pid = w.owningApplication?.processID, let app = NSRunningApplication(processIdentifier: pid) else { return }
    if app.isHidden { app.unhide() }
    if AXIsProcessTrusted() {
        let ax = AXUIElementCreateApplication(pid)
        var ref: CFTypeRef?
        if AXUIElementCopyAttributeValue(ax, kAXWindowsAttribute as CFString, &ref) == .success, let wins = ref as? [AXUIElement] {
            func title(_ e: AXUIElement) -> String? { var v: CFTypeRef?; AXUIElementCopyAttributeValue(e, kAXTitleAttribute as CFString, &v); return v as? String }
            func frame(_ e: AXUIElement) -> CGRect? {
                var p: CFTypeRef?, s: CFTypeRef?; var pt = CGPoint.zero, sz = CGSize.zero
                guard AXUIElementCopyAttributeValue(e, kAXPositionAttribute as CFString, &p) == .success,
                      AXUIElementCopyAttributeValue(e, kAXSizeAttribute as CFString, &s) == .success else { return nil }
                AXValueGetValue(p as! AXValue, .cgPoint, &pt); AXValueGetValue(s as! AXValue, .cgSize, &sz)
                return CGRect(origin: pt, size: sz)
            }
            let hit = wins.first { frame($0).map { abs($0.minX - w.frame.minX) < 2 && abs($0.minY - w.frame.minY) < 2 && abs($0.width - w.frame.width) < 2 && abs($0.height - w.frame.height) < 2 } ?? false }
                ?? wins.first { (w.title ?? "") != "" && title($0) == w.title }
            if let e = hit {
                AXUIElementSetAttributeValue(e, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
                AXUIElementPerformAction(e, kAXRaiseAction as CFString)
                AXUIElementSetAttributeValue(e, kAXMainAttribute as CFString, kCFBooleanTrue)
            }
        }
    }
    app.activate(options: [])
}

Task {
    do {
        if frontID != 0 {
            let c = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
            if let w = c.windows.first(where: { $0.windowID == frontID }) { await MainActor.run { bringToFront(w) } }
            else { fputs("capture: window \(frontID) not found\n", stderr) }
            exit(0)
        }
        if listWindows {
            let c = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
            let me = Bundle.main.bundleIdentifier ?? ""
            var rows = [[String: Any]]()
            var wins = [SCWindow]()
            for w in c.windows where w.isOnScreen && w.windowLayer == 0 && w.frame.width >= 200 && w.frame.height >= 150 {
                guard let app = w.owningApplication, app.bundleIdentifier != me, !app.applicationName.isEmpty else { continue }
                rows.append(["id": Int(w.windowID), "app": app.applicationName, "bundle": app.bundleIdentifier, "title": w.title ?? "",
                             "w": Int(w.frame.width), "h": Int(w.frame.height)])
                wins.append(w)
            }
            if wantThumbs {
                var thumbs = [Int: String]()
                await withTaskGroup(of: (Int, String?).self) { g in
                    for w in wins {
                        g.addTask {
                            let cfg = SCStreamConfiguration()
                            let tw = 520.0, th = max(60.0, tw * Double(w.frame.height) / Double(w.frame.width))
                            cfg.width = Int(tw); cfg.height = Int(th); cfg.showsCursor = false
                            guard let img = try? await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: w), configuration: cfg) else { return (Int(w.windowID), nil) }
                            let data = NSMutableData()
                            guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else { return (Int(w.windowID), nil) }
                            CGImageDestinationAddImage(dest, img, [kCGImageDestinationLossyCompressionQuality: 0.6] as CFDictionary)
                            guard CGImageDestinationFinalize(dest) else { return (Int(w.windowID), nil) }
                            return (Int(w.windowID), (data as Data).base64EncodedString())
                        }
                    }
                    for await (id, b64) in g { if let b = b64 { thumbs[id] = b } }
                }
                for i in rows.indices { if let id = rows[i]["id"] as? Int, let t = thumbs[id] { rows[i]["thumb"] = "data:image/jpeg;base64," + t } }
            }
            let d = try JSONSerialization.data(withJSONObject: rows)
            FileHandle.standardOutput.write(d); exit(0)
        }
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        guard let display = content.displays.first else { fputs("capture: no display\n", stderr); exit(2) }
        let cfg = SCStreamConfiguration()
        cfg.capturesAudio = true
        cfg.sampleRate = 48000
        cfg.channelCount = 2
        cfg.excludesCurrentProcessAudio = true
        if useMic { cfg.captureMicrophone = true; fputs("capture: microphone ON\n", stderr) }
        var filter = SCContentFilter(display: display, excludingApplications: [], exceptingWindows: [])
        if windowID != 0 {
            guard let win = content.windows.first(where: { $0.windowID == windowID }) else { fputs("capture: window \(windowID) not found\n", stderr); exit(2) }
            filter = SCContentFilter(desktopIndependentWindow: win)
            let scale = 2.0
            var w = win.frame.width * scale, h = win.frame.height * scale
            let k = min(1.0, 1920 / w, 1080 / h); w *= k; h *= k
            let wi = Int(w) / 2 * 2, hi = Int(h) / 2 * 2
            cfg.width = wi; cfg.height = hi
            cfg.minimumFrameInterval = CMTime(value: 1, timescale: 30)
            cfg.showsCursor = true
            if let rp = recordPath { recorder = try Recorder(path: rp, w: wi, h: hi, mic: useMic); fputs("capture: recording \(wi)x\(hi) -> \(rp)\n", stderr) }
            fputs("capture: window \(win.owningApplication?.applicationName ?? "?") - \(win.title ?? "")\n", stderr)
        } else {
            if !allAudio {
                let apps = content.applications.filter { $0.bundleIdentifier == targetBundle }
                if apps.isEmpty { fputs("capture: \(targetBundle) not running, capturing ALL system audio\n", stderr) }
                else { filter = SCContentFilter(display: display, including: apps, exceptingWindows: []); fputs("capture: capturing audio of \(targetBundle)\n", stderr) }
            } else { fputs("capture: capturing ALL system audio\n", stderr) }
            cfg.width = 16; cfg.height = 16
            cfg.minimumFrameInterval = CMTime(value: 1, timescale: 2)
        }
        let s = SCStream(filter: filter, configuration: cfg, delegate: tap)
        try s.addStreamOutput(tap, type: .audio, sampleHandlerQueue: DispatchQueue(label: "audio"))
        if useMic { try s.addStreamOutput(tap, type: .microphone, sampleHandlerQueue: DispatchQueue(label: "mic")); tap.startMixer() }
        try s.addStreamOutput(windowID != 0 ? tap : dummy, type: .screen, sampleHandlerQueue: DispatchQueue(label: "video"))
        try await s.startCapture()
        keep = s
        fputs("capture: started\n", stderr)
    } catch {
        fputs("capture: failed: \(error.localizedDescription)\n", stderr)
        fputs("capture: grant Screen & System Audio Recording permission in System Settings > Privacy & Security, then restart the app.\n", stderr)
        exit(2)
    }
}
dispatchMain()
