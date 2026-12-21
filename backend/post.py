"""Post-processing pipeline for one session ("Follow up"):
prep -> asr (recordings: the live transcript; imported files: transcribe them; then who spoke: the microphone track and the meeting
window's screenshots, speakers.py) -> refine (full-context correction, plus translation when a language was picked) -> burn (the
meeting's video) -> minutes (summary, decisions, to-dos, people, in the meeting's own language; then earlier meetings' to-dos are
brought up to date from this one, todo_sync.py) -> archive.

Languages: everything is first made in the meeting's original language (orig_lang): cues.json, minutes.json, todos.json.
A translation language adds cues.<l>.json (one translated line per cue) and minutes.<l>.json. --add-lang <l> adds a language to a
finished meeting without transcribing it again."""
import argparse, json, os, re, subprocess, sys, time, shutil, datetime, threading
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import core, dates, speakers, todo_sync, notes, localagent
import todos as TD
from core import emit, log, mmss

ap = argparse.ArgumentParser()
ap.add_argument("--session", required=True)
ap.add_argument("--source", help="process this media file instead of <session>/raw.mp4")
ap.add_argument("--skip-burn", action="store_true")
ap.add_argument("--burn-only", action="store_true", help="only create a copy with burned-in subtitles (Export)")
ap.add_argument("--lang", help="--burn-only: the subtitle language (the original only when it's the meeting's own language)")
ap.add_argument("--add-lang", help="translate a finished meeting's subtitles and minutes into this language")
args = ap.parse_args()
SID, SD = args.session, core.sdir(args.session)
META0 = core.read_meta(SID) or {}
FOLLOW = META0.get("follow_lang") if META0.get("follow_lang") in core.MINUTES_LANGS else None   # translation picked on Follow up
J = lambda name: os.path.join(SD, name)
if META0.get("target_lang") in core.TARGETS: os.environ["MP_TARGET"] = META0["target_lang"]   # older meetings: their subtitle font
RAW, CLEAN = os.path.join(SD, "raw.mp4"), os.path.join(SD, "clean.mp4")
SRC = args.source or (RAW if os.path.exists(RAW) or not os.path.exists(CLEAN) else CLEAN)
T0 = time.time()
STAGES = ["prep", "asr", "refine", "burn", "minutes", "archive"]


def stage(name, pct, msg=""):
    if args.burn_only: return          # exporting a subtitled copy leaves the meeting's own state alone
    st = {n: {"state": "done" if STAGES.index(n) < STAGES.index(name) else "idle", "pct": 1.0 if STAGES.index(n) < STAGES.index(name) else 0.0}
          for n in STAGES}
    st[name] = {"state": "running" if pct < 1 else "done", "pct": round(pct, 3), "msg": msg}
    core.update_meta(SID, stages=st, stage=name, status="processing")
    emit(ev="stage", stage=name, pct=round(pct, 3), msg=msg)


def fail(msg):
    core.update_meta(SID, status="error", error=msg)
    emit(ev="error", msg=msg); sys.exit(1)


def translate_cues(rows, L, progress=None, only=None):
    """One translated line per cue, in L (only the lines in `only` when given; the others stay empty). Each request shows the
    lines to translate numbered, in order, among a few unnumbered neighbours for context. A batch may come back with some lines
    missing (the model skips short fragments like "Need to." or stops early), so the lines still empty get one more pass of their
    own; whatever fails both times stays empty."""
    name = core.lang_name(L)
    sys_p = f"""You translate the subtitles of a business meeting into {name}.
You receive an excerpt of the transcript. Numbered lines ("N: text") are the ones to translate; indented lines are only context.
For EACH numbered line output:
<c id="N"><t>{name} subtitle</t></c>
Natural, concise spoken {name}; if a line is already in {name}, keep it. Translate every numbered line, even a short or unfinished
fragment (translate it as the same fragment). Keep product/code names, abbreviations and person names in their original form.
No explanations. Output only the <c> elements."""
    B = 40; out = [""] * len(rows)          # 40 lines per request: fewer round trips than 20 (a 26-min meeting: ~24 s instead of ~31 s)
    todo = [i for i in (range(len(rows)) if only is None else only) if 0 <= i < len(rows) and (rows[i].get("orig") or "").strip()]

    def one(chunk):
        want = set(chunk)
        near = sorted({j for i in chunk for j in range(max(0, i - 3), min(len(rows), i + 3))})
        text = "\n".join(f"{j}: {rows[j]['orig']}" if j in want else f"  {rows[j]['orig']}" for j in near)
        best = {}
        for _ in range(2):
            try:
                got = core.parse_items(core.llm(sys_p, f"Transcript excerpt:\n{text}", max_tokens=8000, effort="low"), bare="t")
                got = {k: v for k, v in got.items() if k in want and v[1]}
                if len(got) > len(best): best = got
                if len(best) >= len(chunk) * 0.8: break
            except Exception as e:
                log("translate retry", e)
        return best

    for pass_ in range(2):
        chunks = [todo[k:k + B] for k in range(0, len(todo), B)]
        done = 0
        with ThreadPoolExecutor(4) as ex:
            for got in ex.map(one, chunks):
                for k, (_, t) in got.items(): out[k] = t
                done += 1
                if progress and pass_ == 0: progress(done / max(1, len(chunks)))
        todo = [i for i in todo if not out[i]]
        if not todo: break
        log("translate: %d line(s) came back empty, asking again" % len(todo) if pass_ == 0 else "translate: %d line(s) left untranslated" % len(todo))
    return out


def write_md_files(mins, rows_by_lang, info, archive_name=None):
    """minutes.md (original language) and minutes.<l>.md, each with the transcript in that language; copied to the archive."""
    for l, m_ in mins.items():
        fn = "minutes.md" if l == BASE else f"minutes.{l}.md"
        open(J(fn), "w", encoding="utf-8").write(core.build_md(m_, l if l in core.MD_L else "en", info, rows_by_lang.get(l)))
        if archive_name: shutil.copy(J(fn), os.path.join(core.ARCHIVE, archive_name + (".md" if l == BASE else f".{l}.md")))


def with_tr(rows, tr):
    return [dict(r, zh=(tr[i] if tr and i < len(tr) else "")) for i, r in enumerate(rows)]


if args.add_lang:      # ---------------------------------------------- add a language to a finished meeting
    L = args.add_lang

    def fail(msg):        # the meeting itself is still done; only the new language is missing
        core.update_meta(SID, status="done", error=msg); emit(ev="error", msg=msg); sys.exit(1)

    def stage(name, pct, msg=""):
        core.update_meta(SID, status="processing", stage=name, stages={name: {"state": "running" if pct < 1 else "done", "pct": round(pct, 3), "msg": msg}})
        emit(ev="stage", stage=name, pct=round(pct, 3), msg=msg)

    if L not in core.MINUTES_LANGS: fail("unknown language: " + L)
    stage("refine", 0.02, core.lang_name(L))
    try:
        rows = json.load(open(J("cues.json"), encoding="utf-8")); base_mn = json.load(open(J("minutes.json"), encoding="utf-8"))
    except Exception: fail("这场会议还没有跟进结果 / This meeting hasn't been followed up yet.")
    BASE = META0.get("base_lang") or "zh"                       # older meetings wrote their first minutes in Chinese
    ORIG = META0.get("orig_lang") or core.orig_lang(rows, META0.get("lang") or BASE)
    free = core.free_lang(L, ORIG)
    if not core.work_engine(): fail("SIGN_IN")
    if not free and core.paid_work() and (core.cloud_credits() or 0) < core.TRANSLATION_COST: fail("INSUFFICIENT_CREDITS")
    # The minutes (what the page shows first, streamed as they're written) and the subtitles are translated at the same
    # time: one request for the minutes, the subtitle batches share the other slots. One after the other, the minutes
    # only started once every subtitle batch was done (~35 s into a 26-minute meeting).
    mres = {}

    def minutes_job():
        try:
            live = core.delta_batcher(lambda ev: emit(**ev), L, proc=True)
            mres["mn"] = core.translate_minutes(base_mn, L, on_delta=live, src=BASE); live.flush()
        except Exception as e: mres["err"] = e
    mt = threading.Thread(target=minutes_job, daemon=True)
    if L != BASE: mt.start()
    if L != ORIG:          # subtitles: the original language needs no translation
        tr = translate_cues(rows, L, lambda f: stage("refine", 0.05 + 0.9 * f, core.lang_name(L)))
        if rows and not any(tr): fail("翻译失败,请稍后重试 / Translation failed, please try again.")
        json.dump(tr, open(J(f"cues.{L}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    stage("minutes", 0.1, core.lang_name(L))
    if L == BASE: mn_l = base_mn
    else:
        mt.join()
        if isinstance(mres.get("err"), core.CreditError): fail("INSUFFICIENT_CREDITS")
        if "mn" not in mres: log("minutes translation failed", mres.get("err")); fail("翻译纪要失败,请稍后重试 / Couldn't translate the minutes, please try again.")
        mn_l = mres["mn"]
        json.dump(mn_l, open(J(f"minutes.{L}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if not free:
        try: core.charge_translation(SID, L)
        except core.CreditError: fail("INSUFFICIENT_CREDITS")
        except Exception as e: log("translation charge failed", e)
    try:
        date = (META0.get("started") or "")[:10]
        info = {"title": META0.get("title", ""), "date": date, "dur": mmss(META0.get("duration") or 0), "source": META0.get("window_title", ""), "video": META0.get("final_video") or "-"}
        tr = None if L == ORIG else json.load(open(J(f"cues.{L}.json"), encoding="utf-8"))
        arc = META0.get("archive")
        write_md_files({L: mn_l}, {L: with_tr(rows, tr)}, info)
        if arc and os.path.isdir(os.path.dirname(arc)) and L != BASE: shutil.copy(J(f"minutes.{L}.md"), arc[:-3] + f".{L}.md")
    except Exception as e: log("writing minutes file failed", e)
    langs = [l for l in core.MINUTES_LANGS if l == BASE or os.path.exists(J(f"minutes.{l}.json"))]
    core.update_meta(SID, status="done", error="", follow_lang=L, orig_lang=ORIG, langs=langs, stages={})
    if not free: emit(ev="credits")
    emit(ev="done", session=SID, title=META0.get("title", "")); sys.exit(0)


if not os.path.exists(SRC): log("recording not found:", SRC); fail("找不到录制文件,请重新导入或录制。")


def live_rows():
    """A meeting that already has a transcript is not transcribed again, which took longer than people want to wait: a recording
    has the live recognizer's (live_cues.json), and a meeting followed up before (an imported file too) has the one that run
    made (raw_cues.json). Only a first follow-up of an imported file transcribes."""
    if args.burn_only: return []
    lc = []
    # (not when live subtitles stopped partway, e.g. cloud credits ran out: then the whole recording is transcribed)
    for fn in (() if META0.get("source") or META0.get("live_incomplete") else ("live_cues.json",)) + ("raw_cues.json",):
        try: lc = json.load(open(J(fn), encoding="utf-8"))
        except Exception: lc = []
        if lc: break
    out = []
    for r in lc:
        text = core.tidy(r.get("orig") or "")
        if text and r.get("t1", 0) > r.get("t0", 0): out.append({"t0": float(r["t0"]), "t1": float(r["t1"]), "orig": text, "lang": r.get("lang") or ""})
    return out


LIVE = live_rows()
stage("prep", 0.02, "starting")          # resets the progress display right away (old run's states are cleared)

# ------------------------------------------------------------------ 1. prep
import av, imageio_ffmpeg
FF = imageio_ffmpeg.get_ffmpeg_exe()
stage("prep", 0.1, "reading recording")
c = av.open(SRC)
n_aud = len(c.streams.audio); has_video = len(c.streams.video) > 0
W = c.streams.video[0].codec_context.width if has_video else 0
H = c.streams.video[0].codec_context.height if has_video else 0
dur = float(c.duration / 1e6) if c.duration else 0.0
c.close()
core.update_meta(SID, no_audio=n_aud == 0)      # the app hides "Follow up" for these: running it again can't help
if n_aud == 0: fail("录制文件里没有声音,请检查后重新导入或录制。")
cmd = [FF, "-v", "error", "-i", SRC]
if n_aud >= 2: cmd += ["-filter_complex", "[0:a:0][0:a:1]amix=inputs=2:duration=longest:normalize=0[a]", "-map", "[a]"]
cmd += ["-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
audio = np.zeros(0 if LIVE else int(dur * 16000), dtype=np.float32) if (args.burn_only and dur) or LIVE else \
    np.frombuffer(subprocess.run(cmd, stdout=subprocess.PIPE, check=True).stdout, dtype=np.float32)
dur = dur or len(audio) / 16000
core.update_meta(SID, duration=round(dur, 1), has_video=has_video)
stage("prep", 1.0, "%.1f min of audio" % ((len(audio) / 16000 or dur) / 60))

FINAL = os.path.join(SD, "final.mp4")
same = lambda x, y: os.path.abspath(x) == os.path.abspath(y)


def track_rms(i, hop=0.05, sr=8000):
    """Loudness of audio track i, one value per `hop` seconds (decoded in chunks, so a long meeting doesn't fill memory)."""
    n = int(hop * sr); step = n * 4; out = []; buf = b""
    p = subprocess.Popen([FF, "-v", "error", "-i", SRC, "-map", f"0:a:{i}", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], stdout=subprocess.PIPE)
    while chunk := p.stdout.read(step * 2000):
        buf += chunk; k = len(buf) // step
        if k: out.append(np.sqrt((np.frombuffer(buf[:k * step], dtype=np.float32).reshape(k, n) ** 2).mean(1))); buf = buf[k * step:]
    p.wait()
    return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)


def my_voice(hop=0.05):
    """When/whether the user spoke. A recording made with the microphone on has it as its own audio track next to the
    meeting app's (capture.swift: track 0 = the app, track 1 = the mic). The user is speaking where the mic is loud and the
    app is quiet: meeting apps don't play your own voice back, and when others talk the mic only hears them faintly through
    the speakers. Saved to speakers.json, because raw.mp4 (the only file with the tracks apart) is removed once the
    follow-up is done. Returns {"me": [[t0, t1], ...]} or None when the microphone wasn't recorded."""
    f = J("speakers.json")
    if not (n_aud >= 2 and META0.get("mic") and not META0.get("source") and same(SRC, RAW)):
        try: return json.load(open(f, encoding="utf-8"))
        except Exception: return None
    try:
        app, mic = track_rms(0, hop), track_rms(1, hop); L = min(len(app), len(mic)); app, mic = app[:L], mic[:L]
        def level(x):                       # a track's speaking level: loud frames, above its own noise floor
            act = x[x > max(1e-4, float(np.percentile(x, 10)) * 3)] if len(x) else x
            return float(np.percentile(act, 90)) if len(act) > 20 else 0.0
        lm, la = level(mic), level(app)
        me = (mic / lm > 0.2) & (mic / lm > 2 * app / max(la, 1e-6)) if lm else np.zeros(L, dtype=bool)
        spans, i = [], 0
        while i < L:                        # frames -> stretches, bridging pauses under 0.3 s; stretches under 0.3 s are noise
            if not me[i]: i += 1; continue
            j = last = i
            while j < L and j - last <= 6:
                if me[j]: last = j
                j += 1
            if (last + 1 - i) * hop >= 0.3: spans.append([round(i * hop, 2), round((last + 1) * hop, 2)])
            i = j
        out = {"me": spans, "mic_level": round(lm, 5)}
        json.dump(out, open(f, "w", encoding="utf-8"))
        log("my voice: %d stretches, %.0f s" % (len(spans), sum(b - a for a, b in spans)))
        return out
    except Exception as e:
        log("speaker detection failed:", e); return None


def tag_speakers(rows, voice):
    """spk = "me" on lines mostly said while the user was speaking, "other" on the rest (only when the mic was recorded)."""
    if not voice: return
    spans = voice.get("me") or []
    for r in rows:
        ov = sum(max(0.0, min(b, r["t1"]) - max(a, r["t0"])) for a, b in spans)
        r["spk"] = "me" if ov >= 0.5 * max(0.1, r["t1"] - r["t0"]) else "other"


# The saved video is compressed: a meeting window is mostly still, so H.264 at CRF 28 and 15 fps keeps names and shared
# slides readable at a fraction of the recording's size (capture.swift writes ~4 Mbps / 30 fps, about 1.8 GB an hour;
# this is typically 150-400 MB). MP_VIDEO_CRF changes the quality (lower = better and bigger); MP_VIDEO_COMPRESS=0 turns it off.
VIDEO_CRF = os.environ.get("MP_VIDEO_CRF", "28")
VIDEO_FPS = 15
VIDEO_MAX = (1920, 1080)
LEAN_BPS = 1_200_000          # a source already under this (an earlier compressed clean.mp4, a lean import) is copied, not re-encoded


def should_compress():
    """Re-encode the picture unless the source is already small: encoding it again would only lose quality."""
    if os.environ.get("MP_VIDEO_COMPRESS", "1") == "0" or not dur: return False
    try: return os.path.getsize(SRC) * 8 / dur > LEAN_BPS
    except OSError: return False


def keep_clean():
    """clean.mp4 is the meeting's video: the recording without burned-in subtitles (all audio tracks mixed into one so every
    player hears everyone) plus the original-language subtitles as a switchable text track (the CC menu in QuickTime, IINA, VLC).
    The picture is compressed (see VIDEO_CRF) unless the source is already lean; if that encode fails it is stream-copied.
    The app plays it and draws its own subtitles (CC button). Rewritten on every run, so the subtitle track follows the current
    translation. Returns True when clean.mp4 exists."""
    if not has_video or same(SRC, FINAL): return False      # never from a subtitled video (older meetings only have that)
    srt = os.path.join(SD, "bilingual.srt"); has_srt = os.path.exists(srt)
    tmp = os.path.join(SD, "clean.new.mp4")
    base = [FF, "-y", "-v", "error", "-progress", "pipe:1", "-i", SRC] + (["-i", srt] if has_srt else [])
    if n_aud >= 2: base += ["-filter_complex", "[0:a:0][0:a:1]amix=inputs=2:duration=longest:normalize=0[a]", "-map", "0:v:0", "-map", "[a]", "-c:a", "aac", "-b:a", "128k"]
    else: base += ["-map", "0:v:0", "-map", "0:a:0", "-c:a", "copy" if same(SRC, CLEAN) else "aac"] + ([] if same(SRC, CLEAN) else ["-b:a", "128k"])
    if has_srt: base += ["-map", "1:s", "-c:s", "mov_text", "-metadata:s:s:0", "handler_name=Original", "-metadata:s:s:0", "title=Original"]
    mw, mh = VIDEO_MAX
    small = ["-vf", f"scale='min({mw},iw)':'min({mh},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,fps={VIDEO_FPS}",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF, "-pix_fmt", "yuv420p", "-x264-params", "keyint=150:min-keyint=15"]
    tries = ([small] if should_compress() else []) + [["-c:v", "copy"]]
    err = b""
    for i, v in enumerate(tries):
        msg = "compressing video" if v is small else "saving video"
        p = subprocess.Popen(base + v + ["-movflags", "+faststart", tmp], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True); last = 0
        for line in p.stdout:
            if line.startswith("out_time_us=") and dur and time.time() - last > 1:
                try: stage("burn", round(0.1 + 0.85 * min(1.0, int(line.split("=")[1]) / 1e6 / dur), 3), msg); last = time.time()
                except ValueError: pass
        err = p.stderr.read()
        if p.wait() == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 2000:
            before = os.path.getsize(SRC); after = os.path.getsize(tmp)
            log("clean.mp4: %s, %.0f MB -> %.0f MB" % ("compressed" if v is small else "copied", before / 1e6, after / 1e6))
            os.replace(tmp, CLEAN); return True
        log("writing clean.mp4 failed%s:" % (" (compressing; trying a plain copy)" if i < len(tries) - 1 else ""), err[-800:])
        if os.path.exists(tmp): os.remove(tmp)
    return os.path.exists(CLEAN)


def poster(video):
    """Poster frame: the first frame is often black, so grab one from ~10% in."""
    try:
        at = max(0.5, min(dur * 0.1, 30)) if dur else 1.0
        subprocess.run([FF, "-y", "-v", "error", "-ss", "%.2f" % at, "-i", video, "-frames:v", "1", "-vf", "scale=960:-2",
                        os.path.join(SD, "poster.jpg")], timeout=60)
    except Exception: pass


def save_video():
    """The meeting's video step: write clean.mp4 (compressed, see keep_clean). A copy with burned-in subtitles is only made on request
    (Export, --burn-only); an earlier export is removed here because its subtitles may no longer match. Returns the video path or ""."""
    stage("burn", 0.1, "saving video")
    if keep_clean():
        if os.path.exists(FINAL) and not same(SRC, FINAL): os.remove(FINAL)
        poster(CLEAN); stage("burn", 1.0, "done"); return CLEAN
    if os.path.exists(FINAL): stage("burn", 1.0, "done"); return FINAL      # older meeting: only the subtitled video is left
    stage("burn", 1.0, "skipped"); return ""


def drop_raw():
    """raw.mp4 is only removed once clean.mp4 (the same recording) is safely written."""
    if not args.source and os.path.exists(RAW) and os.path.exists(CLEAN): os.remove(RAW)


def export_video(rows, font=None):
    """Burn the subtitles (original, plus a translation in r["zh"]) into a copy for sharing (final.mp4). Progress goes out as 'export' events."""
    ass = os.path.join(SD, "bilingual.ass"); core.write_ass(rows, ass, W, H, font)
    assf = core.ff_filter_path(ass)
    cmd = [FF, "-y", "-v", "error", "-progress", "pipe:1", "-i", SRC]
    if n_aud >= 2: cmd += ["-filter_complex", f"[0:v:0]ass={assf}[v];[0:a:0][0:a:1]amix=inputs=2:duration=longest:normalize=0[a]", "-map", "[v]", "-map", "[a]"]
    else: cmd += ["-filter_complex", f"[0:v:0]ass={assf}[v]", "-map", "[v]", "-map", "0:a:0"]
    tmp_out = os.path.join(SD, "final.new.mp4")
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", tmp_out]
    emit(ev="export", pct=0.0)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True); last = 0
    for line in p.stdout:
        if line.startswith("out_time_us=") and dur and time.time() - last > 0.5:
            try: emit(ev="export", pct=round(min(0.99, int(line.split("=")[1]) / 1e6 / dur), 3)); last = time.time()
            except ValueError: pass
    if p.wait() != 0 or not os.path.exists(tmp_out):
        if os.path.exists(tmp_out): os.remove(tmp_out)
        return False
    os.replace(tmp_out, FINAL); return True


if args.burn_only:      # "Export with subtitles": a copy with burned-in subtitles for sharing; no AI calls, no credits
    if not has_video or same(SRC, FINAL): emit(ev="export", pct=-1, msg="no video to export"); sys.exit(1)
    rows = json.load(open(J("cues.json"), encoding="utf-8")); L = args.lang; font = None
    if META0.get("base_lang"):          # followed up with separate languages: add the chosen translation (none for the original)
        try: tr = json.load(open(J(f"cues.{L}.json"), encoding="utf-8")) if L else None
        except Exception: tr = None
        rows = with_tr(rows, tr); font = core.TARGETS.get(core.tcode(L or ""), (0, 0, None))[2] if tr else "Hiragino Sans"
    ok = export_video(rows, font)
    if ok: core.update_meta(SID, export_lang=L or "")
    emit(ev="export", pct=1.0 if ok else -1, msg="" if ok else "video encoding failed"); sys.exit(0 if ok else 1)


# ------------------------------------------------------------------ 1b. fail fast if the LLM is unusable
# (Clarie's model, or the user's own agent when it does the work: core.work_engine; not signed in to it is reported as such)
if not core.work_engine():
    fail("请先登录(左下角),然后点「重新处理」")
log("AI work by:", core.work_engine())
try:
    core.llm("Reply with OK.", "ping", model=core.POST_MODEL, max_tokens=8, effort="low", retries=1)
except localagent.AgentLogin as e:
    fail(str(e))
except core.CreditError:
    fail("INSUFFICIENT_CREDITS: 额度不足,请在「升级」里选择 Pro / Max 方案后点「重新处理」。录制/导入的文件已保留。")
except core.AuthExpired as e:
    fail(str(e) + ",然后点「重新处理」。录制/导入的文件已保留。")
except Exception as e:
    log("model check failed:", e)
    fail("NET_MODEL_KEPT")       # NET_* code words: the dashboard words them in the user's language (errT)

# ------------------------------------------------------------------ 2. full re-transcription
SR = 16000
FR = int(0.03 * SR); n = len(audio) // FR
rms = np.sqrt((audio[:n * FR].reshape(n, FR) ** 2).mean(1))
# lower limit follows the recording's loudness (live.py: a quietly played meeting is otherwise mostly taken for silence)
thr = max(np.percentile(rms, 20) * 3, min(0.006, max(0.0015, np.percentile(rms, 95) * 0.15))) if len(rms) else 0.006   # no audio decoded: following up from the live transcript
speech = rms > thr
segs, i = [], 0
GAP, MAXL = int(0.6 / 0.03), int(11 / 0.03)
while i < n:
    if not speech[i]: i += 1; continue
    s = last = j = i
    while j < n and (j - last) <= GAP and (j - s) < MAXL:
        if speech[j]: last = j
        j += 1
    e = last + 1
    if (j - s) >= MAXL and (j - last) <= GAP:
        w0 = max(s + 1, j - int(2 / 0.03)); e = w0 + int(np.argmin(rms[w0:j])) + 1
    if (e - s) * 0.03 >= 0.4: segs.append((max(0, s - 3) * FR, min(n, e + 4) * FR))
    i = max(e, s + 1)



def cloud_wanted():
    """Transcribe in the cloud (the live relay, after the meeting) instead of on this computer: for a recording whose cloud live
    subtitles didn't make it (couldn't connect, stopped partway) on a computer where local recognition is slow (Windows: Whisper
    on the CPU, often slower than real time; Intel / 8 GB Macs: the built-in recognizer). The user picked cloud subtitles for it,
    so its 15 credits an hour of speech is what they agreed to pay. Imported files keep local recognition (free)."""
    return (not LIVE and not args.burn_only and META0.get("live_asr") == "cloud" and core.llm_mode() == "cloud"
            and META0.get("live_asr_stop") not in ("INSUFFICIENT_CREDITS", "PLAN_REQUIRED", "UNAUTHORIZED", "PROVIDER_AUTH")
            and not core.local_asr_fast() and bool(core.CLOUD.get("live_url")) and len(audio) > SR)


def cloud_rows():
    """The recording's speech through the relay, paced at up to CLOUD["asr_batch_speed"] x real time (speech only: silence is
    skipped). -> rows, or None when it didn't work out completely (then Whisper / the built-in recognizer does it all)."""
    import cloudasr
    out, stop = [], {}
    speed = float(core.CLOUD.get("asr_batch_speed") or 4)
    c = cloudasr.CloudASR(SID, on_partial=lambda t: None,
                          on_final=lambda t, t0, t1: out.append((core.tidy(t), t0, t1)) if core.tidy(t) else None,
                          on_stop=lambda code, why="": stop.update(code=code, why=why), on_charged=lambda cr: emit(ev="credits", credits=cr),
                          hotwords=core.glossary(), log=log, batch=True)
    t_start, total, last = time.time(), max(1, n), 0.0
    for i in range(n):
        if c.stopped: break
        # don't run ahead of the relay: at most `speed` x real time of speech sent, plus a little queued
        while not c.stopped and c.pos + len(c.q) * cloudasr.FD > (time.time() - t_start) * speed + 8: time.sleep(0.05)
        c.frame(audio[i * FR:(i + 1) * FR], bool(speech[i]), i * FR / SR)
        if time.time() - last > 2: last = time.time(); stage("asr", 0.02 + 0.93 * i / total, "cloud speech recognition")
    c.end(timeout=240)
    if stop or c.incomplete or not out:
        log("cloud speech recognition didn't complete:", stop or ("incomplete" if c.incomplete else "no text"), "- transcribing here")
        return None
    rows = []
    for text, t0, t1 in sorted(out, key=lambda x: x[1]):
        rows += [{"t0": a, "t1": b, "orig": x, "lang": cloudasr.lang_of(x)} for x, a, b in core.split_cue(text, t0, max(t1, t0 + 0.3))]
    return rows


CLOUD_ROWS = None
if cloud_wanted():
    stage("asr", 0.01, "cloud speech recognition")
    try: CLOUD_ROWS = cloud_rows()
    except Exception as e: log("cloud speech recognition failed:", repr(e))
ENGINE = "cloud" if CLOUD_ROWS else "live" if LIVE else core.asr_engine()
if ENGINE == "none":       # Windows before the model finished downloading: faster-whisper fetches it now (into the same model folder)
    stage("asr", 0.01, "downloading speech model")
    ENGINE = "whisper"
ASR_MODEL = None if LIVE or CLOUD_ROWS else core.asr_model()
live_terms = []
try:
    lc = json.load(open(os.path.join(SD, "live_cues.json"), encoding="utf-8"))
    live_terms = list(dict.fromkeys(re.findall(r"\b[A-Z][A-Za-z0-9]{2,}\b", " ".join(r["orig"] for r in lc))))[:25]
except Exception: pass
prompt = core.asr_prompt(live_terms)
rows = list(LIVE)
if LIVE: stage("asr", 1.0, "using the existing transcript (%d lines)" % len(rows))
if CLOUD_ROWS: rows, segs = list(CLOUD_ROWS), []
if ENGINE == "apple":      # macOS built-in recognizer transcribes the whole recording and splits it into sentences itself
    import wave
    LANG = (core.read_meta(SID) or {}).get("lang")
    if LANG not in ("en", "zh", "ja"):
        stage("asr", 0.01, "detecting meeting language")
        LANG = core.detect_lang(audio, SR); core.update_meta(SID, lang_detected=LANG)
    wav = os.path.join(SD, "asr16k.wav")
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    stage("asr", 0.02, "macOS speech recognition (%s)" % LANG)
    p = subprocess.Popen(core.apple_asr_cmd("file", LANG, wav), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    err = ""
    for line in p.stdout:
        try: d = json.loads(line)
        except Exception: continue
        if d.get("t") == "final":
            text = core.tidy(d.get("text", ""))
            if text and not core.is_junk(text, d["t1"] - d["t0"], live_terms, prompt):
                rows += [{"t0": a, "t1": b, "orig": x, "lang": LANG} for x, a, b in core.split_cue(text, d["t0"], d["t1"])]
                stage("asr", min(0.99, d["t1"] / max(1.0, dur)), "%d utterances" % len(rows))
        elif d.get("t") == "status": stage("asr", 0.02, d.get("msg", ""))
        elif d.get("t") == "error": err = d.get("msg", "")
    p.wait()
    try: os.remove(wav)
    except Exception: pass
    if err and not rows: log("speech recognition failed:", err); fail("语音识别失败,请稍后点「重新处理」。录制/导入的文件已保留。")
    segs = []
# Whisper prompt = the previous segment's text (same as live). A "Names and terms: ..." prompt made Whisper answer
# "Names and terms." or nothing for whole 10 s segments: on a 65 s test meeting 30 s of speech vanished from the video.
for k, (a, b) in enumerate(segs):
    prev = rows[-1]["orig"] if rows else None
    r = core.whisper_transcribe(audio[a:b], ASR_MODEL, initial_prompt=prev)
    text = core.whisper_text(r)
    if text and not core.is_junk(text, (b - a) / SR, live_terms, prev):
        if rows and rows[-1]["orig"].lower() == text.lower(): rows[-1]["t1"] = b / SR - 0.1
        else: rows.append({"t0": a / SR + 0.1, "t1": b / SR - 0.1, "orig": text, "lang": r.get("language", "")})
    if k % 10 == 0: stage("asr", k / max(1, len(segs)), "%d/%d utterances" % (k, len(segs)))
json.dump(rows, open(os.path.join(SD, "raw_cues.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
stage("asr", 1.0, "%d subtitles" % len(rows))
if not rows: fail("没有识别到语音(未扣额度)。如果会议不是英语,请在导入/录制时选择会议语言后点「重新处理」。" if ENGINE == "apple" else "没有识别到语音(未扣额度)。请确认录制文件里有人说话后点「重新处理」。")
VOICE = my_voice()
tag_speakers(rows, VOICE)
ORIG = core.orig_lang(rows, (core.read_meta(SID) or {}).get("lang") or "en"); BASE = ORIG
if FOLLOW == ORIG: FOLLOW = None          # "translate" into the language that was spoken: that's the original
ORIG_NAME = core.lang_name(ORIG)
# ------------------------------------------------------------------ 2b. credits: charged only once speech was recognized (Clarie cloud; reprocessing is charged again)
try:
    ch = core.charge_meeting(SID, dur / 60.0)
    if ch: core.update_meta(SID, credits_charged=(core.read_meta(SID) or {}).get("credits_charged", 0) + (ch.get("charged") or 0)); emit(ev="credits", **ch)
except core.AuthExpired as e:
    fail(str(e) + ",然后点「重新处理」。录制/导入的文件已保留。")
except core.CreditError:
    fail("INSUFFICIENT_CREDITS: 本次会议需要 %d 额度,当前额度不足。请在「升级」里选择 Pro / Max 方案后点「重新处理」。" % core.meeting_cost(dur / 60.0))
except Exception as e:
    log("credit check failed:", e)
    fail("NET_CREDITS_KEPT")

if not core.work_engine(): fail("请先登录(左下角),然后点「重新处理」")
ME = TD.profile()

# ------------------------------------------------------------------ 2c. who is in the meeting and who spoke: screenshots of the meeting window
SCREEN = None
if has_video and not same(SRC, FINAL) and speakers.enabled():
    stage("refine", 0.01, "identifying speakers")
    try: SCREEN = speakers.identify(SID, SRC, rows, dur, FF, has_video, log)
    except Exception as e: log("speaker identification skipped:", e)
else:
    try: SCREEN = json.load(open(J(speakers.FILE), encoding="utf-8"))
    except Exception: SCREEN = None
speakers.label(rows, SCREEN, ME["name"])

# ------------------------------------------------------------------ 3. (no overview pass)
# An extra AI call that read the whole transcript first (title, summary, a glossary of name spellings) used to run here; the
# subtitles and the minutes had to wait for it. They now start straight from the transcript and work names out from it themselves.

# ------------------------------------------------------------------ 4a. minutes, to-dos, people
# written from the original transcript at the same time as the subtitles are corrected (step 4), not after it: the follow-up
# is done sooner. They are in the meeting's own language; other languages are made when someone picks them. When a language
# was picked on Follow up, its minutes are written straight from the transcript too, alongside the original ones (not
# translated from them afterwards): the page shows that language as it is written instead of the original first.
MDAY = TD.meeting_day(META0) or datetime.date.today().isoformat()


def who_block():
    """What the minutes model is told about the user and who said what, so to-dos that are the user's get the user's name."""
    out = []
    if ME["name"]:
        al = f' (also called {", ".join(ME["aliases"])})' if ME["aliases"] else ""
        out.append(f'The user of this app is "{ME["name"]}"{al}. When an action item or open question belongs to the user, write its owner exactly as "{ME["name"]}".')
    if VOICE:
        out.append('Lines that start with [ME] were spoken by the user; the others by other participants. A commitment in a [ME] line '
                   '("I\'ll send it", "送ります", "我来") is owned by the user; a request in a [ME] line is owned by the person asked.')
    elif not META0.get("source") and META0.get("mic") is False and not (SCREEN and SCREEN.get("self")):
        out.append("The user's microphone was not recorded, so every line was said by someone else: a first-person commitment "
                   '("I\'ll do it", "やります") belongs to that other participant, not the user. The user owns an item only when someone asks them by name.')
    sb = speakers.prompt_block(SCREEN)
    if sb: out.append(sb)
    return "\n".join(out)


def min_sys(lang_name):
    wd = datetime.date.fromisoformat(MDAY).strftime("%A")
    return """You write meeting minutes from a speech-recognition transcript of a business meeting (English/Japanese mix about e-commerce advertising AI agents, releases, QA).
The meeting took place on """ + f"{MDAY} ({wd})." + ("\n" + who_block() if who_block() else "") + """
Return JSON only, in """ + lang_name + """ (keep names, product names and abbreviations in original form):
{"title": "<=40 chars topic",
 "summary": ["3-6 key bullets"],
 "topics": [{"title": "agenda item", "points": ["..."]}],
 "decisions": [{"text": "what was decided", "ts": "mm:ss"}],
 "action_items": [{"task": "the action, verb first, kept short (aim for one line of about 15 words or 30 CJK characters) but complete: who or what it concerns, the object and any key numbers or names needed to act on it come first; background goes in context", "owner": "person as named in the meeting, or 未指定", "due": "deadline exactly as stated, or 未指定", "due_date": "the deadline as YYYY-MM-DD counted from the meeting date, or empty", "priority": "高|中|低", "ts": "mm:ss", "context": "one sentence why"}],
 "risks": [{"text": "...", "ts": "mm:ss"}],
 "open_questions": [{"text": "...", "owner": "who should answer, or 未指定", "ts": "mm:ss"}],
 "people": [{"name": "canonical name of an INDIVIDUAL person (never teams, groups or roles like QA)", "role": "role/team ONLY if stated or clearly implied, else 未明确", "involvement": "what they said/own/were asked to do", "action_items": 0}]}
Strict rules: ground everything in the transcript; never invent owners, dates or decisions. Use the timestamps given. Recognition errors remain (the same name may be written several ways): use the spelling best supported by the transcript, consistently.
""" + TD.WRITE_RULES


def _who(r):
    w = "ME" if r.get("spk") == "me" else r.get("who")
    return f"[{w}] " if w else ""


tr_text = "\n".join(f"[{mmss(r['t0'])}] {_who(r)}{r['orig']}" for r in rows)
if len(tr_text) > 120000: tr_text = tr_text[:120000]
MY_NOTES = notes.user_notes(SID).strip()[:30000]      # what the user typed during / after the meeting (notes.py)
if MY_NOTES:
    tr_text += ("\n\n## The user's own notes, typed during the meeting\nThey show what mattered to the user: cover every point in them, follow "
                "their emphasis, and use them to get names, numbers and owners right (the transcript has recognition errors). "
                "Shorthand like '@Ken deck fri' or 'TODO' is an action item.\n" + MY_NOTES)
MIN = {}


def write_minutes(lang, show):
    for eff in ("medium", "low"):
        try:
            live = core.delta_batcher(lambda ev: emit(**ev), lang, proc=True, base=lang == BASE) if show else None   # the page shows them as they are written
            MIN[lang] = core.parse_json(core.llm(min_sys(core.lang_name(lang)), f"Transcript:\n{tr_text}", max_tokens=8000, effort=eff,
                                                 on_delta=live))
            if live: live.flush()
            return
        except Exception as e:
            log("minutes attempt failed:", lang, eff, e)


min_threads = [threading.Thread(target=write_minutes, args=(BASE, not FOLLOW), daemon=True)]
if FOLLOW: min_threads.append(threading.Thread(target=write_minutes, args=(FOLLOW, True), daemon=True))
for t_ in min_threads: t_.start()

# ------------------------------------------------------------------ 4. refine + translate with full-meeting context
TARGET = core.lang_name(FOLLOW) if FOLLOW else None
RF_SYS = f"""You are a subtitle editor{" and translator" if TARGET else ""} for a business meeting. The transcript comes from speech recognition and contains errors.

You receive numbered utterances (with a few surrounding lines for context). For EACH numbered utterance output:
{f'<c id="N"><o>corrected original</o><t>{TARGET} subtitle</t></c>' if TARGET else '<c id="N"><o>corrected original</o></c>'}
Rules:
- <o>: fix obvious recognition errors (wrong words, mis-heard names/terms, broken sentences) using the context; spell each name and term the same way every time. Keep the speaker's language (do not translate it to English), keep the meaning and wording as close as possible; never add content that was not said. Remove stuttering fillers only if they carry no meaning.
- If the utterance is only noise/filler/hallucination (e.g. a stray "Thank you", keyword lists), return empty <o></o>{"<t></t>" if TARGET else ""}.
""" + (f"""- <t>: natural, concise spoken {TARGET} for subtitles (if the utterance is already in {TARGET}, keep it). Keep product/code names, abbreviations and person names in original form. No explanations, no notes, no mention of errors.
""" if TARGET else "- No explanations, no notes, no mention of errors.\n") + """Output only the <c> elements."""
BATCH = 16


def refine_batch(bi):
    lo = bi * BATCH; items = rows[lo:lo + BATCH]
    pre = "\n".join(f"  {r['orig']}" for r in rows[max(0, lo - 3):lo]) or "  (none)"
    post = "\n".join(f"  {r['orig']}" for r in rows[lo + BATCH:lo + BATCH + 2]) or "  (none)"
    body = "\n".join(f"{lo + j}: {r['orig']}" for j, r in enumerate(items))
    best = {}
    for _ in range(2):
        try:
            out = core.llm(RF_SYS, f"Previous lines (context):\n{pre}\n\nUtterances:\n{body}\n\nNext lines (context):\n{post}", max_tokens=4500, effort="low")
            got = {k: v for k, v in core.parse_items(out).items() if lo <= k < lo + len(items)}
            if len(got) > len(best): best = got
            if len(best) >= len(items) * 0.8: break             # most lines came back: done; otherwise ask once more
        except Exception as e:
            log("refine retry", e)
    return best


nb = (len(rows) + BATCH - 1) // BATCH
done = 0
refined = [dict(r) for r in rows]
with ThreadPoolExecutor(8) as ex:
    for got in ex.map(refine_batch, range(nb)):
        for k, (o, t) in got.items():
            if 0 <= k < len(refined):
                if o is not None: refined[k]["orig"] = o              # no <o> at all: keep the recognized text
                if TARGET: refined[k]["zh"] = t or ""
        done += 1; stage("refine", done / nb, "%d/%d batches" % (done, nb))
if TARGET and nb and not any(r.get("zh") for r in refined): fail("NET_TRANSLATE_KEPT")
if TARGET:      # lines the editor kept but left without a translation (a skipped fragment, a batch that came back short): fill them in
    gaps = [i for i, r in enumerate(refined) if r["orig"].strip() and not r.get("zh")]
    if gaps:
        stage("refine", 0.99, "translating %d missed line(s)" % len(gaps))
        tr_ = translate_cues(refined, FOLLOW, only=gaps)
        for i in gaps: refined[i]["zh"] = tr_[i]
final_rows = [r for r in refined if r["orig"].strip()]
miss = sum(1 for r in final_rows if TARGET and not r.get("zh"))
# a new transcript: translations made for the previous one no longer line up with it
for f in os.listdir(SD):
    if re.fullmatch(r"(cues|minutes)\.[\w-]+\.(json|md)", f): os.remove(J(f))
json.dump([{k: v for k, v in r.items() if k != "zh"} for r in final_rows], open(J("cues.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
if TARGET: json.dump([r.get("zh") or "" for r in final_rows], open(J(f"cues.{FOLLOW}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
core.write_srt([{k: v for k, v in r.items() if k != "zh"} for r in final_rows], J("bilingual.srt"))     # the video's own track: the original
core.update_meta(SID, orig_lang=ORIG, base_lang=BASE, target_lang=core.tcode(FOLLOW) if FOLLOW else None)
stage("refine", 1.0, "%d subtitles (%d without translation)" % (len(final_rows), miss))

# ------------------------------------------------------------------ 5. bilingual video
final_video = save_video()

stage("minutes", 0.5, "writing minutes")
for t_ in min_threads: t_.join()
mn = MIN.get(BASE)
if not mn: fail("NET_MINUTES_KEPT")

for p_ in mn.get("people", []):
    nm = (p_.get("name") or "").lower()
    p_["action_items"] = sum(1 for a in mn.get("action_items", []) if nm and nm in (a.get("owner") or "").lower())
old = {}                 # a follow-up run again keeps each to-do's id and check mark (matched by wording)
try: old = {t.get("task"): t for t in json.load(open(os.path.join(SD, "todos.json"), encoding="utf-8"))}
except Exception: pass


def due_iso(a):
    """The deadline as a date: worked out from what was said (dates.py), else the model's own date if it looks like one."""
    d = dates.resolve_iso(a.get("due"), MDAY)
    m_ = str(a.get("due_date") or "")
    return d or (m_ if re.fullmatch(r"20\d\d-\d\d-\d\d", m_) else "")


todos, ids = [], set()
for a in mn.get("action_items", []):
    o = old.get(a.get("task")) or {}
    i_ = o.get("id") if o.get("id") and o.get("id") not in ids else TD.new_id()
    ids.add(i_)
    todos.append(dict({k: v for k, v in a.items() if k != "due_date"}, id=i_, due_date=due_iso(a), done=bool(o.get("done")),
                      **({"mine": o["mine"]} if isinstance(o.get("mine"), bool) else {})))     # "+ Me" / "Not mine" taps survive too
json.dump(mn, open(os.path.join(SD, "minutes.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
notes.reset_docs(SID)          # the Notes tab now shows these minutes; what the user typed is kept as my-notes.md
json.dump(todos, open(os.path.join(SD, "todos.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
title = META0.get("cal_title") or mn.get("title") or META0.get("title") or "会议"
core.update_meta(SID, title=title)
mins = {BASE: mn}
# the language picked on Follow up (written above; translated from the original only if writing it failed)
if FOLLOW:
    try:
        r_ = MIN.get(FOLLOW)
        if not r_:
            stage("minutes", 0.7, "translating minutes (%s)" % TARGET)
            live = core.delta_batcher(lambda ev: emit(**ev), FOLLOW, proc=True)
            r_ = core.translate_minutes(mn, FOLLOW, on_delta=live, src=BASE); live.flush()
        for p_ in r_.get("people", []):
            nm = (p_.get("name") or "").lower()
            p_["action_items"] = sum(1 for a in r_.get("action_items", []) if nm and nm in (a.get("owner") or "").lower())
        mins[FOLLOW] = r_
        json.dump(r_, open(J(f"minutes.{FOLLOW}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception as e: log("minutes translation failed", FOLLOW, e)
# earlier meetings' to-dos: close the ones this meeting finished or cancelled, move deadlines (todo_sync.py); never fails the meeting
if not META0.get("sample"):
    stage("minutes", 0.9, "updating earlier to-dos")
    try:
        sync = todo_sync.run(SID, log)
        if sync and any(u.get("applied") for u in sync.get("updates", [])): emit(ev="todo_sync", session=SID)
    except Exception as e: log("to-do sync skipped:", e)
stage("minutes", 1.0, "%d to-dos, %d people" % (len(todos), len(mn.get("people", []))))

# ------------------------------------------------------------------ 7. archive
stage("archive", 0.3, "writing files")
meta = core.read_meta(SID) or {}
date = (meta.get("started") or "")[:10] or f"{SID[:4]}-{SID[4:6]}-{SID[6:8]}"
safe = re.sub(r"[^\w぀-ヿ一-鿿]+", "-", title).strip("-")[:40] or "meeting"
name = f"{date}_{safe}"
info = {"title": title, "date": date, "dur": mmss(dur), "source": meta.get("window_title") or os.path.basename(SRC), "video": final_video or "-"}
os.makedirs(os.path.join(core.ARCHIVE, "subtitles"), exist_ok=True)
write_md_files(mins, {BASE: with_tr(final_rows, None), **({FOLLOW: final_rows} if FOLLOW else {})}, info, name)
shutil.copy(J("bilingual.srt"), os.path.join(core.ARCHIVE, "subtitles", name + ".srt"))
prev = meta.get("archive")
if prev and os.path.abspath(prev) != os.path.abspath(os.path.join(core.ARCHIVE, name + ".md")) and os.path.exists(prev):
    for f in [prev] + [prev[:-3] + f".{l}.md" for l in core.MINUTES_LANGS] + [os.path.join(core.ARCHIVE, "subtitles", os.path.basename(prev)[:-3] + ".srt")]:
        try: os.remove(f)
        except OSError: pass
    old_name = os.path.basename(prev)[:-3]
else: old_name = None
# index
rd = os.path.join(core.ARCHIVE, "README.md")
head = ["# 会议记录索引(MeetingMinutes)", "", "> 转写为本地 Whisper 识别 + 大模型精调/翻译,说话人为自动识别(可能有误),人名/缩写可能有误;纪要为自动生成,请以会议原始记录为准。", "",
        "| 日期 | 主题 | 时长 | 文件 | 带字幕视频 |", "|---|---|---|---|---|"]
old = [l for l in open(rd, encoding="utf-8").read().splitlines() if re.match(r"\| 20\d\d-", l)] if os.path.exists(rd) else []
old = [l for l in old if f"({name}.md)" not in l and not (old_name and f"({old_name}.md)" in l)]
new = f"| {date} | {title} | {mmss(dur)} | [{name}.md]({name}.md) | `{final_video.replace(os.path.expanduser('~'), '~') if final_video else '无'}` |"
rows_idx = sorted(old + [new], key=lambda l: l.split("|")[1].strip())
open(rd, "w", encoding="utf-8").write("\n".join(head + rows_idx) + "\n\n字幕文件(`.srt`)在 `subtitles/` 下。\n")
stage("archive", 1.0, name)
core.update_meta(SID, status="done", error="", title=title, archive=os.path.join(core.ARCHIVE, name + ".md"), final_video=final_video,
                 orig_lang=ORIG, base_lang=BASE, follow_lang=FOLLOW or ORIG, langs=sorted({ORIG} | ({FOLLOW} if FOLLOW and FOLLOW in mins else set())),
                 finished=datetime.datetime.now().isoformat(timespec="seconds"), process_seconds=round(time.time() - T0))
if final_video: drop_raw()       # safe now: every stage has finished
emit(ev="done", session=SID, title=title)
