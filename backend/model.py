"""Background download of the local speech models, run inside the server process: Whisper (about 1.6 GB) and, on Windows,
first SenseVoice (about 240 MB), which live subtitles use there (core.live_asr_engine), so they work minutes after install.

Started by the dashboard right after onboarding, never by a recording: until the model is complete, core.asr_engine() picks the
macOS recognizer (Windows: records without live subtitles), so a meeting never waits on a download. Resumable (.part files + HTTP Range), verified against the repo's
sha256 / git oids before it is marked complete, falls back to a mirror when huggingface.co is unreachable, and slows down while a
meeting is being recorded so it doesn't compete with Zoom/Teams for bandwidth.
"""
import os, json, time, shutil, hashlib, threading, urllib.request, urllib.parse
import core

ENDPOINTS = [e.strip().rstrip("/") for e in os.environ.get("MP_MODEL_ENDPOINTS", "https://huggingface.co,https://hf-mirror.com").split(",") if e.strip()]
WANT = (".json", ".bin", ".txt") if core.IS_WIN else (".json", ".safetensors", ".npz")   # what faster-whisper / mlx_whisper load; skip README/.gitattributes
CHUNK = 1 << 20
SLOW_BPS = 2 << 20                                 # cap while recording
DISK_MARGIN = 500 << 20
UA = {"User-Agent": "Clarie"}

_lock = threading.Lock()
_stop = threading.Event()
_thread = None
_S = {"state": "idle", "done": 0, "total": 0, "bps": 0, "error": "", "need": 0}

on_change = lambda status: None                    # set by the server: broadcast to the dashboard
busy = lambda: False                               # set by the server: True while a meeting is being recorded


class _Stopped(Exception): pass


def targets():
    """The models this computer uses, in download order: [{"repo", "dir", "want"(path) -> bool, "ready"() -> folder or None}].
    A model given as a local folder (MP_ASR_MODEL / MP_LIVE_ASR_MODEL) is not downloaded."""
    t = []
    if core.sensevoice_wanted() and not os.path.isdir(core.LIVE_ASR_REPO):
        t.append({"repo": core.LIVE_ASR_REPO, "dir": core.sensevoice_dir(), "want": lambda p: p in core.LIVE_ASR_FILES, "ready": core.sensevoice_path})
    if core.whisper_wanted() and not os.path.isdir(core.ASR_REPO):
        t.append({"repo": core.ASR_REPO, "dir": core.asr_model_dir(), "want": lambda p: p.endswith(WANT), "ready": core.asr_model_path})
    return t


def _missing(): return [t for t in targets() if not t["ready"]()]


def _manifest_file(t): return os.path.join(t["dir"], "manifest.json")


def _local_manifest(t):
    try: return json.load(open(_manifest_file(t), encoding="utf-8"))
    except Exception: return None


def _on_disk(t, files):
    d = t["dir"]; n = 0
    for f in files:
        p = os.path.join(d, f["path"])
        n += f["size"] if os.path.exists(p) else min(f["size"], os.path.getsize(p + ".part")) if os.path.exists(p + ".part") else 0
    return n


def status():
    """{"state": unsupported|ready|idle|paused|downloading|retrying|verifying|error, "done", "total", "bps", "error", "need",
    "live": live subtitles have their model (SenseVoice on Windows)}. done/total count every model this computer uses."""
    ts = targets()
    if not ts and not core.whisper_wanted(): return {"state": "unsupported"}
    live = core.live_asr_engine() == "sensevoice" or not core.sensevoice_wanted()
    with _lock: s = dict(_S, live=live)
    if s["state"] in ("downloading", "retrying", "verifying"): return s
    ms = [(t, _local_manifest(t)) for t in ts]
    size = lambda m: sum(f["size"] for f in m["files"]) if m else 0
    if not _missing(): return {"state": "ready", "live": live, "total": s["total"] or sum(size(m) for _, m in ms)}
    if s["state"] == "error": return s
    # not running: report what is already on disk (e.g. paused at 40% before a restart)
    s["total"] = sum(size(m) for _, m in ms)
    s["done"] = sum(size(m) if t["ready"]() else _on_disk(t, m["files"]) for t, m in ms if m)
    s["state"] = "paused" if core.settings().get("model_paused") else "idle"
    return s


def _set(**kw):
    with _lock: _S.update(kw)
    try: on_change(status())
    except Exception: pass


def start():
    global _thread
    if not _missing(): return status()
    core.save_settings(model_paused=False)
    with _lock:
        if _thread and _thread.is_alive(): return dict(_S)
        _stop.clear(); _S.update(state="downloading", error="", bps=0)
        _thread = threading.Thread(target=_run, daemon=True, name="model-download"); _thread.start()
    return status()


def pause():
    core.save_settings(model_paused=True); _stop.set()
    t = _thread
    if t: t.join(timeout=5)
    return status()


def _get(url, headers=None, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers={**UA, **(headers or {})}), timeout=timeout)


def _manifest(ep, t):
    """File list with sizes and hashes from the hub's tree API (cached on disk so a paused download knows its total offline)."""
    try:
        with _get(f"{ep}/api/models/{t['repo']}/tree/main") as r: tree = json.load(r)
        files = [{"path": x["path"], "size": x["size"], "sha256": (x.get("lfs") or {}).get("oid"), "git": x.get("oid")}
                 for x in tree if x.get("type") == "file" and t["want"](x["path"])]
        if not files: raise RuntimeError("no model files listed")
        m = {"repo": t["repo"], "files": files}
        os.makedirs(t["dir"], exist_ok=True)
        json.dump(m, open(_manifest_file(t), "w", encoding="utf-8"), indent=1)
        return m
    except Exception:
        m = _local_manifest(t)
        if m and m.get("repo") == t["repo"]: return m
        raise


def _fetch(ep, t, f, progress):
    d = t["dir"]; dst = os.path.join(d, f["path"]); part = dst + ".part"
    if os.path.exists(dst): return
    os.makedirs(os.path.dirname(part), exist_ok=True)
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if have > f["size"]: os.remove(part); have = 0
    if have == f["size"]: return
    url = f"{ep}/{t['repo']}/resolve/main/{urllib.parse.quote(f['path'])}"
    with _get(url, {"Range": f"bytes={have}-"} if have else None) as r:
        if have and r.status != 206: progress(-have); have = 0       # server ignored the range: start this file over
        with open(part, "ab" if have else "wb") as out:
            t0, sent = time.monotonic(), 0
            while True:
                if _stop.is_set(): raise _Stopped()
                b = r.read(CHUNK)
                if not b: break
                out.write(b); progress(len(b))
                if busy():                                            # meeting in progress: leave it the bandwidth
                    sent += len(b); ahead = sent / SLOW_BPS - (time.monotonic() - t0)
                    if ahead > 0: time.sleep(ahead)
                else: t0, sent = time.monotonic(), 0
    if os.path.getsize(part) != f["size"]: raise RuntimeError(f"{f['path']}: connection closed early")


def _verify(t, f):
    part = os.path.join(t["dir"], f["path"]) + ".part"
    if f.get("sha256"):
        h = hashlib.sha256()
        with open(part, "rb") as fp:
            for b in iter(lambda: fp.read(8 << 20), b""):
                if _stop.is_set(): raise _Stopped()
                h.update(b)
        ok = h.hexdigest() == f["sha256"]
    elif f.get("git"):                                                # small non-LFS files: git blob sha1
        data = open(part, "rb").read(); ok = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == f["git"]
    else: ok = os.path.getsize(part) == f["size"]
    if not ok: os.remove(part); raise RuntimeError(f"{f['path']}: checksum mismatch, downloading again")


def _run():
    err = ""
    for attempt in range(6):                                          # network hiccups: back off, alternate endpoints
        ep = ENDPOINTS[attempt % len(ENDPOINTS)]
        try:
            todo = [(t, _manifest(ep, t)["files"]) for t in _missing()]
            total = sum(f["size"] for _, files in todo for f in files)
            done = sum(_on_disk(t, files) for t, files in todo)
            need = total - done
            if todo:
                os.makedirs(todo[0][0]["dir"], exist_ok=True)
                if shutil.disk_usage(todo[0][0]["dir"]).free < need + DISK_MARGIN: return _set(state="error", error="disk", need=need + DISK_MARGIN)
            _set(state="downloading", total=total, done=done, error="", bps=0)
            win = [time.monotonic(), done]; last = [0.0]
            def progress(n):
                with _lock:
                    _S["done"] += n; now = time.monotonic()
                    if now - win[0] >= 2: _S["bps"] = int((_S["done"] - win[1]) / (now - win[0])); win[:] = [now, _S["done"]]
                if time.monotonic() - last[0] >= 0.5: last[0] = time.monotonic(); _set()
            for t, files in todo:                                     # one model at a time: the first is usable before the next starts
                d = t["dir"]
                for f in files: _fetch(ep, t, f, progress)
                _set(state="verifying", bps=0)
                for f in files:
                    if not os.path.exists(os.path.join(d, f["path"])): _verify(t, f)
                for f in files:
                    p = os.path.join(d, f["path"])
                    if os.path.exists(p + ".part"): os.replace(p + ".part", p)
                open(os.path.join(d, ".complete"), "w").write(json.dumps({"repo": t["repo"], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}))
                _set(state="downloading", bps=0)
            return _set(state="idle", bps=0)                          # status() now reports "ready"
        except _Stopped:
            return _set(state="idle", bps=0)                          # status() reports "paused" from settings
        except Exception as e:
            err = f"{type(e).__name__}: {e}"[:200]
            _set(state="retrying", error=err, bps=0)
            for _ in range(min(60, 5 * 2 ** attempt)):
                if _stop.is_set(): return _set(state="idle", bps=0)
                time.sleep(1)
    _set(state="error", error="network", detail=err)
