"""capture (Windows): port of src/capture.swift, same command line and output.
  capture --list-windows [--thumbs]           -> JSON list of on-screen windows (id = HWND)
  capture [--app <exe>|--all]                 -> stream audio only
  capture --front <id>                        -> bring that window to the front, then exit
  capture --window <id> [--record out.mp4] [--mic]
        -> stream audio (+ record the window's video, system audio and, with --mic, the microphone into out.mp4)
Raw PCM (s16le, 16 kHz, mono) goes to stdout for speech recognition: system audio (WASAPI loopback of the default output),
mixed with the default microphone when --mic. out.mp4 has H.264 video of the window (Windows.Graphics.Capture, so covered and
GPU-drawn windows work), audio track 0 = system audio (AAC 48 kHz stereo), track 1 = microphone (AAC mono, --mic only): the
same layout as the macOS Recorder, which post.py relies on.
Stopping: Windows can't signal a child like SIGINT does, so a "stop" line on stdin, stdin closing (when it is a pipe), Ctrl+C or
Ctrl+Break finalize the recording and exit 0. Status lines go to stderr prefixed "capture: " (the backend shows them)."""
import base64, ctypes, io, json, os, signal, sys, threading, time
from concurrent.futures import ThreadPoolExecutor, wait
from ctypes import wintypes as W
from fractions import Fraction

import numpy as np
import _winutil as U
from _winutil import user32, gdi32, dwmapi, _sig

SR, FPS, LAG = 48000, 30, 0.2      # LAG: audio is written this far behind real time, so a late device packet is never replaced by silence
stop = threading.Event()


def log(msg):
    try: sys.stderr.write(f"capture: {msg}\n"); sys.stderr.flush()
    except (OSError, ValueError): pass


WNDENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
_sig(user32.EnumWindows, W.BOOL, WNDENUMPROC, W.LPARAM)
_sig(user32.IsWindow, W.BOOL, W.HWND)
_sig(user32.IsWindowVisible, W.BOOL, W.HWND)
_sig(user32.IsIconic, W.BOOL, W.HWND)
_sig(user32.IsHungAppWindow, W.BOOL, W.HWND)
_sig(user32.InternalGetWindowText, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
_sig(user32.GetClassNameW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
_sig(user32.GetWindowRect, W.BOOL, W.HWND, ctypes.POINTER(W.RECT))
_sig(user32.ShowWindow, W.BOOL, W.HWND, ctypes.c_int)
_sig(user32.BringWindowToTop, W.BOOL, W.HWND)
_sig(user32.AttachThreadInput, W.BOOL, W.DWORD, W.DWORD, W.BOOL)
_sig(user32.keybd_event, None, W.BYTE, W.BYTE, W.DWORD, ctypes.c_size_t)
_sig(user32.PrintWindow, W.BOOL, W.HWND, W.HDC, W.UINT)
_sig(user32.GetDC, W.HDC, W.HWND)
_sig(user32.ReleaseDC, ctypes.c_int, W.HWND, W.HDC)
_sig(gdi32.CreateCompatibleDC, W.HDC, W.HDC)
_sig(gdi32.CreateDIBSection, W.HBITMAP, W.HDC, ctypes.c_void_p, W.UINT, ctypes.POINTER(ctypes.c_void_p), W.HANDLE, W.DWORD)
_sig(gdi32.SelectObject, W.HGDIOBJ, W.HDC, W.HGDIOBJ)
_sig(gdi32.DeleteObject, W.BOOL, W.HGDIOBJ)
_sig(gdi32.DeleteDC, W.BOOL, W.HDC)
_sig(dwmapi.DwmGetWindowAttribute, ctypes.HRESULT, W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD)
_sig(U.kernel32.GetCurrentThreadId, W.DWORD)
_sig(U.kernel32.GetFileType, W.DWORD, W.HANDLE)
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def title_of(h):
    buf = ctypes.create_unicode_buffer(512)
    user32.InternalGetWindowText(h, buf, 512)       # not GetWindowText: that sends WM_GETTEXT and blocks on a hung window
    return buf.value


def frame_rect(h):
    """The window's visible bounds in physical pixels (GetWindowRect also counts the invisible resize borders)."""
    r = W.RECT()
    if dwmapi.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:     # DWMWA_EXTENDED_FRAME_BOUNDS
        user32.GetWindowRect(h, ctypes.byref(r))
    return r


def cloaked(h):
    v = W.DWORD()     # DWMWA_CLOAKED: UWP windows on other virtual desktops and suspended Store apps are "visible" but cloaked
    return dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(v), 4) == 0 and v.value != 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD), ("biBitCount", W.WORD),
                ("biCompression", W.DWORD), ("biSizeImage", W.DWORD), ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG),
                ("biClrUsed", W.DWORD), ("biClrImportant", W.DWORD)]


def grab(h):
    """BGRA pixels (H x W x 4) of the window's visible area via PrintWindow(PW_RENDERFULLCONTENT): works for covered windows and
    for GPU-drawn ones (browsers, Electron), unlike a screen grab. None if the window can't be drawn."""
    wr, fr = W.RECT(), frame_rect(h)
    user32.GetWindowRect(h, ctypes.byref(wr))
    w, ht = wr.right - wr.left, wr.bottom - wr.top
    if w <= 0 or ht <= 0: return None
    bmi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-ht, biPlanes=1, biBitCount=32)   # top-down BI_RGB
    screen = user32.GetDC(None); dc = gdi32.CreateCompatibleDC(screen)
    bits = ctypes.c_void_p()
    bmp = gdi32.CreateDIBSection(dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    try:
        if not bmp: return None
        old = gdi32.SelectObject(dc, bmp)
        ok = user32.PrintWindow(h, dc, 2)            # PW_RENDERFULLCONTENT (Windows 8.1+)
        px = np.frombuffer(ctypes.string_at(bits, w * ht * 4), np.uint8).reshape(ht, w, 4) if ok else None
        gdi32.SelectObject(dc, old)
    finally:
        if bmp: gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(dc); user32.ReleaseDC(None, screen)
    if px is None: return None
    x0, y0 = max(0, fr.left - wr.left), max(0, fr.top - wr.top)
    x1, y1 = min(w, x0 + fr.right - fr.left), min(ht, y0 + fr.bottom - fr.top)
    return np.ascontiguousarray(px[y0:y1, x0:x1]) if x1 > x0 and y1 > y0 else px


def thumb(h):
    from PIL import Image
    if user32.IsHungAppWindow(h): return None        # PrintWindow would wait on a frozen app
    px = grab(h)
    if px is None: return None
    ht, w = px.shape[:2]
    img = Image.frombuffer("RGB", (w, ht), px.tobytes(), "raw", "BGRX", 0, 1)
    tw = 520; th = max(60, round(tw * ht / w))
    img = img.resize((tw, th), Image.BILINEAR, reducing_gap=2.0)
    b = io.BytesIO(); img.save(b, "JPEG", quality=60)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def list_windows(thumbs):
    mine, rows, hwnds = U.own_pids(), [], []
    def cb(h, _):
        if not user32.IsWindowVisible(h) or user32.IsIconic(h) or cloaked(h): return True
        if user32.GetWindowLongPtrW(h, U.GWL_EXSTYLE) & U.WS_EX_TOOLWINDOW: return True
        cls = ctypes.create_unicode_buffer(256); user32.GetClassNameW(h, cls, 256)
        title = title_of(h)
        if cls.value in SHELL_CLASSES or not title: return True
        r = frame_rect(h); w, ht = r.right - r.left, r.bottom - r.top
        if w < 200 or ht < 150: return True
        pid = U.window_app_pid(h)
        if pid in mine: return True
        a = U.app_info(pid)
        if not a["path"] or a["bundle"] == "clarie.exe": return True
        rows.append({"id": h, "app": a["name"], "bundle": a["bundle"], "title": title, "w": w, "h": ht}); hwnds.append(h)
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)            # front to back
    if thumbs and hwnds:
        pool = ThreadPoolExecutor(max_workers=8)
        futs = [pool.submit(thumb, h) for h in hwnds]
        wait(futs, timeout=8)                         # a window that won't draw in time just has no picture
        for row, f in zip(rows, futs):
            if f.done() and not f.exception() and f.result(): row["thumb"] = f.result()
    sys.stdout.write(json.dumps(rows)); sys.stdout.flush()
    os._exit(0)                                       # don't wait for a PrintWindow stuck on a busy app


def front(h):
    """Restore and focus the window. Windows only lets the foreground app hand out the focus: attach to its input queue and, if
    that isn't enough, tap Alt (the system then treats us as having had the last input) and try again."""
    if not user32.IsWindow(h): log(f"window {h} not found"); return
    if user32.IsIconic(h): user32.ShowWindow(h, 9)                 # SW_RESTORE
    fg = user32.GetForegroundWindow()
    me, other = U.kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(other and other != me and user32.AttachThreadInput(me, other, True))
    try:
        user32.BringWindowToTop(h); user32.SetForegroundWindow(h)
        if user32.GetForegroundWindow() != h:
            user32.keybd_event(0x12, 0, 0, 0); user32.keybd_event(0x12, 0, 2, 0)     # VK_MENU down / KEYEVENTF_KEYUP
            user32.SetForegroundWindow(h); user32.BringWindowToTop(h)
    finally:
        if attached: user32.AttachThreadInput(me, other, False)


# ---------------------------------------------------------------- audio
class Track:
    """One audio source, kept in step with the wall clock from t0: when the device delivers nothing (no output device, the mic
    failed, a device switch) the gap is filled with silence, so the tracks and the video stay aligned."""

    def __init__(self, ch):
        self.ch, self.q, self.n, self.lock = ch, [], 0, threading.Lock()
        self.written, self.rest = 0, np.zeros(0, np.float32)

    def push(self, d):
        with self.lock: self.q.append(d); self.n += len(d)

    def take(self, elapsed):
        want = int((elapsed - LAG) * SR)
        with self.lock: q, n, self.q, self.n = self.q, self.n, [], 0
        d = np.concatenate(q) if q else np.zeros((0, self.ch), np.float32)
        if self.written + n < want:
            d = np.concatenate([np.zeros((want - self.written - n, self.ch), np.float32), d])
        elif self.written + n > want + SR // 2:          # the device ran ahead of the clock: drop the oldest audio
            d = d[self.written + n - want - SR // 4:]
        self.written += len(d)
        return d

    def mono16k(self, d):
        """48 kHz -> 16 kHz mono by averaging each 3 samples (the same box filter the macOS helper uses)."""
        b = np.concatenate([self.rest, d.mean(axis=1, dtype=np.float32)]) if len(d) else self.rest
        k = len(b) // 3 * 3
        self.rest = b[k:]
        return b[:k].reshape(-1, 3).mean(axis=1)


def read_device(track, loopback):
    """Feed a Track from the default output (loopback) or the default microphone; follows the default device when it changes."""
    import warnings
    warnings.simplefilter("ignore")          # soundcard warns on every data discontinuity; nothing to do about it
    name, said = ("system audio" if loopback else "microphone"), None
    try: import soundcard as sc
    except Exception as e:
        log(f"{name} unavailable: {e}"); return
    while not stop.is_set():
        try:
            dev = sc.get_microphone(sc.default_speaker().id, include_loopback=True) if loopback else sc.default_microphone()
            # a 200 ms WASAPI buffer: the encoder holding the GIL for a few frames must not drop audio
            with dev.recorder(samplerate=SR, channels=track.ch, blocksize=SR // 5) as r:
                if said: log(f"{name}: {dev.name}"); said = None
                checked = time.monotonic()
                while not stop.is_set():
                    d = r.record(numframes=None)
                    if len(d): track.push(np.ascontiguousarray(d, np.float32))
                    if time.monotonic() - checked > 3:
                        checked = time.monotonic()
                        now = sc.default_speaker().id if loopback else sc.default_microphone().id
                        if now != dev.id: break
        except Exception as e:
            msg = f"{name} unavailable: {e}"
            if msg != said: log(msg); said = msg
            stop.wait(2)


# ---------------------------------------------------------------- video
class Source:
    """The window's latest picture. Windows.Graphics.Capture (the windows-capture package) only delivers a frame when the window
    changes; PrintWindow polling is the fallback where it can't start (old Windows 10, some remote sessions)."""

    def __init__(self, h):
        self.h, self.frame, self.seq, self.closed, self.last = h, None, 0, False, 0.0
        self.keep = None       # the running capture and its control, kept alive

    def put(self, px):
        self.frame, self.seq = px, self.seq + 1

    def start(self, timeout=3.0):
        try:
            if self.start_wgc(timeout): return "Windows.Graphics.Capture"
        except Exception as e:
            log(f"graphics capture unavailable ({e}), using PrintWindow")
        px = grab(self.h)
        if px is None: return None
        self.put(px)
        threading.Thread(target=self.poll, daemon=True).start()
        return "PrintWindow"

    def start_wgc(self, timeout):
        import importlib.util, types
        if importlib.util.find_spec("cv2") is None:     # windows-capture imports OpenCV only to save screenshots; we install it without
            sys.modules["cv2"] = types.ModuleType("cv2")
        from windows_capture import WindowsCapture
        def on_frame_arrived(frame, control):
            if stop.is_set(): control.stop(); return
            now = time.monotonic()
            if now - self.last < 1 / FPS - 0.004: return            # the encoder takes at most FPS frames a second
            self.last = now
            self.put(np.array(frame.frame_buffer, np.uint8))     # copy: the buffer belongs to the capture
        def on_closed():
            self.closed = True
        err = None
        for opts in ({"draw_border": False}, {}):    # hiding the yellow border needs Windows 11; Windows 10 refuses the option
            try:
                cap = WindowsCapture(cursor_capture=True, window_hwnd=self.h, **opts)
                cap.frame_handler, cap.closed_handler = on_frame_arrived, on_closed
                ctl = cap.start_free_threaded()
            except Exception as e:
                err = e; continue
            end = time.monotonic() + timeout
            while time.monotonic() < end and not self.seq and not ctl.is_finished(): time.sleep(0.05)
            if self.seq or not ctl.is_finished():
                self.keep = (cap, ctl)
                return True      # running (a minimized window sends its first frame when it is restored)
            try: ctl.wait()
            except Exception as e: err = e
        raise RuntimeError(str(err or "capture ended at once"))

    def poll(self):
        while not stop.is_set():
            t = time.monotonic()
            if not user32.IsWindow(self.h): self.closed = True; return
            if not user32.IsIconic(self.h):
                px = grab(self.h)
                if px is not None: self.put(px)
            stop.wait(max(0.0, 1 / 15 - (time.monotonic() - t)))


class Recorder:
    """out.mp4 written live with PyAV: H.264 + AAC system audio (+ AAC microphone). Frames are stamped with their wall-clock time
    since t0 in 1/FPS units, so a static window costs nothing and a slow encoder drops frames instead of drifting."""

    def __init__(self, path, w, h, mic):
        import av
        self.av, self.w, self.h = av, w, h
        if os.path.exists(path): os.remove(path)
        self.c = av.open(path, "w", format="mp4")
        self.v = self.c.add_stream("libx264", rate=FPS)
        self.v.width, self.v.height, self.v.pix_fmt = w, h, "yuv420p"
        # no B-frames: with frames only when the window changes, B-frame reordering breaks the mp4's timestamps and duration
        self.v.options = {"preset": "veryfast", "crf": "23", "maxrate": "6M", "bufsize": "12M", "bf": "0"}
        self.a = self.add_audio("stereo", 128000)
        self.m = self.add_audio("mono", 96000) if mic else None
        self.lock, self.vpts, self.last = threading.Lock(), -1, None
        self.apts = {}

    def add_audio(self, layout, rate):
        s = self.c.add_stream("aac", rate=SR, layout=layout)
        s.bit_rate = rate
        return s

    def mux(self, packets):
        with self.lock: self.c.mux(packets)

    def video(self, px, t):
        pts = int(t * FPS + 0.5)
        if pts <= self.vpts: return
        self.vpts, self.last = pts, px
        av = self.av
        fh, fw = px.shape[:2]
        f = av.VideoFrame.from_ndarray(px, format="bgra")
        k = min(self.w / fw, self.h / fh)
        if abs(fw * k - self.w) > 2 or abs(fh * k - self.h) > 2:     # the window was resized: fit it in the first size, black bars
            sw, sh = max(2, int(fw * k)), max(2, int(fh * k))
            canvas = np.zeros((self.h, self.w, 4), np.uint8)
            x, y = (self.w - sw) // 2, (self.h - sh) // 2
            canvas[y:y + sh, x:x + sw] = f.reformat(width=sw, height=sh, format="bgra").to_ndarray()
            f = av.VideoFrame.from_ndarray(canvas, format="bgra")
        f = f.reformat(width=self.w, height=self.h, format="yuv420p")
        f.pts, f.time_base = pts, Fraction(1, FPS)
        self.mux(self.v.encode(f))

    def audio(self, s, d):
        if s is None or not len(d): return
        f = self.av.AudioFrame.from_ndarray(np.ascontiguousarray(d.T), format="fltp", layout="stereo" if d.shape[1] == 2 else "mono")
        f.sample_rate, f.pts, f.time_base = SR, self.apts.get(id(s), 0), Fraction(1, SR)
        self.apts[id(s)] = f.pts + len(d)
        self.mux(s.encode(f))

    def close(self, t):
        if self.last is not None: self.video(self.last, max(t, (self.vpts + 1) / FPS))   # hold the last picture to the end
        for s in (self.v, self.a, self.m):
            if s is not None: self.mux(s.encode(None))
        self.c.close()


def out_size(w, h):
    k = min(1.0, 1920 / w, 1080 / h)
    return max(2, int(w * k) // 2 * 2), max(2, int(h * k) // 2 * 2)


# ---------------------------------------------------------------- run
def watch_stdin():
    """A "stop" line, or the pipe closing (the backend went away), stops the capture. A console or NUL stdin (run by hand) gives
    EOF without meaning it: there Ctrl+C stops."""
    if sys.stdin is None: return
    try:
        import msvcrt
        pipe = U.kernel32.GetFileType(msvcrt.get_osfhandle(sys.stdin.fileno())) == 3     # FILE_TYPE_PIPE
    except (OSError, ValueError): pipe = False
    try:
        for line in sys.stdin.buffer:
            if line.strip().lower() == b"stop": stop.set(); return
    except (OSError, ValueError): pass
    if pipe: stop.set()


def record(h, path, mic, app):
    out = sys.stdout.buffer
    sysT, micT = Track(2), (Track(1) if mic else None)
    if mic: log("microphone ON")
    rec = src = None
    if h:
        if not user32.IsWindow(h): log(f"window {h} not found"); return 2
        if path:
            src = Source(h)
            how = src.start()
            if not how: log(f"failed: window {h} can't be captured"); return 2
            px = src.frame if src.frame is not None else grab(h)
            if px is None: r = frame_rect(h); sw, sh = r.right - r.left, r.bottom - r.top
            else: sh, sw = px.shape[:2]
            w, ht = out_size(sw, sh)
            try: rec = Recorder(path, w, ht, mic)
            except Exception as e: log(f"failed: can't write {path}: {e}"); return 2
            log(f"recording {w}x{ht} -> {path}")
            log(f"video via {how}")
        a = U.app_info(U.window_app_pid(h))
        log(f"window {a['name'] or '?'} - {title_of(h)}")
    else:
        log(f"{app} audio can't be captured on its own on Windows, capturing ALL system audio" if app else "capturing ALL system audio")
    t0 = time.monotonic()
    threading.Thread(target=read_device, args=(sysT, True), daemon=True).start()
    if mic: threading.Thread(target=read_device, args=(micT, False), daemon=True).start()
    def encode(stream, d):
        try: rec.audio(stream, d)
        except Exception as e: log(f"audio dropped: {e}")

    def mixer():
        ps, pm = np.zeros(0, np.float32), np.zeros(0, np.float32)
        while not stop.wait(0.1):
            el = time.monotonic() - t0
            d = sysT.take(el)
            if rec: encode(rec.a, d)
            ps = np.concatenate([ps, sysT.mono16k(d)])
            if micT:
                m = micT.take(el)
                if rec: encode(rec.m, m)
                pm = np.concatenate([pm, micT.mono16k(m)])
                n = min(len(ps), len(pm)); x = ps[:n] + pm[:n]; ps, pm = ps[n:], pm[n:]
            else: x, ps = ps, ps[:0]
            try:
                if len(x): out.write((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()); out.flush()
            except (OSError, ValueError): stop.set()          # nobody reads the audio any more: the backend is gone

    def video():
        seen = -1
        while not stop.is_set():
            t = time.monotonic() - t0
            if src.seq != seen and src.frame is not None:
                seen = src.seq
                try: rec.video(src.frame, t)
                except Exception as e: log(f"video frame dropped: {e}")
            stop.wait(max(0.0, (int(t * FPS) + 1) / FPS - (time.monotonic() - t0)))

    threads = [threading.Thread(target=mixer, daemon=True)]
    if rec: threads.append(threading.Thread(target=video, daemon=True))
    for t in threads: t.start()
    log("started")
    while not stop.wait(0.25):
        if h and (not user32.IsWindow(h) or (src and src.closed)):
            log("window closed"); stop.set()
    threading.Timer(25, lambda: os._exit(1)).start()     # never hang the backend if finishing gets stuck
    for t in threads: t.join(timeout=10)
    if rec:
        try: rec.close(time.monotonic() - t0)
        except Exception as e: log(f"finishing the recording failed: {e}")
    log("stopped")
    return 0


def main():
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError): pass
    U.dpi_aware()
    args, opt = sys.argv[1:], {}
    while args:
        a = args.pop(0)
        if a in ("--all", "--mic", "--thumbs", "--list-windows"): opt[a] = True
        elif a in ("--app", "--window", "--front", "--record") and args: opt[a] = args.pop(0)
    num = lambda k: int(opt[k]) if str(opt.get(k, "")).isdigit() else 0
    if "--front" in opt: front(num("--front")); return 0
    if "--list-windows" in opt:
        import faulthandler      # never leave the window picker waiting: after 20 s print where it is stuck and give up
        faulthandler.dump_traceback_later(20, exit=True)
        list_windows("--thumbs" in opt)                                  # exits
    for sig in ("SIGINT", "SIGBREAK", "SIGTERM"):
        if hasattr(signal, sig): signal.signal(getattr(signal, sig), lambda *_: stop.set())
    threading.Thread(target=watch_stdin, daemon=True).start()
    h = num("--window")
    try: code = record(h, opt.get("--record") if h else None, "--mic" in opt, None if "--all" in opt else opt.get("--app"))
    except Exception as e:
        log(f"failed: {e}"); code = 2
    sys.stderr.flush()
    os._exit(code)            # the capture and audio threads are native: don't wait for them


if __name__ == "__main__":
    main()
