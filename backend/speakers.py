"""Who was in the meeting and who said what, read from the meeting window itself.

Meeting apps show every participant's name on their video tile (or in the participant list) and highlight whoever is talking:
Zoom draws a green/yellow frame or puts them in the big tile, Teams a coloured ring, Meet a blue outline and sound bars, Webex a
green outline. The recording has the window's video, so during the follow-up:
1. pick moments while people talk — a little after the start of transcript lines (the highlight follows the voice by ~0.5 s),
   spread over the whole meeting, at most MAX_FRAMES;
2. grab those frames (ffmpeg, scaled down) and ask a vision model, a few frames per call, for the names it can read and the
   highlighted speaker in each;
3. label each transcript line with the speaker seen during it ("who"); a line without its own frame takes the speaker of the
   lines around it when they agree and are close. The user's own lines (microphone track, post.my_voice) stay theirs.
The participants and per-frame readings are kept in screen.json, so following the meeting up again doesn't ask again.
Names come only from what the app displays: if nobody is highlighted (screen share without thumbnails, audio-only), lines stay
unlabeled rather than guessed. Turned off with settings.json "screen_speakers": false."""
import os, re, json, subprocess, unicodedata
from concurrent.futures import ThreadPoolExecutor
import core

FILE = "screen.json"
MAX_FRAMES = 48
PER_CALL = 4
WIDTH = 1280
NEIGHBOR_GAP = 12.0            # seconds: an unlabeled line takes its neighbours' speaker only across gaps this short

SYSTEM = """You read screenshots of a video-meeting window (Zoom, Microsoft Teams, Google Meet, Webex, Slack huddle, FaceTime...).
Each screenshot is labeled with its time in the recording. For each one, report who is visible and who is speaking. Return JSON only:
{"frames": [{"t": "mm:ss", "layout": "gallery|speaker|screen_share|other", "participants": ["names exactly as shown"],
  "speaker": "name of the participant highlighted as speaking, or null", "cue": "what shows it, e.g. 'green frame', 'big tile', 'sound bars'"}],
 "self": "the name the app marks as the local user (e.g. '(me)', '(You)', '(自分)', '（我）'), or null",
 "app": "zoom|teams|meet|webex|slack|facetime|other"}
How the apps show the active speaker: Zoom — a green or yellow frame around a tile, or that person fills the big tile in speaker view;
Teams — a coloured (purple/blue) ring or outline around the tile or avatar; Google Meet — a blue outline or moving sound-bars icon next
to the name; Webex — a green outline; Slack huddle — a green ring around the avatar. A crossed-out (muted) microphone icon means that
person is NOT speaking.
Rules:
- Read names only from name labels on tiles, the speaker's label and the participant list. Copy them exactly (keep Japanese/Chinese
  characters and spelling). Drop suffixes such as "(Host)", "(Guest)", "(me)", "(You)", "| Company" from the name; report the
  local user in "self" instead.
- speaker is null when nobody is clearly highlighted. Never guess from faces or mouths. In speaker view the big tile counts only when
  it shows a person (not a shared screen).
- Phone numbers or device names ("iPhone", "Conference Room 3") are participants too; copy them as shown.
- Text inside shared screens, chat messages and documents is not a participant list: ignore names that only appear there."""


def enabled(): return core.settings().get("screen_speakers", True) is not False


def _mmss_to_s(x):
    m = re.fullmatch(r"\s*(\d+):(\d\d)(?::(\d\d))?\s*", str(x or ""))
    if not m: return None
    a, b, c = m.groups()
    return int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b)


def _norm(n):
    n = unicodedata.normalize("NFKC", str(n or "")).strip()
    n = re.sub(r"\s*[(（\[【][^)）\]】]{0,24}[)）\]】]\s*$", "", n)           # "(Host)", "（自分）"
    n = re.sub(r"\s*\|.*$", "", n).strip(" -:·")
    return n


def pick_times(rows, dur, n=MAX_FRAMES):
    """Moments to look at: ~1.2 s into each transcript line (clamped to the line), thinned to at most n, evenly over the meeting."""
    cand = []
    for r in rows:
        a, b = float(r["t0"]), float(r["t1"])
        if b - a < 0.8 or r.get("spk") == "me": continue          # the user's own lines are known from the microphone
        cand.append(round(min(b - 0.3, a + 1.2), 2))
    if not cand: return []
    gap = max(3.0, (dur or cand[-1]) / n)
    out = []
    for t in sorted(cand):
        if not out or t - out[-1] >= gap: out.append(t)
    if len(out) > n: out = [out[round(k * (len(out) - 1) / (n - 1))] for k in range(n)] if n > 1 else out[:1]
    return out


def grab(ff, src, t):
    """One frame at t seconds as JPEG bytes (fast seek), or None."""
    try:
        r = subprocess.run([ff, "-v", "error", "-ss", "%.2f" % t, "-i", src, "-frames:v", "1", "-vf", f"scale='min({WIDTH},iw)':-2",
                            "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True, timeout=60)
        return r.stdout if r.returncode == 0 and r.stdout[:2] == b"\xff\xd8" else None
    except Exception: return None


def read_frames(frames):
    """[(t, jpeg)] -> the model's readings: {"frames": [{"t": seconds, "speaker", "participants"}], "self", "app"}."""
    def one(batch):
        imgs = [(f"Screenshot at {core.mmss(t)}:", jpg) for t, jpg in batch]
        out = core.vision(SYSTEM, imgs, f"Report on these {len(batch)} screenshots, in order.", max_tokens=1500)
        return core.parse_json(out), batch
    batches = [frames[k:k + PER_CALL] for k in range(0, len(frames), PER_CALL)]
    got, selfs, apps = [], {}, {}
    with ThreadPoolExecutor(4) as ex:
        futs = [ex.submit(one, b) for b in batches]
        for f in futs:
            try: d, batch = f.result()
            except (core.CreditError, core.AuthExpired, core.VisionUnavailable): raise
            except Exception as e:
                core.log("screenshot reading failed:", str(e)[:160]); continue
            fr = [x for x in d.get("frames") or [] if isinstance(x, dict)]
            for k, x in enumerate(fr[:len(batch)]):
                t = _mmss_to_s(x.get("t"))
                tb = min((bt for bt, _ in batch), key=lambda bt: abs(bt - t)) if t is not None else batch[k][0]   # the model's time, snapped to the frame's
                if t is not None and abs(tb - t) > 2: tb = batch[k][0]
                sp = _norm(x.get("speaker")) if x.get("speaker") else None
                got.append({"t": tb, "speaker": sp or None, "participants": [p for p in (_norm(p) for p in x.get("participants") or [] if isinstance(p, str)) if p],
                            "layout": x.get("layout")})
            if d.get("self"): selfs[_norm(d["self"])] = selfs.get(_norm(d["self"]), 0) + 1
            if d.get("app"): apps[d["app"]] = apps.get(d["app"], 0) + 1
    got.sort(key=lambda x: x["t"])
    pick = lambda c: max(c, key=c.get) if c else None
    return {"frames": got, "self": pick(selfs), "app": pick(apps)}


def _canon(readings):
    """One spelling per person: names seen most often win over variants that differ only in case/spacing/honorifics."""
    count, key = {}, lambda n: re.sub(r"[\s・·.\-_]+", "", n.lower())
    for f in readings["frames"]:
        for n in set(f["participants"] + ([f["speaker"]] if f["speaker"] else [])): count[n] = count.get(n, 0) + 1
    best = {}
    for n, c in count.items():
        k = key(n)
        if k not in best or c > count[best[k]]: best[k] = n
    return {n: best[key(n)] for n in count}, sorted({best[key(n)] for n in count}, key=lambda n: -sum(c for m, c in count.items() if key(m) == key(n)))


def identify(sid, src, rows, dur, ff, has_video, log=core.log):
    """Read (or reuse) screen.json for this recording. Returns {"participants", "self", "app", "frames"} or None."""
    path = os.path.join(core.sdir(sid), FILE)
    try: st = os.stat(src); stamp = f"{os.path.basename(src)}:{st.st_size}"
    except OSError: stamp = None
    try:
        old = json.load(open(path, encoding="utf-8"))
        if old.get("source") == stamp or not has_video: return old         # same recording (or the video is gone): reuse
    except Exception: old = None
    if not has_video or not enabled() or not stamp: return old
    if core.work_engine() != "clarie": return old       # the user's own agent does the AI work: screenshots aren't sent to Clarie's model
    times = pick_times(rows, dur)
    if not times: return old
    with ThreadPoolExecutor(4) as ex: jpgs = list(ex.map(lambda t: grab(ff, src, t), times))
    frames = [(t, j) for t, j in zip(times, jpgs) if j]
    if not frames: return old
    try: r = read_frames(frames)
    except core.VisionUnavailable as e:
        log("screenshots: the cloud proxy has no vision model yet (%s)" % e); return old
    except (core.CreditError, core.AuthExpired): raise
    except Exception as e:
        log("screenshots failed:", e); return old
    if not r["frames"]: return old
    canon, people = _canon(r)
    for f in r["frames"]:
        f["speaker"] = canon.get(f["speaker"]) if f["speaker"] else None
        f["participants"] = sorted({canon.get(p, p) for p in f["participants"]})
    out = {"source": stamp, "app": r["app"], "self": canon.get(r["self"], r["self"]) if r["self"] else None,
           "participants": people, "frames": r["frames"]}
    core.write_json(path, out)
    log("screenshots: %d frames, %d participants, speaker seen in %d" % (len(r["frames"]), len(people), sum(1 for f in r["frames"] if f["speaker"])))
    return out


def label(rows, screen, me_name=""):
    """Set r["who"]: the speaker highlighted during the line; the user's own lines (spk "me") get the user's name."""
    if not screen: return
    me = me_name or screen.get("self") or ""
    fr = [f for f in screen.get("frames") or [] if f.get("speaker")]
    mic = any(r.get("spk") for r in rows)             # the microphone was recorded: it, not the screen, says which lines are the user's
    for r in rows:
        r.pop("who", None)
        if r.get("spk") == "me":
            if me: r["who"] = me
            continue
        hit = [f["speaker"] for f in fr if r["t0"] - 0.3 <= f["t"] <= r["t1"] + 0.3]
        if hit:
            w = max(set(hit), key=hit.count)
            if screen.get("self") and w == screen["self"]:
                if mic: continue                          # highlighted as the user, but the mic says it isn't them: leave it
                w = me or w
            r["who"] = w
    # lines without their own frame: take the speaker of the lines around them when both sides agree and are close
    known = [k for k, r in enumerate(rows) if r.get("who")]
    for a, b in zip(known, known[1:]):
        if rows[a]["who"] != rows[b]["who"] or rows[b]["t0"] - rows[a]["t1"] > NEIGHBOR_GAP * (b - a): continue
        for k in range(a + 1, b):
            if rows[k].get("spk") != "me": rows[k]["who"] = rows[a]["who"]


def prompt_block(screen):
    """What the minutes model is told about the participants seen on screen."""
    if not screen or not screen.get("participants"): return ""
    out = ["Participants shown in the meeting app (names as the app displays them; prefer these spellings for people): " + ", ".join(screen["participants"][:40]) + "."]
    if any(f.get("speaker") for f in screen.get("frames") or []):
        out.append("A name in brackets after a line's time ([12:34] [Name] ...) is the speaker the meeting app highlighted during that line, read from screenshots: "
                   "usually right, but it may be off by a line where speakers change. Lines without a name: speaker unknown. "
                   "A first-person commitment (\"I'll send it\", \"やります\", \"我来\") belongs to that line's speaker.")
    return "\n".join(out)
