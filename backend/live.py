"""Live capture -> speech recognition -> cloud translation. Recognition (--asr): "cloud" = cloud speech recognition through
Clarie's relay (lineasr.py; speech only, 15 credits an hour), "local" = Whisper on capable Macs / macOS built-in / SenseVoice on
Windows (Whisper on the CPU there until SenseVoice's model is downloaded), "off" = record only (subtitles come from processing afterwards). Emits events for the dashboard, drives the on-screen overlay,
and records the chosen window to <session>/raw.mp4 (finalized on SIGINT).
Pause / resume (the stop square on the meeting page, then Resume): SIGUSR1 stops the capture, so nothing is recorded while
paused, but this process stays up with its model, transcript and clock; SIGUSR2 starts a new capture into the next segment
(raw.2.mp4, ...). The clock only counts recorded audio, so on finishing the segments are joined into raw.mp4 and the
subtitle times still line up with the video. (Windows: the same commands arrive as lines on stdin, see core.send_ctl.)"""
import argparse, collections, json, os, re, subprocess, sys, threading, time
import numpy as np
import core, sentences
from core import emit, log

SR, CHUNK = 16000, 1600
clock = 0.0            # audio time (s) of the meeting so far; defined before any thread that reads it starts
TARGET = core.target_name()
TARGET_BASE = core.target_lang().split("-")[0]      # "zh-Hans" -> "zh": compared with the language Whisper hears

ap = argparse.ArgumentParser()
ap.add_argument("--session", required=True)
ap.add_argument("--window", type=int, default=0)
ap.add_argument("--mic", action="store_true")
ap.add_argument("--overlay", action="store_true")
ap.add_argument("--lang", default=None)
ap.add_argument("--file", help="simulate from a media file (testing)")
ap.add_argument("--speed", type=float, default=1.0)
ap.add_argument("--seconds", type=float, default=0)
ap.add_argument("--asr", choices=("cloud", "local", "off"), default="local")
args = ap.parse_args()
SD = core.sdir(args.session)
os.makedirs(SD, exist_ok=True)
RAW = os.path.join(SD, "raw.mp4")


def translate_on():
    """Live translation can be switched on/off from the dashboard while recording (stored in meta.json)."""
    return (core.read_meta(args.session) or {}).get("live_translate", True) is not False


GL = core.glossary()[:60]

procs, stop_evt = [], threading.Event()
pause_evt, resume_evt = threading.Event(), threading.Event()
cap = None
segments = [RAW]       # recorded pieces, in order; joined into raw.mp4 at the end


def source():
    global cap
    if args.file:
        import av
        c = av.open(args.file); rs = av.AudioResampler(format="s16", layout="mono", rate=SR); buf, sent, t0 = b"", 0, time.time()
        for fr in c.decode(c.streams.audio[0]):
            for f in rs.resample(fr): buf += f.to_ndarray().tobytes()
            while len(buf) >= CHUNK * 2:
                yield buf[:CHUNK * 2]; buf = buf[CHUNK * 2:]; sent += CHUNK
                d = t0 + sent / SR / args.speed - time.time()
                if d > 0: time.sleep(d)
        return
    while True:
        yield from capture_segment(segments[-1])
        if not pause_evt.is_set() or stop_evt.is_set(): return          # the capture ended by itself (window closed...) or we are finishing
        yield None                                                       # tells the loop below: the audio breaks here, end the line
        emit(ev="paused"); log("paused")
        while not (resume_evt.is_set() or stop_evt.is_set()): time.sleep(0.1)
        if stop_evt.is_set(): return
        pause_evt.clear(); resume_evt.clear()
        segments.append(os.path.join(SD, f"raw.{len(segments) + 1}.mp4"))
        emit(ev="listening"); log("resumed ->", segments[-1])


def capture_segment(path):
    global cap
    cmd = core.helper("capture", "--window", str(args.window), "--record", path) + (["--mic"] if args.mic else [])
    cap = subprocess.Popen(cmd, stdin=core.STDIN_CTL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
    procs.append(cap)
    threading.Thread(target=lambda c=cap: [log(l.decode(errors="ignore").rstrip()) or emit(ev="capture_log", line=l.decode(errors="ignore").rstrip())
                                           for l in iter(c.stderr.readline, b"")], daemon=True).start()
    # A pipe read returns whatever has arrived, often 20-40 ms rather than the 100 ms asked for. Everything downstream counts
    # chunks as CHUNK samples (line length, cut points, timestamps), so hand out exactly CHUNK samples each time; otherwise the
    # clock runs ~2.5x fast and lines are cut after ~4 s of speech, mid-sentence.
    buf = b""
    while True:
        d = cap.stdout.read(CHUNK * 2)
        if not d: break
        buf += d
        while len(buf) >= CHUNK * 2:
            yield buf[:CHUNK * 2]; buf = buf[CHUNK * 2:]
    try: cap.wait(timeout=30)          # the recording of this segment is finalized when capture exits
    except Exception: pass


def join_segments():
    """raw.mp4 + raw.2.mp4 + ... -> raw.mp4. Stream copy when every piece has the same picture size, else re-encoded to the
    first one's size (the window was resized between pieces)."""
    parts = [f for f in segments if os.path.exists(f) and os.path.getsize(f) > 2000]
    if len(segments) < 2: return
    if len(parts) < 2:
        if parts and parts[0] != RAW: os.replace(parts[0], RAW)
        for f in segments[1:]:
            if os.path.exists(f) and f != RAW: os.remove(f)
        return
    emit(ev="status", msg="joining recording")
    import av, imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    sizes = []
    for f in parts:
        try:
            with av.open(f) as c: v = c.streams.video[0]; sizes.append((v.codec_context.width, v.codec_context.height))
        except Exception: sizes.append(None)
    out = os.path.join(SD, "raw.joined.mp4")
    if len(set(sizes)) == 1 and sizes[0]:
        lst = os.path.join(SD, "segments.txt")
        with open(lst, "w") as fh: fh.writelines(f"file '{os.path.abspath(f)}'\n" for f in parts)
        cmd = [ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out]
    else:
        w, h = next(x for x in sizes if x) if any(sizes) else (1280, 720)
        ins = sum((["-i", f] for f in parts), [])
        fl = "".join(f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{i}];" for i in range(len(parts)))
        fl += "".join(f"[v{i}][{i}:a]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=1[v][a]"
        cmd = [ff, "-y", "-loglevel", "error"] + ins + ["-filter_complex", fl, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                                                        "-crf", "20", "-c:a", "aac", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if os.path.exists(os.path.join(SD, "segments.txt")): os.remove(os.path.join(SD, "segments.txt"))
    if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 2000:
        os.replace(out, RAW)
        for f in segments[1:]:
            if os.path.exists(f): os.remove(f)
    else:
        log("joining segments failed, keeping the first one:", r.stderr[-800:])      # the pieces stay in the session folder


# ---------------------------------------------------------------- overlay
overlay = None
if args.overlay:
    overlay = subprocess.Popen(core.helper("overlay"), stdin=subprocess.PIPE); procs.append(overlay)
entries = collections.OrderedDict(); elock = threading.Lock()
SHOW_SENTENCES = 2     # finished lines on screen; below them, the sentence being spoken (original only)


def push_overlay():
    if not overlay or overlay.poll() is not None: return
    shown = [e for k, e in entries.items() if k != "p"][-SHOW_SENTENCES:] + ([entries["p"]] if "p" in entries else [])
    lines = [{"orig": e["orig"], "zh": e.get("zh"), "fin": e["fin"]} for e in shown]
    try: overlay.stdin.write((json.dumps({"lines": lines}, ensure_ascii=False) + "\n").encode()); overlay.stdin.flush()
    except Exception: pass


def setentry(k, **kw):
    with elock:
        e = entries.setdefault(k, {"orig": "", "zh": None, "fin": False}); e.update(kw)
        while len(entries) > SHOW_SENTENCES + 4: entries.popitem(last=False)
        push_overlay()


def dropentry(k, push=True):
    with elock:
        if entries.pop(k, None) is not None and push: push_overlay()


def updentry(k, **kw):
    """Change a line that is still kept (a late or revised translation); never brings back one that has scrolled away."""
    with elock:
        if k in entries: entries[k].update(kw); push_overlay()


# ---------------------------------------------------------------- ASR
ENGINE = "cloud" if args.asr == "cloud" else "none" if args.asr == "off" else core.live_asr_engine()
LOCAL = ENGINE in ("whisper", "sensevoice")      # lines cut here and recognized on this computer
terms = core.glossary()
# Whisper prompt = the previous final line in the same language. It keeps casing/punctuation and carries names along.
# A fixed "Names and terms: ..." prompt made Whisper skip the start of a line: on a 65 s test meeting live recall fell
# to 36% of words (72% without it); the previous line scored as well as no prompt, with properly punctuated text.
prev_line = {}
ASR_MODEL = core.sensevoice_path() if ENGINE == "sensevoice" else core.asr_model()
if ENGINE != "cloud": core.update_meta(args.session, live_engine=ENGINE)


# Language per line. Speakers may switch between Chinese, English and Japanese at any time, so nothing is locked: every
# line is recognized in the language Whisper hears in it, limited to zh / en / ja (short clips are otherwise sometimes
# taken for Korean etc.). On a whole line that guess is reliable; on the 1-2 s an in-progress line starts from it often is
# not, and with the wrong language Whisper does not fail, it *translates* (Japanese speech shown as English). So an
# in-progress line is only shown once Whisper is sure of its language (PARTIAL_SURE_P) or has PARTIAL_SURE_S of audio;
# until then the previous in-progress text stays up and no recognition is spent on it.
# Test (13 min of native ja/en/zh speech, 35 switches): final lines 0/88 wrong; in-progress text in the wrong language
# 7.0% -> 0.4%, with 12% of in-progress updates held back one step. Sticking to the previous language made it worse (40%).
PARTIAL_SURE_P, PARTIAL_SURE_S = 0.9, 2.4


# The language check costs as much as the recognition itself (~0.8 s each on an M-series Mac), and in-progress previews of a
# line run every 1.6 s, so checking every time kept Whisper busy and finished lines waited in line. Now a line's language is
# checked until it is certain, then reused for its later previews, its final recognition and the rest of a line cut at
# MAX_LINE (people switch language at pauses, which start a new line).
line_lang = collections.OrderedDict()


last_lang = [None]      # language of the last finished line


def asr_run(audio, final=True, line=None, guess=False):
    """(text, language), or None for an in-progress clip whose language is still uncertain.
    guess=True (a line's first preview): use the previous line's language instead of checking, so the first words show ~0.8 s
    sooner; it is not remembered for the line, whose language is still checked by the next preview or the final recognition."""
    if ENGINE == "sensevoice":         # language comes with the text, from the same pass: nothing to check first
        text, lang = core.sensevoice_transcribe(audio, ASR_MODEL, args.lang)
        return (text if final else re.sub(r"[。.]$", "", text)), lang     # a line still being spoken has no full stop yet
    lang = args.lang or line_lang.get(line) or (last_lang[0] if guess and not final else None)
    if not lang:
        p = core.whisper_lang_probs(audio, ASR_MODEL)
        if p:
            lang = max(p, key=p.get)
            if not final and p[lang] < PARTIAL_SURE_P and len(audio) / SR < PARTIAL_SURE_S: return None
            if line is not None:
                line_lang[line] = lang
                while len(line_lang) > 50: line_lang.popitem(last=False)
    r = core.whisper_transcribe(audio, ASR_MODEL, language=lang, initial_prompt=prev_line.get(lang))
    return core.whisper_text(r), r.get("language") or lang or ""


if LOCAL:
    emit(ev="status", msg="loading speech model")
    asr_run(np.zeros(SR, dtype=np.float32))
elif ENGINE == "none": log("recording without live subtitles", "(turned off)" if args.asr == "off" else "(no speech model yet: Windows, still downloading)")
emit(ev="status", msg="ready")

# ---------------------------------------------------------------- sentences + translation (backend/sentences.py)
# Recognized lines are pieces cut at short pauses. They are joined into whole sentences first; only whole sentences are
# translated, together with the sentences before them (whose subtitles may then be corrected).
# who translates: Clarie's model / your own endpoint, or the user's own agent when one does Clarie's AI work (Settings)
WORK = core.work_engine()
mode = core.llm_mode() or (WORK if WORK and WORK != "clarie" else None)
live_rows = {}
llock = threading.Lock()
inflight = [0]         # final Whisper lines handed to the recognizer and not back yet
sent_n = 0


def speaking():
    """Audio that may still continue the current sentence is being heard or recognized."""
    return (LOCAL or ENGINE == "cloud") and (globals().get("in_sp", False) or inflight[0] > 0 or bool(cloud and cloud.busy()))


GREY_MAX = 220          # the sentence being spoken shows only its last ~2 lines on screen (CJK characters count double)


def tail(text, limit=GREY_MAX):
    """The end of text that fits in `limit` (CJK = 2), starting at a word boundary, with "…" in front when cut."""
    w = 0
    for i in range(len(text) - 1, -1, -1):
        w += 2 if sentences._CJK.match(text[i]) else 1
        if w > limit:
            rest = text[i + 1:]
            if not sentences._CJK.match(rest[:1] or "a"): rest = rest.split(" ", 1)[-1] if " " in rest else rest
            return "…" + rest.lstrip()
    return text


def show_progress(text):
    if text: setentry("p", orig=tail(text), zh=None, fin=False)
    else: dropentry("p")
    emit(ev="partial", orig=text)


def on_sentence(text, lang, t0, t1):
    global sent_n
    sent_n += 1; k = sent_n
    dropentry("p", push=False)                       # its text is now this sentence; the assembler shows what is left
    same = bool(lang) and lang == TARGET_BASE        # already in the translation language (Chinese meeting, Chinese subtitles)
    on = bool(mode) and translate_on() and not same
    setentry(k, orig=text, zh="…" if on else None, fin=True)
    with llock: live_rows[k] = {"id": k, "t0": round(t0, 2), "t1": round(t1, 2), "orig": text, "zh": "" if same else None, "lang": lang}
    emit(ev="final", id=k, t0=t0, t1=t1, orig=text, lang=lang)
    if same: emit(ev="zh", id=k, zh="", revised=False)       # nothing to translate: the line is final as it is
    if on: tr.add(k, text)


def on_translation(k, z, revised):
    with llock:
        if k in live_rows: live_rows[k]["zh"] = z
    updentry(k, zh=z)
    emit(ev="zh", id=k, zh=z, revised=revised)


asm = sentences.Assembler(lambda: clock, speaking, show_progress, on_sentence)
asm.PER_PIECE = True    # a subtitle ends where the speaker pauses (SILENCE) or after MAX_LINE, in every language
tr = sentences.Translator(TARGET, on_translation, lambda m: emit(ev="error", msg=m), glossary=GL)
# the dashboard is told (no agent named) when lines go to the fallback model; also after the agent is picked mid-meeting
import liveagent
liveagent.on_notice = lambda code: emit(ev="live_translate_notice", code=code)
if WORK and WORK != "clarie" and translate_on():       # the agent starts now, not on the first sentence
    threading.Thread(target=liveagent.warm, args=(WORK, tr.system), daemon=True).start()

# ---------------------------------------------------------------- ASR worker
cond = threading.Condition(); pending = []


def submit(job):
    with cond:
        pending[:] = [j for j in pending if j["final"]]      # an older in-progress clip is out of date either way
        if job["final"]: inflight[0] += 1
        pending.append(job); cond.notify()


def recognize(job):
    res = asr_run(job["audio"], job["final"], job.get("line"), job.get("guess", False))
    if res is None: return                           # in-progress clip, language not certain yet: keep what is shown
    text, lang = res
    if not job["final"]:
        if text.strip(): asm.set_partial(text)
        return
    if not text.strip(): asm.set_partial(""); return
    prev_line[lang] = text; last_lang[0] = lang
    asm.piece(text, lang, job["t0"], job["t1"])


def worker():
    while True:
        with cond:
            while not pending: cond.wait()
            fin = [j for j in pending if j["final"]]
            job = fin[0] if fin else pending[-1]; pending.remove(job)
        try: recognize(job)
        except Exception as e: log("ASR error", e)
        finally:
            if job["final"]:
                with cond: inflight[0] -= 1
                asm.tick()


# macOS built-in recognizer: bin/asr cuts its own phrases; they go through the same sentence assembly as Whisper lines.
# It needs the language up front. With "auto", the first seconds of audio are buffered and checked in Chinese, English and
# Japanese (file mode, in parallel); then one live recognizer starts in the winning language, catches up on the buffered
# audio and continues live.
apple, apple_done = None, threading.Event()
CANDIDATES = ("zh", "en", "ja")
PROBE_FIRST, PROBE_EVERY, PROBE_MAX, PROBE_MIN_SCORE = 12.0, 8.0, 60.0, 2.0
LANG = args.lang if args.lang in CANDIDATES else None
flock, start_lock, pending_pcm = threading.Lock(), threading.Lock(), bytearray()


def apple_reader(p):
    last_partial = 0.0
    for line in p.stdout:
        try: d = json.loads(line)
        except Exception: continue
        t = d.get("t")
        if t == "partial":
            now = time.time()
            if now - last_partial < 0.25: continue       # results arrive word by word; don't flood the UI
            last_partial = now; txt = core.tidy(d.get("text", ""))
            asm.set_partial(txt, voice=True)
        elif t == "final":
            txt = core.tidy(d.get("text", ""))
            if not txt: continue
            asm.piece(txt, LANG, d["t0"], d["t1"])
        elif t == "status": emit(ev="status", msg=d.get("msg", ""))
        elif t == "error": emit(ev="error", msg="speech recognition: " + d.get("msg", ""))
        elif t == "done": break
    apple_done.set()


def start_apple(lang):
    """Start the live recognizer and hand it everything recorded so far (it then continues with live audio)."""
    global apple, LANG
    with start_lock:                                  # the detector thread and the end of the meeting may both get here
        if apple is not None: return
        _start_apple(lang)


def _start_apple(lang):
    global apple, LANG
    p = subprocess.Popen(core.apple_asr_cmd("stream", lang), stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    p.stdout = __import__("io").TextIOWrapper(p.stdout, encoding="utf-8")
    procs.append(p)
    threading.Thread(target=apple_reader, args=(p,), daemon=True).start()
    with flock:
        LANG = lang
        if pending_pcm: p.stdin.write(bytes(pending_pcm)); pending_pcm.clear()
        apple = p


def detect_live():
    """Check the buffered start of the meeting until one language clearly wins (or give up after PROBE_MAX)."""
    emit(ev="status", msg="detecting meeting language")
    nxt, lang = PROBE_FIRST, None
    while lang is None:
        if stop_evt.is_set() or source_done.is_set(): return     # meeting ended first: the shutdown path decides
        if clock < nxt: time.sleep(0.3); continue
        with flock: pcm = bytes(pending_pcm)
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        best, scores = core.detect_lang(audio, SR, CANDIDATES, seconds=len(audio) / SR, with_scores=True)
        if scores.get(best, 0) >= PROBE_MIN_SCORE: lang = best
        elif clock >= PROBE_MAX: lang = best if scores.get(best, 0) > 0 else "en"
        nxt = clock + PROBE_EVERY
    log("live language detection ->", lang)
    emit(ev="lang", lang=lang); emit(ev="status", msg="recording")
    start_apple(lang)


def apple_feed(raw):
    with flock:
        if apple is None: pending_pcm.extend(raw); return True       # still detecting: keep the audio for the recognizer
        try: apple.stdin.write(raw); return True
        except Exception: return False


source_done = threading.Event()
cloud = None


def cloud_stopped(code, why=""):
    """Cloud subtitles ended for this meeting (no credits, no paid plan, or the service can't be reached): keep recording
    without live subtitles; the recording is transcribed after the meeting (live_incomplete)."""
    global ENGINE
    ENGINE = "none"
    core.update_meta(args.session, live_incomplete=True, live_asr_stop=code)
    asm.set_partial("")
    emit(ev="live_asr_stopped", code=code, why=why)


if ENGINE == "cloud":
    import cloudasr, lineasr
    cloud = lineasr.LineASR(args.session, on_line=lambda t, t0, t1: asm.piece(core.tidy(t), cloudasr.lang_of(t), t0, t1) if core.tidy(t) else None,
                            on_stop=cloud_stopped, on_status=lambda m: emit(ev="status", msg=m),
                            on_charged=lambda c: emit(ev="credits", credits=c), hotwords=terms)
elif ENGINE == "apple":
    apple = None
    if LANG: start_apple(LANG)
    else: threading.Thread(target=detect_live, daemon=True).start()
else:
    threading.Thread(target=worker, daemon=True).start()


def on_signal(*_):
    stop_evt.set()
    if cap:
        try: core.send_ctl(cap, "stop")
        except Exception: pass


def on_pause(*_):
    if pause_evt.is_set() or stop_evt.is_set(): return
    pause_evt.set()
    if cap:
        try: core.send_ctl(cap, "stop")
        except Exception: pass


def on_resume(*_):
    if pause_evt.is_set(): resume_evt.set()


core.on_ctl(on_signal, on_pause, on_resume)

# ---------------------------------------------------------------- segmentation (energy VAD)
# Loudness is measured every 30 ms (FRAME). The speech threshold follows the noise floor of the last 8 s (20th percentile of
# frame loudness, x2.5), so a noisy line (room mic, own mic, a noisy participant) still has pauses. Its lower limit follows how
# loud the audio is: 15% of the loudest 5% of the last 8 s, between 0.0015 and 0.008. A fixed 0.008 (-42 dBFS) took most of a
# quietly played meeting for silence: a YouTube talk at ~-48 dBFS kept 7 of 29 stretches of speech (16 of 86 s); the rest
# were dropped as too short, so subtitles came late and with long gaps. At normal levels the limit is 0.008, as before.
# A line ends after SILENCE of continuous quiet; one that reaches MAX_LINE is cut at its quietest moment in the last CUT_BACK s
# and the rest carries over to the next line. Each line is one subtitle (see SENTENCE_PER_LINE below).
FRAME = 480                                   # 30 ms at 16 kHz
FD = FRAME / SR
MAX_LINE, SILENCE, FLOOR_PCT, FLOOR_X = 5.0, 0.6, 20, 2.5
MIN_THR, MAX_THR, LOUD_PCT, LOUD_X = 0.0015, 0.008, 95, 0.15
CUT_BACK, CUT_WIN = 2.0, 1                    # a line at MAX_LINE is cut at its quietest CUT_WIN frames in the last CUT_BACK s
# cloud: no in-progress previews, so a line is shown ~1.5 s after it was cut; shorter lines make up for that. Its cut looks for
# 150 ms of quiet: a single quiet frame is often inside a word, whose other half the recognizer then guesses.
FIRST_LINE = MAX_LINE                         # MAX_LINE for the first line after a pause
if ENGINE == "cloud": MAX_LINE, FIRST_LINE, CUT_BACK, CUT_WIN = 4.0, 3.3, 1.5, 5
FIRST_PREVIEW, PREVIEW_EVERY = 0.7, 1.2      # s of speech before a line's first preview; s between later previews
PREVIEW_QUIET = 0.3                           # s of quiet after which no new in-progress preview is started
MIN_SPEECH = int(0.3 / FD)                    # frames of speech a line needs (shorter: a click or a cough)
clock = 0.0
hist = collections.deque(maxlen=int(8 / FD))
preroll = collections.deque(maxlen=int(0.3 / FD))
carry = np.zeros(0, dtype=np.float32)
line_no = 0                                   # one per stretch of speech between pauses (its language is checked once)
utt, urms, in_sp, silent, nsp, last_partial, t_start, n = [], [], False, 0.0, 0, 0.0, 0.0, 0
previewed = False                             # the current line has had its first preview
limit = FIRST_LINE                            # where the current line is cut


last_level = -1


def level_of(raw):
    """0..4 from one 100 ms chunk: 0 below -40 dBFS (room noise), then a step per 7 dB."""
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    db = 10 * np.log10(float(np.mean(x * x)) + 1e-12)
    return int(max(0, min(4, (db + 40) / 7 + (1 if db > -40 else 0))))


def submit_line(chunks, t0, t1):
    global n
    if cloud: return cloud.line(np.concatenate(chunks), t0, t1)
    n += 1; submit({"final": True, "id": n, "line": line_no, "audio": np.concatenate(chunks), "t0": t0, "t1": t1})


def ticker():
    while True: asm.tick(); time.sleep(0.2)


threading.Thread(target=ticker, daemon=True).start()
emit(ev="listening")
for raw in source():
    if raw is None:                    # paused: the audio breaks here, so the line being spoken ends now
        if LOCAL or ENGINE == "cloud":
            if in_sp and nsp >= MIN_SPEECH: submit_line(utt, t_start, clock)
            else: asm.set_partial("")
            in_sp, utt, urms, silent, nsp = False, [], [], 0.0, 0
            preroll.clear(); carry = np.zeros(0, dtype=np.float32)
        continue
    lv = level_of(raw)                 # the page's voice wave (dots when quiet); only sent when it changes
    if lv != last_level: last_level = lv; emit(ev="level", v=lv)
    if ENGINE == "none":               # recording only: subtitles come from processing afterwards
        clock += len(raw) / 2 / SR
        if stop_evt.is_set() or (args.seconds and clock >= args.seconds): break
        continue
    if ENGINE == "apple":
        clock += len(raw) / 2 / SR
        if not apple_feed(raw): emit(ev="error", msg="speech recognition stopped (see live.log)"); break
        if stop_evt.is_set() or (args.seconds and clock >= args.seconds): break
        continue
    xs = np.concatenate([carry, np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0])
    nfr = len(xs) // FRAME; carry = xs[nfr * FRAME:]
    for j in range(nfr):
        x = xs[j * FRAME:(j + 1) * FRAME]
        clock += FD
        rms = float(np.sqrt(np.mean(x * x)))
        hist.append(rms)
        if len(hist) >= 30:
            floor, loud = np.percentile(hist, (FLOOR_PCT, LOUD_PCT))
            thr = max(float(floor) * FLOOR_X, min(MAX_THR, max(MIN_THR, float(loud) * LOUD_X)))
        else: thr = MAX_THR
        sp = rms > thr
        if sp and not in_sp:
            in_sp, utt, urms, silent, nsp, last_partial = True, list(preroll), [0.0] * len(preroll), 0.0, 0, clock
            line_no += 1; previewed, limit = False, FIRST_LINE
            t_start = clock - len(utt) * FD
        if in_sp:
            utt.append(x); urms.append(rms)
            if sp: silent, nsp = 0.0, nsp + 1
            else: silent += FD
            length = len(utt) * FD
            if silent >= SILENCE - 1e-9:
                if nsp >= MIN_SPEECH: submit_line(utt, t_start, clock - silent)
                else: asm.set_partial("")
                in_sp, utt, urms = False, [], []
            elif length >= limit:
                limit = MAX_LINE
                k0 = max(1, len(utt) - int(CUT_BACK / FD))
                k = k0 + int(np.argmin(np.convolve(urms[k0:], np.ones(CUT_WIN), "valid"))) + CUT_WIN // 2
                t_cut = t_start + k * FD
                if nsp >= MIN_SPEECH: submit_line(utt[:k], t_start, t_cut)
                t_start, utt, urms, silent, last_partial, previewed = t_cut, utt[k:], urms[k:], 0.0, clock, False
                nsp = sum(1 for r_ in urms if r_ > thr)
            elif LOCAL and silent < PREVIEW_QUIET and (length >= FIRST_PREVIEW if not previewed else clock - last_partial >= PREVIEW_EVERY):
                # first words early, then every PREVIEW_EVERY; none once the speaker has paused: the line is probably about
                # to end, and its final recognition should not have to wait for a preview that is already out of date
                last_partial = clock
                submit({"final": False, "line": line_no, "guess": not previewed, "audio": np.concatenate(utt)})
                previewed = True
        else: preroll.append(x)
    if stop_evt.is_set() or (args.seconds and clock >= args.seconds): break

if in_sp and nsp >= MIN_SPEECH and (LOCAL or ENGINE == "cloud"): submit_line(utt, t_start, clock)
source_done.set()
if cloud and ENGINE == "cloud":
    emit(ev="status", msg="finishing subtitles")
    cloud.end()
    if cloud.incomplete: core.update_meta(args.session, live_incomplete=True)
if ENGINE == "apple":
    if apple is None and pending_pcm:                # meeting ended before the language was decided: decide now
        audio = np.frombuffer(bytes(pending_pcm), dtype=np.int16).astype(np.float32) / 32768.0
        start_apple(core.detect_lang(audio, SR, CANDIDATES, seconds=len(audio) / SR))
    if apple is not None:
        try: apple.stdin.close()
        except Exception: pass
        apple_done.wait(timeout=30)
emit(ev="status", msg="stopping")
if cap:
    try: core.send_ctl(cap, "stop"); cap.wait(timeout=30)
    except Exception: pass
end = time.time() + 40
while time.time() < end:
    with cond:
        if not pending and not inflight[0]: break
    time.sleep(0.2)
asm.flush(); tr.stop(timeout=60)
liveagent.close()
rows = [live_rows[k] for k in sorted(live_rows)]
json.dump(rows, open(os.path.join(SD, "live_cues.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
if overlay and overlay.poll() is None: overlay.terminate()
join_segments()
emit(ev="live_done", cues=len(rows), duration=round(clock, 1), has_video=os.path.exists(RAW) and os.path.getsize(RAW) > 2000)
os._exit(0)
