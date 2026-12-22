"""In-app update when the backend can't reach the update server (a company proxy) but the dashboard's web view can: the dashboard
hands over the manifest (POST /api/update {"action": "manifest"}) and, while the download is held back, the file itself
(POST /api/update/file). Only files under the manifest's folder with a sha256 are taken, and only the file being downloaded.

Run: python3 tests/test_update_from_browser.py   (or pytest)"""
import hashlib, http.server, io, json, os, sys, tempfile, threading, time, urllib.error, urllib.request, zipfile
os.environ["MP_DATA"] = tempfile.mkdtemp()
os.environ["MP_UPDATE_URL"] = "https://127.0.0.1:9/updates/latest.json"        # nothing listens there: the backend can't get through
os.environ["MP_TOKEN"] = "test-token"
os.environ["MP_BUNDLE_DIR"] = tempfile.mkdtemp()   # a bundle that lists no update key (not the repo's config/): signing is
                                                   # tests/test_signed_updates.py's job, these manifests are unsigned
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import core, server, updater

TMP = tempfile.mkdtemp()
updater.WORK, updater.PATCH_DIR = os.path.join(TMP, "updates"), os.path.join(TMP, "patch")
updater.APP_BUNDLE = os.path.join(TMP, "Clarie.exe" if core.IS_WIN else "Clarie.app")
updater._RUNNING = {"build": 10, "shell": "s1", "version": "1.0"}
updater.HOLD_STEPS = (30,)                                  # the backend's own retry would wait 30 s: the handed-over file must not

BASE = "https://127.0.0.1:9/updates/"


def patch_zip(build):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("version.json", json.dumps({"build": build, "shell": "s1"}))
        z.writestr("backend/server.py", "# new\n")
    return b.getvalue()


ZIP = patch_zip(11)
GOOD = {"build": 11, "version": "1.0", "shell": "s1", "notes": {"en": "n"},
        "patch": {"url": BASE + "Clarie-patch-11.zip", "sha256": hashlib.sha256(ZIP).hexdigest(), "size": len(ZIP)},
        "full": {"url": BASE + "Clarie-11.zip", "sha256": "0" * 64, "size": 5}}

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"


def post(path, body, ctype="application/json", origin=None):
    data = json.dumps(body).encode() if ctype == "application/json" else body
    h = {"Content-Type": ctype, "X-Clarie-Token": "test-token", **({"Origin": origin} if origin else {})}
    try:
        with urllib.request.urlopen(urllib.request.Request(URL + path, data=data, headers=h), timeout=10) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e: return e.code, json.load(e)


def wait_for(cond, secs=15):
    end = time.time() + secs
    while not cond() and time.time() < end: time.sleep(0.05)
    return cond()


def test_from_browser():
    u = updater.check(force=True)
    assert u["check_error"] and not u["kind"] and u["manifest_url"] == os.environ["MP_UPDATE_URL"]

    # files outside the manifest's folder, or without a sha256, are refused
    for bad in ({**GOOD, "patch": {**GOOD["patch"], "url": "https://evil.example/updates/Clarie-patch-11.zip"}},
                {**GOOD, "full": {**GOOD["full"], "url": "https://127.0.0.1:9/other/Clarie-11.zip"}},
                {**GOOD, "patch": {**GOOD["patch"], "sha256": ""}}, {**GOOD, "build": 0}, "x"):
        code, r = post("/api/update", {"action": "manifest", "manifest": bad})
        assert code == 400 and r["error"], (bad, r)
        assert not updater.status()["kind"]
    # another web page can't hand one over
    code, _ = post("/api/update", {"action": "manifest", "manifest": GOOD}, origin="https://evil.example")
    assert code == 403 and not updater.status()["kind"]

    code, u = post("/api/update", {"action": "manifest", "manifest": GOOD})
    assert code == 200 and u["kind"] == "patch" and u["latest"] == 11 and u["via"] == "browser"
    assert u["file_url"] == GOOD["patch"]["url"] and u["size"] == len(ZIP)

    # nothing is being downloaded yet: a file is refused
    code, r = post("/api/update/file?kind=patch&build=11", ZIP, "application/octet-stream")
    assert code == 409, r

    # the backend's own download can't get through: it is held, retrying by itself
    updater.install()
    assert wait_for(lambda: (updater.status().get("wait") or {}).get("reason") == "net"), updater.status()

    # a wrong file, the wrong build, or the wrong kind: refused, nothing changes
    for path, body in (("/api/update/file?kind=patch&build=11", b"x" * len(ZIP)), ("/api/update/file?kind=patch&build=12", ZIP),
                       ("/api/update/file?kind=full&build=11", ZIP), ("/api/update/file?kind=patch&build=11", ZIP[:-1])):
        code, r = post(path, body, "application/octet-stream")
        assert code == 409 and r["error"], (path, r)
    assert updater.status()["state"] == "downloading" and not os.path.exists(os.path.join(updater.WORK, "patch-11.zip"))

    # the dashboard's download: taken at once (not after the backend's 30 s wait), checked, installed
    t0 = time.time()
    code, u = post("/api/update/file?kind=patch&build=11", ZIP, "application/octet-stream")
    assert code == 200, u
    assert wait_for(lambda: updater.status()["state"] == "ready", 10), updater.status()
    assert time.time() - t0 < 10
    assert json.load(open(os.path.join(updater.PATCH_DIR, "version.json")))["build"] == 11


if __name__ == "__main__":
    test_from_browser(); print("ok")
