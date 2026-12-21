"""The local API only answers the app: every request needs the per-launch token (header or the web view's cookie) and must
be addressed to 127.0.0.1 / localhost (a DNS-rebound page sends its own host name); files are served from a meeting's own
folder only, also when the path is percent-encoded.

Run: python3 tests/test_local_api.py   (or pytest)"""
import hashlib, hmac, http.client, http.server, json, os, sys, tempfile, threading
os.environ["MP_DATA"] = DATA = tempfile.mkdtemp(prefix="clarie-test-")
os.environ["MP_TOKEN"] = TOKEN = "t0k3n-for-tests"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import server

SID = "20261220-100000"
os.makedirs(os.path.join(DATA, SID))
open(os.path.join(DATA, SID, "bilingual.srt"), "w").write("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
open(os.path.join(DATA, ".auth.json"), "w").write('{"refresh_token": "SECRET"}')

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]


def req(method, path, body=None, headers=None, token=True, host=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    h = {"Host": host or f"127.0.0.1:{PORT}", **({"X-Clarie-Token": TOKEN} if token else {}), **(headers or {})}
    data = json.dumps(body).encode() if body is not None else None
    if data: h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse(); out = r.read(); c.close()
    return r.status, out, r


def test_token_required():
    assert req("GET", "/api/state", token=False)[0] == 403
    assert req("POST", "/api/auth/stored", {}, token=False)[0] == 403
    assert req("POST", "/api/start", {"window_id": 1}, token=False)[0] == 403
    assert req("GET", f"/files/{SID}/bilingual.srt", token=False)[0] == 403
    assert req("GET", "/api/state", headers={"X-Clarie-Token": "wrong"}, token=False)[0] == 403
    assert req("GET", "/api/state")[0] == 200


def test_cookie_from_first_url():
    st, _, r = req("GET", "/?t=" + TOKEN, token=False)
    assert st == 303 and r.getheader("Location") == "/"
    cookie = r.getheader("Set-Cookie")
    assert "HttpOnly" in cookie and cookie.startswith(f"clarie_t{PORT}=")
    assert req("GET", "/api/state", headers={"Cookie": cookie.split(";")[0]}, token=False)[0] == 200
    assert req("GET", "/?t=wrong", token=False)[0] == 403


def test_host_must_be_loopback():
    assert req("GET", "/api/state", host=f"evil.example:{PORT}")[0] == 421
    assert req("POST", "/api/auth/stored", {}, host="evil.example")[0] == 421
    assert req("GET", "/api/state", host=f"localhost:{PORT}")[0] == 200


def test_ping_proves_the_token():
    st, out, _ = req("GET", "/api/ping?n=abc123", token=False)
    assert st == 200 and json.loads(out)["mac"] == hmac.new(TOKEN.encode(), b"abc123", hashlib.sha256).hexdigest()


def test_files_stay_in_the_meeting_folder():
    assert req("GET", f"/files/{SID}/bilingual.srt")[0] == 200
    for bad in (f"/files/{SID}/%2e%2e%2f.auth.json", f"/files/{SID}/%2e%2e%2f%2e%2e%2fetc%2fpasswd", "/files/%2e%2e/.auth.json",
                f"/files/{SID}/..%5c.auth.json", "/files/x", "/static/%2e%2e%2f%2e%2e%2fbackend%2fcore.py"):
        st, out, _ = req("GET", bad)
        assert st in (400, 404) and b"SECRET" not in out, (bad, st)


def test_browser_callback_needs_no_token():
    assert req("POST", "/api/auth/code", {"code": "abcdefgh12345"}, token=False)[0] == 200
    assert req("POST", "/api/notify", {"ev": "billing_changed"}, token=False)[0] == 200
    assert req("POST", "/api/notify", {"ev": "agent_changed", "session": SID}, token=False)[0] == 403
    assert req("GET", "/auth/callback", token=False)[0] == 200
    # still refused from another site
    assert req("POST", "/api/auth/code", {"code": "abcdefgh12345"}, token=False, headers={"Origin": "https://evil.example"})[0] == 403


def test_dashboard_has_a_content_security_policy():
    import core
    st, body, r = req("GET", "/")
    c = r.getheader("Content-Security-Policy") or ""
    assert st == 200 and b"<html" in body.lower()
    assert "frame-ancestors 'none'" in c and "object-src 'none'" in c
    connect = next(x for x in c.split("; ") if x.startswith("connect-src"))
    assert core.CLOUD["supabase_url"] in connect and "'self'" in connect and "https:" not in connect.split()[1:] , connect
    assert req("GET", "/auth/callback", token=False)[2].getheader("Content-Security-Policy")


def test_session_is_an_id_not_a_path():
    assert req("POST", "/api/open", {"session": "../../etc", "what": "folder"})[0] == 404


def test_session_list_reads_meta_only_when_it_changed():
    import core
    sid = "20261221-090000"
    os.makedirs(os.path.join(DATA, sid)); core.update_meta(sid, id=sid, title="A", started="2026-12-21T09:00:00", status="done")
    reads = []; real = core.read_meta
    server.core.read_meta = lambda s: (reads.append(s), real(s))[1]
    try:
        server.list_sessions(); server.list_sessions()
        assert reads.count(sid) == 1, reads
        core.update_meta(sid, title="B")
        assert next(m for m in server.list_sessions() if m["id"] == sid)["title"] == "B"
    finally: server.core.read_meta = real


def test_export_waits_for_processing_but_not_behind_it():
    import core
    sid = "20261221-100000"
    os.makedirs(os.path.join(DATA, sid)); core.update_meta(sid, id=sid, status="processing", started="2026-12-21T10:00:00")
    open(os.path.join(DATA, sid, "cues.json"), "w").write("[]"); open(os.path.join(DATA, sid, "clean.mp4"), "wb").write(b"x" * 10)
    assert req("POST", "/api/burn", {"session": sid})[0] == 409, "its subtitles may be rewritten right now"
    core.update_meta(sid, status="done")
    st, _, _ = req("POST", "/api/burn", {"session": sid})
    assert st == 200 and server.S["export_q"].qsize() == 1 and server.S["post_q"].qsize() == 0
    assert req("POST", "/api/reprocess", {"session": sid})[0] == 409, "not while it is being exported"


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"): f(); print("ok", k)
