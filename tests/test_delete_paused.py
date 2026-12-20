"""Deleting a paused recording ends it without following it up (nothing is sent to the AI); a running one can't be deleted.

Run: python3 tests/test_delete_paused.py   (or pytest)"""
import os, subprocess, sys, tempfile, threading, time
os.environ["MP_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import core, server

trashed = []
server.to_trash = lambda p: trashed.append(p)
LIVE = "import time\nprint('EVT {\"ev\": \"%s\"}', flush=True)\ntime.sleep(60)"          # stands in for live.py


def start(sid, ev):
    os.makedirs(core.sdir(sid)); core.update_meta(sid, id=sid, status="recording")
    p = subprocess.Popen([sys.executable, "-c", LIVE % ev], stdin=core.STDIN_CTL, stdout=subprocess.PIPE, text=True)
    server.S.update(live_proc=p, live_sid=sid, live_status="", paused_at=None)
    t = threading.Thread(target=server.live_watch, args=(p, sid), daemon=True); t.start()
    end = time.time() + 10
    while server.S["live_status"] not in ("paused", "recording") and time.time() < end: time.sleep(0.02)
    return p, t


def test_paused():
    followed = []; server.auto_follow_up = followed.append
    p, t = start("20260101-000001", "paused")
    assert server.S["paused_at"]
    server.delete_session("20260101-000001"); t.join(5)
    assert p.poll() is not None and server.S["live_sid"] is None and server.S["live_proc"] is None
    assert trashed == [core.sdir("20260101-000001")] and not followed and server.S["post_q"].empty()


def test_recording_is_busy():
    p, t = start("20260101-000002", "listening"); n = len(trashed)
    try: server.delete_session("20260101-000002"); raise AssertionError("deleted a running recording")
    except RuntimeError as e: assert str(e) == "BUSY"
    assert p.poll() is None and len(trashed) == n
    p.kill(); t.join(5)


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"): f(); print("ok", n)
    sys.stdout.flush(); os._exit(0)
