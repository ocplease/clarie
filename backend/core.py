"""Shared helpers for Clarie: paths, LLM access (Clarie cloud by default; your own OpenAI-compatible endpoint or Claude key optional), cloud credits, subtitle writers, events."""
import os, io, re, json, sys, time, threading, contextlib, subprocess, hashlib
import truststore
truststore.inject_into_ssl()
IS_WIN = sys.platform == "win32"
if IS_WIN:
    import msvcrt
    # The app shell starts the backend without a console; any console program it starts (python, ffmpeg, agents' CLIs) would
    # otherwise open a console window of its own. Every Clarie process imports core first, so this covers all of them.
    _popen_init = subprocess.Popen.__init__

    # Children also get no stdin unless they ask for one: the server (and live.py) keep a thread blocked reading their own stdin pipe
    # (see on_ctl), and on Windows a child that inherits that pipe hangs at startup, before any of its code runs, until the read ends.
    def _no_window(self, *a, **kw):
        if not kw.get("creationflags"): kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        if kw.get("stdin") is None and len(a) < 3: kw["stdin"] = subprocess.DEVNULL
        _popen_init(self, *a, **kw)
    subprocess.Popen.__init__ = _no_window
else:
    import fcntl


def _lock_fd(fd):
    """Exclusive lock on an open file, across processes (fcntl on macOS; a 1-byte region lock on Windows, retried until free)."""
    if not IS_WIN: return fcntl.flock(fd, fcntl.LOCK_EX)
    os.lseek(fd, 0, 0)
    while True:
        try: return msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError: time.sleep(0.05)


def _unlock_fd(fd):
    if not IS_WIN: return fcntl.flock(fd, fcntl.LOCK_UN)
    os.lseek(fd, 0, 0)
    try: msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError: pass

def _clean_env():
    """Credentials are often pasted with trailing junk (newline, the '⏺' bullet from a terminal...). Keep only the first whitespace-delimited chunk."""
    for k in ("AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "MP_LLM_API_KEY"):
        v = os.environ.get(k)
        if v:
            parts = v.split()
            os.environ[k] = parts[0] if parts else ""
            if not os.environ[k]: del os.environ[k]


_clean_env()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get("MP_BIN") or os.path.join(ROOT, *(("windows", "helpers") if IS_WIN else ("bin",)))   # a hot-patched backend (updater.py) still uses the bundle's native helpers


def helper(name, *args):
    """Command line of a native helper (capture, overlay, detect, perms, asr): a binary in bin/ on macOS; on Windows a script in
    windows/helpers run by this same Python (the app ships no compiled helpers there)."""
    if IS_WIN: return [sys.executable, os.path.join(BIN, name + ".py"), *args]
    return [os.path.join(BIN, name), *args]


# Process control. On macOS the server pauses / resumes / stops live.py, and live.py stops capture, with SIGUSR1 / SIGUSR2 / SIGINT.
# Windows can't send those to a child, so there the same commands are lines on the child's stdin ("pause", "resume", "stop"), and
# stdin closing (the parent is gone) means stop. Children that are controlled this way are started with stdin=subprocess.PIPE.
STDIN_CTL = subprocess.PIPE if IS_WIN else None


def send_ctl(p, cmd):
    """cmd: "stop", "pause" or "resume"."""
    if not IS_WIN:
        import signal
        return p.send_signal({"stop": signal.SIGINT, "pause": signal.SIGUSR1, "resume": signal.SIGUSR2}[cmd])
    line = cmd + "\n"
    try: p.stdin.write(line if isinstance(p.stdin, io.TextIOBase) else line.encode()); p.stdin.flush()
    except (OSError, ValueError, AttributeError): pass          # it has already exited


def on_ctl(stop, pause=None, resume=None):
    """Call these when the parent sends the command (see send_ctl). stop also runs on SIGINT / SIGTERM (and stdin EOF on Windows)."""
    import signal
    signal.signal(signal.SIGINT, lambda *_: stop()); signal.signal(signal.SIGTERM, lambda *_: stop())
    if not IS_WIN:
        if pause: signal.signal(signal.SIGUSR1, lambda *_: pause())
        if resume: signal.signal(signal.SIGUSR2, lambda *_: resume())
        return
    acts = {"stop": stop, "pause": pause, "resume": resume}

    def read():
        for line in sys.stdin:
            f = acts.get(line.strip())
            if f: f()
        stop()
    threading.Thread(target=read, daemon=True, name="ctl").start()


def open_path(target, reveal=False):
    """Open a file / folder / URL with its default app; reveal=True selects the file in Finder / Explorer instead."""
    if IS_WIN:
        if reveal: return subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
        return os.startfile(target if "://" in target else os.path.normpath(target))
    return subprocess.Popen(["open", "-R", target] if reveal else ["open", target])


if IS_WIN:
    # Pipes and files default to the ANSI code page on Windows; Clarie's events, logs and JSON are UTF-8 everywhere. The shell
    # also sets PYTHONUTF8=1, which covers open() in this process; children inherit it from here either way.
    os.environ.setdefault("PYTHONUTF8", "1")
    for _s in (sys.stdout, sys.stderr):
        try: _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass


DATA = os.path.expanduser(os.environ.get("MP_DATA", "~/MeetingPilot-Data"))
ARCHIVE = os.path.expanduser(os.environ.get("MP_ARCHIVE", "~/project/MeetingMinutes"))
LIVE_MODEL = os.environ.get("MP_LIVE_MODEL", "claude-haiku-5-5")
POST_MODEL = os.environ.get("MP_POST_MODEL", "claude-sonnet-5-5")
# Whisper large-v3-turbo: the MLX build on Apple silicon, the CTranslate2 build (faster-whisper, int8 on the CPU) on Windows
ASR_REPO = os.environ.get("MP_ASR_MODEL", "mobiuslabsgmbh/faster-whisper-large-v3-turbo" if IS_WIN else "mlx-community/whisper-large-v3-turbo")
WHISPER_MIN_RAM = (8 if IS_WIN else 16) * 2 ** 30
# Live subtitles on Windows: SenseVoice-Small (int8 ONNX, about 240 MB, run by sherpa-onnx). Whisper on the CPU is slower than
# speech there; SenseVoice is non-autoregressive and recognizes a line in a few hundred ms, language included (zh/en/ja/ko/yue).
LIVE_ASR_REPO = os.environ.get("MP_LIVE_ASR_MODEL", "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17")
LIVE_ASR_FILES = ("model.int8.onnx", "tokens.txt")
os.makedirs(DATA, exist_ok=True)


# ------------------------------------------------------------------ translation target language (bilingual subtitles)
# code -> (name for the model, native label for the UI, subtitle font that covers the script)
TARGETS = {
    "zh-Hans": ("Simplified Chinese", "简体中文", "Hiragino Sans GB"), "zh-Hant": ("Traditional Chinese", "繁體中文", "PingFang TC"),
    "en": ("English", "English", "Helvetica Neue"), "ja": ("Japanese", "日本語", "Hiragino Sans"), "ko": ("Korean", "한국어", "Apple SD Gothic Neo"),
    "es": ("Spanish", "Español", "Helvetica Neue"), "fr": ("French", "Français", "Helvetica Neue"), "de": ("German", "Deutsch", "Helvetica Neue"),
    "pt": ("Portuguese", "Português", "Helvetica Neue"), "it": ("Italian", "Italiano", "Helvetica Neue"), "ru": ("Russian", "Русский", "Helvetica Neue"),
    "ar": ("Arabic", "العربية", "Geeza Pro"), "hi": ("Hindi", "हिन्दी", "Kohinoor Devanagari"), "th": ("Thai", "ไทย", "Thonburi"),
    "vi": ("Vietnamese", "Tiếng Việt", "Helvetica Neue"), "id": ("Indonesian", "Bahasa Indonesia", "Helvetica Neue"), "tr": ("Turkish", "Türkçe", "Helvetica Neue"),
}


def target_lang():
    t = os.environ.get("MP_TARGET") or settings().get("target_lang", "zh-Hans")   # MP_TARGET: the meeting's own language, set by live.py / post.py
    return t if t in TARGETS else "zh-Hans"


def target_name(code=None): return TARGETS[code or target_lang()][0]


def minutes_code(target):
    """Minutes are written in Chinese ("zh") first; every other language is a translation saved as minutes.<code>.json."""
    return "zh" if target in (None, "zh", "zh-Hans") else target


def ui_lang():
    """The app's interface language (zh/en/ja), reported by the web UI; minutes open in this language by default."""
    l = settings().get("ui_lang", "zh")
    return l if l in ("zh", "en", "ja") else "zh"


MINUTES_LANGS = ["zh"] + [k for k in TARGETS if k != "zh-Hans"]
TRANSLATION_COST = 10


# A meeting's languages use the minutes codes above ("zh" = Simplified Chinese). The meeting is first followed up in its
# original language (orig_lang); every other language is a translation of its subtitles and minutes, added on request.
def tcode(l):
    """minutes code -> TARGETS code (subtitle font, model name)."""
    return "zh-Hans" if l == "zh" else l


def lang_name(l):
    return "Simplified Chinese" if l == "zh" else TARGETS.get(l, (LANG_NAME.get(l, l),))[0]


def free_lang(l, orig=None):
    """The app's own languages (中/EN/日) and the meeting's original language cost nothing extra."""
    return l in ("zh", "en", "ja") or l == orig


def orig_lang(cues, fallback=None):
    """The meeting's main spoken language: the language of most recognized text (whisper/apple codes), as a minutes code."""
    w = {}
    for c in cues or []:
        l = (c.get("lang") or "").split("-")[0]
        if l: w[l] = w.get(l, 0) + len(c.get("orig") or "")
    l = max(w, key=w.get) if w else fallback
    return l if l in MINUTES_LANGS else (fallback if fallback in MINUTES_LANGS else "en")


def charge_translation(sid, lang):
    """10 credits for minutes in an extra language (once per meeting + language). Only when Clarie cloud does the work."""
    if not paid_work(): return None
    return with_login(lambda: _charge("mp_charge_translation", {"p_session": sid, "p_lang": lang}))


def _charge(rpc, body):
    code, r = _http_json(CLOUD["supabase_url"] + "/rest/v1/rpc/" + rpc, body, _cloud_headers(), timeout=30)
    if code == 200: return r
    msg = (r or {}).get("message") or (r or {}).get("error") or str(r)
    if "INSUFFICIENT_CREDITS" in msg: raise CreditError(msg)
    raise RuntimeError(f"credit check failed ({code}): {msg}")


def cloud_credits():
    if not (auth() or {}).get("access_token"): return None
    r = _http_get(CLOUD["supabase_url"] + "/rest/v1/mp_profiles?select=credits", _cloud_headers())
    return r[0].get("credits") if isinstance(r, list) and r else None


# ------------------------------------------------------------------ speech recognition engine
_whisper_ok = None


def whisper_ok():
    """Whisper (MLX) needs Apple Silicon and enough memory to run large-v3-turbo next to Zoom/Teams."""
    global _whisper_ok
    if _whisper_ok is None:
        import platform, importlib.util
        if IS_WIN:
            _whisper_ok = _ram() >= WHISPER_MIN_RAM and importlib.util.find_spec("faster_whisper") is not None
        else:
            _whisper_ok = platform.machine() == "arm64" and _ram() >= WHISPER_MIN_RAM and importlib.util.find_spec("mlx_whisper") is not None
    return _whisper_ok


def _ram():
    """Physical memory in bytes (0 if unknown)."""
    try:
        if not IS_WIN: return int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], text=True).strip())
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                       [(n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                                          "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
        m = MEMORYSTATUSEX(); m.dwLength = ctypes.sizeof(m)
        return m.ullTotalPhys if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else 0
    except Exception: return 0


APP_SUPPORT = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local"), "Clarie") if IS_WIN \
    else os.path.expanduser("~/Library/Application Support/Clarie")
MODEL_ROOT = os.path.expanduser(os.environ.get("MP_MODEL_DIR") or (os.path.join(APP_SUPPORT, "models") if IS_WIN
                                                                   else "~/Library/Application Support/MeetingPilot/models"))


def whisper_wanted():
    """This Mac should use local Whisper (so the model is worth downloading)."""
    return os.environ.get("MP_ASR", "auto") != "apple" and whisper_ok()


def asr_model_dir(): return os.path.join(MODEL_ROOT, ASR_REPO.replace("/", "--"))


def asr_model_path():
    """Folder of a complete, verified Whisper model, or None while it is missing or still downloading (backend/model.py fetches it)."""
    if os.path.isdir(ASR_REPO): return ASR_REPO                      # MP_ASR_MODEL may point at a local folder
    d = asr_model_dir()
    if os.path.exists(os.path.join(d, ".complete")): return d
    # reuse a complete copy already in the Hugging Face cache (dev machines, earlier versions downloaded it there);
    # the hub only links a snapshot file once its blob is fully downloaded, so a present weights file is a whole one
    import glob
    # (on Windows also the copy faster-whisper fetched itself into MODEL_ROOT when a meeting was processed before the download finished)
    cached = f"models--{ASR_REPO.replace('/', '--')}/snapshots/*"
    for s in sorted(glob.glob(os.path.expanduser("~/.cache/huggingface/hub/" + cached)) + glob.glob(os.path.join(MODEL_ROOT, cached))):
        w = [os.path.join(s, n) for n in ("weights.safetensors", "weights.npz", "model.bin") if os.path.exists(os.path.join(s, n))]
        if os.path.exists(os.path.join(s, "config.json")) and w and os.path.getsize(w[0]) > 100 * 2 ** 20: return s
    return None


def asr_model():
    """What to pass to mlx_whisper as path_or_hf_repo (faster-whisper: model_size_or_path)."""
    return asr_model_path() or ASR_REPO


def local_asr_fast():
    """Live subtitles on this computer keep up with speech: Whisper on the Apple GPU (MLX). Windows runs Whisper on the CPU,
    often slower than real time, and macOS's built-in recognizer is less accurate: there cloud subtitles are the better default."""
    return not IS_WIN and whisper_wanted()


def asr_engine():
    """"whisper" (local model) or "apple" (macOS built-in), decided automatically from the Mac; MP_ASR=whisper|apple overrides (dev).
    On a Whisper-capable Mac the built-in recognizer is used until the model has finished downloading, so recording never waits for it.
    Windows has no built-in recognizer to fall back on: "none" until the model is there (a live recording then has no subtitles,
    and processing afterwards fetches the model itself)."""
    pref = os.environ.get("MP_ASR", "auto")
    if IS_WIN: return "whisper" if pref == "whisper" or asr_model_path() else "none"
    if pref == "apple" or not whisper_ok(): return "apple"
    if pref == "whisper": return "whisper"                            # dev: mlx_whisper fetches the model itself if it is missing
    return "whisper" if asr_model_path() else "apple"


# ------------------------------------------------------------------ SenseVoice (live subtitles on Windows)
def sensevoice_wanted():
    """Live subtitles on this computer should use SenseVoice: Windows (Whisper there runs on the CPU, slower than speech).
    MP_LIVE_ASR=sensevoice turns it on elsewhere (dev, benchmarks); MP_LIVE_ASR=whisper turns it off."""
    import importlib.util
    pref = os.environ.get("MP_LIVE_ASR", "auto")
    if pref == "whisper" or not (IS_WIN or pref == "sensevoice"): return False
    return importlib.util.find_spec("sherpa_onnx") is not None


def sensevoice_dir():
    return LIVE_ASR_REPO if os.path.isdir(LIVE_ASR_REPO) else os.path.join(MODEL_ROOT, LIVE_ASR_REPO.replace("/", "--"))


def sensevoice_path():
    """Folder of the complete SenseVoice model (backend/model.py fetches it before Whisper), or None."""
    d = sensevoice_dir()
    if os.path.isdir(LIVE_ASR_REPO): return d if all(os.path.exists(os.path.join(d, f)) for f in LIVE_ASR_FILES) else None
    return d if os.path.exists(os.path.join(d, ".complete")) else None


def live_asr_engine():
    """Recognizer for live subtitles on this computer: "sensevoice" on Windows once its model is there, else asr_engine().
    Processing afterwards keeps asr_engine() (Whisper), and only for meetings without a live transcript."""
    if sensevoice_wanted() and sensevoice_path(): return "sensevoice"
    return asr_engine()


def live_local_fast():
    """Live subtitles on this computer keep up with speech: Whisper on the Apple GPU, or SenseVoice (Windows)."""
    return local_asr_fast() or live_asr_engine() == "sensevoice"


_sv = {}
_CJK = "\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef"     # CJK punctuation, kana, ideographs, full-width forms
SV_LANG = {"zh": "zh", "en": "en", "ja": "ja", "ko": "ko", "yue": "zh"}      # Cantonese is shown and translated as Chinese


def _sv_model(path, language):
    if (path, language) not in _sv:
        import sherpa_onnx
        _sv[(path, language)] = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=os.path.join(path, LIVE_ASR_FILES[0]), tokens=os.path.join(path, LIVE_ASR_FILES[1]),
            num_threads=max(1, min(4, (os.cpu_count() or 4) // 2)), use_itn=True, language=language or "auto")
    return _sv[(path, language)]


def sensevoice_transcribe(audio, path, language=None):
    """One line (16 kHz float32) -> (text, language). language: "zh" / "en" / "ja" when the meeting's language was chosen,
    else detected per line. Text comes punctuated, numbers as digits (use_itn); "" for no speech."""
    rec = _sv_model(path, language if language in ("zh", "en", "ja", "ko", "yue") else None)
    s = rec.create_stream(); s.accept_waveform(16000, audio); rec.decode_stream(s)
    r = s.result
    lang = SV_LANG.get((r.lang or "").strip("<|>"), "")
    # it sometimes puts a space between Japanese (and Chinese) words: "うち の 中学 は"; spaces next to Latin text stay
    text = tidy(re.sub(f"(?<=[{_CJK}])\\s+(?=[{_CJK}])", "", r.text or ""))
    # what it says for no speech: silence, room noise and coughs come back as a short Korean "그."; music or a tone as
    # "Yeah." tagged <|BGM|>; the first 1 s of a line often as a lone "."
    words = re.sub(r"[^\w]+", " ", text).split()
    hangul = re.search(r"[\uac00-\ud7a3]", text)
    if not words or (hangul and len("".join(words)) <= 2) or ("Speech" not in (r.event or "Speech") and len(words) <= 2):
        return "", lang or language or ""
    return text, lang or language or ""


_fw = {}


def _fw_model(path):
    """faster-whisper model, loaded once per process: int8 on the CPU, leaving half the cores to the meeting app."""
    if path not in _fw:
        from faster_whisper import WhisperModel
        _fw[path] = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=max(2, min(8, (os.cpu_count() or 4) // 2)),
                                 download_root=MODEL_ROOT if not os.path.isdir(path) else None)
    return _fw[path]


def whisper_transcribe(audio, model, language=None, initial_prompt=None):
    """One clip through Whisper with Clarie's settings (greedy, no timestamps, the same hallucination thresholds on both platforms).
    Returns mlx_whisper's shape: {"text", "language", "segments": [{"text", "no_speech_prob", "avg_logprob", "compression_ratio"}]}."""
    kw = dict(language=language, condition_on_previous_text=False, initial_prompt=initial_prompt or None, temperature=0.0,
              no_speech_threshold=0.6, compression_ratio_threshold=2.4, without_timestamps=True)
    if not IS_WIN:
        import mlx_whisper
        return mlx_whisper.transcribe(audio, path_or_hf_repo=model, logprob_threshold=-1.2, verbose=None, **kw)
    segs, info = _fw_model(model).transcribe(audio, beam_size=1, log_prob_threshold=-1.2, **kw)
    segs = [{"text": x.text, "no_speech_prob": x.no_speech_prob, "avg_logprob": x.avg_logprob, "compression_ratio": x.compression_ratio}
            for x in segs]
    return {"text": "".join(x["text"] for x in segs), "language": info.language, "segments": segs}


def apple_asr_cmd(mode, lang, path=None):
    """Command line for bin/asr (macOS speech). The glossary is passed as custom vocabulary."""
    tf = os.path.join(DATA, ".asr_terms.txt")
    try: open(tf, "w", encoding="utf-8").write("\n".join(glossary()))
    except Exception: tf = None
    cmd = helper("asr", "--" + mode) + ([path] if path else []) + ["--lang", lang if lang in ("en", "zh", "ja") else "en"]
    return cmd + (["--terms", tf] if tf else [])


def detect_lang(audio, sr=16000, candidates=("zh", "en", "ja"), seconds=60, with_scores=False):
    """macOS recognizers need the language up front: transcribe a sample in each candidate language (in parallel) and keep
    the one that recognizes the most audio with the highest confidence (score = confidence x seconds covered)."""
    import wave, subprocess, tempfile
    from concurrent.futures import ThreadPoolExecutor
    import numpy as np
    a = audio[: int(seconds * sr)]
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False); tmp.close()
    with wave.open(tmp.name, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())

    def probe(lang):
        try:
            r = subprocess.run(apple_asr_cmd("file", lang, tmp.name), capture_output=True, text=True, timeout=300)
            fin = [json.loads(l) for l in r.stdout.splitlines() if '"final"' in l]
            return lang, sum(d.get("conf", 0.5) * (d["t1"] - d["t0"]) for d in fin)
        except Exception as e:
            log("language probe failed", lang, e); return lang, 0.0
    with ThreadPoolExecutor(len(candidates)) as ex: scores = dict(ex.map(probe, candidates))
    os.remove(tmp.name)
    best = max(scores, key=scores.get) if scores and max(scores.values()) > 0 else "en"
    log("language detection", {k: round(v, 2) for k, v in scores.items()}, "->", best)
    return (best, scores) if with_scores else best


def split_cue(text, t0, t1, max_cjk=40, max_words=24):
    """Split a long recognizer segment into subtitle-sized pieces; time is shared out in proportion to length.
    Safety net only: bin/asr already splits at word boundaries with real word timings."""
    cjk = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text)) > len(text) / 3
    if cjk:
        if len(text) <= max_cjk: return [(text, t0, t1)]
        parts, cur = [], ""
        for ch in text:
            cur += ch
            if (ch in "，。？！、；" and len(cur) >= max_cjk * 0.5) or len(cur) >= max_cjk: parts.append(cur); cur = ""
        if cur: parts.append(cur)
    else:
        words = text.split()
        if len(words) <= max_words: return [(text, t0, t1)]
        parts, cur = [], []
        for w in words:
            cur.append(w)
            if (w[-1:] in ",.?!;:" and len(cur) >= max_words * 0.5) or len(cur) >= max_words: parts.append(" ".join(cur)); cur = []
        if cur: parts.append(" ".join(cur))
    total = sum(len(p) for p in parts) or 1; out, t = [], t0
    for p in parts:
        d = (t1 - t0) * len(p) / total; out.append((p.strip(), t, t + d)); t += d
    return [x for x in out if x[0]]


def tidy(text):
    """macOS output for Chinese/Japanese puts spaces before full-width punctuation."""
    return re.sub(r"\s+([，。？！、：；])", r"\1", text).strip()


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def emit(**kw):
    """One JSON event per line on stdout, picked up by the server."""
    print("EVT " + json.dumps(kw, ensure_ascii=False), flush=True)


def delta_batcher(send, lang, every=0.12, **extra):
    """Turn a streaming LLM reply into small 'minutes_stream' events (batched, ~8 per second) passed to send(event).
    seq lets the page tell whether it saw the stream from the start; reset means a retry began. Call .flush() at the end."""
    st = {"buf": [], "t": 0.0, "seq": 0, "reset": False}

    def flush():
        if not st["buf"] and not st["reset"]: return
        send(dict(extra, ev="minutes_stream", lang=lang, seq=st["seq"], reset=st["reset"], delta="".join(st["buf"])))
        st["seq"] += 1; st["buf"] = []; st["reset"] = False; st["t"] = time.monotonic()

    def on_delta(piece):
        if piece is None: st["buf"] = []; st["reset"] = True; st["seq"] = 0; return flush()
        st["buf"].append(piece)
        if time.monotonic() - st["t"] >= every: flush()
    on_delta.flush = flush
    return on_delta


# ------------------------------------------------------------------ cloud account (Supabase login + credits)
CLOUD = json.load(open(os.path.join(ROOT, "config", "cloud.json"), encoding="utf-8"))
AUTH_FILE = os.path.join(DATA, ".auth.json")          # written by the server when the dashboard signs in (0600)
SETTINGS_FILE = os.path.join(DATA, "settings.json")
SESSION = os.environ.get("MP_SESSION", "")             # meeting being processed (lets the proxy finish a paid meeting)
# Signed-in users go through Clarie cloud: it holds the model provider's key and picks the models, so the app names neither.
# Developers and self-hosters can bring their own OpenAI-compatible endpoint instead (direct, no sign-in, no credits):
#   MP_LLM_API_KEY       the key (setting it switches the app to this endpoint)
#   MP_LLM_BASE_URL      the API base (…/v1) or the full …/chat/completions URL
#   MP_LLM_MODEL         model for translation, minutes and chat; MP_LLM_FAST_MODEL for live subtitles (default: MP_LLM_MODEL)
#   MP_LLM_VISION_MODEL  model for meeting screenshots (default: MP_LLM_MODEL)
#   MP_LLM_EXTRA_BODY    JSON merged into every request, for provider-specific options (e.g. turning off "thinking")
OAI_MODEL = os.environ.get("MP_LLM_MODEL", "")
OAI_FAST_MODEL = os.environ.get("MP_LLM_FAST_MODEL", "") or OAI_MODEL
OAI_VISION_MODEL = os.environ.get("MP_LLM_VISION_MODEL", "") or OAI_MODEL


def _oai_url():
    u = os.environ.get("MP_LLM_BASE_URL", "").strip().rstrip("/")
    if not u: raise RuntimeError("MP_LLM_API_KEY is set but MP_LLM_BASE_URL is not (your OpenAI-compatible endpoint)")
    return u if u.endswith("/chat/completions") else u + "/chat/completions"


def _oai_extra():
    try: return json.loads(os.environ.get("MP_LLM_EXTRA_BODY") or "{}")
    except ValueError: log("MP_LLM_EXTRA_BODY is not valid JSON: ignored"); return {}


def _llm_endpoint():
    """(url, headers) of the chat-completion endpoint: your own (MP_LLM_*) or the Clarie cloud proxy."""
    if llm_mode() == "openai": return _oai_url(), {"Authorization": "Bearer " + os.environ["MP_LLM_API_KEY"]}
    return CLOUD["supabase_url"] + "/functions/v1/" + CLOUD.get("llm_function", "mp-llm"), _cloud_headers()


def _llm_body(model, **kw):
    """Request body: your own endpoint gets the model and MP_LLM_EXTRA_BODY; the cloud proxy chooses the model itself."""
    body = dict(kw)
    if llm_mode() == "openai":
        if not model: raise RuntimeError("Set MP_LLM_MODEL (the model to use at your OpenAI-compatible endpoint)")
        body = {"model": model, **body, **_oai_extra()}
    return body


class CreditError(RuntimeError):
    pass


LOGIN_EXPIRED = "E_LOGIN_EXPIRED"          # a code word, like the ones below: the dashboard words it (errT)
# What users see when the model can't be reached. Never pass on the raw error: it names the provider, model, hosts and
# keys behind Clarie's cloud. The real error goes to the log. It is a code word: the dashboard shows it in the user's
# language (errT in web/index.html), like the other NET_* codes post.py fails with.
MODEL_UNREACHABLE = "NET_MODEL"


def user_error(e):
    """A model / cloud failure as users may see it (the code words the dashboard translates itself are kept)."""
    if isinstance(e, CreditError): return "INSUFFICIENT_CREDITS"
    if isinstance(e, AuthExpired): return str(e)
    return MODEL_UNREACHABLE


class AuthExpired(RuntimeError):
    """The Clarie sign-in is no longer valid and could not be renewed: the user has to sign in again."""
    def __init__(self, msg=LOGIN_EXPIRED): super().__init__(msg)


def auth():
    try: return json.load(open(AUTH_FILE, encoding="utf-8"))
    except Exception: return None


def save_auth(a):
    if not a:
        try: os.remove(AUTH_FILE)
        except FileNotFoundError: pass
        return
    tmp = f"{AUTH_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"      # unique per writer: token updates can arrive concurrently
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump(a, f)
    os.replace(tmp, AUTH_FILE)


def settings():
    try: return json.load(open(SETTINGS_FILE, encoding="utf-8"))
    except Exception: return {}


def save_settings(**kw):
    """Change some settings. The server, live.py, post.py and every agent's MCP server write this file: the change is made
    under data_lock and the file replaced atomically, so no writer drops another's change or leaves half a file."""
    with data_lock():
        s = settings(); s.update(kw)
        write_json(SETTINGS_FILE, s)
        return s


def _http_json(url, body, headers, timeout=180):
    import urllib.request, urllib.error
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: return e.code, json.loads(raw or b"null")
        except Exception: return e.code, {"error": raw.decode("utf-8", "replace")[:300]}


# ------------------------------------------------------------------ keeping the sign-in valid
# The access token lasts about an hour. The dashboard renews it while its window is in front, but timers stop when the
# window is closed or in the background, so the backend renews it too, with the refresh token the dashboard handed over.
# Both share one copy (the dashboard reads the backend's through /api/auth/stored), so a refresh token is never used twice.
REFRESH_MARGIN = 60          # seconds before expiry at which the backend renews the token (the dashboard does it at ~90 s)
_auth_lock = threading.Lock()


def auth_record(session, user=None):
    """What .auth.json keeps for a Supabase session (the dashboard's, or one the backend renewed)."""
    s = dict(session)
    if not s.get("expires_at") and s.get("expires_in"): s["expires_at"] = int(time.time()) + int(s["expires_in"])
    u = s.get("user") or user or {}
    return {"access_token": s.get("access_token"), "refresh_token": s.get("refresh_token"), "expires_at": s.get("expires_at"),
            "user_id": u.get("id"), "email": u.get("email"), "session": s if s.get("refresh_token") else None}


def refresh_login(stale=None):
    """Renew the saved sign-in with its refresh token. Without stale, only when it is about to expire; with stale (the token
    the cloud just refused), whenever the saved token is still that one. Every Clarie process (server, live, post) goes
    through one file lock, so a token is renewed once and the others pick up the new one. True when the saved token is usable."""
    with _auth_lock, open(AUTH_FILE + ".lock", "a") as lf:
        _lock_fd(lf.fileno())
        try:
            a = auth() or {}
            if not a.get("access_token"): return False
            if stale and a["access_token"] != stale: return True              # another process already renewed it
            if not stale and (a.get("expires_at") or 0) - time.time() > REFRESH_MARGIN: return True
            if not a.get("refresh_token"): return False                       # signed in with an older dashboard: it renews it
            try:
                code, r = _http_json(CLOUD["supabase_url"] + "/auth/v1/token?grant_type=refresh_token", {"refresh_token": a["refresh_token"]},
                                     {"apikey": CLOUD["supabase_publishable_key"]}, timeout=20)
            except Exception as e:
                log("sign-in refresh failed:", e); return False
            if code != 200 or not (r or {}).get("access_token"):
                log("sign-in refresh refused:", code, str(r)[:160]); return False
            rec = auth_record(r, (a.get("session") or {}).get("user"))
            if a.get("user_id") and rec["user_id"] and rec["user_id"] != a["user_id"]: return False
            save_auth(rec); log("sign-in renewed, valid until", rec["expires_at"])
            return True
        finally:
            _unlock_fd(lf.fileno())


def login_rejected(msg):
    """Did the cloud refuse the sign-in token (as opposed to the model provider refusing the platform key, which also comes back as 401)?
    The Supabase gateway answers "Invalid JWT" / "JWT expired", PostgREST "JWT expired", the proxy "invalid/missing token"."""
    m = str(msg).lower()
    return "401" in m and any(h in m for h in ("jwt", "invalid token", "missing token"))


def with_login(call):
    """Run a Clarie cloud call; if the cloud refused the sign-in token, renew it once and run the call again."""
    tok = (auth() or {}).get("access_token")
    try: return call()
    except AuthExpired: raise
    except Exception as e:
        if not login_rejected(e): raise
        log("cloud refused the sign-in token, renewing it:", str(e)[:120])
        if not refresh_login(stale=tok): raise AuthExpired() from e
    try: return call()
    except AuthExpired: raise
    except Exception as e:
        if login_rejected(e): raise AuthExpired() from e
        raise


def _cloud_headers():
    a = auth() or {}
    if a.get("refresh_token") and (a.get("expires_at") or 0) - time.time() <= REFRESH_MARGIN and refresh_login():
        a = auth() or {}
    h = {"apikey": CLOUD["supabase_publishable_key"], "Authorization": "Bearer " + a.get("access_token", "")}
    if SESSION: h["x-mp-session"] = SESSION
    return h


def _http_get(url, headers, timeout=20):
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r: return json.loads(r.read() or b"null")
    except Exception as e:
        log("GET failed", url, e); return None






def meeting_cost(minutes):
    import math
    return CLOUD.get("credits_per_hour", 15) * max(1, math.ceil((minutes or 0) / 60.0))


def charge_meeting(sid, minutes):
    """Deduct credits for one processing run of a meeting (reprocessing is charged again). Only when Clarie cloud does the work:
    not when the user's own agent does it (work_engine)."""
    if not paid_work(): return None
    return with_login(lambda: _charge("mp_consume_credits", {"p_session": sid, "p_minutes": round(minutes, 2)}))


def transcript_key(rows, minutes):
    """What a processing run is charged for: this transcript of this length."""
    h = hashlib.sha256(json.dumps([[round(r.get("t0", 0), 1), r.get("orig", "")] for r in rows], ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()[:24] + ":%.1f" % (minutes or 0)


def charge_meeting_once(sid, minutes, key):
    """charge_meeting, unless an earlier run already paid for the same transcript (key) and then failed before it finished
    (the network went away during the minutes, say): pressing Reprocess then doesn't charge again. A run that finishes clears
    the mark (meta "charged_run"), so reprocessing a finished meeting is charged as before. Returns charge_meeting's result,
    or None when nothing was charged."""
    m = read_meta(sid) or {}
    if (m.get("charged_run") or {}).get("key") == key:
        log("credits: already charged for this transcript by a run that didn't finish, not again"); return None
    ch = charge_meeting(sid, minutes)
    if ch: update_meta(sid, charged_run={"key": key}, credits_charged=(read_meta(sid) or {}).get("credits_charged", 0) + (ch.get("charged") or 0))
    return ch


# ------------------------------------------------------------------ LLM
_client = None
_lock = threading.Lock()


_has_anthropic = None


def _claude_mode():
    """A Claude key or Bedrock-compatible gateway (developer setup). The app doesn't bundle the anthropic package: without it a
    key left in the environment (or in the Keychain from an old version) is ignored and Clarie uses its other engines."""
    global _has_anthropic
    if _has_anthropic is None:
        import importlib.util
        _has_anthropic = importlib.util.find_spec("anthropic") is not None
    if not _has_anthropic: return None
    if os.environ.get("AWS_BEARER_TOKEN_BEDROCK") and os.environ.get("ANTHROPIC_BEDROCK_BASE_URL"): return "gateway"
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"): return "anthropic"
    return None


def _default_mode():
    if os.environ.get("MP_LLM_API_KEY"): return "openai"         # developer / self-hosted endpoint: direct, no credits
    if (auth() or {}).get("access_token"): return "cloud"       # signed in: Clarie cloud, uses credits
    return None


def llm_mode():
    """Clarie cloud for users. MP_PROVIDER=claude is a developer override for a Claude key / Bedrock-compatible gateway."""
    if os.environ.get("MP_PROVIDER") == "claude": return _claude_mode() or _default_mode()
    return _default_mode() or _claude_mode()


def work_engine():
    """Who does Clarie's AI work after a meeting (minutes, subtitle translation, notes, to-do sync, what Clarie learns about the
    user): one of the user's own agents on this computer (localagent.LOCAL: their account, no Clarie credits) or "clarie" (Clarie's
    model, llm_mode()); None when there is neither. Picked in Settings ("work_engine"); a choice that can't run falls back to the
    other kind. Without a choice: Clarie's model when there is one (as before agents could do it), else the first agent found.
    Live subtitles always use Clarie's model (an agent takes seconds to start); see llm()."""
    import localagent
    pref = settings().get("work_engine")
    if pref == "clarie" and llm_mode(): return "clarie"
    if pref in localagent.BY_ID and localagent.available(pref): return pref
    if llm_mode(): return "clarie"
    return next((e["id"] for e in localagent.LOCAL if localagent.available(e["id"])), None)


def paid_work():
    """Clarie cloud does the AI work, so it costs credits."""
    return llm_mode() == "cloud" and work_engine() == "clarie"


def models():
    if llm_mode() == "cloud": return {}       # the cloud picks the model by plan (Free: fast, Pro/Max: advanced)
    if llm_mode() == "openai": return {"live": OAI_FAST_MODEL, "post": OAI_MODEL}
    return {"live": LIVE_MODEL, "post": POST_MODEL}


def client():
    global _client
    with _lock:
        if _client is None:
            try: import anthropic       # only for the developer setup (a Claude key / gateway); not bundled with the app
            except ImportError: raise RuntimeError("A Claude key or gateway is set, but the anthropic package isn't installed (pip install anthropic)")
            m = _claude_mode()
            if m == "gateway":
                _client = anthropic.AnthropicBedrock(api_key=os.environ["AWS_BEARER_TOKEN_BEDROCK"], base_url=os.environ["ANTHROPIC_BEDROCK_BASE_URL"],
                                                     aws_region=os.environ.get("AWS_REGION", "us-east-1"), max_retries=2, timeout=120.0)
            elif m == "anthropic":
                _client = anthropic.Anthropic(max_retries=2, timeout=120.0)
            else:
                raise RuntimeError("No LLM credentials (set gateway URL + token, or ANTHROPIC_API_KEY) in Settings")
        return _client


def model_id(name):
    return name if (llm_mode() != "gateway" or name.startswith("us.")) else "us.anthropic." + name


def _turns(user):
    """llm() takes one user message, or a whole conversation as [{"role": "user"|"assistant", "content": ...}, ...]."""
    return [{"role": m["role"], "content": m["content"]} for m in user] if isinstance(user, list) else [{"role": "user", "content": user}]


# The model service limits how many requests one account runs at once (about 4; behind the Clarie cloud proxy that account is
# shared by everyone) and refuses the rest straight away with 429. A follow-up used to send
# 8 subtitle batches plus the minutes at once: most batches were refused, their quick retries were refused too, and those lines
# ended up without a translation. Each process now keeps to a few requests at a time, and llm() waits out a refusal.
LLM_SLOTS = threading.BoundedSemaphore(max(1, int(os.environ.get("MP_LLM_CONCURRENCY") or "3")))


class RateLimited(RuntimeError):
    """The model service refused a request for going over the account's rate or concurrency limit; worth waiting and retrying."""


def _llm_error(code, text):
    if code == 402: return CreditError("INSUFFICIENT_CREDITS")
    # Provider error codes the cloud passes on: 1302 concurrency, 1303 frequency, 1305 overloaded = wait and retry. 1301 (content
    # filter) and 1304 (daily limit) don't clear by waiting, so they fail like any error instead of sitting through the backoff.
    if re.search(r'"code"\s*:\s*"?130[14]\b', text or ""): return RuntimeError(f"{code} {(text or '')[:200]}")
    if code == 429 or re.search(r'"code"\s*:\s*"?130[235]\b', text or ""): return RateLimited(f"{code} {(text or '')[:200]}")
    return RuntimeError(f"{code} {(text or '')[:200]}")


def _oai_call(system, user, model, max_tokens, on_delta=None):
    """OpenAI-compatible chat completion against your own endpoint (MP_LLM_*) or the Clarie cloud proxy.
    With on_delta, the reply is streamed and each text piece is passed to on_delta as it arrives."""
    with LLM_SLOTS: return _oai_call1(system, user, model, max_tokens, on_delta)


def _oai_call1(system, user, model, max_tokens, on_delta=None):
    live = model == LIVE_MODEL
    body = _llm_body(OAI_FAST_MODEL if live else OAI_MODEL, max_tokens=max_tokens, temperature=0.3,
                     messages=[{"role": "system", "content": system}] + _turns(user))
    url, hdr = _llm_endpoint()
    if live and llm_mode() == "cloud": body["live"] = True      # live subtitles always use the fast model, whatever the plan
    if on_delta: return _oai_stream(url, dict(body, stream=True), hdr, on_delta)
    code, r = _http_json(url, body, hdr)
    if code != 200: raise _llm_error(code, json.dumps(r, ensure_ascii=False))
    return (r["choices"][0]["message"].get("content") or "").strip()


def _oai_stream(url, body, headers, on_delta):
    """Read an SSE chat-completion stream. A proxy that answers with plain JSON (no streaming) still works: one big delta."""
    import urllib.request, urllib.error
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "text/event-stream", **headers})
    try: resp = urllib.request.urlopen(req, timeout=90)
    except urllib.error.HTTPError as e:
        raise _llm_error(e.code, e.read().decode("utf-8", "replace"))
    with resp:
        if "event-stream" not in (resp.headers.get("Content-Type") or ""):
            r = json.loads(resp.read() or b"null")
            text = (r["choices"][0]["message"].get("content") or "").strip(); on_delta(text); return text
        out = []
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"): continue
            data = line[5:].strip()
            if data == "[DONE]": break
            try: ch = json.loads(data)["choices"][0]
            except Exception: continue
            piece = (ch.get("delta") or {}).get("content") or ""
            if piece: out.append(piece); on_delta(piece)
        return "".join(out).strip()


def oai_round(system, messages, tools=None, max_tokens=2500, on_delta=None):
    with LLM_SLOTS:
        if llm_mode() == "cloud": return with_login(lambda: _oai_round(system, messages, tools, max_tokens, on_delta))
        return _oai_round(system, messages, tools, max_tokens, on_delta)


def _oai_round(system, messages, tools=None, max_tokens=2500, on_delta=None):
    """One streamed chat-completion round with function calling (OpenAI format), for Ask Clarie's own agent (your own
    endpoint or the Clarie cloud proxy). Returns {"content", "tool_calls": [{"id", "name", "arguments"}]}, or None when tools were offered
    but the cloud proxy doesn't forward them (it answers with an "x-mp-tools" header once it does) — then call without tools."""
    import urllib.request, urllib.error
    body = _llm_body(OAI_MODEL, max_tokens=max_tokens, temperature=0.3, stream=True,
                     messages=[{"role": "system", "content": system}] + list(messages))
    if tools: body.update(tools=tools, tool_choice="auto")
    url, hdr = _llm_endpoint()
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "text/event-stream", **hdr})
    try: resp = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        raise _llm_error(e.code, e.read().decode("utf-8", "replace"))
    with resp:
        if tools and llm_mode() == "cloud" and not resp.headers.get("x-mp-tools"): return None
        content, calls = [], {}
        def take(msg, delta=True):
            piece = msg.get("content") or ""
            if piece:
                content.append(piece)
                if on_delta: on_delta(piece)
            for j, tc in enumerate(msg.get("tool_calls") or []):
                c = calls.setdefault(tc.get("index", j), {"id": "", "name": "", "arguments": ""})
                c["id"] = tc.get("id") or c["id"]
                fn = tc.get("function") or {}
                c["name"] = fn.get("name") or c["name"]
                a = fn.get("arguments")
                if isinstance(a, dict): a = json.dumps(a, ensure_ascii=False)
                if a: c["arguments"] = (c["arguments"] + a) if delta else a
        if "event-stream" not in (resp.headers.get("Content-Type") or ""):
            take(json.loads(resp.read() or b"null")["choices"][0]["message"], delta=False)
        else:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"): continue
                data = line[5:].strip()
                if data == "[DONE]": break
                try: ch = json.loads(data)["choices"][0]
                except Exception: continue
                take(ch.get("delta") or {})
    out = [dict(c, id=c["id"] or f"call_{k}") for k, c in sorted(calls.items()) if c["name"]]
    return {"content": "".join(content).strip(), "tool_calls": out}


def engine_for(model=None, builtin=False):
    """Who answers one request: ("agent", id) when the user's own agent does Clarie's AI work (work_engine), else Clarie's model
    as llm_mode() names it: ("cloud" | "openai" | "anthropic" | "gateway", None). Live subtitles (LIVE_MODEL) and builtin=True
    (Ask Clarie with Clarie picked as the answering agent) always use Clarie's model: an agent takes seconds to start."""
    if not builtin and model != LIVE_MODEL:
        eng = work_engine()
        if eng and eng != "clarie": return "agent", eng
    return llm_mode(), None


def _retrying(attempt, retries, label, on_delta=None, patience=8):
    """Run attempt() until it answers. A rate-limit refusal doesn't use up a retry: the call waits (longer each time, with
    jitter so parallel batches don't all come back together) and tries again, at most `patience` times. Running out of credits,
    an expired sign-in or an agent that isn't signed in is final. on_delta(None) before each attempt: a retry starts over."""
    import random, localagent
    err = None; i = 0; waits = 0
    while i < retries:
        try:
            if on_delta: on_delta(None)
            return attempt()
        except (CreditError, AuthExpired, VisionUnavailable, localagent.AgentLogin):
            raise
        except RateLimited as e:
            err = e; waits += 1
            if waits > patience: break
            d = min(30.0, 2.0 ** waits) * (0.5 + random.random())
            log("%s rate-limited, waiting %.0fs (%d/%d)" % (label, d, waits, patience)); time.sleep(d)
        except Exception as e:      # noqa
            err = e; i += 1; log(label, "retry:", type(e).__name__, str(e)[:160])
            if i < retries: time.sleep(1.5 * i)
    raise RuntimeError("%s failed: %s" % (label, err))


def llm(system, user, model=None, max_tokens=4000, effort="low", retries=3, on_delta=None, builtin=False):
    """user is one message, or a conversation (list of {"role", "content"} ending with the user's turn).
    on_delta(piece) streams the reply; on_delta(None) is sent before each attempt, so a retry starts over.
    The engine comes from engine_for(): the user's own agent (localagent.complete, a few at a time like any model, at most two
    tries), Clarie's cloud proxy or an OpenAI-compatible endpoint (_oai_call), or a Claude key / gateway (developer setup).
    Live subtitles only wait briefly on a rate limit: a late line is no use to them."""
    kind, eng = engine_for(model, builtin)
    if kind == "agent":
        import localagent
        def ask():
            with LLM_SLOTS: return localagent.complete(eng, system, user, on_delta)
        return _retrying(ask, max(1, min(retries, 2)), "LLM call", on_delta)
    m = model or POST_MODEL
    if kind == "cloud": ask = lambda: with_login(lambda: _oai_call(system, user, m, max_tokens, on_delta))
    elif kind == "openai": ask = lambda: _oai_call(system, user, m, max_tokens, on_delta)
    else:
        def ask():
            args = dict(model=model_id(m), max_tokens=max_tokens, system=system, messages=_turns(user),
                        **({"output_config": {"effort": effort}} if effort else {}))
            if on_delta:
                with client().messages.stream(**args) as st:
                    for piece in st.text_stream: on_delta(piece)
                    r = st.get_final_message()
            else:
                r = client().messages.create(**args)
            return "".join(b.text for b in r.content if b.type == "text").strip()
    return _retrying(ask, retries, "LLM call", on_delta, patience=2 if model == LIVE_MODEL else 8)


def _vision_oai(system, images, text, max_tokens):
    import base64
    content = []
    for label, jpg in images:
        content += [{"type": "text", "text": label}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}}]
    content.append({"type": "text", "text": text})
    body = _llm_body(OAI_VISION_MODEL, max_tokens=max_tokens, temperature=0.1,
                     messages=[{"role": "system", "content": system}, {"role": "user", "content": content}])
    url, hdr = _llm_endpoint()
    if llm_mode() == "cloud": body["vision"] = True      # the proxy picks its vision model
    code, r = _http_json(url, body, hdr, timeout=180)
    if code == 402: raise CreditError("INSUFFICIENT_CREDITS")
    if code != 200: raise RuntimeError(f"{code} {json.dumps(r, ensure_ascii=False)[:200]}")
    if llm_mode() == "cloud":       # an older cloud proxy sent the images to a text model
        used = str(r.get("model") or "").lower()
        if used and not re.search(r"\dv\b|vision", used): raise VisionUnavailable(used)
    return (r["choices"][0]["message"].get("content") or "").strip()


class VisionUnavailable(Exception):
    pass


def vision(system, images, text, max_tokens=3000, retries=2):
    """Ask about screenshots: images = [(label, jpeg bytes)], each shown after its label, then `text`. A vision model at your own
    endpoint or behind the Clarie cloud proxy, or Claude for a Claude key / gateway; the user's own agent when it does Clarie's AI
    work (engine_for, localagent.vision)."""
    import base64
    kind, eng = engine_for()
    if kind == "agent":
        import localagent
        def ask():
            with LLM_SLOTS: return localagent.vision(eng, system, images, text)
        return _retrying(ask, max(1, retries), "vision call")
    if kind == "cloud": ask = lambda: with_login(lambda: _vision_oai(system, images, text, max_tokens))
    elif kind == "openai": ask = lambda: _vision_oai(system, images, text, max_tokens)
    else:
        def ask():
            content = []
            for label, jpg in images:
                content += [{"type": "text", "text": label},
                            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpg).decode()}}]
            content.append({"type": "text", "text": text})
            r = client().messages.create(model=model_id(POST_MODEL), max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": content}])
            return "".join(b.text for b in r.content if b.type == "text").strip()
    return _retrying(ask, retries, "vision call")


def parse_json(text):
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < 0: raise ValueError("no JSON in model output")
    try: return json.loads(text[a:b + 1])
    except json.JSONDecodeError as e:
        if e.msg != "Extra data": raise
        return json.JSONDecoder().raw_decode(text[a:])[0]          # a complete object, then something else: the object is the answer


# ------------------------------------------------------------------ glossary / filters
def glossary():
    # your own list in the data folder wins (the packaged app's own files are read-only), then the repo's, then the example
    p = next((c for c in (os.path.join(DATA, "glossary.txt"), os.path.join(ROOT, "config", "glossary.txt"))
              if os.path.exists(c)), os.path.join(ROOT, "config", "glossary.example.txt"))
    return [l.strip() for l in open(p, encoding="utf-8") if l.strip() and not l.startswith("#")] if os.path.exists(p) else []


def asr_prompt(extra=()):
    """Whisper initial prompt: names/terms only. Nothing topic-specific is hard-coded, because a prompt about the
    wrong topic pulls recognition (and hallucinations on noise) toward that topic."""
    terms = list(dict.fromkeys(list(extra) + glossary()))
    return ("Names and terms: " + ", ".join(terms[:40]) + ".") if terms else None


ASR_LANGS = ("zh", "en", "ja")      # the meeting languages the app supports; speakers may switch between them at any time
_lp_failed = False


def whisper_lang_probs(audio, model_path):
    """Whisper's spoken-language probabilities for this audio, limited to ASR_LANGS and renormalised, or None if they can't
    be read. Same steps mlx_whisper.transcribe() takes when language=None (log-mel of the first 30 s -> detect_language),
    so it costs no more than letting transcribe() detect; the model object is the one transcribe() caches."""
    global _lp_failed
    if _lp_failed: return None
    try:
        if IS_WIN:      # faster-whisper detects on the first 30 s the same way and returns every language's probability
            _, _, probs = _fw_model(model_path).detect_language(audio)
            probs = dict(probs)
        else:
            probs = _mlx_lang_probs(audio, model_path)
    except Exception as e:
        _lp_failed = True; log("language probabilities unavailable, falling back to Whisper's own detection:", e); return None
    p = {k: float(probs.get(k, 0.0)) for k in ASR_LANGS}
    t = sum(p.values())
    return {k: v / t for k, v in p.items()} if t > 0 else None


def _mlx_lang_probs(audio, model_path):
    import mlx.core as mx
    from mlx_whisper.transcribe import ModelHolder
    from mlx_whisper.audio import log_mel_spectrogram, pad_or_trim, N_SAMPLES, N_FRAMES
    model = ModelHolder.get_model(model_path, mx.float16)
    mel = log_mel_spectrogram(audio, n_mels=model.dims.n_mels, padding=N_SAMPLES)
    _, probs = model.detect_language(pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16))
    return probs[0] if isinstance(probs, list) else probs


def whisper_text(r):
    """Join Whisper segments, dropping the ones it was not confident were speech (noise, music and other sounds
    otherwise come out as invented sentences)."""
    keep = []
    for s in r.get("segments", []):
        nsp, lp, cr = s.get("no_speech_prob", 0), s.get("avg_logprob", 0), s.get("compression_ratio", 1)
        if nsp >= 0.7 or lp < -1.0 or cr > 2.4 or (nsp > 0.45 and lp < -0.55): continue
        keep.append(s["text"].strip())
    return " ".join(keep).strip()


HALLUC = {"thank you", "thanks", "thank you for watching", "thanks for watching", "you", "bye", "okay",
          "ご視聴ありがとうございました", "ありがとうございました", "ご清聴ありがとうございました", "字幕作成", "んー", "ん",
          "谢谢", "谢谢大家", "谢谢观看", "感谢观看", "嗯", "好"}
# Things Whisper is known to produce from silence/noise (it learned them from subtitled videos); junk at any length.
HALLUC_RE = re.compile(r"(amara\.org|字幕由|字幕提供|字幕志愿者|请不吝|点赞.{0,4}订阅|订阅.{0,6}(转发|打赏)|打赏支持|明镜|感谢观看|谢谢观看|"
                       r"thanks? (you )?for watching|please subscribe|like and subscribe|subtitles? by|captions? by|transcribed by|"
                       r"ご視聴ありがとう|チャンネル登録)", re.I)


FILLER_RE = re.compile(r"((u+m+|u+h+|h+m+|m+h*m+|e+r+m*|a+h+|o+h+|嗯+|呃+|啊+|额+|えっと|ええと|えー+|あの+|うーん)\s*)+")


def _norm(x): return re.sub(r"[\s\.,!?。、!?…~\-:;:;]+", " ", x or "").strip().lower()


def is_junk(text, dur, terms=(), prompt=None):
    t = _norm(text)
    if not t: return True
    if "terms used" in t or "business meeting about" in t or "names and terms" in t or t.startswith("glossary"): return True
    if prompt and len(t) >= 6 and t in _norm(prompt): return True           # Whisper echoing its own prompt
    if HALLUC_RE.search(t) and len(t) <= 60: return True
    if FILLER_RE.fullmatch(t): return True                                    # "Um...", "Uh...", "嗯", "えっと": nothing to subtitle
    words = re.findall(r"[a-z0-9]+", t)
    tw = {w for x in list(terms) + glossary() for w in re.findall(r"[a-z0-9]+", x.lower())}
    if len(words) >= 2 and tw and sum(w in tw for w in words) / len(words) >= 0.7: return True
    if dur < 3.0 and t in HALLUC: return True
    if re.search(r"(.{2,}?)\1{4,}", t): return True
    return False


# ------------------------------------------------------------------ parsing the model's tagged replies
# The model sometimes drops a closing tag ("<t>展示还是不展示</c>"). A plain <o>(.*?)</o><t>(.*?)</t> match then runs on
# to the next item's </t> and the markup of the following lines ends up inside a subtitle. These parsers work item by item
# and tolerate missing closing tags; whatever tags remain are removed.
_TAG_RE = re.compile(r"</?\s*(?:c|o|t)(?:\s+id=\"?\d*\"?)?\s*/?>", re.I)


def clean_sub(x):
    """Subtitle text without stray item markup. Text after a leaked item boundary belongs to other lines and is dropped."""
    if not x: return x
    m = re.search(r"</c\s*>|<c\s+id=", x, re.I)
    if m: x = x[:m.start()]
    return re.sub(r"\s{2,}", " ", _TAG_RE.sub("", x)).strip()


def parse_items(out, bare=None):
    """<c id="N"><o>original</o><t>translation</t></c> ... -> {N: (original, translation)}, tolerant of missing closing tags.
    A part whose tag is missing altogether comes back as None (an empty <o></o> is the model saying "drop this line").
    bare="t": a reply that asked for one field only may leave its tag out (<c id="N">text</c>, which fast models do
    for whole batches); that text is then the translation instead of being thrown away."""
    got, parts = {}, re.split(r'<c\s+id="?(\d+)"?\s*>', out or "")
    for k in range(1, len(parts) - 1, 2):
        body = re.split(r"</c\s*>", parts[k + 1], maxsplit=1)[0]
        o = re.search(r"<o>(.*?)(?:</o>|<t>|$)", body, re.S)
        t = re.search(r"<t>(.*?)(?:</t>|<o>|$)", body, re.S)
        if o or t: got[int(parts[k])] = (clean_sub(o.group(1)) if o else None, clean_sub(t.group(1)) if t else None)
        elif bare == "t" and clean_sub(body): got[int(parts[k])] = (None, clean_sub(body))
    return got




# ------------------------------------------------------------------ subtitle files
def cue_times(rows):
    out = []
    for i, r in enumerate(rows):
        t0 = max(0.0, r["t0"]); t1 = max(r["t1"] + 0.3, t0 + 1.5)
        if i + 1 < len(rows): t1 = min(t1, max(rows[i + 1]["t0"], t0 + 0.8))
        out.append((t0, t1))
    return out


def write_srt(rows, path):
    def ts(s):
        ms = int(s * 1000); return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms % 3600000 // 60000, ms % 60000 // 1000, ms % 1000)
    out = [f"{i}\n{ts(a)} --> {ts(b)}\n{r['orig']}\n{r.get('zh') or ''}\n" for i, (r, (a, b)) in enumerate(zip(rows, cue_times(rows)), 1)]
    open(path, "w", encoding="utf-8").write("\n".join(out))


# Windows has none of the macOS subtitle fonts: the system font that covers the same script
WIN_FONTS = {"Hiragino Sans GB": "Microsoft YaHei", "PingFang TC": "Microsoft JhengHei", "Hiragino Sans": "Yu Gothic",
             "Apple SD Gothic Neo": "Malgun Gothic", "Kohinoor Devanagari": "Nirmala UI", "Thonburi": "Leelawadee UI"}


def sub_font(font):
    return WIN_FONTS.get(font, "Segoe UI") if IS_WIN else font


def ff_filter_path(path):
    """A file path as an ffmpeg filter argument (ass=..., subtitles=...): forward slashes, the drive letter's colon escaped."""
    return (path.replace("\\", "/") if IS_WIN else path).replace(":", "\\:")


def write_ass(rows, path, w, h, font=None):
    """Burned subtitles: the original line, plus the translation in r["zh"] when there is one."""
    def ts(s):
        cs = int(s * 100); return "%d:%02d:%02d.%02d" % (cs // 360000, cs % 360000 // 6000, cs % 6000 // 100, cs % 100)
    zh, og, mv = int(h / 19), int(h / 31), int(h / 22)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Default,{sub_font(font or TARGETS[target_lang()][2])},{zh},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,{max(2, h // 300)},1,2,{int(w * 0.08)},{int(w * 0.08)},{mv},1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    clean = lambda t: (t or "").replace("{", "(").replace("}", ")").replace("\n", " ")
    lines = []
    for r, (a, b) in zip(rows, cue_times(rows)):
        txt = "{\\fs%d\\b0\\c&H00E6FF&}%s" % (og, clean(r["orig"]))
        if r.get("zh"): txt += "\\N{\\fs%d\\b1\\c&HFFFFFF&}%s" % (zh, clean(r["zh"]))
        lines.append(f"Dialogue: 0,{ts(a)},{ts(b)},Default,,0,0,0,,{txt}")
    open(path, "w", encoding="utf-8").write(head + "\n".join(lines) + "\n")


def mmss(s):
    s = int(s); return f"{s // 3600:d}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def sdir(sid):
    return os.path.join(DATA, sid)


def read_meta(sid):
    try: return json.load(open(os.path.join(sdir(sid), "meta.json"), encoding="utf-8"))
    except Exception: return None


def update_meta(sid, **kw):
    """Change some of a meeting's meta.json. The server (and its share sync), live.py and post.py all write it while a meeting
    is recorded or processed: under data_lock, replaced atomically (each writer its own temp file)."""
    with data_lock():
        m = read_meta(sid) or {"id": sid}
        for k, v in kw.items():
            if k == "stages":
                if not v: m["stages"] = {}                 # empty dict = reset all stages
                else: m.setdefault("stages", {}).update(v)
            else: m[k] = v
        write_json(os.path.join(sdir(sid), "meta.json"), m)
        return m


# ------------------------------------------------------------------ edits shared with AI agents
# The dashboard's backend and the MCP servers that AI agents start (mcp_server.py, one process per agent) both edit
# to-dos and minutes: every read-modify-write holds this lock, and files are replaced atomically.
_LOCK_FILE = os.path.join(DATA, ".write.lock")
_tlock = threading.Lock()
_held = threading.local()


@contextlib.contextmanager
def data_lock():
    """Exclusive lock across threads and processes. Re-entrant within a thread: a write that already holds it (a to-do
    edit that also updates meta.json, say) just goes on."""
    if getattr(_held, "depth", 0):
        _held.depth += 1
        try: yield
        finally: _held.depth -= 1
        return
    with _tlock:
        fd = os.open(_LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            _lock_fd(fd)
            _held.depth = 1
            try: yield
            finally: _held.depth = 0
        finally:
            _unlock_fd(fd); os.close(fd)


# Someone changed a meeting's to-dos or notes here (the dashboard, Ask Clarie, an agent through MCP, to-do sync). The server
# registers share.kick, so a shared meeting's cloud copy hears about it soon. In post.py (a child of the server) nothing is
# registered: the change is reported to the server as an event instead. Other processes (an agent's MCP server) tell the
# server through /api/notify.
on_change = []


def changed(sid):
    if on_change:
        for f in on_change:
            try: f(sid)
            except Exception as e: log("change hook failed:", e)
    elif SESSION: emit(ev="data_changed", changed=sid)


def write_json(path, obj, indent=1):
    """Replace a JSON file atomically: readers see the old file or the new one, never half of one."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)


def write_text(path, text):
    """Replace a text file atomically (archive Markdown, subtitles)."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(text)
    os.replace(tmp, path)


ARCHIVE_INDEX_HEAD = ["# 会议记录索引(MeetingMinutes)", "",
                      "> 转写为本地 Whisper 识别 + 大模型精调/翻译,说话人为自动识别(可能有误),人名/缩写可能有误;纪要为自动生成,请以会议原始记录为准。", "",
                      "| 日期 | 主题 | 时长 | 文件 | 带字幕视频 |", "|---|---|---|---|---|"]


def update_archive_index(drop=(), add=None):
    """The archive's README.md index: one table row per meeting, sorted by date. drop: archive names (without .md) whose rows
    go; add: a new row. post.py (a finished meeting) and the server (a deleted one) both change it, under data_lock."""
    rd = os.path.join(ARCHIVE, "README.md")
    with data_lock():
        rows = [l for l in open(rd, encoding="utf-8").read().splitlines() if re.match(r"\| 20\d\d-", l)] if os.path.exists(rd) else []
        rows = [l for l in rows if not any(n and f"({n}.md)" in l for n in drop)]
        if add: rows.append(add)
        if not rows and not os.path.exists(rd): return
        rows.sort(key=lambda l: l.split("|")[1].strip())
        os.makedirs(ARCHIVE, exist_ok=True)
        write_text(rd, "\n".join(ARCHIVE_INDEX_HEAD + rows) + "\n\n字幕文件(`.srt`)在 `subtitles/` 下。\n")


# ------------------------------------------------------------------ multilingual minutes
LANG_NAME = {"en": "English", "ja": "Japanese (日本語)"}
KEEP = "未指定"
MD_L = {
    "zh": dict(date="日期", topic="主题", dur="时长", src="来源", video="带字幕视频", note="自动转写 + 全文精调 + 机器翻译,说话人为自动识别(可能有误),请以实际会议为准。",
               summary="概要", topics="议题", decisions="决策", todo="To-do", cols=["完成", "事项", "负责人", "截止", "优先级", "时间点"], risks="风险",
               open="待确认问题", owner="负责人", people="相关人员", pcols=["姓名", "角色", "涉及内容", "待办数"], tr="逐句记录(时间 / 原文 / 译文)", unspec="未指定",
               pri={"高": "高", "中": "中", "低": "低"}),
    "en": dict(date="Date", topic="Topic", dur="Duration", src="Source", video="Subtitled video", note="Auto-transcribed, refined and machine-translated; speakers are identified automatically and may be wrong. Verify against the actual meeting.",
               summary="Summary", topics="Agenda", decisions="Decisions", todo="To-do", cols=["Done", "Task", "Owner", "Due", "Priority", "Time"], risks="Risks",
               open="Open questions", owner="owner", people="People", pcols=["Name", "Role", "Involvement", "To-dos"], tr="Transcript (time / original / translation)", unspec="Unassigned",
               pri={"高": "High", "中": "Medium", "低": "Low"}),
    "ja": dict(date="日付", topic="議題", dur="所要時間", src="ソース", video="字幕付き動画", note="自動文字起こし・全文校正・機械翻訳です。話者は自動判別のため誤りがある場合があります。実際の会議内容と照合してください。",
               summary="概要", topics="アジェンダ", decisions="決定事項", todo="To-do", cols=["完了", "タスク", "担当", "期限", "優先度", "時間"], risks="リスク",
               open="未解決の質問", owner="担当", people="関係者", pcols=["氏名", "役割", "関与内容", "タスク数"], tr="文字起こし(時間 / 原文 / 訳文)", unspec="未定",
               pri={"高": "高", "中": "中", "低": "低"}),
}


def translate_minutes(mn, lang, on_delta=None, src=None):
    """Translate the structured minutes into another language, keeping structure, order, timestamps, names and priority labels.
    on_delta(piece) receives the raw JSON as it streams in (None = start over: a new attempt)."""
    keys = ("title", "summary", "topics", "decisions", "action_items", "risks", "open_questions", "people")
    payload = json.dumps({k: mn[k] for k in keys if k in mn}, ensure_ascii=False)
    sys_p = f"""Translate the string VALUES of this meeting-minutes JSON (currently {lang_name(src) if src else "Chinese"}) into {lang_name(lang)}.
Keep every key, the array order and the array lengths EXACTLY as in the input. Keep unchanged: person names, product/system/team names, abbreviations, timestamps ("ts"), the "priority" values (高/中/低), numeric values, and the literal "{KEEP}".
Translate "due" naturally (e.g. 会后 -> after the meeting). Output the JSON object only."""
    last = None
    for _ in range(2):
        try:
            out = parse_json(llm(sys_p, payload, model=POST_MODEL, max_tokens=9000, effort="low", on_delta=on_delta))
            ok = all(len(out.get(k, [])) == len(mn.get(k, [])) for k in ("action_items", "people", "decisions", "risks", "open_questions", "topics"))
            if not ok: last = "structure mismatch"; continue
            for a_t, a_o in zip(out.get("action_items", []), mn.get("action_items", [])):
                a_t["priority"], a_t["ts"] = a_o.get("priority"), a_o.get("ts")
                if a_o.get("owner") == KEEP: a_t["owner"] = KEEP
                if a_o.get("due") == KEEP: a_t["due"] = KEEP
            for p_t, p_o in zip(out.get("people", []), mn.get("people", [])): p_t["action_items"] = p_o.get("action_items", 0)
            for q_t, q_o in zip(out.get("open_questions", []), mn.get("open_questions", [])):
                if q_o.get("owner") == KEEP: q_t["owner"] = KEEP
            return out
        except Exception as e:      # noqa
            last = e
    raise RuntimeError("minutes translation failed: %s" % last)


def build_md(mn, lang, info, rows=None):
    L = MD_L.get(lang, MD_L["en"]); U = lambda v: L["unspec"] if v in (KEEP, "", None) else v
    md = [f"# {mn.get('title') or info.get('title', '')}", "", f"- **{L['date']}:** {info['date']}", f"- **{L['topic']}:** {mn.get('title') or info.get('title', '')}",
          f"- **{L['dur']}:** {info['dur']}", f"- **{L['src']}:** {info['source']}", f"- **{L['video']}:** `{info['video']}`", f"- {L['note']}", "", f"## {L['summary']}", ""]
    md += [f"- {s}" for s in mn.get("summary", [])]
    if mn.get("topics"):
        md += ["", f"## {L['topics']}"]
        for t in mn["topics"]: md += ["", f"### {t.get('title', '')}"] + [f"- {x}" for x in t.get("points", [])]
    if mn.get("decisions"): md += ["", f"## {L['decisions']}"] + [f"- {d.get('text')} ({d.get('ts', '')})" for d in mn["decisions"]]
    md += ["", f"## {L['todo']}", "", "| " + " | ".join(L["cols"]) + " |", "|" + "---|" * len(L["cols"])]
    md += [f"| [ ] | {a.get('task')} | {U(a.get('owner'))} | {U(a.get('due'))} | {L['pri'].get(a.get('priority'), a.get('priority'))} | {a.get('ts', '')} |" for a in mn.get("action_items", [])]
    if mn.get("risks"): md += ["", f"## {L['risks']}"] + [f"- {r.get('text')} ({r.get('ts', '')})" for r in mn["risks"]]
    if mn.get("open_questions"): md += ["", f"## {L['open']}"] + [f"- {q.get('text')} ({L['owner']}: {U(q.get('owner'))}, {q.get('ts', '')})" for q in mn["open_questions"]]
    if mn.get("people"):
        md += ["", f"## {L['people']}", "", "| " + " | ".join(L["pcols"]) + " |", "|" + "---|" * len(L["pcols"])]
        md += [f"| {p.get('name')} | {p.get('role')} | {p.get('involvement')} | {p.get('action_items', 0)} |" for p in mn["people"]]
    out = "\n".join(md) + "\n"
    if rows:
        tr = ["", f"## {L['tr']}", ""]
        for r in rows: tr += [f"**[{mmss(r['t0'])}]** {r['orig']}  "] + ([f"　{r['zh']}  "] if r.get("zh") else []) + [""]
        out += "\n".join(tr)
    return out
