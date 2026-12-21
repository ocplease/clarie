"""Clarie backend: local HTTP API + SSE for the dashboard. Spawns live.py (recording/live subtitles) and post.py (refine/minutes)."""
import http.server, socketserver, json, os, sys, threading, subprocess, queue, signal, time, re, mimetypes, datetime, urllib.parse
import shutil, shlex, secrets, hmac, hashlib, http.cookies
import core, store, model, sample, updater, agents, detect, chat, memory, todo_sync, speakers, notes, focus, share, localagent
import todos as TD

PORT = int(os.environ.get("MP_PORT", "8765"))
WEB = os.path.join(core.ROOT, "web")
HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

# ---------------------------------------------------------------- who may talk to this server
# The server listens on 127.0.0.1 only, but every program on this computer (other user accounts too) and, through DNS
# rebinding, any web page can reach that. So every request needs the per-launch token: the app shell makes it (MP_TOKEN),
# hands it to the web view once in the first URL (/?t=...), and the page then carries it as an HttpOnly cookie; programs
# send it as the X-Clarie-Token header (the MCP server reads it from TOKEN_FILE, readable by this user only). Without
# MP_TOKEN (development in a browser) one is made up and the URL to open is printed.
TOKEN = os.environ.get("MP_TOKEN") or secrets.token_urlsafe(32)
TOKEN_FILE = os.path.join(core.DATA, ".api_token")
# open without the token: the sign-in / checkout page opened in the system browser (which has no cookie) and what it loads
OPEN_GET = ("/auth/callback", "/api/ping")
OPEN_POST = ("/api/auth/code", "/api/notify")      # /api/notify: only "billing_changed" without the token (see do_POST)


def write_token_file():
    tmp = f"{TOKEN_FILE}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(TOKEN)
    os.replace(tmp, TOKEN_FILE)


def ping_mac(nonce):
    """The app shell checks that the server on the port is the one it started (not another program that took the port first):
    only that one knows the token, so only it can answer this for a fresh nonce."""
    return hmac.new(TOKEN.encode(), nonce.encode(), hashlib.sha256).hexdigest()


def safe_join(base, name):
    """base/name, or None when name (already URL-decoded) would lead outside base."""
    root = os.path.realpath(base)
    path = os.path.realpath(os.path.join(root, name))
    return path if path.startswith(root + os.sep) else None


def _origin(url):
    u = urllib.parse.urlparse(url or "")
    return f"{u.scheme}://{u.netloc}" if u.scheme in ("http", "https", "ws", "wss") and u.netloc else ""


def csp():
    """Content-Security-Policy for the dashboard. Its scripts are inline (and so are its event handlers), so script-src has to
    allow inline code; what this limits is where a script that got in anyway could send anything: only this server, the
    Clarie cloud (config/cloud.json: sign-in, sharing) and the update site; images only from here and the sign-in avatars."""
    sb = _origin(core.CLOUD.get("supabase_url"))
    connect = ["'self'", sb, sb.replace("https://", "wss://", 1) if sb else "", _origin(updater.MANIFEST_URL), _origin(core.CLOUD.get("site_url"))]
    return "; ".join([
        "default-src 'self'", "script-src 'self' 'unsafe-inline'", "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com", "img-src 'self' data: blob: https://*.googleusercontent.com " + sb,
        "media-src 'self' blob:", "worker-src 'self' blob:", "connect-src " + " ".join(dict.fromkeys(x for x in connect if x)),
        "object-src 'none'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'"])


def valid_sid(sid):
    """A meeting id as Clarie makes them (a folder name in MP_DATA): letters, digits, "_" and "-" only."""
    return isinstance(sid, str) and bool(re.fullmatch(r"[\w\-]+", sid))


def known_sid(sid):
    return valid_sid(sid) and os.path.isdir(core.sdir(sid))

subs, subs_lock = [], threading.Lock()
S = {"live_proc": None, "live_sid": None, "paused_at": None, "live_cues": {}, "post_q": queue.Queue(), "post_sid": None, "export_q": queue.Queue(), "export_sid": None, "live_status": "", "export": {}, "chatting": set(), "syncing": set(), "notegen": {}}   # export: sid -> progress of a running "Export with subtitles"; chatting: meetings with an Ask Clarie answer in progress
lock = threading.RLock()


def broadcast(ev):
    with subs_lock:
        for q in subs: q.put(ev)


def _stream_to_app(sid, lang):
    """Forward a streaming minutes translation to the dashboard (see core.delta_batcher)."""
    return core.delta_batcher(lambda ev: broadcast(dict(ev, session=sid)), lang)


def spawn(script, argv, sid, logname):
    lf = open(os.path.join(core.sdir(sid), logname), "ab")
    return subprocess.Popen([PY, os.path.join(HERE, script)] + argv, stdin=core.STDIN_CTL, stdout=subprocess.PIPE, stderr=lf, text=True, bufsize=1,
                            cwd=HERE, env=dict(os.environ, PYTHONUNBUFFERED="1", MP_SESSION=sid))


def pump(proc, sid, handler):
    for line in proc.stdout:
        if line.startswith("EVT "):
            try: ev = json.loads(line[4:])
            except Exception: continue
            ev["session"] = sid
            handler(sid, ev)
    proc.wait()


# ---------------------------------------------------------------- live
def on_live(sid, ev):
    k = ev.get("ev")
    with lock:
        cues = S["live_cues"].setdefault(sid, [])
        if k == "final": cues.append({"id": ev["id"], "t0": ev["t0"], "t1": ev["t1"], "orig": ev["orig"], "zh": None, "lang": ev.get("lang")})
        elif k == "zh":
            for c in cues:
                if c["id"] == ev["id"]: c["zh"] = ev.get("zh")
        elif k == "status": S["live_status"] = ev.get("msg", "")
        elif k == "listening": S["live_status"] = "recording"; S["paused_at"] = None; core.update_meta(sid, status="recording")
        elif k == "paused": S["live_status"] = "paused"; S["paused_at"] = time.time(); core.update_meta(sid, status="paused")
    if k == "live_asr_stopped" and ev.get("code") == "PLAN_REQUIRED": core.save_settings(live_asr="local")   # don't try cloud again
    broadcast(ev)
    if k in ("paused", "listening"):
        broadcast({"ev": "session_updated", "session": sid}); DET.notify_recording_changed()
    if k == "live_done":
        with lock: S["live_proc"] = None; S["live_sid"] = None; S["paused_at"] = None
        if ev.get("has_video"):
            core.update_meta(sid, status="recorded", duration=ev.get("duration"))
            auto_follow_up(sid)
        else:
            core.update_meta(sid, status="error", error="E_NO_VIDEO")
            broadcast({"ev": "error", "session": sid, "msg": "E_NO_VIDEO"})
        DET.notify_recording_changed()


def auto_follow_up(sid):
    """A finished recording is followed up right away, from its live transcript (post.py doesn't transcribe it again), in its
    original language only: subtitles and minutes are translated when someone picks a language in the Follow up menu.
    Without an account or model keys it stays "recorded" and the Follow up button does it later."""
    if core.CLOUD and not core.work_engine(): return
    core.update_meta(sid, status="processing", error="", stages={}, follow_lang=None)
    S["post_q"].put((sid, None)); broadcast({"ev": "session_updated", "session": sid})


def live_watch(proc, sid):
    pump(proc, sid, on_live)
    with lock:
        if S["live_sid"] == sid:        # process died without live_done
            S["live_proc"] = None; S["live_sid"] = None; S["paused_at"] = None
            m = core.read_meta(sid) or {}
            if m.get("status") in ("recording", "paused"):
                has = os.path.exists(os.path.join(core.sdir(sid), "raw.mp4"))
                core.update_meta(sid, status="interrupted" if has else "error", error="E_LIVE_CRASHED")
                broadcast({"ev": "error", "session": sid, "msg": "E_LIVE_CRASHED"})


def live_asr_choice(asked=None):
    """Live subtitles for a new recording: "cloud" (speech recognition through Clarie's relay, paid plans, 15 credits/hour), "local" (this
    computer) or "off". What the user picked last is remembered; until then: local where it is fast (Whisper on an Apple
    Silicon Mac, SenseVoice on Windows), else cloud when signed in to Clarie, else local."""
    c = asked if asked in ("cloud", "local", "off") else core.settings().get("live_asr")
    if c not in ("cloud", "local", "off"): c = "local" if core.live_local_fast() or core.llm_mode() != "cloud" else "cloud"
    if c == "cloud" and core.llm_mode() != "cloud": c = "local"           # cloud subtitles need a Clarie account
    return c


def start_live(window_id, window_title, title, mic, overlay, lang="auto", target=None, translate=True, bundle=None, cal_title=None, asr=None):
    """cal_title: the calendar event this meeting is (it names the meeting, also after processing). asr: live subtitles
    (live_asr_choice)."""
    asr = live_asr_choice(asr)
    finish_paused()
    with lock:
        if S["live_proc"]: raise RuntimeError("E_ALREADY_RECORDING")
        if target in core.TARGETS: core.save_settings(target_lang=target)      # remembered as the default for the next meeting
        sid = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        os.makedirs(core.sdir(sid), exist_ok=True)
        core.update_meta(sid, id=sid, started=datetime.datetime.now().isoformat(timespec="seconds"), window_id=window_id,
                         window_title=window_title, title=cal_title or title or window_title or "会议", cal_title=cal_title or None, mic=bool(mic), status="starting", stages={},
                         lang=lang if lang in ("en", "zh", "ja") else None, target_lang=core.target_lang(), live_translate=bool(translate),
                         window_bundle=bundle or None, live_asr=asr)
        argv = ["--session", sid, "--window", str(window_id), "--asr", asr] + (["--mic"] if mic else []) + (["--overlay"] if overlay else []) \
               + (["--lang", lang] if lang in ("en", "zh", "ja") else [])
        p = spawn("live.py", argv, sid, "live.log")
        try: subprocess.Popen(core.helper("capture", "--front", str(window_id)), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError: pass      # bringing the meeting window forward is a nicety; recording goes on without it
        S["live_proc"], S["live_sid"], S["live_status"] = p, sid, "loading speech model"
        S["live_cues"][sid] = []
    threading.Thread(target=live_watch, args=(p, sid), daemon=True).start()
    broadcast({"ev": "session_started", "session": sid})
    DET.notify_recording_changed()
    return sid


PAUSE_FINISH = 30 * 60     # a meeting left paused this long is finished and followed up on its own


def pause_live():
    """The stop square: stop capturing but keep the meeting open, so Resume continues it (see live.py)."""
    with lock: p = S["live_proc"]
    if not p: raise RuntimeError("E_NOT_RECORDING")
    if S.get("paused_at"): return
    core.send_ctl(p, "pause")


def resume_live():
    with lock: p, sid = S["live_proc"], S["live_sid"]
    if not p or not S.get("paused_at"): raise RuntimeError("E_NOT_PAUSED")
    core.send_ctl(p, "resume")
    S["live_status"] = "resuming"; broadcast({"ev": "status", "session": sid, "msg": "resuming"})


def discard_paused(sid):
    """Delete on a paused recording: end it without saving or following it up (a follow-up sends its transcript and some
    pictures to the AI, which is what someone deleting it doesn't want). Nothing is being captured, so live.py can just go."""
    with lock:
        if S["live_sid"] != sid or not S["paused_at"] or S["live_status"] == "resuming": return
        p = S["live_proc"]; S["live_proc"] = S["live_sid"] = S["paused_at"] = None      # live_watch: nothing to report
    p.kill()
    try: p.wait(timeout=10)
    except subprocess.TimeoutExpired: pass
    core.update_meta(sid, status="interrupted")
    DET.notify_recording_changed()


def finish_paused(wait=90):
    """Starting another recording ends a paused one first (only one capture at a time), and waits for it to be saved."""
    with lock: p = S["live_proc"] if S.get("paused_at") else None
    if not p: return
    stop_live()
    try: p.wait(timeout=wait)
    except Exception: pass
    end = time.time() + 10
    while S["live_proc"] is p and time.time() < end: time.sleep(0.1)     # live_done handled


def pause_watch():
    while True:
        time.sleep(30)
        t = S.get("paused_at")
        if t and time.time() - t > PAUSE_FINISH:
            try: stop_live()
            except Exception as e: core.log("auto finish failed:", e)


threading.Thread(target=pause_watch, daemon=True).start()


def stop_live():
    """Finish the meeting: the recording is saved and followed up (minutes, to-dos...)."""
    with lock:
        p = S["live_proc"]
    if not p: raise RuntimeError("E_NOT_RECORDING")
    S["paused_at"] = None
    S["stopping"] = S["live_sid"]       # live_sid stays set until live.py has saved the recording (live_done)
    core.send_ctl(p, "stop")
    core.update_meta(S["live_sid"], status="stopping")
    broadcast({"ev": "status", "session": S["live_sid"], "msg": "stopping"})
    DET.notify_recording_changed()      # drop a "Meeting ended?" bar that's still up


# ---------------------------------------------------------------- post
def on_post(sid, ev):
    if ev.get("ev") == "data_changed":          # post.py changed a meeting's to-dos (to-do sync closes earlier meetings' ones)
        if valid_sid(ev.get("changed")): share.kick(ev["changed"])
        return
    if ev.get("ev") == "export":
        if 0 <= ev.get("pct", -1) < 1: S["export"][sid] = ev["pct"]
        else: S["export"].pop(sid, None)
    broadcast(ev)


def to_trash(path):
    """Move a file or folder to ~/.Trash (recoverable from Finder) instead of erasing it. Windows: the Recycle Bin."""
    if not path or not os.path.exists(path): return
    if core.IS_WIN: return recycle(path)
    trash = os.path.expanduser("~/.Trash"); os.makedirs(trash, exist_ok=True)
    base = os.path.basename(path.rstrip("/")); dest = os.path.join(trash, base); n = 2
    while os.path.exists(dest):
        stem, ext = os.path.splitext(base) if os.path.isfile(path) else (base, "")
        dest = os.path.join(trash, f"{stem} {n}{ext}"); n += 1
    shutil.move(path, dest)


def recycle(path):
    """Windows: SHFileOperationW with FOF_ALLOWUNDO, the documented way to send a file or folder to the Recycle Bin."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW(wFunc=FO_DELETE, pFrom=os.path.abspath(path) + "\0",          # the list ends with a second NUL
                         fFlags=FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI)
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) or op.fAnyOperationsAborted:
        raise OSError(f"could not move {path} to the Recycle Bin")


def delete_session(sid):
    """Delete a meeting: its data folder and archived minutes/subtitles go to the Trash, and its row leaves the archive index.
    An imported source video is the user's own file and is left alone."""
    if not known_sid(sid): raise ValueError("not found")
    discard_paused(sid)
    with lock:
        busy = S["live_sid"] == sid or sid in (S["post_sid"], S["export_sid"]) or \
            sid in [x[0] for q in (S["post_q"], S["export_q"]) for x in list(q.queue)]
    if busy: raise RuntimeError("BUSY")
    m = core.read_meta(sid) or {}; arc = m.get("archive")
    if arc and os.path.abspath(arc).startswith(os.path.abspath(core.ARCHIVE) + os.sep):
        name = os.path.basename(arc)[:-3]
        for f in [arc] + [arc[:-3] + f".{l}.md" for l in core.MINUTES_LANGS] + [os.path.join(core.ARCHIVE, "subtitles", name + ".srt")]:
            to_trash(f)
        core.update_archive_index(drop=[name])
    for i in range(10):
        try: to_trash(core.sdir(sid)); break
        except OSError:           # Windows: a helper of a recording that was just ended can hold a file for a moment
            if i == 9: raise
            time.sleep(0.5)
    with lock: S["live_cues"].pop(sid, None)


def post_worker():
    while True:
        sid, source, *extra = S["post_q"].get()
        with lock: S["post_sid"] = sid
        argv = ["--session", sid] + (["--source", source] if source else []) + list(extra)
        p = spawn("post.py", argv, sid, "post.log")
        pump(p, sid, on_post)
        m = core.read_meta(sid) or {}
        if m.get("status") not in ("done",):
            if m.get("status") != "error": core.update_meta(sid, status="error", error="E_POST_CRASHED")
            broadcast({"ev": "error", "session": sid, "msg": (core.read_meta(sid) or {}).get("error", "E_POST_FAILED")})
        broadcast({"ev": "session_updated", "session": sid})
        with lock: S["post_sid"] = None
        if m.get("status") == "done" and (m.get("share") or {}).get("id"):     # shared: send the new transcript and minutes up
            threading.Thread(target=share_republish, args=(sid,), daemon=True).start()


def export_worker():
    """"Export with subtitles" (post.py --burn-only) has its own queue: ffmpeg only, no AI, and the meeting itself doesn't change,
    so a quick export doesn't wait behind an hour-long follow-up of another meeting."""
    while True:
        sid, source, *extra = S["export_q"].get()
        with lock: S["export_sid"] = sid
        try:
            p = spawn("post.py", ["--session", sid, "--source", source, "--burn-only", *extra], sid, "export.log")
            pump(p, sid, on_post)
        except Exception as e: core.log("export failed", sid, e)
        finally:
            with lock: S["export_sid"] = None; S["export"].pop(sid, None)
            broadcast({"ev": "session_updated", "session": sid})


def share_republish(sid):
    try: share.publish(sid)
    except Exception as e: core.log("share: pushing the reprocessed meeting failed", sid, e); share.kick(sid)


# Share meeting (web/share-dialog.js): what the dialog asks for, by meeting here. The meeting is put in the cloud only when
# it is first shared with someone, its link is first copied, or what is shared is first set.
SHARE_ACTIONS = ("invite", "resend", "member", "share_again", "link", "include", "revoke")


def share_action(sid, b):
    a = b.get("action")
    m = core.read_meta(sid) or {}
    me = {"user_id": (core.auth() or {}).get("user_id"), "email": (core.auth() or {}).get("email"), "name": TD.profile().get("name") or ""}
    try:
        if a == "get":
            bd = share.bundle(sid)
            return {"shared": bool(bd), "me": me, **(bd or {})}, 200
        if m.get("sample") or (m.get("kind") != "note" and m.get("status") != "done"): return {"error": "BUSY"}, 409
        published = False
        if a == "publish" or (a in ("invite", "link", "include") and not (share.info(sid) or {}).get("id")):
            share.publish(sid); published = True
        s = share.info(sid) or {}
        if a == "publish":
            bd = share.bundle(sid)
            broadcast({"ev": "session_updated", "session": sid})
            return {"meeting": bd["meeting"], "members": bd["members"]}, 200
        if a not in SHARE_ACTIONS or not s.get("id"): return {"error": "bad request"}, 400
        body = {k: v for k, v in b.items() if k not in ("session", "action", "meeting")}
        r = share.call(a, meeting=s["id"], **body) or {}
        if a == "revoke": share.forget(sid)
        elif a == "include" and (r.get("include") or {}).get("video") and share.video_file(sid):
            bd = share.bundle(sid)
            if bd and bd["meeting"].get("video_status") == "none": share.upload_video(sid)
        if published: r["meeting"] = share.bundle(sid)["meeting"]
        share.kick(sid)
        broadcast({"ev": "session_updated", "session": sid})
        return r, 200
    except share.ShareError as e:
        out = {"error": e.code}
        if e.data.get("latest"): out["latest"] = e.data["latest"]
        return out, e.status if e.status < 500 else 502
    except core.AuthExpired:
        return {"error": "SIGN_IN"}, 401
    except Exception as e:
        core.log("share action failed", a, sid, e); return {"error": "NET_SHARE"}, 502


def list_sessions():
    """Every meeting (store.meetings), newest first, with a recording or processing that nothing is running anymore shown as
    interrupted."""
    queued = [x[0] for x in list(S["post_q"].queue)]
    out = store.meetings()                       # copies: changing the status here doesn't touch the cache
    for m in out:
        d = m["id"]
        if m.get("status") in ("recording", "paused", "starting", "stopping") and S["live_sid"] != d: m["status"] = "interrupted"
        if m.get("status") == "processing" and S["post_sid"] != d and d not in queued: m["status"] = "interrupted"
    return out


def session_detail(sid):
    m = core.read_meta(sid)
    if not m: return None
    sd = core.sdir(sid)
    def j(name, default):
        try: return json.load(open(os.path.join(sd, name), encoding="utf-8"))
        except Exception: return default
    cues = j("cues.json", None)
    if cues is None: cues = S["live_cues"].get(sid) or j("live_cues.json", None) or j("live_cues.partial.json", [])   # partial: the recording's process died
    if cues and any("<" in (c.get("zh") or "") + (c.get("orig") or "") for c in cues):   # meetings processed before the tolerant parser
        cues = [dict(c, orig=core.clean_sub(c.get("orig") or ""), zh=core.clean_sub(c.get("zh") or "")) for c in cues]
    # languages: minutes.json is in base_lang (the original language; older meetings: Chinese), minutes.<l>.json are translations;
    # cues.json holds the original subtitles and cues.<l>.json one translated line per cue (older meetings kept theirs in cue["zh"])
    base = m.get("base_lang") or "zh"
    i18n = {l: j(f"minutes.{l}.json", None) for l in core.MINUTES_LANGS if l != base}
    cues_tr = {l: x for l in core.MINUTES_LANGS if (x := j(f"cues.{l}.json", None))}
    if m.get("status") == "done" and not m.get("base_lang") and cues:
        if any(c.get("zh") for c in cues): cues_tr.setdefault(core.minutes_code(m.get("target_lang")), [c.get("zh") or "" for c in cues])
        for l in {k for c in cues for k in (c.get("tr") or {})}: cues_tr.setdefault(l, [(c.get("tr") or {}).get(l) or "" for c in cues])
    orig = m.get("orig_lang") or core.orig_lang(cues, m.get("lang") or base)
    return {"meta": m, "cues": cues, "cues_tr": cues_tr, "base_lang": base, "orig_lang": orig,
            "minutes": j("minutes.json", None), "minutes_i18n": {k: x for k, x in i18n.items() if x}, "todos": detail_todos(sid, m),
            "files": [f for f in ("final.mp4", "clean.mp4", "raw.mp4", "bilingual.srt", "minutes.md") if os.path.exists(os.path.join(sd, f))],
            "exporting": S["export"].get(sid), "chat": chat.load(sid),
            "notes": notes.user_notes(sid), "notes_generating": sid in S["notegen"], "notes_error": (m.get("notes_error") or ""),
            # the Notes tab: one editable document per language (the AI notes written out, or the user's edited copy)
            "docs": {base: notes.doc(sid, base, j("minutes.json", None), base), **{l: notes.doc(sid, l, x, base) for l, x in i18n.items() if x}},
            "todo_updates": dict(todo_sync.load(sid), running=sid in S["syncing"]), "participants": (j("screen.json", {}) or {}).get("participants") or []}


def perms(*argv):
    """Permission status via bin/perms (a child of the app, so macOS attributes the prompts to Clarie)."""
    try:
        r = subprocess.run(core.helper("perms", *argv), capture_output=True, text=True, timeout=130)
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception as e:
        return {"error": str(e)[:200]}


def all_todos(lang=None):
    """Open + done to-dos across finished meetings, newest meeting first (feeds the home page to-do card): each with its id,
    whether it's the user's own, its due date and status (todos.py), and what the secretary pass made of it (focus.py): whether
    it needs the user ("mine", "follow", "none", or None while Clarie hasn't decided yet), why, its project, its wording in the
    UI language ("show") and its rank (today / week / later). Returns (to-dos, number not decided yet)."""
    out = []; keys = TD.me_keys(); fd = focus.snapshot(); pending = 0
    for m in list_sessions():
        if m.get("status") != "done": continue
        items = TD.load(m["id"])
        tr = []
        if m.get("sample") and lang in ("en", "ja"):       # the sample ships in each UI language; real meetings keep what the model wrote
            try: tr = json.load(open(os.path.join(core.sdir(m["id"]), f"minutes.{lang}.json"), encoding="utf-8")).get("action_items", [])
            except Exception: tr = []
        for i, x in enumerate(items):
            v = TD.view(x, i, m, keys, tr[i] if i < len(tr) else None)
            f = focus.look(fd, m["id"], x, v["owner_is_me"])
            if f["focus"] is None and not v["done"] and not m.get("sample"): pending += 1
            out.append(dict(v, session=m["id"], title=m.get("title") or m.get("window_title") or m["id"], started=m.get("started"), sample=bool(m.get("sample")),
                            focus=f["focus"], focus_why=f["why"], project=f["project"], show=f["title"], rank=f["rank"]))
    return out, pending


def detail_todos(sid, m):
    """A meeting's to-dos for its To-do tab, with the same id / owner / due date / status as the home page."""
    keys = TD.me_keys()
    return [dict(x, **{k: v for k, v in TD.view(x, i, m, keys).items() if k in ("owner_is_me", "due_date", "status", "days_overdue")})
            for i, x in enumerate(TD.load(sid))]


# meeting apps first, then browsers (Meet): macOS bundle ids, or on Windows the lowercase exe name (windows/helpers/capture.py)
MEETING_APPS = ("us.zoom.xos", "com.microsoft.teams2", "com.microsoft.teams", "com.cisco.webexmeetingsapp", "com.tinyspeck.slackmacgap",
                "com.google.Chrome", "com.apple.Safari", "com.apple.FaceTime") if not core.IS_WIN else \
               ("zoom.exe", "ms-teams.exe", "teams.exe", "webexmta.exe", "ciscocollabhost.exe", "slack.exe", "chrome.exe", "msedge.exe", "firefox.exe")
MEETING_APPS_FIRST = 6 if core.IS_WIN else 5


def windows(thumbs=True):
    r = subprocess.run(core.helper("capture", "--list-windows", *(["--thumbs"] if thumbs else [])), capture_output=True, text=True, timeout=40)
    if r.returncode != 0: core.log("capture --list-windows failed:", r.returncode, (r.stderr or "")[-1500:])
    arr = [w for w in json.loads(r.stdout or "[]") if w.get("bundle") not in ("local.meetingpilot", "clarie.exe")]
    def rank(w):
        title = (w.get("title") or "").lower()
        meet = 0 if w.get("bundle") in MEETING_APPS[:MEETING_APPS_FIRST] else (1 if any(k in title for k in ("meet", "zoom", "teams", "会議", "huddle")) else 2)
        return (meet, w.get("app", ""), title)
    return sorted(arr, key=rank)


# ---------------------------------------------------------------- meeting detection (detect.py + bin/detect)
def activate_app():
    """Bring Clarie's window forward (the app shell reopens it if it was closed)."""
    b = os.environ.get("MP_APP_BUNDLE")
    try:
        if core.IS_WIN:      # a second Clarie.exe hands over to the running one, which shows its window (windows/shell)
            if os.environ.get("MP_APP_EXE"): subprocess.Popen([os.environ["MP_APP_EXE"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else: subprocess.Popen(["open", b] if b else ["open", "-b", "local.meetingpilot"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError: pass


def auto_start(w, app, cal_title=None):
    """Start button on the "meeting detected" bar (or a calendar meeting the user chose to record): record that window
    with the options used last time in the picker."""
    if core.CLOUD and not core.work_engine(): raise RuntimeError("SIGN_IN")
    st = core.settings()
    return start_live(w["id"], f'{w.get("app", "")} — {w.get("title") or ""}', "", st.get("rec_mic_on", True), True, "auto",
                      translate=st.get("rec_translate", True), bundle=app.get("bundle"), cal_title=cal_title)


def open_url(url):
    """Open a calendar meeting's link in the default browser / meeting app."""
    if not re.match(r"https?://", url or ""): return
    try: core.open_path(url)
    except OSError as e: core.log("couldn't open the meeting link:", e)


def open_picker(bundle):
    activate_app(); broadcast({"ev": "open_picker", "bundle": bundle})


DET = detect.Detector({"recording": lambda: None if S["paused_at"] else S["live_sid"],      # paused: free to offer a new call (Start ends the paused one)
                        "rec_bundle": lambda: (core.read_meta(S["live_sid"]) or {}).get("window_bundle") if S["live_sid"] else None,
                        "stopping": lambda: bool(S["live_sid"]) and S.get("stopping") == S["live_sid"],     # stop sent, still saving
                       "windows": lambda: windows(False), "start": auto_start, "stop": stop_live, "open_picker": open_picker, "open_url": open_url,
                       "broadcast": broadcast})


# ---------------------------------------------------------------- HTTP
def upcoming_text():
    """The calendar's next meetings, for the home page's Ask Clarie ("prep me for my next meeting")."""
    try: c = DET.calendar_state()
    except Exception: return ""
    if c.get("status") != "granted": return ""
    fmt = lambda ts: datetime.datetime.fromtimestamp(ts).strftime("%a %m-%d %H:%M")
    rows = [f"- {fmt(e['start'])}–{datetime.datetime.fromtimestamp(e['end']).strftime('%H:%M')} · {e['title']}"
            + "".join(f" · {x}" for x in (e.get("provider"), f"{e['attendees'] + 1} people" if e.get("attendees") else "") if x)
            + (" (now)" if e.get("now") else "") for e in (c.get("events") or [])[:12] if e.get("meeting")]
    return "## Upcoming meetings (from the user's calendar)\n" + "\n".join(rows) if rows else ""


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def port(self): return self.server.server_address[1]

    def host_ok(self):
        """Only requests addressed to this server by its loopback name (a DNS-rebound page sends its own host name)."""
        return (self.headers.get("Host") or "").lower() in (f"127.0.0.1:{self.port()}", f"localhost:{self.port()}")

    def cookie_name(self): return f"clarie_t{self.port()}"

    def authed(self):
        t = self.headers.get("X-Clarie-Token") or ""
        if not t:
            try:
                c = http.cookies.SimpleCookie(self.headers.get("Cookie") or "")
                t = c[self.cookie_name()].value if self.cookie_name() in c else ""
            except http.cookies.CookieError: t = ""
        return hmac.compare_digest(t.encode(), TOKEN.encode())

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = u.path
        if not self.host_ok(): return self.send_json({"error": "bad host"}, 421)
        q = urllib.parse.parse_qs(u.query)
        if p in ("/", "/index.html") and (q.get("t") or [""])[0]:
            if not hmac.compare_digest(q["t"][0].encode(), TOKEN.encode()): return self.send_json({"error": "forbidden"}, 403)
            self.send_response(303)          # the token goes into an HttpOnly cookie, and out of the address bar
            self.send_header("Set-Cookie", f"{self.cookie_name()}={TOKEN}; Path=/; HttpOnly; SameSite=Lax")
            self.send_header("Location", "/"); self.send_header("Content-Length", "0"); self.end_headers(); return
        if p == "/api/ping": return self.send_json({"mac": ping_mac((q.get("n") or [""])[0][:128])})
        if not (p in OPEN_GET or p.startswith("/static/") or self.authed()):
            return self.send_json({"error": "forbidden"}, 403)
        try:
            if p in ("/", "/index.html"): return self.file(os.path.join(WEB, "index.html"), csp=csp())
            if p == "/api/state":
                with lock:
                    return self.send_json({"sessions": list_sessions(), "live_sid": S["live_sid"], "live_status": S["live_status"],
                                           "live_cues": S["live_cues"].get(S["live_sid"], []) if S["live_sid"] else [],
                                           "live_translate": (core.read_meta(S["live_sid"]) or {}).get("live_translate", True) is not False if S["live_sid"] else True,
                                           "llm": core.llm_mode(), "work": core.work_engine(), "models": core.models(), 
                                           "signed_in": bool((core.auth() or {}).get("access_token")), "cloud": core.CLOUD,
                                           "asr": core.asr_engine(), "model": model.status(),
                                           "update": updater.status(),
                                           "target_lang": core.target_lang(), "targets": {k: v[1] for k, v in core.TARGETS.items()}, "translation_cost": core.TRANSLATION_COST,
                                           "detect": {"on": detect.enabled(), "available": detect.available()}, "profile": TD.profile(), "screen_speakers": speakers.enabled(),
                                           "live_asr": live_asr_choice(), "local_asr_fast": core.live_local_fast(), "live_engine": core.live_asr_engine(),
                                           "archive": core.ARCHIVE, "data": core.DATA, "platform": "windows" if core.IS_WIN else "mac"})
            if p == "/api/llm_test":
                try:
                    core.llm("Reply with OK.", "ping", model=core.LIVE_MODEL, max_tokens=8, effort="low", retries=1); return self.send_json({"ok": True, "mode": core.llm_mode()})
                except core.CreditError: return self.send_json({"ok": False, "error": "INSUFFICIENT_CREDITS"})
                except Exception as e:
                    core.log("model check failed:", e); return self.send_json({"ok": False, "error": core.user_error(e)})
            if p == "/api/agents": return self.send_json(agents.status())
            if p == "/api/calendar": return self.send_json(DET.calendar_state())
            if p == "/api/memory": return self.send_json({"enabled": memory.enabled(), "facts": memory.facts()})
            if p == "/api/chat_engines": return self.send_json({"engines": chat.engines(), "current": chat.engine(), "work": core.work_engine()})
            if p == "/api/home_chat": return self.send_json({"chat": chat.load(chat.HOME), "busy": chat.HOME in S["chatting"]})
            if p == "/api/todos":
                items, pending = all_todos(urllib.parse.parse_qs(u.query).get("lang", [None])[0])
                focus.ensure(broadcast)      # learn who the user is / pick new to-dos in the background
                return self.send_json({"todos": items, "focus": focus.state(pending)})
            if p == "/api/focus": return self.send_json(focus.state())
            if p == "/api/perms": return self.send_json(perms("status"))
            if p == "/api/model": return self.send_json(model.status())
            if p == "/api/update": return self.send_json(updater.check(force="check" in u.query))
            if p == "/auth/callback":           # opened in the system browser: it only posts the code back here
                return self.file(os.path.join(WEB, "callback.html"), csp="default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                 "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            if p == "/api/auth/code":      # OAuth / email-confirm code captured by the system browser, picked up by the app once
                with lock: c, S["auth_code"] = S.get("auth_code"), None
                return self.send_json({"code": c})
            if p == "/api/windows": return self.send_json({"windows": windows("nothumbs" not in u.query)})
            if p.startswith("/api/session/"):
                d = session_detail(p.split("/")[-1]); return self.send_json(d) if d else self.send_json({"error": "not found"}, 404)
            if p == "/api/stream": return self.sse()
            if p.startswith("/files/"):
                parts = p.split("/", 3)
                sid, name = (urllib.parse.unquote(x) for x in (parts[2:4] if len(parts) == 4 else ("", "")))
                # checked after decoding: "%2e%2e%2f" is "../" once unquoted
                path = safe_join(core.sdir(sid), name) if valid_sid(sid) and name and "/" not in name and "\\" not in name else None
                if not path: return self.send_json({"error": "bad path"}, 400)
                return self.file(path)
            if p.startswith("/static/"):
                path = safe_join(WEB, os.path.basename(urllib.parse.unquote(p)))
                return self.file(path) if path else self.send_json({"error": "bad path"}, 400)
            self.send_json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception as e:
            core.log("request failed", p, repr(e))
            try: self.send_json({"error": "E_GENERIC"}, 500)
            except Exception: pass

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        if not self.host_ok(): return self.send_json({"error": "bad host"}, 421)
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{self.port()}", f"http://localhost:{self.port()}"):
            return self.send_json({"error": "forbidden origin"}, 403)      # block cross-site requests from other web pages
        authed = self.authed()
        if not authed and p not in OPEN_POST: return self.send_json({"error": "forbidden"}, 403)
        try:
            if p == "/api/update/file":   # an update file the dashboard downloaded (the backend's own download is held back): raw body
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                try: return self.send_json(updater.receive((q.get("kind") or [""])[0], (q.get("build") or [""])[0], self.rfile,
                                                           int(self.headers.get("Content-Length") or 0)))
                except RuntimeError as e: self.close_connection = True; return self.send_json({"error": str(e)}, 409)
            b = self.body()
            if not isinstance(b, dict): return self.send_json({"error": "bad request"}, 400)
            # every route's "session" is a meeting id, never a path (/api/auth/session: the sign-in session object instead)
            if p != "/api/auth/session" and b.get("session") not in (None, "", chat.HOME) and not valid_sid(b["session"]):
                return self.send_json({"error": "not found"}, 404)
            if p in ("/api/start", "/api/import", "/api/reprocess") and core.CLOUD and not core.work_engine():
                return self.send_json({"error": "SIGN_IN"}, 401)      # recording/processing needs the signed-in account, local keys or the user's own agent
            if p == "/api/start":
                core.save_settings(rec_mic_on=bool(b.get("mic", True)), rec_translate=bool(b.get("translate", True)),   # the "meeting detected" bar starts with these
                                   **({"live_asr": b["asr"]} if b.get("asr") in ("cloud", "local", "off") else {}))
                ev = None if b.get("title") else DET.event_now(b.get("bundle"))      # recording during a calendar meeting: name it after the event
                sid = start_live(int(b["window_id"]), b.get("window_title", ""), b.get("title", ""), b.get("mic", True), b.get("overlay", True), b.get("lang", "auto"),
                                 target=b.get("target"), translate=b.get("translate", True), bundle=b.get("bundle"), cal_title=ev and ev["title"], asr=b.get("asr"))
                return self.send_json({"session": sid})
            if p == "/api/live_translate":    # switch live translation on/off while recording (live.py checks it for every new line)
                sid = S["live_sid"]
                if not sid: return self.send_json({"error": "E_NOT_RECORDING"}, 400)
                core.update_meta(sid, live_translate=bool(b.get("on")))
                broadcast({"ev": "live_translate", "session": sid, "on": bool(b.get("on"))}); return self.send_json({"ok": True, "on": bool(b.get("on"))})
            if p == "/api/stop": stop_live(); return self.send_json({"ok": True})
            if p == "/api/pause": pause_live(); return self.send_json({"ok": True})
            if p == "/api/resume": resume_live(); return self.send_json({"ok": True})
            if p == "/api/sample":        # built-in sample meeting: remove it, or bring it back
                if b.get("action") == "remove": sample.remove()
                else: sample.ensure(force=True)
                return self.send_json({"ok": True})
            if p in ("/api/reprocess", "/api/burn") and (core.read_meta(b.get("session")) or {}).get("sample"):
                return self.send_json({"error": "E_SAMPLE_NO_RECORDING"}, 400)
            if p in ("/api/reprocess", "/api/add_lang") and b.get("session") in S["export"]:
                return self.send_json({"error": "BUSY"}, 409)          # its subtitles are being burned into a video right now
            if p == "/api/reprocess":
                sid = b["session"]; m = core.read_meta(sid) or {}
                sd = core.sdir(sid); raw = os.path.join(sd, "raw.mp4")
                # best source first: the imported file, the recording, its subtitle-free copy, and last the subtitled video
                src = next((f for f in (m.get("source"), raw, os.path.join(sd, "clean.mp4"), os.path.join(sd, "final.mp4")) if f and os.path.exists(f)), None)
                if not src: return self.send_json({"error": "E_NO_SOURCE"}, 400)
                if src == raw: src = None
                # Follow up: lang "orig" (or none) = the meeting's own language only; a language code = also translate into it
                lang = b.get("lang") if b.get("lang") in core.MINUTES_LANGS else None
                core.update_meta(sid, status="processing", error="", stages={}, follow_lang=lang); S["post_q"].put((sid, src)); broadcast({"ev": "session_updated", "session": sid}); return self.send_json({"ok": True})
            if p == "/api/add_lang":      # a followed-up meeting in another language: translate its subtitles and minutes (no re-transcription)
                sid, lang = b.get("session"), b.get("lang"); m = core.read_meta(sid) or {}
                if lang not in core.MINUTES_LANGS: return self.send_json({"error": "bad language"}, 400)
                if m.get("status") != "done": return self.send_json({"error": "BUSY"}, 409)
                if m.get("sample"): return self.send_json({"error": "E_SAMPLE_NO_LANG"}, 400)
                if not core.work_engine(): return self.send_json({"error": "SIGN_IN"}, 401)
                core.update_meta(sid, status="processing", error="", stages={}); S["post_q"].put((sid, None, "--add-lang", lang))
                broadcast({"ev": "session_updated", "session": sid}); return self.send_json({"ok": True})
            if p == "/api/burn":          # "Export with subtitles": burn them into a copy for sharing (final.mp4); the meeting stays as it is
                sid = b["session"]; sd = core.sdir(sid); m = core.read_meta(sid) or {}
                if not os.path.exists(os.path.join(sd, "cues.json")): return self.send_json({"error": "no subtitles yet"}, 400)
                src = next((f for f in (os.path.join(sd, "clean.mp4"), os.path.join(sd, "raw.mp4"), m.get("source")) if f and os.path.exists(f)), None)
                if not src: return self.send_json({"error": "E_SOURCE_GONE"}, 400)
                if sid in S["export"]: return self.send_json({"ok": True})
                if m.get("status") in ("processing", "recording", "paused", "starting", "stopping"): return self.send_json({"error": "BUSY"}, 409)
                lang = b.get("lang") if b.get("lang") in core.MINUTES_LANGS else None
                S["export"][sid] = 0.0; S["export_q"].put((sid, src, *(["--lang", lang] if lang else [])))
                broadcast({"ev": "export", "session": sid, "pct": 0.0}); return self.send_json({"ok": True})
            if p == "/api/delete":
                try: delete_session(str(b.get("session") or ""))
                except RuntimeError: return self.send_json({"error": "BUSY"}, 409)
                except ValueError: return self.send_json({"error": "not found"}, 404)
                broadcast({"ev": "session_deleted", "session": b["session"]}); return self.send_json({"ok": True})
            if p == "/api/screen_speakers":   # Settings: read participants and the active speaker from screenshots of the meeting window
                core.save_settings(screen_speakers=bool(b.get("on"))); return self.send_json({"on": speakers.enabled()})
            if p == "/api/calendar":       # calendar reminders: ask for access, open its privacy settings, change settings, join a meeting
                a = b.get("action")
                if a == "connect":
                    if not DET.request_calendar(): return self.send_json(dict(DET.calendar_state(), error="NOT_RUNNING"), 409)
                elif a == "open_settings" and not core.IS_WIN: core.open_path("x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars")
                elif a == "settings": DET.set_calendar(b.get("remind"), b.get("before"))
                elif a == "join":
                    if not DET.join(str(b.get("id") or "")): return self.send_json({"error": "not found"}, 404)
                else: return self.send_json({"error": "bad request"}, 400)
                return self.send_json(DET.calendar_state())
            if p == "/api/detect":         # Settings: show the "meeting detected" bar
                DET.set_enabled(bool(b.get("on"))); return self.send_json({"on": detect.enabled(), "available": detect.available()})
            if p == "/api/target":
                if b.get("target") not in core.TARGETS: return self.send_json({"error": "bad language"}, 400)
                core.save_settings(target_lang=b["target"]); return self.send_json({"target_lang": b["target"]})
            if p == "/api/ui_lang":           # the interface language: processing also writes the minutes in it, so they are ready when the meeting is done
                if b.get("lang") not in ("zh", "en", "ja"): return self.send_json({"error": "bad language"}, 400)
                if core.settings().get("ui_lang") != b["lang"]: core.save_settings(ui_lang=b["lang"])
                return self.send_json({"ui_lang": b["lang"]})
            if p == "/api/import":
                path = os.path.expanduser(b["path"])
                if not os.path.exists(path): return self.send_json({"error": "E_FILE_NOT_FOUND"}, 400)
                if b.get("target") in core.TARGETS: core.save_settings(target_lang=b["target"])
                sid = datetime.datetime.now().strftime("%Y%m%d-%H%M%S"); os.makedirs(core.sdir(sid), exist_ok=True)
                core.update_meta(sid, id=sid, started=datetime.datetime.now().isoformat(timespec="seconds"), title=os.path.basename(path),
                                 window_title=os.path.basename(path), source=path, status="processing", stages={},
                                 lang=b.get("lang") if b.get("lang") in ("en", "zh", "ja") else None,
                                 follow_lang=core.minutes_code(b.get("target")) if b.get("target") in core.TARGETS else None)
                S["post_q"].put((sid, path)); broadcast({"ev": "session_started", "session": sid}); return self.send_json({"session": sid})
            if p == "/api/chat_engine":   # which agent answers in Ask Clarie (saved; falls back when it isn't available)
                if b.get("engine") not in [e["id"] for e in chat.engines()]: return self.send_json({"error": "bad engine"}, 400)
                core.save_settings(chat_engine=b["engine"]); return self.send_json({"engines": chat.engines(), "current": chat.engine(), "work": core.work_engine()})
            if p == "/api/work_engine":   # who does the AI work after meetings: the user's own agent or Clarie's model (core.work_engine)
                if b.get("engine") not in [e["id"] for e in chat.engines()]: return self.send_json({"error": "bad engine"}, 400)
                core.save_settings(work_engine=b["engine"])
                return self.send_json({"engines": chat.engines(), "current": chat.engine(), "work": core.work_engine()})
            if p == "/api/chat": return self.chat(b)
            if p == "/api/agent_login":   # Ask Clarie: the user's agent isn't signed in -> open Terminal with its sign-in command
                cli = {"claude-code": ("claude", "auth login"), "codex": ("codex", "login")}.get(b.get("engine"))
                path = cli and agents.find_cli(cli[0])
                if not path: return self.send_json({"error": "not installed"}, 400)
                if core.IS_WIN:      # a console window of its own that stays open after the sign-in
                    subprocess.Popen(["cmd.exe", "/k", path, *cli[1].split()], creationflags=subprocess.CREATE_NEW_CONSOLE)
                else:
                    cmd = f"{shlex.quote(path)} {cli[1]}"
                    script = 'tell application "Terminal"\nactivate\ndo script ' + json.dumps(cmd) + '\nend tell'
                    subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self.send_json({"ok": True, "command": f"{cli[0]} {cli[1]}"})
            if p == "/api/memory":         # Settings → Memory: what Clarie remembers about the user
                a = b.get("action")
                if a == "toggle": memory.set_enabled(bool(b.get("on")))
                elif a == "remove": memory.remove(str(b.get("id") or ""))
                elif a == "clear": memory.clear()
                elif a == "add":
                    try: memory.add(b.get("text"), source="user")
                    except ValueError as e: return self.send_json({"error": str(e)}, 400)
                else: return self.send_json({"error": "bad request"}, 400)
                return self.send_json({"enabled": memory.enabled(), "facts": memory.facts()})
            if p == "/api/share":          # Share meeting: the dialog's actions (share.py keeps the cloud copy in step)
                sid = str(b.get("session") or "")
                if not known_sid(sid): return self.send_json({"error": "not found"}, 404)
                if not share.signed_in(): return self.send_json({"error": "SIGN_IN"}, 401)
                return self.send_json(*share_action(sid, b))
            if p == "/api/todo":           # the To-do list's edits: check off / reopen, take it ("me") / give it back (""), edit, add, delete
                sid = str(b.get("session") or "")
                if not known_sid(sid): return self.send_json({"error": "not found"}, 404)
                m = core.read_meta(sid) or {}
                act = b.get("action")
                if act in ("add", "delete", "edit") and m.get("status") in todo_sync.BUSY: return self.send_json({"error": "BUSY"}, 409)
                if act == "delete":
                    try: gone = TD.delete(sid, b.get("id"))
                    except KeyError: return self.send_json({"error": "not found"}, 404)
                    return self.send_json({"ok": True, "deleted": gone.get("id")})
                if act == "add":
                    try: i, t = TD.add(sid, b.get("task"), b.get("owner") or "", b.get("due_date") or "", b.get("due_date") or "",
                                       b.get("priority") or "中", b.get("context") or "")
                    except ValueError: return self.send_json({"error": "EMPTY"}, 400)
                    return self.send_json({"ok": True, "todo": dict(t, **TD.view(t, i, m))})
                edits = {}
                if "owner" in b:
                    edits["owner"] = TD.me_name() if b["owner"] == "me" else (str(b["owner"] or "").strip()[:80] or core.KEEP)
                    edits["mine"] = b["owner"] == "me" or TD.is_me(edits["owner"])
                if "task" in b:
                    task = str(b.get("task") or "").strip()[:2000]
                    if not task: return self.send_json({"error": "EMPTY"}, 400)
                    edits["task"] = task
                if "due_date" in b:            # from the date picker: YYYY-MM-DD, or "" for no deadline
                    dd = str(b.get("due_date") or "").strip()
                    if dd and not re.fullmatch(r"20\d\d-\d\d-\d\d", dd): return self.send_json({"error": "bad date"}, 400)
                    edits.update(due_date=dd, due=dd or core.KEEP)
                if b.get("priority") in ("高", "中", "低"): edits["priority"] = b["priority"]
                if "context" in b: edits["context"] = str(b.get("context") or "").strip()[:2000]
                if "done" in b and not b["done"]:      # reopened: a to-do a later meeting closed stays open from now on
                    cur = next((x for x in TD.load(sid) if x.get("id") == b.get("id")), {})
                    if cur.get("resolution"): edits.update(resolution="", close_reason="", closed_in="", closed_by="", ai_skip=cur.get("closed_by") == "ai")
                if edits: edits["edited"] = True
                was = next((x for x in TD.load(sid) if x.get("id") == b.get("id")), None) if b.get("id") else None
                try: i, t = TD.update(sid, b.get("id") if b.get("id") else b.get("index"), done=b["done"] if "done" in b else None, **edits)
                except KeyError: return self.send_json({"error": "not found"}, 404)
                v = TD.view(t, i, m)
                try:                           # what the user did teaches Clarie what is theirs (focus.py)
                    if t.get("id") and not m.get("sample"):
                        if b.get("owner") == "me": focus.set_override(sid, t["id"], False); focus.feedback(sid, t["id"], "mine")
                        elif "owner" in b and not b["owner"]: focus.set_override(sid, t["id"], True); focus.feedback(sid, t["id"], "not_mine")
                        elif b.get("done") and was and not was.get("done") and not v["owner_is_me"]: focus.feedback(sid, t["id"], "did")
                except Exception as e: core.log("focus feedback failed:", e)
                return self.send_json({"ok": True, "todo": dict(t, **v)})
            if p == "/api/note":           # Quick note: create one; autosave its text / title (any meeting's notes too); Generate note
                a = b.get("action")
                if a == "create":
                    sid = notes.create(b.get("title") or ""); broadcast({"ev": "session_started", "session": sid}); return self.send_json({"session": sid})
                sid = str(b.get("session") or "")
                if not known_sid(sid): return self.send_json({"error": "not found"}, 404)
                if a == "save":
                    m = notes.save(sid, b.get("text"), b.get("title"), b.get("lang"))
                    if "title" in b: broadcast({"ev": "note_title", "session": sid, "title": m.get("title") or ""})
                    return self.send_json({"ok": True, "meta": m})
                if a == "generate":
                    if (core.read_meta(sid) or {}).get("status") in notes.BUSY: return self.send_json({"error": "BUSY"}, 409)
                    if not core.work_engine(): return self.send_json({"error": "SIGN_IN"}, 401)
                    if not notes.user_notes(sid).strip() and not os.path.exists(os.path.join(core.sdir(sid), "cues.json")): return self.send_json({"error": "EMPTY"}, 400)
                    with lock:
                        if sid in S["notegen"]: return self.send_json({"ok": True, "running": True})
                        S["notegen"][sid] = time.time()
                    def go():
                        err = ""
                        try:
                            notes.generate(sid)
                            try: todo_sync.run(sid)          # the note may say earlier to-dos are done or no longer needed
                            except Exception as e: core.log("to-do sync after note failed", sid, e)
                        except core.CreditError: err = "INSUFFICIENT_CREDITS"
                        except Exception as e: core.log("note generation failed", sid, e); err = core.user_error(e)
                        finally:
                            with lock: S["notegen"].pop(sid, None)
                        core.update_meta(sid, notes_error=err)
                        broadcast({"ev": "note_generated", "session": sid, "error": err})
                    threading.Thread(target=go, daemon=True).start()
                    broadcast({"ev": "note_generating", "session": sid})
                    return self.send_json({"ok": True, "running": True})
                return self.send_json({"error": "bad request"}, 400)
            if p == "/api/todo_sync":      # updates this meeting made to earlier to-dos: apply / undo / dismiss one, or check again
                sid = str(b.get("session") or ""); a = b.get("action")
                if not known_sid(sid): return self.send_json({"error": "not found"}, 404)
                if a == "run":
                    if (core.read_meta(sid) or {}).get("status") != "done": return self.send_json({"error": "BUSY"}, 409)
                    if not core.work_engine(): return self.send_json({"error": "SIGN_IN"}, 401)
                    with lock:
                        if sid in S["syncing"]: return self.send_json({"ok": True, "running": True})
                        S["syncing"].add(sid)
                    def go():
                        err = ""
                        try:
                            if todo_sync.run(sid) is None: err = "FAILED"
                        except core.CreditError: err = "INSUFFICIENT_CREDITS"
                        except Exception as e: core.log("to-do sync failed", sid, e); err = core.user_error(e)
                        finally:
                            with lock: S["syncing"].discard(sid)
                        broadcast({"ev": "todo_sync", "session": sid, "error": err})
                    threading.Thread(target=go, daemon=True).start()
                    return self.send_json({"ok": True, "running": True})
                if a not in ("apply", "undo", "dismiss"): return self.send_json({"error": "bad request"}, 400)
                try: d = todo_sync.act(sid, str(b.get("uid") or ""), a)
                except KeyError: return self.send_json({"error": "not found"}, 404)
                except RuntimeError: return self.send_json({"error": "GONE"}, 409)
                return self.send_json(dict(d, ok=True))
            if p == "/api/focus":          # who the user is (Settings > You, the home page) and "Not for me" on a to-do (focus.py)
                a = b.get("action")
                if a == "save":
                    if "name" in b or "aliases" in b: TD.save_profile(b.get("name"), b.get("aliases")); broadcast({"ev": "profile"})
                    focus.save_stated(b.get("role") if "role" in b else None, b.get("focus") if "focus" in b else None, True)
                elif a == "confirm": focus.confirm()
                elif a == "relearn": focus.relearn()
                elif a in ("hide", "show"):
                    sid, tid = str(b.get("session") or ""), str(b.get("id") or "")
                    if not known_sid(sid): return self.send_json({"error": "not found"}, 404)
                    focus.set_override(sid, tid, a == "hide")
                    if a == "hide": focus.feedback(sid, tid, "not_mine")
                else: return self.send_json({"error": "bad request"}, 400)
                focus.ensure(broadcast)
                return self.send_json(focus.state())
            if p == "/api/profile":        # Settings > You: the user's name and the other names people use for them
                pr = TD.save_profile(b.get("name"), b.get("aliases"))
                broadcast({"ev": "profile"}); return self.send_json({"profile": pr})
            if p == "/api/agents":         # Connect page: add/remove Clarie in an agent's config, or set what agents may do
                a = b.get("action")
                try:
                    if a == "access": agents.set_access(b.get("access")); return self.send_json(agents.status())
                    if a == "connect": agents.connect(str(b.get("client"))); return self.send_json(agents.status())
                    if a == "disconnect": agents.disconnect(str(b.get("client"))); return self.send_json(agents.status())
                except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as e:
                    return self.send_json(dict(agents.status(), error=str(e)), 400)
                return self.send_json({"error": "bad request"}, 400)
            if p == "/api/open":
                sid = b.get("session"); what = b.get("what", "folder"); m = core.read_meta(sid) or {}
                target = {"folder": core.sdir(sid), "archive": m.get("archive") or core.ARCHIVE, "video": m.get("final_video") or core.sdir(sid),
                          "export": os.path.join(core.sdir(sid), "final.mp4")}[what]
                core.open_path(target, reveal=os.path.isfile(target)); return self.send_json({"ok": True})
            if p == "/api/pick" and core.IS_WIN:      # the Windows file chooser, in front of Clarie's window
                return self.send_json(pick_file_windows())
            if p == "/api/pick":         # native Finder file chooser (works in the app and in a browser)
                script = ['tell application "System Events" to activate',
                          'POSIX path of (choose file with prompt "选择要处理的会议视频/音频" of type {"public.movie", "public.audio", "public.mpeg-4"})']
                r = subprocess.run(["osascript"] + sum([["-e", x] for x in script], []), capture_output=True, text=True)
                if r.returncode != 0: return self.send_json({"path": "", "cancelled": True})
                return self.send_json({"path": r.stdout.strip()})
            if p == "/api/auth/session":   # dashboard signed in / refreshed its token / signed out
                if b.get("access_token"):
                    old = core.auth() or {}
                    rec = core.auth_record(b["session"]) if isinstance(b.get("session"), dict) and b["session"].get("access_token") else \
                        {"access_token": b["access_token"], "user_id": b.get("user_id"), "email": b.get("email"), "expires_at": b.get("expires_at")}
                    # the backend may have renewed the token while the window was hidden: never go back to an older one
                    stale = old.get("user_id") == rec.get("user_id") and (old.get("expires_at") or 0) > (rec.get("expires_at") or 0)
                    if not stale: core.save_auth(rec)
                else: core.save_auth(None)
                broadcast({"ev": "auth_changed"}); return self.send_json({"ok": True, "llm": core.llm_mode()})
            if p == "/api/auth/stored":    # the dashboard's sign-in storage: the session as the backend last saved (or renewed) it
                return self.send_json({"session": (core.auth() or {}).get("session")})
            if p == "/api/auth/code":      # posted by /auth/callback in the system browser
                code = str(b.get("code") or "")
                if not re.fullmatch(r"[A-Za-z0-9_\-]{8,200}", code): return self.send_json({"error": "bad code"}, 400)
                with lock: S["auth_code"] = code
                broadcast({"ev": "auth_code"}); return self.send_json({"ok": True})
            if p == "/api/open_url":       # open checkout / Google sign-in in the default browser (Google blocks embedded web views)
                url = str(b.get("url") or "")
                host = urllib.parse.urlparse(url).hostname or ""
                okhost = host.endswith(".supabase.co") or host.endswith("stripe.com") or host.endswith(".card0.app") or host in ("127.0.0.1", "localhost")
                if not url.startswith("https://") and not url.startswith("http://127.0.0.1") or not okhost: return self.send_json({"error": "url not allowed"}, 400)
                core.open_path(url); return self.send_json({"ok": True})
            if p == "/api/notify":         # checkout finished in the system browser -> app re-reads the plan; an AI agent changed a meeting
                if b.get("ev") == "agent_changed":
                    if not authed: return self.send_json({"error": "forbidden"}, 403)
                    if valid_sid(b.get("session")): share.kick(b["session"])     # an agent's MCP server changed it: a shared copy hears soon
                    broadcast({"ev": "agent_changed", "session": str(b.get("session") or "")[:80]}); return self.send_json({"ok": True})
                if b.get("ev") != "billing_changed": return self.send_json({"error": "bad event"}, 400)
                broadcast({"ev": "billing_changed"}); return self.send_json({"ok": True})
            if p == "/api/model":         # local Whisper model: start/resume or pause the background download
                if b.get("action") not in ("start", "pause"): return self.send_json({"error": "bad request"}, 400)
                return self.send_json(model.start() if b["action"] == "start" else model.pause())
            if p == "/api/update":        # in-app update: download + install (hot patch or new app), then apply a staged new app
                a = b.get("action")
                if a == "install":
                    try: return self.send_json(updater.install())
                    except RuntimeError as e: return self.send_json({"error": str(e)}, 409)
                if a == "apply":
                    try: return self.send_json(updater.apply())
                    except RuntimeError as e: return self.send_json({"error": str(e)}, 409)
                if a == "manifest":       # the manifest as the dashboard read it, when the backend's own check can't get through
                    try: return self.send_json(updater.from_browser(b.get("manifest")))
                    except RuntimeError as e: return self.send_json({"error": str(e)}, 400)
                return self.send_json({"error": "bad request"}, 400)
            if p == "/api/perms":         # onboarding: request a permission or open its System Settings pane
                if b.get("action") not in ("request", "open") or b.get("kind") not in ("mic", "screen", "speech"): return self.send_json({"error": "bad request"}, 400)
                return self.send_json(perms(b["action"], b["kind"]))
            if p == "/api/settings":     # browser/dev mode: keep credentials in memory only
                for k_in, k_env in (("gateway_url", "ANTHROPIC_BEDROCK_BASE_URL"), ("token", "AWS_BEARER_TOKEN_BEDROCK"), ("api_key", "ANTHROPIC_API_KEY")):
                    if b.get(k_in): os.environ[k_env] = b[k_in]; core._clean_env()
                core._client = None; return self.send_json({"llm": core.llm_mode()})
            self.send_json({"error": "not found"}, 404)
        except Exception as e:
            core.log("request failed", p, repr(e))
            self.send_json({"error": str(e) if isinstance(e, (ValueError, RuntimeError)) and re.fullmatch(r"[A-Z][A-Z0-9_]+", str(e)) else "E_GENERIC"}, 400)

    def chat(self, b):
        """Ask Clarie about a meeting, answered by the user's own agent (Claude Code, Codex) or Clarie's model (chat.engine()).
        The answer streams back as NDJSON lines: {"engine": id} first, {"d": text piece}, {"reset": true} when the text starts over
        (a retry, or a new turn after a tool call), {"action": change} for each change the agent makes (to-dos, notes, memory),
        then {"done": true, "text": full answer, "actions": [...]} or {"error": code}."""
        sid = str(b.get("session") or "")
        home = sid == chat.HOME          # the home page's conversation, about all meetings
        if not home and (not valid_sid(sid) or not core.read_meta(sid)): return self.send_json({"error": "not found"}, 404)
        if b.get("action") == "clear":
            if sid in S["chatting"]: return self.send_json({"error": "BUSY"}, 409)
            chat.clear(sid); return self.send_json({"ok": True})
        eng = chat.engine(b.get("engine"))
        if not eng: return self.send_json({"error": "SIGN_IN" if core.CLOUD else "NO_ENGINE"}, 401)   # no local agent: Clarie's model needs the account
        if not str(b.get("text") or "").strip(): return self.send_json({"error": "empty question"}, 400)
        d = None if home else session_detail(sid)
        if d is not None and not d.get("cues") and not d.get("minutes") and not d.get("notes", "").strip(): return self.send_json({"error": "NO_CONTENT"}, 409)
        with lock:
            if sid in S["chatting"]: return self.send_json({"error": "BUSY"}, 409)
            S["chatting"].add(sid)
        try:
            self.send_response(200); self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-cache"); self.send_header("Connection", "close"); self.end_headers()
            self.close_connection = True
            gone = [False]
            def out(obj):
                if gone[0]: return
                try: self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode()); self.wfile.flush()
                except OSError: gone[0] = True          # the page went away; the answer is still finished and saved
            out({"engine": eng})
            try:
                text, eng, acts = chat.ask(d, b.get("text"), b.get("lang") if b.get("lang") in ("zh", "en", "ja") else core.ui_lang(), live=S["live_sid"] == sid,
                                           on_delta=lambda piece: out({"reset": True} if piece is None else {"d": piece}), engine_id=eng,
                                           on_action=lambda a: out({"action": a}), extra=upcoming_text() if home else "")
                out({"done": True, "text": text, "engine": eng, "actions": acts})
            except localagent.AgentLogin as e:          # the page offers to sign in or to switch to another agent
                out({"error": "AGENT_LOGIN:" + e.engine})
            except Exception as e:
                core.log("chat failed", sid, e)
                # the user's own agent (Claude Code, Codex): its message helps them fix it; Clarie's model: never the raw error
                out({"error": str(e)[:200] if eng != "clarie" else core.user_error(e)})
        finally:
            with lock: S["chatting"].discard(sid)

    def file(self, path, csp=None):
        if not os.path.isfile(path): return self.send_json({"error": "not found"}, 404)
        size = os.path.getsize(path); ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        rng = self.headers.get("Range"); start, end = 0, size - 1; code = 200
        if rng and (m := re.match(r"bytes=(\d*)-(\d*)", rng)):
            if m.group(1): start = int(m.group(1))
            if m.group(2): end = min(size - 1, int(m.group(2)))
            code = 206
        self.send_response(code); self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
        self.send_header("Accept-Ranges", "bytes"); self.send_header("Content-Length", str(end - start + 1))
        if code == 206: self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store"); self.send_header("X-Content-Type-Options", "nosniff")
        if csp: self.send_header("Content-Security-Policy", csp)
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start); left = end - start + 1
            while left > 0:
                d = f.read(min(1 << 20, left))
                if not d: break
                self.wfile.write(d); left -= len(d)

    def sse(self):
        q = queue.Queue()
        with subs_lock: subs.append(q)
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive"); self.end_headers()
        try:
            while True:
                try: ev = q.get(timeout=15); self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode())
                except queue.Empty: self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except Exception: pass
        finally:
            with subs_lock: subs.remove(q)


class Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def shutdown(*_):
    with lock: p = S["live_proc"]
    if p:
        try: core.send_ctl(p, "stop"); p.wait(timeout=60)
        except Exception: pass
    os._exit(0)


def pick_file_windows():
    """Open-file dialog through PowerShell + WinForms (owned by a topmost form so it comes up in front of the app)."""
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms;"
          "$o=New-Object Windows.Forms.Form -Property @{TopMost=$true;ShowInTaskbar=$false};"
          "$d=New-Object Windows.Forms.OpenFileDialog -Property @{Title='选择要处理的会议视频/音频';"
          "Filter='视频/音频|*.mp4;*.mov;*.m4v;*.mkv;*.webm;*.avi;*.mp3;*.m4a;*.wav;*.aac;*.flac;*.ogg|所有文件|*.*'};"
          "if($d.ShowDialog($o) -eq 'OK'){$d.FileName}")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True, encoding="utf-8")
    path = r.stdout.strip()
    return {"path": path} if r.returncode == 0 and path else {"path": "", "cancelled": True}


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, shutdown); signal.signal(signal.SIGINT, shutdown)
    if core.IS_WIN:      # the app shell stops the backend by closing its stdin (and it closes by itself if the shell dies)
        threading.Thread(target=lambda: (sys.stdin.read(), shutdown()), daemon=True, name="stdin-eof").start()
    try: sample.ensure()
    except Exception as e: print("sample meeting not created:", e, flush=True)
    try: agents.write_launcher()      # keeps connected AI agents pointed at this version of the MCP server
    except Exception as e: print("agent launcher not written:", e, flush=True)
    threading.Thread(target=post_worker, daemon=True).start()
    threading.Thread(target=export_worker, daemon=True).start()
    model.busy = lambda: S["live_proc"] is not None
    model.on_change = lambda m: broadcast({"ev": "model", "model": m, "asr": core.asr_engine(), "live_engine": core.live_asr_engine()})
    updater.busy = lambda: S["live_proc"] is not None or S["post_sid"] is not None or not S["post_q"].empty() \
        or S["export_sid"] is not None or not S["export_q"].empty()
    updater.on_change = lambda u: broadcast({"ev": "update", "update": u})
    if updater.enabled(): threading.Thread(target=updater.loop, daemon=True).start()
    if core.IS_WIN: model.start()      # Windows has no built-in recognizer to fall back on: fetch SenseVoice, then Whisper, right away
    threading.Thread(target=DET.run, daemon=True).start()
    share.start(broadcast)       # shared meetings: keep them in step with their cloud copy
    core.on_change.append(share.kick)       # ... including what Ask Clarie and to-do sync change in this process
    write_token_file()
    print(f"Clarie backend on http://127.0.0.1:{PORT}  data={core.DATA}  archive={core.ARCHIVE}  llm={core.llm_mode()}", flush=True)
    if not os.environ.get("MP_TOKEN"): print(f"open http://127.0.0.1:{PORT}/?t={TOKEN}", flush=True)     # development in a browser
    Srv(("127.0.0.1", PORT), H).serve_forever()
