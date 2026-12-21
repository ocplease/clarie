"""The follow-up pipeline (backend/post.py) end to end: a short recording with its live transcript, an OpenAI-compatible endpoint
that answers like a model would (refined subtitles, minutes JSON), and the real post.py process. It must finish with cues.json,
minutes, to-dos, the Markdown archive and its index, and status "done". Also: a run that already paid for a transcript and then
failed doesn't charge again when retried; a finished run clears that, so reprocessing is charged as before.

Needs av and imageio-ffmpeg (skipped without them).
Run: python3 tests/test_post_pipeline.py   (or pytest)"""
import json, os, re, subprocess, sys, tempfile, threading, http.server
os.environ["MP_DATA"] = DATA = tempfile.mkdtemp(prefix="clarie-test-")
os.environ["MP_ARCHIVE"] = ARCHIVE = tempfile.mkdtemp(prefix="clarie-archive-")
BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend")
sys.path.insert(0, BACKEND)
try:
    import av, imageio_ffmpeg  # noqa: F401
    HAVE_MEDIA = True
except ImportError:
    HAVE_MEDIA = False

MINUTES = {"title": "Launch sync", "summary": ["We ship on Friday."], "topics": [{"title": "Launch", "points": ["Ship Friday"], "ts": "00:01"}],
           "decisions": [{"text": "Ship on Friday", "ts": "00:01"}],
           "action_items": [{"task": "Send the release notes to the team", "owner": "Bob", "due": "Friday", "priority": "中", "ts": "00:02", "context": ""}],
           "risks": [], "open_questions": [], "people": [{"name": "Bob", "role": "PM", "involvement": "release", "action_items": 1}]}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        user = body["messages"][-1]["content"]
        user = user if isinstance(user, str) else json.dumps(user)
        if user == "ping": out = "OK"
        elif "Utterances:" in user:          # refine: echo each numbered line, corrected
            part = user.split("Utterances:", 1)[1].split("Next lines", 1)[0]
            out = "".join(f'<c id="{n}"><o>{t.strip()}</o></c>' for n, t in re.findall(r"^(\d+): (.*)$", part, re.M))
        elif user.startswith("Transcript:"): out = json.dumps(MINUTES)
        else: out = "{}"                     # to-do sync and the rest: nothing to change
        b = json.dumps({"choices": [{"message": {"content": out}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)


def env():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    e = dict(os.environ, MP_LLM_API_KEY="k", MP_LLM_MODEL="m", MP_LLM_BASE_URL=f"http://127.0.0.1:{srv.server_address[1]}/v1",
             PYTHONDONTWRITEBYTECODE="1")
    for k in ("ANTHROPIC_API_KEY", "MP_PROVIDER"): e.pop(k, None)
    return e


def make_meeting(sid):
    import core
    sd = core.sdir(sid); os.makedirs(sd)
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=320x240:d=4", "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", os.path.join(sd, "raw.mp4")], check=True)
    core.write_json(os.path.join(sd, "live_cues.json"), [
        {"id": 1, "t0": 0.2, "t1": 1.6, "orig": "Let's ship the launch on Friday.", "lang": "en"},
        {"id": 2, "t0": 1.8, "t1": 3.6, "orig": "Bob will send the release notes.", "lang": "en"}])
    core.update_meta(sid, id=sid, title="Zoom", window_title="Zoom — Launch", started="2026-12-20T10:00:00", status="processing", stages={},
                     duration=4.0, live_asr="local")


def test_follow_up_end_to_end():
    if not HAVE_MEDIA: print("skipped: no av / imageio-ffmpeg"); return
    import core
    core.save_settings(work_engine="clarie", screen_speakers=False)
    sid = "20261220-100000"; make_meeting(sid)
    r = subprocess.run([sys.executable, os.path.join(BACKEND, "post.py"), "--session", sid], env=env(), capture_output=True, text=True, timeout=600)
    events = [json.loads(l[4:]) for l in r.stdout.splitlines() if l.startswith("EVT ")]
    assert r.returncode == 0, r.stderr[-3000:]
    m = core.read_meta(sid)
    assert m["status"] == "done" and not m.get("error") and m["title"] == "Launch sync", m
    assert [e["ev"] for e in events][-1] == "done"
    cues = json.load(open(os.path.join(core.sdir(sid), "cues.json")))
    assert [c["orig"] for c in cues] == ["Let's ship the launch on Friday.", "Bob will send the release notes."]
    todos = json.load(open(os.path.join(core.sdir(sid), "todos.json")))
    assert [t["task"] for t in todos] == ["Send the release notes to the team"] and todos[0]["id"].startswith("t")
    assert os.path.exists(m["archive"]) and "Launch sync" in open(m["archive"], encoding="utf-8").read()
    idx = open(os.path.join(ARCHIVE, "README.md"), encoding="utf-8").read()
    assert os.path.basename(m["archive"]) in idx
    assert m.get("charged_run") is None, "a finished run clears the charge mark"
    assert not [f for f in os.listdir(core.sdir(sid)) if f.endswith(".tmp")]

    # "Export with subtitles", as the server's export queue runs it: final.mp4, and the meeting itself unchanged
    src = next(os.path.join(core.sdir(sid), f) for f in ("clean.mp4", "raw.mp4") if os.path.exists(os.path.join(core.sdir(sid), f)))
    r = subprocess.run([sys.executable, os.path.join(BACKEND, "post.py"), "--session", sid, "--source", src, "--burn-only"],
                       env=env(), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    assert os.path.getsize(os.path.join(core.sdir(sid), "final.mp4")) > 1000 and core.read_meta(sid)["status"] == "done"


def test_charge_once_per_failed_transcript():
    import core
    sid = "20261221-100000"; os.makedirs(core.sdir(sid)); core.update_meta(sid, id=sid)
    charged = []
    real = (core.charge_meeting,)
    core.charge_meeting = lambda s, minutes: (charged.append(minutes), {"charged": 15})[1]
    try:
        rows = [{"t0": 0.2, "orig": "hello"}]
        k = core.transcript_key(rows, 30)
        assert core.charge_meeting_once(sid, 30, k) == {"charged": 15}
        assert core.charge_meeting_once(sid, 30, k) is None, "the retry of a failed run"
        assert core.charge_meeting_once(sid, 30, core.transcript_key([{"t0": 0.2, "orig": "hello there"}], 30)), "another transcript"
        core.update_meta(sid, charged_run=None)          # what a finished run does
        assert core.charge_meeting_once(sid, 30, core.transcript_key([{"t0": 0.2, "orig": "hello there"}], 30)), "reprocessing a finished meeting"
        assert len(charged) == 3 and core.read_meta(sid)["credits_charged"] == 45
    finally: core.charge_meeting = real[0]


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"): f(); print("ok", k)
