"""Clarie's AI engines, end to end against fakes: an OpenAI-compatible endpoint (MP_LLM_*: plain and streamed replies, function
calling, vision, rate limits, credits) and the user's own command-line agents (fake `claude` / `codex` on the PATH that speak
their JSON-lines formats: streamed text, sign-in errors, Clarie's MCP tools, an agent that refuses Clarie's server).

Run: python3 tests/test_llm_engines.py   (or pytest)"""
import json, os, sys, tempfile, threading, time, http.server, stat
os.environ["MP_DATA"] = DATA = tempfile.mkdtemp(prefix="clarie-test-")
os.environ.update(MP_LLM_API_KEY="k-test", MP_LLM_MODEL="m-post", MP_LLM_FAST_MODEL="m-live", MP_LLM_VISION_MODEL="m-vision")
for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "AWS_BEARER_TOKEN_BEDROCK", "MP_PROVIDER"): os.environ.pop(k, None)


# ------------------------------------------------------------------ a fake OpenAI-compatible endpoint
class Fake:
    queue = []            # (status, body or list of SSE chunks) answered in order
    seen = []


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.seen.append({"body": body, "auth": self.headers.get("Authorization")})
        code, out = Fake.queue.pop(0)
        if isinstance(out, list):           # streamed
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            for ch in out: self.wfile.write(b"data: " + json.dumps(ch).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n"); return
        b = json.dumps(out).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["MP_LLM_BASE_URL"] = f"http://127.0.0.1:{srv.server_address[1]}/v1"

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import core, agents, localagent, chat

def reply(text): return {"choices": [{"message": {"content": text}}], "model": "m-vision"}
def deltas(*pieces): return [{"choices": [{"delta": {"content": p}}]} for p in pieces]


# ------------------------------------------------------------------ fake agent CLIs
BIN = tempfile.mkdtemp(prefix="clarie-bin-")
CLAUDE = r'''
import json, os, sys
argv = sys.argv[1:]; mode = os.environ.get("FAKE_MODE", "text"); stdin = sys.stdin.read()
open(os.environ["FAKE_LOG"], "a").write(json.dumps({"cli": "claude", "argv": argv, "stdin": stdin}) + "\n")
out = lambda o: print(json.dumps(o), flush=True)
if mode == "refuse_mcp" and "--mcp-config" in argv:
    out({"type": "result", "subtype": "error", "is_error": True, "result": "error: unknown option '--mcp-config'"}); sys.exit(1)
if mode == "login":
    out({"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login"}); sys.exit(1)
if mode == "tool":
    out({"type": "stream_event", "event": {"type": "message_start"}})
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu1", "name": "mcp__clarie__add_todo", "input": {"meeting_id": "m1", "task": "Ship it"}}]}})
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": [{"type": "text", "text": json.dumps({"ok": True, "todo": {"task": "Ship it", "meeting_id": "m1", "todo_id": "m1#t1"}})}]}]}})
out({"type": "stream_event", "event": {"type": "message_start"}})
for p in ("Hel", "lo"): out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": p}}})
out({"type": "result", "subtype": "success", "result": "Hello"})
'''
CODEX = r'''
import json, os, sys
argv = sys.argv[1:]; mode = os.environ.get("FAKE_MODE", "text"); stdin = sys.stdin.read()
open(os.environ["FAKE_LOG"], "a").write(json.dumps({"cli": "codex", "argv": argv, "stdin": stdin}) + "\n")
out = lambda o: print(json.dumps(o), flush=True)
if mode == "refuse_mcp" and any(a.startswith("mcp_servers.") for a in argv):
    out({"type": "error", "message": "unrecognized configuration key mcp_servers"}); sys.exit(1)
if mode == "login": out({"type": "error", "message": "You are not logged in. Please run codex login"}); sys.exit(1)
if mode == "tool":
    out({"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "clarie", "tool": "update_todo", "status": "completed",
         "arguments": json.dumps({"todo_id": "m1#t1", "done": True}),
         "result": {"content": [{"type": "text", "text": json.dumps({"ok": True, "todo": {"task": "Ship it", "meeting_id": "m1", "todo_id": "m1#t1"}})}]}}})
out({"type": "item.completed", "item": {"type": "agent_message", "text": "Hi from Codex"}})
'''
for name, code in (("claude", CLAUDE), ("codex", CODEX)):
    open(os.path.join(BIN, name + ".py"), "w").write(code)
    p = os.path.join(BIN, name)            # a sh wrapper: the Python's path may hold spaces, which a #! line can't
    open(p, "w").write(f'#!/bin/sh\nexec "{sys.executable}" "{p}.py" "$@"\n'); os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
os.environ["FAKE_LOG"] = LOG = os.path.join(BIN, "log.jsonl")
open(LOG, "w").close()
agents._login_path = BIN + os.pathsep + os.environ.get("PATH", "")
agents._login_env.update(env=dict(os.environ, PATH=agents._login_path), t=time.time() + 1e9)


def calls():
    try: return [json.loads(l) for l in open(LOG)]
    finally: open(LOG, "w").close()


def mode(m): os.environ["FAKE_MODE"] = m; agents._login_env["env"]["FAKE_MODE"] = m


# ------------------------------------------------------------------ OpenAI-compatible endpoint
def test_openai_plain_streamed_and_errors():
    core.save_settings(work_engine="clarie")
    assert core.llm_mode() == "openai" and core.work_engine() == "clarie"
    Fake.queue = [(200, reply("plain"))]
    assert core.llm("sys", "hi") == "plain"
    assert Fake.seen[-1]["body"]["model"] == "m-post" and Fake.seen[-1]["auth"] == "Bearer k-test"
    assert Fake.seen[-1]["body"]["messages"][0] == {"role": "system", "content": "sys"}
    got = []
    Fake.queue = [(200, deltas("a", "b", "c"))]
    assert core.llm("sys", [{"role": "user", "content": "q"}, {"role": "assistant", "content": "x"}, {"role": "user", "content": "q2"}],
                    on_delta=got.append) == "abc"
    assert got == [None, "a", "b", "c"], got
    Fake.queue = [(200, reply("fast"))]
    core.llm("sys", "hi", model=core.LIVE_MODEL); assert Fake.seen[-1]["body"]["model"] == "m-live"
    Fake.queue = [(429, {"error": "slow down"}), (200, reply("after wait"))]
    assert core.llm("sys", "hi", model=core.LIVE_MODEL) == "after wait", "a rate limit is waited out"
    Fake.queue = [(402, {"error": "no credits"})]
    try: core.llm("sys", "hi"); raise AssertionError("no CreditError")
    except core.CreditError: pass
    Fake.queue = [(500, {"error": "boom"})] * 2
    try: core.llm("sys", "hi", retries=2); raise AssertionError("no error")
    except RuntimeError as e: assert "LLM call failed" in str(e)


def test_openai_tool_calls_and_vision():
    core.save_settings(work_engine="clarie")
    Fake.queue = [(200, [{"choices": [{"delta": {"content": "Let me "}}]},
                         {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "list_todos", "arguments": "{\"sta"}}]}}]},
                         {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "tus\": \"open\"}"}}]}}]}])]
    r = core.oai_round("sys", [{"role": "user", "content": "q"}], tools=[{"type": "function", "function": {"name": "list_todos"}}])
    assert r == {"content": "Let me", "tool_calls": [{"id": "c1", "name": "list_todos", "arguments": "{\"status\": \"open\"}"}]}, r
    Fake.queue = [(200, reply("Alice is speaking"))]
    assert core.vision("sys", [("00:01", b"\xff\xd8jpeg")], "who?") == "Alice is speaking"
    b = Fake.seen[-1]["body"]
    assert b["model"] == "m-vision" and b["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


# ------------------------------------------------------------------ the user's own agents
def test_agent_does_the_work():
    core.save_settings(work_engine="claude-code"); mode("text"); calls()
    assert core.work_engine() == "claude-code"
    got = []
    assert core.llm("Be brief.", "hi", on_delta=got.append) == "Hello"
    assert [g for g in got if g] == ["Hel", "lo"]
    c = calls()[-1]
    assert c["cli"] == "claude" and "--tools" in c["argv"] and "--strict-mcp-config" in c["argv"] and c["stdin"] == "hi"
    Fake.queue = [(200, reply("live line"))]
    assert core.llm("sys", "x", model=core.LIVE_MODEL) == "live line" and not calls(), "live subtitles never go to an agent"
    core.save_settings(work_engine="codex")
    assert core.llm("Be brief.", "hi") == "Hi from Codex"
    c = calls()[-1]
    assert c["cli"] == "codex" and "read-only" in c["argv"] and c["stdin"].startswith("Be brief.")
    assert core.vision("sys", [("00:01", b"jpeg")], "who?") == "Hi from Codex"
    assert any(a == "-i" for a in calls()[-1]["argv"]), "screenshots go to Codex as image files"


def test_agent_not_signed_in():
    for eng in ("claude-code", "codex"):
        core.save_settings(work_engine=eng); mode("login")
        try: core.llm("sys", "hi"); raise AssertionError("no AgentLogin")
        except localagent.AgentLogin as e: assert str(e) == "AGENT_SIGNIN_" + eng.upper().replace("-", "_") and e.engine == eng
        try: chat._claude_code("sys", [{"role": "user", "content": "q"}], DATA, lambda p: None) if eng == "claude-code" else \
                chat._codex("sys", [{"role": "user", "content": "q"}], DATA, lambda p: None)
        except localagent.AgentLogin as e: assert e.engine == eng
        else: raise AssertionError("chat: no AgentLogin")
    mode("text")


def test_chat_agents_act_through_clarie_tools():
    mode("tool"); calls()
    acts, text = [], []
    ans = chat._claude_code("sys", [{"role": "user", "content": "add it"}], DATA, text.append, acts.append)
    assert ans == "Hello" and acts == [{"kind": "add", "item": "Ship it", "session": "m1", "todo_id": "m1#t1"}], (ans, acts)
    c = calls()[-1]
    assert "--mcp-config" in c["argv"] and "mcp__clarie" in c["argv"]
    acts = []
    ans = chat._codex("sys", [{"role": "user", "content": "close it"}], DATA, lambda p: None, acts.append)
    assert ans == "Hi from Codex" and acts == [{"kind": "done", "item": "Ship it", "session": "m1", "todo_id": "m1#t1"}], (ans, acts)
    assert any(a.startswith("mcp_servers.clarie.command=") for a in calls()[-1]["argv"])


def test_chat_agent_that_refuses_clarie_server():
    mode("refuse_mcp"); calls()
    assert chat._claude_code("sys", [{"role": "user", "content": "q"}], DATA, lambda p: None) is None
    assert chat._claude_code("sys", [{"role": "user", "content": "q"}], DATA, lambda p: None, inject=False) == "Hello"
    assert chat._codex("sys", [{"role": "user", "content": "q"}], DATA, lambda p: None) is None
    assert chat._codex("sys", [{"role": "user", "content": "q"}], DATA, lambda p: None, inject=False) == "Hi from Codex"
    mode("text")


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"): f(); print("ok", k)
