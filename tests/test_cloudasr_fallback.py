"""Cloud subtitles switch from WebSocket to HTTPS only when WebSockets are what fails: being offline for a moment must not move
a meeting (and the week after it) to HTTPS.

Run: python3 tests/test_cloudasr_fallback.py   (or pytest)"""
import os, sys, tempfile, time
os.environ["MP_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import cloudasr, core, socket

# run() swaps these out; put them back after each test (pytest calls setup_function / teardown_function), or later tests in the
# same run read no settings at all (the secretary then doesn't know whose to-dos are the user's)
PATCHED = ((core, "settings"), (core, "save_settings"), (cloudasr.CloudASR, "_connect"), (cloudasr, "RETRIES"))
_saved = []


def setup_function(f=None):
    _saved[:] = [(o, n, o.__dict__[n]) for o, n in PATCHED]
    cloudasr.RETRIES = (0.01,) * 6


def teardown_function(f=None):
    for o, n, v in _saved: setattr(o, n, v)
    _saved.clear()


class Conn:
    """A connection that stays open until it is closed."""
    def __init__(self): self.closed = False
    def send_binary(self, d): pass
    def send_text(self, t): self.closed = True
    def recv(self):
        while not self.closed: time.sleep(0.01)
        raise cloudasr.wsclient.Closed("closed")
    def close(self, code=1000): self.closed = True


def run(errors, https_errors=()):
    """Connect with these errors first (then successfully) -> (transport of each attempt, saved live_https_until)."""
    saved, tries, errors, https_errors = {}, [], list(errors), list(https_errors)
    core.settings = lambda: dict(saved); core.save_settings = lambda **k: saved.update(k)

    def connect(self):
        tries.append("https" if self.https else "ws")
        e = https_errors if self.https else errors
        if e: raise e.pop(0)
        return Conn()
    cloudasr.CloudASR._connect = connect
    stops = []
    a = cloudasr.CloudASR("s", lambda t: None, lambda *x: None, lambda *x: stops.append(x), url="wss://x/v1/live", log=lambda *x: None)
    time.sleep(0.5); a.end(timeout=1)
    return tries, saved.get("live_https_until")


def test_offline_keeps_the_websocket():
    for e in (OSError(10051, "unreachable"), socket.gaierror(8, "no DNS")):
        tries, until = run([e, e, e])
        assert tries == ["ws"] * 4 and until is None, (tries, until)


def test_blocked_websocket_switches_and_is_remembered():
    tries, until = run([TimeoutError(), ConnectionResetError()])
    assert tries == ["ws", "ws", "https"] and until > time.time() + 6 * 86400, (tries, until)


def test_not_remembered_when_https_fails_too():
    tries, until = run([TimeoutError()] * 2, [TimeoutError()] * 99)
    assert "https" in tries and until is None, (tries, until)


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            setup_function(f)
            try: f()
            finally: teardown_function(f)
            print("ok", n)
