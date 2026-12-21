"""Update channels and min_os (backend/updater.py).

- stable (default) reads latest.json; beta also reads latest-beta.json and takes whichever build is newer, so a beta copy never
  falls behind stable, and works before any beta is out (404).
- a build whose min_os is newer than this computer's OS is not offered (kind None), and status() says why (os_blocked).
- the channel can't change while an update is on its way.

Run: python3 tests/test_update_channel.py   (or pytest)"""
import http.server, json, os, sys, tempfile, threading
os.environ["MP_DATA"] = tempfile.mkdtemp()
SITE = {}           # path -> manifest the fake site serves (missing: 404)


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        m = SITE.get(self.path.split("?", 1)[0])
        self.send_response(200 if m else 404); self.end_headers()
        if m: self.wfile.write(json.dumps(m).encode())

    def log_message(self, *a): pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["MP_UPDATE_URL"] = f"http://127.0.0.1:{srv.server_address[1]}/updates/latest.json"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import core, updater

updater.APP_BUNDLE = os.path.join(tempfile.mkdtemp(), "Clarie.exe" if core.IS_WIN else "Clarie.app")
updater._RUNNING = {"build": 10, "shell": "s1", "version": "1.0"}
updater._OS = "15.3.1"


def man(build, min_os=None):
    base = os.environ["MP_UPDATE_URL"].rsplit("/", 1)[0] + "/"      # files must sit in the manifest's own folder
    m = {"build": build, "shell": "s1", "patch": {"url": base + f"p-{build}.zip", "sha256": "a" * 64, "size": 1},
         "full": {"url": base + f"f-{build}.zip", "sha256": "b" * 64, "size": 1}}
    if min_os: m["min_os"] = min_os
    return m


def test_beta_url():
    assert updater.beta_url("https://x/updates/latest.json") == "https://x/updates/latest-beta.json"
    assert updater.beta_url("https://x/updates/latest-windows.json?a=1") == "https://x/updates/latest-windows-beta.json?a=1"


def test_channels():
    SITE.clear(); SITE["/updates/latest.json"] = man(11)
    s = updater.check(force=True)
    assert (s["channel"], s["latest"], s["kind"], s["beta"]) == ("stable", 11, "patch", False), s

    s = updater.set_channel("beta")                      # no beta out yet: stable is enough, and no error
    assert (s["channel"], s["latest"], s["check_error"]) == ("beta", 11, ""), s
    assert core.settings()["update_channel"] == "beta"

    SITE["/updates/latest-beta.json"] = man(12)
    s = updater.check(force=True)
    assert (s["latest"], s["beta"]) == (12, True), s

    SITE["/updates/latest-beta.json"] = man(14, "26.0")  # a beta for a newer macOS than this one: stable 11 is still offered
    s = updater.check(force=True)
    assert (s["latest"], s["beta"], s["kind"]) == (11, False, "patch"), s
    SITE["/updates/latest-beta.json"] = man(12)

    SITE["/updates/latest.json"] = man(13)               # stable passed the beta: the beta copy takes stable
    s = updater.check(force=True)
    assert (s["latest"], s["beta"]) == (13, False), s

    SITE["/updates/latest.json"] = man(11)
    s = updater.set_channel("stable")                    # back to stable: the beta manifest isn't read any more
    assert (s["channel"], s["latest"]) == ("stable", 11), s

    try: updater.set_channel("nightly"); raise AssertionError("took a channel that doesn't exist")
    except RuntimeError: pass


def test_no_switch_mid_update():
    updater._st["state"] = "downloading"
    try:
        try: updater.set_channel("beta"); raise AssertionError("switched channel mid-update")
        except RuntimeError: pass
        assert updater.channel() == "stable"
    finally: updater._st["state"] = "idle"


def test_min_os():
    SITE.clear(); SITE["/updates/latest.json"] = man(11, "15.0")
    s = updater.check(force=True)
    assert s["kind"] == "patch" and s["os_blocked"] is None, s

    SITE["/updates/latest.json"] = man(12, "26.0")       # needs a newer macOS than this one
    s = updater.check(force=True)
    assert s["kind"] is None and s["latest"] == 12, s
    assert s["os_blocked"] == {"need": "26.0", "have": "15.3.1", "os": "Windows" if core.IS_WIN else "macOS"}, s
    try: updater.install(); raise AssertionError("installed a build this OS can't run")
    except RuntimeError: pass

    assert updater.os_ok({"min_os": "15.3"}) and updater.os_ok({"min_os": "15.3.1"}) and not updater.os_ok({"min_os": "15.10"})
    updater._OS = "10.0.22631"
    assert updater.os_ok({"min_os": "10.0"}) and not updater.os_ok({"min_os": "10.0.26100"})
    updater._OS = ""                                     # can't tell the OS version: don't hold the update back
    assert updater.os_ok({"min_os": "99"})
    updater._OS = "15.3.1"


def test_min_os_from_browser():
    """The manifest handed over by the dashboard (company networks) goes through the same check."""
    SITE.clear()
    updater._st.update(manifest=None, checked=0.0)
    updater.check(force=True)                             # 404: the backend's own check failed
    s = updater.from_browser(man(12, "26.0"))
    assert s["kind"] is None and s["os_blocked"]["need"] == "26.0", s
    s = updater.from_browser(dict(man(12), beta=True))    # on stable, a manifest marked beta isn't shown as beta
    assert s["kind"] == "patch" and s["beta"] is False, s


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"): f()
    print("ok")
