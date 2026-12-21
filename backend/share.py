"""Sharing a meeting with other people (they open it on the web or on their phone, at clarie.card0.app/m/<id>).

A shared meeting gets a copy in Clarie's cloud: its notes (one document per language), to-dos, transcript and minutes,
and, if the owner chooses, its recording. While it is shared, that copy is what everyone edits, and this module keeps the
meeting's own files here in step with it, both ways:

- what the owner changes here (a to-do, the notes, the title) goes up;
- what others change there comes down into todos.json, the notes files and meta.json.

meta.json "share" remembers, per meeting, the cloud id and how each item looked when last in step ("synced"): every to-do's
fields and version, every notes language's version and text hash, the title. An item that differs here from synced was
changed here; one whose cloud version is newer was changed there. To-dos go up as the fields that changed (the cloud merges
them field by field); notes go up with the version they started from (the cloud merges them line by line, see mp-share).

The cloud is reached through the mp-share Edge Function and the mp_* database functions, with the signed-in session.
A background loop asks the cloud every POLL seconds what changed (mp_share_changes) and syncs those meetings, and any
meeting changed here (kick)."""
import os, json, time, hashlib, datetime, threading, urllib.request, urllib.error
import core, notes
import todos as TD

POLL = 15                       # seconds between "what changed?" checks while something is shared
FIELDS = ("task", "owner", "due", "due_date", "priority", "context", "done", "resolution", "close_reason")
PART = 50 * 1024 * 1024         # recording upload: part size (the media worker takes up to 95 MB in one request)
_lock = threading.RLock()       # one sync at a time
_kick = threading.Event()
_dirty = set()
_state = {"broadcast": None, "uploads": {}}


class ShareError(RuntimeError):
    def __init__(self, status, code, data=None):
        super().__init__(f"{status} {code}")   # "401 invalid token" is what core.login_rejected looks for
        self.status, self.code, self.data = status, code, data or {}


# ------------------------------------------------------------------ cloud calls

def _post(url, body):
    code, r = core._http_json(url, body, core._cloud_headers(), timeout=60)
    if code >= 400:
        d = r if isinstance(r, dict) else {}
        err = d.get("error") or d.get("message") or d.get("msg") or str(r)[:200]
        raise ShareError(code, str(err), d)
    return r


def call(action, **body):
    """One mp-share action."""
    url = core.CLOUD["supabase_url"] + "/functions/v1/mp-share"
    return core.with_login(lambda: _post(url, dict(body, action=action)))


def rpc(name, **args):
    """One mp_* database function, as the signed-in user."""
    url = core.CLOUD["supabase_url"] + "/rest/v1/rpc/" + name
    try: return core.with_login(lambda: _post(url, args))
    except ShareError as e:                       # PostgREST: the function's own error code is the message's first word
        e.code = e.code.split(":")[0].split(" ")[0]; raise


def signed_in(): return bool((core.auth() or {}).get("access_token"))


# ------------------------------------------------------------------ what a meeting has here

def info(sid): return (core.read_meta(sid) or {}).get("share") or None


def _set_info(sid, s): core.update_meta(sid, share=s)


def _h(text): return hashlib.sha1((text or "").encode("utf-8")).hexdigest()


def _fields(t): return {k: t.get(k) for k in FIELDS if k in t}


def _json(sid, name, default):
    try: return json.load(open(os.path.join(core.sdir(sid), name), encoding="utf-8"))
    except Exception: return default


def _langs(sid, m):
    base = m.get("base_lang") or "zh"
    return [base] + [l for l in core.MINUTES_LANGS if l != base and os.path.exists(os.path.join(core.sdir(sid), f"minutes.{l}.json"))]


def local_docs(sid, m=None):
    """The Notes tab's document in each language the meeting has."""
    m = m or core.read_meta(sid) or {}
    base = m.get("base_lang") or "zh"
    out = {}
    for l in _langs(sid, m):
        mn = _json(sid, "minutes.json" if l == base else f"minutes.{l}.json", None)
        out[l] = notes.doc(sid, l, mn, base)
    return out


def snapshot(sid, with_docs=True):
    """What the cloud copy is made from (mp_srv_publish)."""
    m = core.read_meta(sid) or {}
    base = m.get("base_lang") or "zh"
    cues = [{k: c[k] for k in ("t0", "t1", "orig", "who", "spk") if k in c} for c in (_json(sid, "cues.json", []) or [])]
    cues_tr = {l: x for l in core.MINUTES_LANGS if (x := _json(sid, f"cues.{l}.json", None))}
    minutes = {l: mn for l in _langs(sid, m) if (mn := _json(sid, "minutes.json" if l == base else f"minutes.{l}.json", None))}
    title = (m.get("title_set") or m.get("kind") == "note") and m.get("title") or minutes.get(base, {}).get("title") or m.get("title") or m.get("window_title") or ""
    snap = {"local_sid": sid, "title": title,   # as the meeting shows here: a typed title, else the minutes' one
            "started": _aware(m.get("started")), "duration_s": round(m["duration"]) if m.get("duration") else None,
            "kind": "note" if m.get("kind") == "note" else "meeting", "base_lang": base, "langs": list(minutes) or [base],
            "minutes": minutes, "cues": cues, "cues_tr": cues_tr,
            "participants": (_json(sid, "screen.json", {}) or {}).get("participants") or []}
    if with_docs: snap["docs"] = {l: d for l, d in local_docs(sid, m).items() if d.strip()}
    return snap


def _aware(iso):
    """meta.json keeps local wall-clock times; the cloud needs to know the zone."""
    if not iso: return None
    try: return datetime.datetime.fromisoformat(iso).astimezone().isoformat()
    except ValueError: return None


def video_file(sid):
    for f in ("clean.mp4", "final.mp4", "raw.mp4"):
        p = os.path.join(core.sdir(sid), f)
        if os.path.exists(p): return p
    return None


# ------------------------------------------------------------------ share / stop

def publish(sid, include=None):
    """Share the meeting (or push its newer transcript and minutes). Returns its share info."""
    snap = snapshot(sid)
    if include: snap["include"] = include
    s = info(sid) or {}
    snap["todos"] = [] if s.get("id") else [dict(_fields(t), id=t["id"]) for t in TD.load(sid) if t.get("id")]
    r = call("publish", snapshot=snap)
    with _lock:
        s = info(sid) or {}
        if s.get("id") != r["id"]: s = {"id": r["id"], "todos": {}, "docs": {}, "title": None}
        s["url"] = r.get("url")
        _set_info(sid, s)
    kick(sid)
    return s


def bundle(sid):
    """The cloud copy as its owner sees it (people, link, what is shared), for the share dialog."""
    s = info(sid)
    if not s or not s.get("id"): return None
    return rpc("mp_share_get", p_meeting=s["id"])


def forget(sid):
    """No longer shared (stopped here, or the cloud says so): the meeting stays as it is."""
    with _lock: core.update_meta(sid, share=None)


# ------------------------------------------------------------------ keeping in step

def kick(sid=None):
    """Sync soon: the meeting changed here."""
    if sid: _dirty.add(sid)
    _kick.set()


def sync(sid):
    """Bring the meeting here and its cloud copy in step. True when something here changed."""
    with _lock:
        s = info(sid)
        if not s or not s.get("id"): return False
        try: b = rpc("mp_share_get", p_meeting=s["id"])
        except ShareError as e:
            if e.code == "NOT_A_MEMBER":           # stopped from the web, or the meeting is gone there
                core.log("share: no longer shared", sid); forget(sid); return True
            raise
        changed = False
        inc = b["meeting"].get("include") or {}
        if inc.get("todos", True): changed |= _sync_todos(sid, s, b)
        if inc.get("notes", True): changed |= _sync_docs(sid, s, b)
        changed |= _sync_title(sid, s, b)
        s["people"] = sum(1 for p in b.get("members") or [] if p.get("role") != "owner" and p.get("status") != "declined")
        s["include"] = inc
        _set_info(sid, s)
        return changed


def _sync_todos(sid, s, b):
    mid, synced = s["id"], s.setdefault("todos", {})
    cloud = {}
    for t in b.get("todos") or []:
        if isinstance(t, dict) and TD.valid_id(t.get("id")): cloud[t["id"]] = t
        else: core.log("share: skipped a to-do with an invalid id", sid, repr((t or {}).get("id") if isinstance(t, dict) else t)[:60])
    local = {t["id"]: t for t in TD.load(sid) if t.get("id")}
    changed = False

    def record(t): synced[t["id"]] = {"v": t.get("_version", 0), "f": _fields(t)}

    for tid, lt in local.items():
        st = synced.get(tid)
        if st is None and tid in cloud: st = {"v": cloud[tid].get("_version", 0), "f": _fields(cloud[tid])}
        if st is None:                                   # added here
            record(rpc("mp_todo_save", p_meeting=mid, p_todo_id=tid, p_changes=_fields(lt))); continue
        diff = {k: v for k, v in _fields(lt).items() if v != st["f"].get(k)}
        if tid not in cloud:                             # deleted there
            TD.delete(sid, tid); synced.pop(tid, None); changed = True; continue
        if diff:                                         # changed here: send the fields that changed, take back the merge
            ct = rpc("mp_todo_save", p_meeting=mid, p_todo_id=tid, p_changes=diff)
            if _apply_todo(sid, ct, lt): changed = True
            record(ct)
        elif cloud[tid].get("_version", 0) > st["v"]:  # changed there
            if _apply_todo(sid, cloud[tid], lt): changed = True
            record(cloud[tid])
        else: synced[tid] = st
    for tid in [x for x in synced if x not in local]:   # deleted here
        if tid in cloud: rpc("mp_todo_save", p_meeting=mid, p_todo_id=tid, p_changes={"_deleted": True})
        synced.pop(tid, None)
    for tid, ct in cloud.items():                        # added there
        if tid not in local and tid not in synced:
            _apply_todo(sid, ct, None); record(ct); changed = True
    return changed


def _apply_todo(sid, ct, lt):
    """A to-do as the cloud has it, written here. True when that changed anything."""
    f = _fields(ct)
    if lt is not None and all(lt.get(k) == v for k, v in f.items()): return False
    TD.upsert(sid, ct["id"], f)
    return True


def _sync_docs(sid, s, b):
    mid, synced = s["id"], s.setdefault("docs", {})
    m = core.read_meta(sid) or {}
    here = local_docs(sid, m)
    cloud = b.get("docs") or {}
    changed = False
    for lang in sorted(set(here) | set(cloud)):
        if lang not in core.MINUTES_LANGS: continue
        text, cd, st = here.get(lang), cloud.get(lang), synced.get(lang)
        if st is None and cd is not None and text == cd["content"]: synced[lang] = {"v": cd["version"], "h": _h(text)}; continue
        if text is not None and (st is None or _h(text) != st["h"]) and (text.strip() or st):
            try:
                r = call("doc_save", meeting=mid, lang=lang, content=text, base_version=(st or {}).get("v", cd["version"] if cd else 0))
            except ShareError as e:
                if e.code != "CONFLICT": raise
                # The same lines changed here and there. Theirs stays the shared text; the owner's is kept beside it.
                latest = (e.data or {}).get("latest") or {}
                keep = os.path.join(core.sdir(sid), f"notes.{lang}.mine.md")
                with open(keep, "w", encoding="utf-8") as fh: fh.write(text)
                core.log("share: notes conflict, kept the local text in", keep)
                r = {"content": latest.get("content", ""), "version": latest.get("version", 0)}
                _emit({"ev": "share_conflict", "session": sid, "lang": lang})
            if r["content"] != text: notes.save(sid, r["content"], lang=lang); changed = True
            synced[lang] = {"v": r["version"], "h": _h(r["content"])}
        elif cd is not None and cd["version"] > (st or {}).get("v", 0):
            if cd["content"] != text: notes.save(sid, cd["content"], lang=lang); changed = True
            synced[lang] = {"v": cd["version"], "h": _h(cd["content"])}
    return changed


def _sync_title(sid, s, b):
    """A title someone typed (here: meta title_set; there: renamed on the web) wins over the one from the minutes."""
    m = core.read_meta(sid) or {}
    here = (m.get("title") or "").strip() if m.get("title_set") else ""
    there = (b["meeting"].get("title") or "").strip()
    was = s.get("title")
    if was is None: s["title"] = there; was = there
    if here and here != was and here != there:
        s["title"] = rpc("mp_title_save", p_meeting=s["id"], p_title=here)["title"]; return False
    if there and there != was:
        core.update_meta(sid, title=there, title_set=True); s["title"] = there; return True
    if here == there: s["title"] = there
    return False


# ------------------------------------------------------------------ the recording

def upload_video(sid):
    """Upload the meeting's recording to the cloud copy (in parts), in the background. Progress goes out as share_video."""
    if sid in _state["uploads"]: return
    path = video_file(sid)
    if not path: return
    def go():
        _state["uploads"][sid] = 0.0
        try:
            s = info(sid) or {}
            up = call("video_upload", meeting=s["id"])
            size = os.path.getsize(path)
            base = f'{up["url"]}?t={up["ticket"]}'
            with open(path, "rb") as fh:
                if size <= PART:
                    _put(base, fh.read(), "PUT")
                else:
                    uid = _put(base + "&uploads", b"", "POST")["uploadId"]
                    parts, n = [], 1
                    while chunk := fh.read(PART):
                        parts.append(_put(f"{base}&uploadId={uid}&partNumber={n}", chunk, "PUT")); n += 1
                        _state["uploads"][sid] = fh.tell() / size
                        _emit({"ev": "share_video", "session": sid, "pct": round(100 * fh.tell() / size)})
                    _put(f"{base}&uploadId={uid}", json.dumps({"parts": parts}).encode(), "POST")
            call("video_done", meeting=s["id"], key=up["key"])
            _emit({"ev": "share_video", "session": sid, "pct": 100, "done": True})
        except Exception as e:
            core.log("share: recording upload failed", sid, e)
            _emit({"ev": "share_video", "session": sid, "error": str(getattr(e, "code", e))[:80]})
        finally:
            _state["uploads"].pop(sid, None)
    threading.Thread(target=go, daemon=True).start()


def _put(url, data, method):
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/octet-stream"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=600) as r: return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == 3: raise
        except OSError:
            if attempt == 3: raise
        time.sleep(2 ** attempt)


# ------------------------------------------------------------------ background loop

def _emit(ev):
    if _state["broadcast"]: _state["broadcast"](ev)


def shared_sids():
    return [d for d in os.listdir(core.DATA) if not d.startswith(".") and ((core.read_meta(d) or {}).get("share") or {}).get("id")]


def _loop():
    since = None
    while True:
        if _kick.wait(POLL): time.sleep(2)          # changed here: let a burst of autosaves settle first
        _kick.clear()
        if not signed_in(): continue
        try:
            sids = shared_sids()
            if not sids: _dirty.clear(); continue
            todo = set(x for x in _dirty if x in sids); _dirty.difference_update(todo)
            if since is None:                          # just started: sync everything shared, then follow changes from now
                since = rpc("mp_share_changes", p_since=2 ** 62).get("rev") or 0; todo |= set(sids)
            ch = rpc("mp_share_changes", p_since=since)
            for g in ch.get("meetings") or []:
                if g.get("local_sid") in sids: todo.add(g["local_sid"])
            since = ch.get("rev") or since
            for sid in sorted(todo):
                try:
                    if sync(sid): _emit({"ev": "session_updated", "session": sid})
                except Exception as e:
                    core.log("share: sync failed", sid, e); _dirty.add(sid)
        except Exception as e:
            core.log("share: check failed", e)


def start(broadcast):
    _state["broadcast"] = broadcast
    threading.Thread(target=_loop, daemon=True, name="share").start()
