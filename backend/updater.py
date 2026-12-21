"""In-app updates for the packaged Clarie.app, so people don't have to download the dmg again.

Two kinds of update, picked by comparing the running build with the published manifest (package.sh writes it):

  patch  The new build has the same native "shell" (Swift app + helpers + Python packages) as this one, so only the
         backend / dashboard / config changed. It is unpacked into ~/Library/Application Support/Clarie/patch and the
         app restarts its backend from there. The .app bundle is not touched: its signature and the privacy permissions
         macOS granted to it (screen recording, microphone) stay as they are. Takes a few seconds, no relaunch.
  full   Something native changed. The new Clarie.app (zip) is downloaded and verified, then a small script swaps it in
         place of the running bundle once the app quits and reopens it. Ad-hoc signed builds may need screen recording
         permission granted again afterwards.

Windows (windows/package.ps1): the same patch zip, unpacked into %LOCALAPPDATA%/Clarie/patch; the full update is the installer
(Clarie-Setup-<build>.exe), run silently by a small PowerShell script once the app has quit (the installer reopens Clarie).
The manifest there is latest-windows.json, next to latest.json.

Manifest (latest.json): {"build": 123, "version": "1.0", "shell": "ab12…", "notes": {"zh": "…", "en": "…"}, "min_os": "15.0",
                         "patch": {"url", "sha256", "size"}, "full": {"url", "sha256", "size"}}
Only packaged builds update themselves (dev checkouts update with git).

min_os: the oldest macOS (or Windows, "10.0.19041"-style) the build runs on. A computer on an older version is not offered the
build (status() says why: "os_blocked"), so it doesn't install an app that won't open. Builds from before min_os existed ignore
it, so publish.sh asks for RAISE_MIN_OS=1 before raising it.

Channels: "stable" (default) or "beta" (Settings → Update channel, kept in settings.json as update_channel). A beta copy also
reads latest-beta.json (latest-windows-beta.json on Windows), published by CHANNEL=beta ./publish.sh, and takes whichever of the
two manifests has the higher build, so it never falls behind stable. Switching back to stable doesn't go back to an older build:
the copy stays on its beta build until stable passes it.

On company networks the backend's own requests (urllib) often don't get through where a browser does: the proxy is set by a
PAC script, wants the Windows sign-in (NTLM / Kerberos, HTTP 407) or a security proxy (Zscaler) only lets browsers by. Then the
dashboard reads the manifest itself in the app's web view, which goes through all of that like a browser, and hands it to
from_browser(); and when a download is held back, it downloads the file and hands it to receive() (the site sends CORS headers
for /updates/*). Either way only files under the manifest's own folder are taken, each checked against its sha256.
"""
import os, re, json, time, shutil, platform, hashlib, threading, subprocess, tempfile, zipfile, http.client, urllib.error, urllib.request
import core

SUPPORT = core.APP_SUPPORT
PATCH_DIR = os.path.join(SUPPORT, "patch")          # main.swift (windows/shell) runs the backend from here when it is newer than the bundle
WORK = os.path.join(SUPPORT, "updates")
MANIFEST_URL = os.environ.get("MP_UPDATE_URL") or core.CLOUD.get("update_url") or ""
if core.IS_WIN and not os.environ.get("MP_UPDATE_URL"): MANIFEST_URL = MANIFEST_URL.replace("latest.json", "latest-windows.json")
# path of the running app: Clarie.app (set by main.swift) or Clarie.exe (set by windows/shell)
APP_BUNDLE = os.environ.get("MP_APP_EXE" if core.IS_WIN else "MP_APP_BUNDLE", "")
CHANNELS = ("stable", "beta")
CHECK_EVERY = 2 * 3600       # also whenever the window comes forward (the dashboard asks, at most every 15 min)
UA = {"User-Agent": "Clarie-Updater"}

# A download that fails because of the network is retried by itself instead of showing "Retry update". The usual cause on
# company networks: a security proxy (Zscaler, Netskope, …) holds a new file while it scans it in a sandbox and answers with
# its own "checking this file" page (HTTP 403, or 200 with HTML) until it's done. That takes a few minutes, sometimes only
# finishes after the file is asked for again, and nobody can tell from an error when to click Retry.
HOLD_WAIT = 30 * 60             # keep showing the update as in progress (state "downloading", wait set) for this long,
HOLD_STEPS = (15, 30, 45, 60, 90, 120)       # trying again after these many seconds (then every 2 min);
QUIET_EVERY = 10 * 60           # after that: state "waiting", still tried again this often until it gets through (a click: now)
GIVE_UP = 24 * 3600

busy = lambda: False            # server.py: True while recording or processing (no restart then)
on_change = lambda u: None      # server.py: broadcast the state to the dashboard

_lock = threading.Lock()
_wake = threading.Event()       # a click while waiting: try again now
_st = {"state": "idle", "progress": 0.0, "error": "", "manifest": None, "checked": 0.0, "tried": 0.0, "check_error": "", "failed": None,
       "via": ""}       # via "browser": the manifest came from the dashboard (from_browser), the backend's own check failed


def _read_version():
    try:
        with open(os.path.join(core.ROOT, "version.json"), encoding="utf-8") as f: return json.load(f)
    except Exception: return {}


_RUNNING = _read_version()


def current():
    """Version of the code that is running now (bundle or patch): {"build", "shell", "version"}. Read once at startup: when
    this backend runs from the patch folder, installing a patch replaces version.json under it, and reading it again would
    say the new build is already running (so no restart, and the button stuck at "Installing")."""
    return _RUNNING


def enabled():
    return bool(MANIFEST_URL and APP_BUNDLE and current().get("build"))


def channel():
    c = core.settings().get("update_channel")
    return c if c in CHANNELS else "stable"


def beta_url(url=None):
    """latest.json → latest-beta.json, latest-windows.json → latest-windows-beta.json (same folder, so the same files rules)."""
    u, _, q = (url or MANIFEST_URL).partition("?")
    return (u[:-5] + "-beta.json" if u.endswith(".json") else u) + ("?" + q if q else "")


def set_channel(c):
    """Settings → Update channel. Not while an update is on its way (its files belong to the other channel's manifest)."""
    if c not in CHANNELS: raise RuntimeError("bad channel")
    if c != channel():
        if _st["state"] in ("downloading", "installing", "waiting", "ready"): raise RuntimeError("正在更新,完成后再切换更新渠道")
        core.save_settings(update_channel=c)
        _st["checked"] = 0.0
    return check(force=True)


def _vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:4])


_OS = None


def os_version():
    """This computer's OS version, e.g. "15.3.1" (macOS) or "10.0.22631" (Windows); "" if it can't be told."""
    global _OS
    if _OS is None:
        try:
            v = platform.version() if core.IS_WIN else platform.mac_ver()[0]
            if not core.IS_WIN and _vt(v)[:2] in ((), (10, 16)):          # a Python built with an old SDK sees 10.16 on macOS 11+
                v = subprocess.run(["/usr/bin/sw_vers", "-productVersion"], capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception: v = ""
        _OS = v if _vt(v) else ""
    return _OS


def os_ok(m):
    """The build of manifest m runs on this computer (no min_os, or an OS version that can't be told, counts as yes)."""
    need, have = _vt((m or {}).get("min_os")), _vt(os_version())
    return not need or not have or have >= need


def kind(m=None):
    """"patch", "full" or None (up to date) for manifest m."""
    m = m or _st["manifest"]; cur = current()
    if not m or not cur.get("build") or int(m.get("build") or 0) <= int(cur["build"]): return None
    if not os_ok(m): return None                    # needs a newer macOS / Windows: offered once the OS is updated
    if m.get("shell") and m.get("shell") == cur.get("shell") and m.get("patch"): return "patch"
    return "full" if m.get("full") else None


def can_replace_app():
    """The bundle can be swapped in place: not run from the dmg / a read-only or translocated location.
    Windows: the per-user install folder is writable (an admin-wide install can't be updated by the user's installer)."""
    if core.IS_WIN: return bool(APP_BUNDLE) and os.access(os.path.dirname(APP_BUNDLE), os.W_OK)
    if not APP_BUNDLE or not APP_BUNDLE.endswith(".app"): return False
    if APP_BUNDLE.startswith(("/Volumes/", "/private/var/folders/")) or "/AppTranslocation/" in APP_BUNDLE: return False
    return os.access(os.path.dirname(APP_BUNDLE), os.W_OK) and os.access(APP_BUNDLE, os.W_OK)


def status():
    m = _st["manifest"] or {}; k = kind()
    if _st["failed"] is None and k: _st["failed"] = failed()             # once per run: did the last full update install?
    return {"enabled": enabled(), "current": current().get("build"), "latest": m.get("build"), "version": m.get("version"),
            "kind": k, "notes": m.get("notes") or {}, "size": ((m.get(k) or {}).get("size") if k else None),
            "state": _st["state"], "progress": round(_st["progress"], 3), "error": _st["error"],
            "manual": k == "full" and not can_replace_app(), "download_page": core.CLOUD.get("download_url", ""),
            "tried": _st["tried"], "check_error": _st["check_error"], "failed": _st["failed"] or "",
            "wait": _st.get("wait"), "source": MANIFEST_URL.rsplit("/", 1)[0] + "/" if MANIFEST_URL else "",
            "manifest_url": MANIFEST_URL, "via": _st["via"], "file_url": ((m.get(k) or {}).get("url") if k else None),
            "channel": channel(), "beta_url": beta_url() if MANIFEST_URL else "", "beta": bool(m.get("beta")),
            "os_blocked": _os_blocked(m)}     # download retrying by itself: {"reason": "scan"|"net"|"busy", "since", "next", "tries"}     # Settings shows the last check and why it failed


def _os_blocked(m):
    """A newer build is out, but not for this OS version: {"need", "have", "os"} for Settings, else None."""
    cur = int(current().get("build") or 0)
    if not m or int(m.get("build") or 0) <= cur or os_ok(m): return None
    return {"need": str(m.get("min_os")), "have": os_version(), "os": "Windows" if core.IS_WIN else "macOS"}


def _set(**kw):
    _st.update(kw)
    try: on_change(status())
    except Exception: pass


def check(force=False):
    """Fetch the manifest (at most every CHECK_EVERY unless forced). Never raises."""
    if not enabled(): return status()
    if not force and time.time() - _st["checked"] < CHECK_EVERY: return status()
    try:
        m = _fetch(MANIFEST_URL)
        if channel() == "beta":
            try:
                b = _fetch(beta_url())
                # the newer one, unless only stable runs on this OS (a beta that needs a newer macOS mustn't hide a stable update)
                if int(b["build"]) > int(m["build"]) and (os_ok(b) or not os_ok(m)): m = dict(b, beta=True)
            except Exception as e:                   # no beta out yet (404), or it can't be read: stable is enough
                print("beta manifest not read:", repr(e), flush=True)
        _st["checked"] = _st["tried"] = time.time(); _st["check_error"] = ""; _st["via"] = ""
        _take(m)
    except Exception as e:
        print("update check failed:", repr(e), flush=True)
        _st["tried"] = time.time()
        _st["check_error"] = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else \
            (type(getattr(e, "reason", None) or e).__name__ + (f" {e.reason}"[:60] if getattr(e, "reason", None) else ""))
        try: on_change(status())
        except Exception: pass
    return status()


def _fetch(url):
    # from / os: which build is asking, so the site's request log shows whether installed copies reach it (no user data)
    q = f"t={int(time.time())}&from={current().get('build') or 0}&os={'win' if core.IS_WIN else 'mac'}"
    req = urllib.request.Request(url + ("&" if "?" in url else "?") + q, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r: m = json.loads(r.read())
    if not isinstance(m, dict) or not m.get("build"): raise ValueError("bad manifest")
    return m


def _take(m):
    if _st["state"] in ("idle", "error") or (_st["manifest"] or {}).get("build") != m.get("build"):
        if _st["state"] not in ("downloading", "installing", "waiting"): _st.update(state="idle", error="", progress=0.0)
    _set(manifest=m)


def _base():
    return MANIFEST_URL.split("?", 1)[0].rsplit("/", 1)[0] + "/"


def from_browser(m):
    """The manifest as the dashboard read it (its web view gets through company proxies the backend can't). Taken only when the
    backend's own check failed, and only if each file is under the manifest's folder with a sha256 and a size."""
    if not enabled(): return status()
    if not _st["check_error"] and _st["checked"]: return status()          # the backend's own check works: it has the manifest
    try:
        if not isinstance(m, dict) or int(m.get("build") or 0) <= 0: raise ValueError("no build")
        for k in ("patch", "full"):
            it = m.get(k)
            if it is None: continue
            if not isinstance(it, dict) or not str(it.get("url") or "").startswith(_base()) \
                    or not re.fullmatch(r"[0-9a-f]{64}", str(it.get("sha256") or "").lower()) or int(it.get("size") or 0) <= 0:
                raise ValueError(f"bad {k}")
    except (TypeError, ValueError) as e:
        raise RuntimeError(f"更新信息无效({e})")
    if m.get("beta") and channel() != "beta": m = dict(m, beta=False)
    print("update manifest from the web view: build", m.get("build"), flush=True)
    _st["via"] = "browser"
    _take(m)
    return status()


def _dest(k, m):
    ext = ".exe" if core.IS_WIN and k == "full" else ".zip"          # Windows full update = the installer itself
    return os.path.join(WORK, f"{k}-{m['build']}{ext}")


def receive(k, build, src, n):
    """A file of the update in progress, downloaded by the dashboard because the backend's download is held back: n bytes from
    src, checked against the manifest's sha256, put where _download looks for it first; then the retry loop takes it at once."""
    m = _st["manifest"] or {}
    if k != kind(m) or str(build) != str(m.get("build")) or _st["state"] not in ("downloading", "waiting"):
        raise RuntimeError("不是正在下载的更新")
    it = m[k]; want = (it.get("sha256") or "").lower(); size = int(it.get("size") or 0)
    if n != size: raise RuntimeError("文件大小不对")
    os.makedirs(WORK, exist_ok=True)
    dest = _dest(k, m); tmp = dest + ".web"; h = hashlib.sha256(); left = n
    try:
        with open(tmp, "wb") as f:
            while left:
                b = src.read(min(left, 1 << 20))
                if not b: break
                f.write(b); h.update(b); left -= len(b)
        if left or h.hexdigest() != want: raise RuntimeError("下载的文件校验失败")
        os.replace(tmp, dest)
    finally:
        try: os.remove(tmp)
        except OSError: pass
    print(f"update file from the web view: {os.path.basename(dest)}", flush=True)
    _wake.set()
    return status()


def loop():
    time.sleep(20)                  # let the app settle first
    while True:
        check(force=True)
        time.sleep(CHECK_EVERY)


def install():
    """Start downloading + installing the available update in the background."""
    with _lock:
        if _st["state"] == "waiting":                # the thread is still at it: just try again now
            _wake.set(); return status()
        if _st["state"] in ("downloading", "installing"):
            if _st.get("wait"): _wake.set()
            return status()
        k = kind()
        if not k: raise RuntimeError("已是最新版本")
        if busy(): raise RuntimeError("正在录制或处理会议,完成后再更新")
        if k == "full" and not can_replace_app(): raise RuntimeError("MANUAL")
        _st["failed"] = ""
        _wake.clear()
        _set(state="downloading", progress=0.0, error="", wait=None)
    threading.Thread(target=_install, args=(k, _st["manifest"]), daemon=True).start()
    return status()


class Held(Exception):
    """The download didn't get through, for a reason that goes away by itself: reason "scan" (a security proxy is checking the
    file) or "net" (network error, timeout, cut-off download)."""
    def __init__(self, reason, detail):
        super().__init__(detail); self.reason, self.detail = reason, detail


def _download_retrying(k, m):
    """_download, tried again by itself while the network holds it back (see HOLD_WAIT). Follows a newer manifest that
    arrives meanwhile. Returns (path, kind, manifest), or None when there is nothing to install any more."""
    t0, tries = time.time(), 0
    while True:
        m = _st["manifest"] or m; k = kind(m)
        if not k: return None
        if k == "full" and not can_replace_app(): return None             # a newer build needs the dmg: back to "Update"
        try:
            return _download(m[k], _dest(k, m)), k, m
        except Held as e:
            tries += 1; waited = time.time() - t0
            print(f"update download held ({e.reason}, try {tries}, {int(waited)}s):", e.detail, flush=True)
            if waited > GIVE_UP: raise RuntimeError(("网络安全检查一直没有放行更新文件" if e.reason == "scan" else "网络一直连不上") + f"({e.detail})")
            loud = waited < HOLD_WAIT
            delay = (HOLD_STEPS[min(tries, len(HOLD_STEPS)) - 1] if loud else QUIET_EVERY)
            _set(state="downloading" if loud else "waiting", progress=0.0, error="",
                 wait={"reason": e.reason, "detail": e.detail[:80], "since": t0, "next": time.time() + delay, "tries": tries})
            _wake.wait(delay); _wake.clear()
            if _st["state"] == "waiting" or not loud: _set(state="downloading", progress=0.0)    # trying again: show it


def _install(k, m):
    try:
        os.makedirs(WORK, exist_ok=True)
        got = _download_retrying(k, m)
        if not got: _set(state="idle", progress=0.0, error="", wait=None); return
        zpath, k, m = got
        # the retries can take a while: don't swap code under a recording (a patch restarts the backend right after)
        while busy():
            if (_st.get("wait") or {}).get("reason") != "busy":
                _set(state="downloading", progress=1.0, wait={"reason": "busy", "since": time.time(), "next": 0, "tries": 0})
            time.sleep(5)
        _set(state="installing", progress=1.0, wait=None)
        (_apply_patch if k == "patch" else _stage_full)(zpath, m)
        if zpath != _st.get("staged"):
            try: os.remove(zpath)
            except OSError: pass
        _set(state="ready")       # both kinds wait for the user to click Restart (apply()): no restart they didn't ask for
    except Exception as e:
        print("update failed:", repr(e), flush=True)
        why = str(e) if type(e) is RuntimeError else "网络问题(" + type(getattr(e, "reason", None) or e).__name__ + ")"
        _set(state="error", error=f"更新失败:{why}。点击重试。", progress=0.0, wait=None)


def _download(item, dest):
    url, want, size = item["url"], (item.get("sha256") or "").lower(), int(item.get("size") or 0)
    if not url.startswith("https://") or not want: raise RuntimeError("更新信息无效")
    if os.path.exists(dest) and (not size or os.path.getsize(dest) == size) and _sha256(dest) == want:
        return dest                                  # already here from an earlier try (a failed install keeps the installer)
    h, got, head = hashlib.sha256(), 0, b""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r, open(dest + ".part", "wb") as f:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "html" in ctype:                          # a proxy's page instead of the file (our server sends zip / exe)
                raise Held("scan", "HTTP 200 " + _page_hint(r.read(65536)))
            total = size or int(r.headers.get("Content-Length") or 0); last = 0.0
            while True:
                b = r.read(1 << 20)
                if not b: break
                if not head: head = b[:512]
                f.write(b); h.update(b); got += len(b)
                if total and time.time() - last > 0.3: last = time.time(); _set(progress=min(0.99, got / total), wait=None)
    except urllib.error.HTTPError as e:
        try: body = e.read(65536)
        except Exception: body = b""
        hint = _page_hint(body)
        # 403/407/429/5xx (or any HTML page that names a scan): a proxy holding the file, or the server busy: passes by itself.
        # A plain 404 / 410 means the file isn't there: that is an error worth showing.
        if e.code in (403, 407, 429) or e.code >= 500 or (hint and _SCAN.search(hint)):
            raise Held("scan" if e.code in (403, 407) or _SCAN.search(hint) else "net", f"HTTP {e.code} {hint}".strip())
        raise RuntimeError(f"服务器返回 HTTP {e.code}")
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError) as e:
        if isinstance(e, OSError) and not isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)) \
                and getattr(e, "errno", None) in (2, 13, 28, 30): raise       # missing dir / no permission / disk full: not the network
        r = getattr(e, "reason", None) or e
        raise Held("net", type(r).__name__ + (f" {r}"[:60] if str(r) else ""))
    if size and got != size: raise Held("net", f"incomplete {got}/{size}")
    if h.hexdigest() != want:
        if head.lstrip()[:1] == b"<": raise Held("scan", "page instead of file " + _page_hint(head))
        raise RuntimeError("下载的文件校验失败,请重试")
    os.replace(dest + ".part", dest)
    return dest


_SCAN = re.compile(r"scan|sandbox|zscaler|netskope|checking|inspect|analy[sz]|quarantin|blocked|security|safe", re.I)


def _page_hint(body):
    """A few words from a proxy's HTML page for the log / tooltip (its <title>), never the whole page."""
    try: t = body.decode("utf-8", "replace")
    except Exception: return ""
    m = re.search(r"<title[^>]*>(.*?)</title>", t, re.I | re.S)
    t = m.group(1) if m else (t if "<" not in t[:200] else "")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()[:60]


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def _apply_patch(zpath, m):
    """Unpack backend/ web/ config/ version.json into PATCH_DIR (atomically swapped). The bundle's bin/ stays in use."""
    new, old = PATCH_DIR + ".new", PATCH_DIR + ".old"
    shutil.rmtree(new, ignore_errors=True); shutil.rmtree(old, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        for n in z.namelist():
            if n.startswith("/") or ".." in n.split("/"): raise RuntimeError("更新包内容无效")
        z.extractall(new)
    with open(os.path.join(new, "version.json"), encoding="utf-8") as f: v = json.load(f)
    if int(v.get("build") or 0) != int(m["build"]) or v.get("shell") != current().get("shell") \
            or not os.path.isfile(os.path.join(new, "backend", "server.py")):
        shutil.rmtree(new, ignore_errors=True); raise RuntimeError("更新包与当前版本不匹配")
    if os.path.exists(PATCH_DIR): os.replace(PATCH_DIR, old)
    os.replace(new, PATCH_DIR)
    shutil.rmtree(old, ignore_errors=True)


def _stage_full(zpath, m):
    """Unpack the new Clarie.app next to the work dir, verify it, and arm the swap script (runs once the app quits)."""
    if core.IS_WIN: _st["staged"] = zpath; return          # the installer, checked against the manifest's sha256; run by apply()
    stage = os.path.join(WORK, "full"); shutil.rmtree(stage, ignore_errors=True); os.makedirs(stage)
    subprocess.run(["/usr/bin/ditto", "-x", "-k", zpath, stage], check=True, capture_output=True)   # keeps permissions, symlinks
    apps = [n for n in os.listdir(stage) if n.endswith(".app")]
    if len(apps) != 1: raise RuntimeError("更新包内容无效")
    new_app = os.path.join(stage, apps[0])
    r = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", new_app], capture_output=True, text=True)
    if r.returncode != 0: raise RuntimeError("新版本签名校验失败:" + (r.stderr or "").strip()[:120])
    subprocess.run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", new_app], capture_output=True)
    _st["staged"] = new_app


def apply():
    """The user clicked Restart. Patch unpacked: {"reload": True}, the dashboard asks the app to restart the backend from it.
    Full update staged: arm the swap script; the dashboard then quits the app and the script reopens the new one."""
    if _st["state"] == "ready" and kind() == "patch":
        if busy(): raise RuntimeError("正在录制或处理会议,完成后再重启")
        return {"ok": True, "reload": True}
    new_app = _st.get("staged")
    if _st["state"] != "ready" or kind() != "full" or not new_app or not os.path.exists(new_app): raise RuntimeError("没有待安装的更新")
    if busy(): raise RuntimeError("正在录制或处理会议,完成后再更新")
    if core.IS_WIN: return _apply_windows(new_app)
    script = os.path.join(WORK, "swap.sh")
    with open(script, "w") as f: f.write(_SWAP)
    os.chmod(script, 0o755)
    # detached from the app: waits for the app (our parent) to quit, swaps the bundles, reopens Clarie
    subprocess.Popen(["/bin/sh", script, str(os.getppid()), APP_BUNDLE, new_app, PATCH_DIR],
                     stdin=subprocess.DEVNULL, stdout=open(os.path.join(WORK, "swap.log"), "ab"), stderr=subprocess.STDOUT,
                     start_new_session=True)
    return {"ok": True}


RESULT = os.path.join(WORK, "last_update.json")      # what became of the last full update on Windows (the update script writes it)


def _apply_windows(setup):
    """Run the installer silently once Clarie.exe (our parent) has quit; it replaces the app and reopens it."""
    m = _st["manifest"] or {}
    _launch_windows(os.getppid(), setup, APP_BUNDLE, PATCH_DIR, int(m.get("build") or 0))
    return {"ok": True}


def _launch_windows(app_pid, setup, exe, patch, build, extra_args=""):
    """Start the update script (_UPDATE_PS) outside the app's job object, so it survives the app closing.

    What has gone wrong on users' PCs, and what this does about it:
    - company PCs block PowerShell script files by policy (-ExecutionPolicy Bypass doesn't override a group policy): the script
      is passed inline (-EncodedCommand), its arguments in the environment; it sticks to cmdlets and properties, which
      Constrained Language Mode allows.
    - CREATE_BREAKAWAY_FROM_JOB is refused when an outer job doesn't allow it: start without it then (better than nothing).
    - the script not starting at all used to mean "Clarie quits and nothing happens": raise instead, so the app stays open
      and shows the error.
    - a Python process still running from the install folder keeps python3.dll open and the installer fails on it: the
      script ends leftovers first, and tries the installer up to 3 times.
    - whatever happens is written to RESULT and update.log, and shown after the restart (failed())."""
    import base64
    os.makedirs(WORK, exist_ok=True)
    with open(RESULT, "w", encoding="utf-8") as f: json.dump({"build": build, "state": "applying", "at": int(time.time())}, f)
    env = dict(os.environ, CLARIE_UPD_PID=str(app_pid), CLARIE_UPD_SETUP=setup, CLARIE_UPD_EXE=exe, CLARIE_UPD_PATCH=patch,
               CLARIE_UPD_RESULT=RESULT, CLARIE_UPD_BUILD=str(build), CLARIE_UPD_LOG=os.path.join(WORK, "setup.log"),
               CLARIE_UPD_ARGS=extra_args, CLARIE_UPD_PAGE=core.CLOUD.get("download_url", ""))
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    cmd = [ps if os.path.exists(ps) else "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-EncodedCommand", base64.b64encode(_UPDATE_PS.encode("utf-16-le")).decode()]
    base = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    err = None
    for flags in (base | subprocess.CREATE_BREAKAWAY_FROM_JOB, base):
        try:
            p = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=open(os.path.join(WORK, "update.log"), "ab"),
                                 stderr=subprocess.STDOUT, creationflags=flags)
        except OSError as e:
            err = e; print("update script didn't start:", repr(e), flush=True); continue
        time.sleep(1.0)
        if p.poll() is None: return p                # running: it now waits for the app to quit
        err = RuntimeError(f"exit code {p.returncode}"); print("update script ended at once:", p.returncode, flush=True)
    try: os.remove(RESULT)
    except OSError: pass
    raise RuntimeError(f"无法启动更新程序({err})。请从官网下载安装包更新。")


def failed():
    """The last full update on Windows didn't install (this build is still older than the one it was installing): a short
    reason for the dashboard, else "". The marker is kept for a day, then dropped."""
    if not core.IS_WIN: return ""
    try:
        with open(RESULT, encoding="utf-8-sig") as f: r = json.load(f)
    except (OSError, ValueError): return ""
    cur = int(current().get("build") or 0)
    if not r.get("build") or cur >= int(r["build"]) or time.time() - float(r.get("at") or 0) > 86400:
        try: os.remove(RESULT)
        except OSError: pass
        return ""
    if r.get("state") == "applying":
        return "" if time.time() - float(r.get("at") or 0) < 300 else "更新程序没有运行"      # still at it / never ran
    return f"安装程序退出码 {r.get('code')}" if r.get("code") not in (None, "") else (r.get("msg") or "安装没有完成")


# Windows: the full update, run by powershell.exe -EncodedCommand (see _launch_windows). Cmdlets and properties only (no .NET
# method calls on non-core types, no script file), so it also runs where policies restrict PowerShell.
_UPDATE_PS = r"""
$AppPid = $env:CLARIE_UPD_PID; $Setup = $env:CLARIE_UPD_SETUP; $Exe = $env:CLARIE_UPD_EXE; $Patch = $env:CLARIE_UPD_PATCH
$Result = $env:CLARIE_UPD_RESULT; $Build = $env:CLARIE_UPD_BUILD; $Log = $env:CLARIE_UPD_LOG
$Dir = (Split-Path -Parent $Exe).TrimEnd('\').ToLower() + '\'
function Note($state, $code, $msg) {
    $at = Get-Date -UFormat %s
    '{"build": ' + $Build + ', "state": "' + $state + '", "code": "' + $code + '", "msg": "' + $msg + '", "at": ' + ($at -replace '[,.].*$', '') + '}' | Set-Content -Encoding ASCII $Result
}
function Leftovers { @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.ToLower().StartsWith($Dir) }) }
"$(Get-Date) update to build $Build : waiting for Clarie ($AppPid) to quit"
Wait-Process -Id $AppPid -Timeout 120 -ErrorAction SilentlyContinue
if (Get-Process -Id $AppPid -ErrorAction SilentlyContinue) { "quit was cancelled"; Remove-Item -Force $Result -ErrorAction SilentlyContinue; exit 0 }
$code = 'not run'
foreach ($try in 1, 2, 3) {
    # a Python still running from the install folder keeps python3.dll open: the installer can't replace it
    $left = Leftovers
    if ($left) {
        "ending leftover processes: $(($left | ForEach-Object { $_.ProcessName + ' ' + $_.Id }) -join ', ')"
        $left | Stop-Process -Force -ErrorAction SilentlyContinue
        $left | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }
    $a = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', ('/LOG="' + $Log + '"'))
    if ($env:CLARIE_UPD_ARGS) { $a += $env:CLARIE_UPD_ARGS }
    # not -Wait: that also waits for the Clarie the installer reopens. Reading Handle first keeps ExitCode available.
    $p = Start-Process -FilePath $Setup -ArgumentList $a -PassThru
    if (-not $p) { $code = 'not started'; "installer did not start (try $try)"; Start-Sleep -Seconds 3; continue }
    $h = $p.Handle
    Wait-Process -Id $p.Id -ErrorAction SilentlyContinue
    $code = $p.ExitCode
    "installer exit code: $code (try $try)"
    if ($code -eq 0) { break }
    Start-Sleep -Seconds 3
}
if ($code -eq 0) {
    Remove-Item -Recurse -Force $Patch -ErrorAction SilentlyContinue
    Remove-Item -Force $Setup -ErrorAction SilentlyContinue
    Note 'done' 0 ''
    "updated"
} else {
    Note 'failed' $code 'installer failed'
    "update failed"
    if (Test-Path $Exe) { Start-Process -FilePath $Exe } elseif ($env:CLARIE_UPD_PAGE) { Start-Process $env:CLARIE_UPD_PAGE }
}
"""


_SWAP = r"""#!/bin/sh
# $1 app pid, $2 installed Clarie.app, $3 new Clarie.app, $4 patch dir (obsolete after a full update)
PID="$1"; APP="$2"; NEW="$3"; PATCH="$4"; BAK="$APP.old-$$"
echo "$(date) waiting for $PID"
i=0; while kill -0 "$PID" 2>/dev/null; do sleep 0.5; i=$((i+1)); [ $i -gt 240 ] && exit 0; done   # quit was cancelled: give up (click again)
mv "$APP" "$BAK" || { echo "cannot move old app"; open "$APP"; exit 1; }
if mv "$NEW" "$APP"; then
  rm -rf "$BAK" "$PATCH"; echo "updated"
else
  echo "install failed, restoring"; rm -rf "$APP"; mv "$BAK" "$APP"
fi
open "$APP"
"""
