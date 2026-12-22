"""Live subtitle translation on the user's own agent (liveagent.py), against stand-in `claude` and `codex` commands that speak the
same protocols: the agent is started once and kept for line after line, a session is replaced after MAX_TURNS, a line the agent
can't do in time goes to the fallback model (and the dashboard is told once, without naming the agent), a missing sign-in is
reported, and Ask Clarie with Clarie picked (builtin=True) and the work after the meeting are unchanged.

Run: python3 tests/test_live_agent.py   (or pytest)"""
import os, sys, json, stat, tempfile, time
SCRATCH = tempfile.mkdtemp(prefix="clarie-test-")
os.environ["HOME"] = os.path.join(SCRATCH, "home")
os.environ["MP_DATA"] = os.path.join(SCRATCH, "data")
for k in ("MP_LLM_API_KEY", "MP_LLM_BASE_URL", "MP_LLM_MODEL", "MP_PROVIDER", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
          "MP_LIVE_AGENT_MODEL", "MP_LIVE_AGENT_TURNS"): os.environ.pop(k, None)
os.makedirs(os.environ["HOME"], exist_ok=True); os.makedirs(os.environ["MP_DATA"], exist_ok=True)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import core, agents, localagent, liveagent
LLM = core.llm          # other test modules replace core.llm and don't put it back

BIN = os.path.join(SCRATCH, "bin")
LOG = os.path.join(SCRATCH, "calls.jsonl")      # what the stand-ins were started with and asked
SYSTEM = "You translate subtitles."

# Claude Code in `-p --input-format stream-json --output-format stream-json` mode: one JSON message per line in, events out,
# a "result" after each reply. $FAKE_MODE: ok / slow (never answers a real line) / login (not signed in).
FAKE_CLAUDE = r'''
import json, os, sys, time
if "--version" in sys.argv: print("2.1.0 (Claude Code)"); sys.exit(0)
log = open(os.environ["FAKE_LOG"], "a")
log.write(json.dumps({"cli": "claude", "pid": os.getpid(), "argv": sys.argv[1:]}) + "\n"); log.flush()
mode = os.environ.get("FAKE_MODE", "ok")
def out(o): sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    log.write(json.dumps({"cli": "claude", "pid": os.getpid(), "ask": text}) + "\n"); log.flush()
    if mode == "login": out({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"}); continue
    if mode == "slow" and text != "Reply with: OK": time.sleep(30)
    reply = "OK" if text == "Reply with: OK" else '<t id="1">' + text.upper() + "</t>"
    out({"type": "system", "subtype": "init"})
    for i in range(0, len(reply), 4):
        out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": reply[i:i + 4]}}})
    out({"type": "result", "subtype": "success", "is_error": False, "result": reply})
'''

# codex app-server: JSON-RPC lines; a turn streams item/agentMessage/delta, then item/completed and turn/completed.
FAKE_CODEX = r'''
import json, os, sys
if "--version" in sys.argv: print("codex-cli 0.147.0"); sys.exit(0)
log = open(os.environ["FAKE_LOG"], "a")
log.write(json.dumps({"cli": "codex", "pid": os.getpid(), "argv": sys.argv[1:]}) + "\n"); log.flush()
def out(o): sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
threads, models = 0, {}
for line in sys.stdin:
    m = json.loads(line); meth, p, i = m.get("method"), m.get("params") or {}, m.get("id")
    if i is None: continue
    if meth == "initialize": out({"id": i, "result": {"userAgent": "fake"}})
    elif meth == "account/read": out({"id": i, "result": {"account": None if os.environ.get("FAKE_MODE") == "login" else {"type": "chatgpt"}, "requiresOpenaiAuth": True}})
    elif meth == "thread/start":
        threads += 1; models["t%d" % threads] = p.get("model")
        log.write(json.dumps({"cli": "codex", "thread_start": p}) + "\n"); log.flush()
        out({"id": i, "result": {"thread": {"id": "t%d" % threads}}})
    elif meth == "model/list":
        out({"id": i, "result": {"data": [{"id": "hidden-fast", "description": "Fast and cheap", "hidden": True},
                                          {"id": "deep", "description": "Thinks hard", "hidden": False},
                                          {"id": "quick", "description": "Fast model for simple tasks", "hidden": False}]}})
    elif meth == "turn/start":
        text = p["input"][0]["text"]; tid = p["threadId"]
        log.write(json.dumps({"cli": "codex", "pid": os.getpid(), "thread": tid, "ask": text}) + "\n"); log.flush()
        out({"id": i, "result": {"turn": {"id": "u"}}})
        if os.environ.get("FAKE_MODE") == "refuse" and models.get(tid) != "quick":      # a plan that refuses the user's model
            out({"method": "error", "params": {"threadId": tid, "willRetry": False, "error": {"message": "exceeded retry limit, last status: 429 Too Many Requests"}}})
            out({"method": "turn/completed", "params": {"threadId": tid}}); continue
        if os.environ.get("FAKE_MODE") == "broken":                                      # fails, but not for want of a model
            out({"method": "error", "params": {"threadId": tid, "willRetry": False, "error": {"message": "stream disconnected before completion"}}})
            out({"method": "turn/completed", "params": {"threadId": tid}}); continue
        reply = "OK" if text == "Reply with: OK" else '<t id="1">' + text.upper() + "</t>"
        for k in range(0, len(reply), 5): out({"method": "item/agentMessage/delta", "params": {"threadId": tid, "delta": reply[k:k + 5]}})
        out({"method": "item/completed", "params": {"threadId": tid, "item": {"type": "agentMessage", "text": reply}}})
        out({"method": "turn/completed", "params": {"threadId": tid}})
'''


def _exe(name, body):
    os.makedirs(BIN, exist_ok=True)
    p = os.path.join(BIN, name)
    with open(p, "w") as f: f.write(f"#!{sys.executable}\n" + body)
    os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


_exe("claude", FAKE_CLAUDE); _exe("codex", FAKE_CODEX)
agents._login_path = BIN
liveagent._env = lambda: dict(os.environ, FAKE_LOG=LOG, PATH=BIN + os.pathsep + os.environ.get("PATH", ""))


def _calls():
    try: return [json.loads(l) for l in open(LOG)]
    except FileNotFoundError: return []


def _reset(mode="ok", **consts):
    liveagent.close(); liveagent._shown[0] = ""; getattr(localagent, "_works", {}).clear()
    os.environ["FAKE_MODE"] = mode
    if os.path.exists(LOG): os.remove(LOG)
    for k, v in dict(dict(POOL=1, MAX_TURNS=100, FIRST_TIMEOUT=6.0, WAIT_WORKER=10.0, FAILS_TO_PAUSE=3, PAUSE=180.0), **consts).items():
        setattr(liveagent, k, v)


def _warm(eid):
    liveagent.warm(eid, SYSTEM)
    end = time.time() + 20
    while not liveagent.ready(eid) and time.time() < end: time.sleep(0.02)
    assert liveagent.ready(eid), "the agent did not warm up"


def test_claude_stays_running_and_streams():
    _reset()
    _warm("claude-code")
    started = [c for c in _calls() if "argv" in c]
    assert len(started) == 1 and [c["ask"] for c in _calls() if "ask" in c] == ["Reply with: OK"]       # warmed before any line
    argv = started[0]["argv"]
    assert argv[argv.index("--model") + 1] == "haiku" and argv[argv.index("--effort") + 1] == "low"
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv and "--input-format" in argv
    assert json.loads(argv[argv.index("--settings") + 1]) == {"disableAllHooks": True}
    pieces = []
    for word in ("hello", "world", "again"):
        assert liveagent.translate("claude-code", SYSTEM, word, pieces.append) == f'<t id="1">{word.upper()}</t>'
    assert len(pieces) > 3                                                   # streamed in pieces, not in one go
    assert len({c["pid"] for c in _calls() if "ask" in c}) == 1               # one process for every line
    assert len([c for c in _calls() if "argv" in c]) == 1


def test_session_is_replaced_after_max_turns():
    _reset(MAX_TURNS=2)
    _warm("claude-code")
    for i in range(5):
        liveagent.translate("claude-code", SYSTEM, f"line {i}", None)
        time.sleep(0.3)                                                      # lets the replacement warm up
    pids = [c["pid"] for c in _calls() if "ask" in c and c["ask"] != "Reply with: OK"]
    assert len(set(pids)) >= 2, pids                                         # a fresh session took over
    assert all(pids.count(p) <= 2 for p in set(pids)), pids


def test_other_system_prompt_starts_fresh_sessions():
    _reset()
    _warm("claude-code")
    liveagent.translate("claude-code", SYSTEM, "a", None)
    liveagent.translate("claude-code", SYSTEM + " Glossary: Clarie", "b", None)
    assert len({c["pid"] for c in _calls() if "ask" in c}) == 2


def test_codex_app_server_one_thread():
    _reset()
    _warm("codex")
    argv = next(c["argv"] for c in _calls() if "argv" in c)
    assert argv[0] == "app-server" and "features.shell_tool=false" in argv and "mcp_servers={}" in argv
    pieces = []
    assert liveagent.translate("codex", SYSTEM, "hola", pieces.append) == '<t id="1">HOLA</t>' and len(pieces) > 1
    assert liveagent.translate("codex", SYSTEM, "adios", None) == '<t id="1">ADIOS</t>'
    starts = [c["thread_start"] for c in _calls() if "thread_start" in c]
    assert len(starts) == 1 and starts[0]["baseInstructions"] == SYSTEM and starts[0]["ephemeral"] is True
    assert {c["thread"] for c in _calls() if "ask" in c} == {"t1"}


def test_codex_switches_model_only_when_refused():
    _reset("refuse")
    _warm("codex")
    assert liveagent.translate("codex", SYSTEM, "hola", None) == '<t id="1">HOLA</t>'
    tried = [c["thread_start"].get("model") for c in _calls() if "thread_start" in c]
    assert tried[0] is None and tried[-1] == "quick" and "hidden-fast" not in tried and "deep" not in tried, tried
    _reset("ok")                                              # answers: the user's own setting is kept
    _warm("codex")
    assert [c["thread_start"].get("model") for c in _calls() if "thread_start" in c] == [None]


def test_codex_keeps_the_model_on_other_errors():
    _reset("broken")
    liveagent.warm("codex", SYSTEM)
    end = time.time() + 20
    while time.time() < end and not (liveagent._pools["codex"].last_error and not liveagent._pools["codex"].starting): time.sleep(0.05)
    tried = [c["thread_start"].get("model") for c in _calls() if "thread_start" in c]
    assert tried and set(tried) == {None}, tried               # no switch: another model wouldn't fix this
    assert not liveagent.ready("codex")


def test_slow_agent_falls_back_and_says_so_once():
    _reset("slow", FIRST_TIMEOUT=0.3, FAILS_TO_PAUSE=2)
    notices = []
    liveagent.on_notice = notices.append
    old = (localagent.available, core.llm_mode, core._oai_call)
    localagent.available = lambda eid: eid == "claude-code"
    core.llm_mode = lambda: "openai"                                          # there is a fallback model
    core._oai_call = lambda system, user, model, max_tokens, on_delta=None: "FALLBACK " + user
    core.save_settings(work_engine="claude-code")
    try:
        _warm("claude-code")
        for i in range(3):
            assert LLM(SYSTEM, f"x{i}", model=core.LIVE_MODEL, retries=1) == f"FALLBACK x{i}"
        assert notices == ["AGENT_FALLBACK"]                                  # once, when the agent was set aside
        t = time.time()
        assert LLM(SYSTEM, "y", model=core.LIVE_MODEL, retries=1) == "FALLBACK y" and time.time() - t < 0.2   # paused: not tried
    finally:
        localagent.available, core.llm_mode, core._oai_call = old
        liveagent.on_notice = None; core.save_settings(work_engine=None)


def test_set_aside_again_after_the_pause_and_back():
    _reset("slow", FIRST_TIMEOUT=0.3, FAILS_TO_PAUSE=2, PAUSE=0.5)
    notices = []
    liveagent.on_notice = notices.append
    try:
        _warm("claude-code")
        for cycle in range(2):
            for _ in range(2):
                try: liveagent.translate("claude-code", SYSTEM, "x", None); assert False
                except liveagent.Fallback: pass
            p = liveagent._pools["claude-code"]
            assert p.paused and time.time() < p.paused_until, f"not set aside in cycle {cycle}"
            try: liveagent.translate("claude-code", SYSTEM, "x", None); assert False
            except liveagent.Fallback as e: assert str(e) == "paused"
            time.sleep(0.6)
        assert notices == ["AGENT_FALLBACK"]                  # still the same note, not sent again
        os.environ["FAKE_MODE"] = "ok"                        # the agent works again (new sessions start with it)
        for w in list(p.idle): p.idle.remove(w); w.close()
        assert liveagent.translate("claude-code", SYSTEM, "ok", None) == '<t id="1">OK</t>'
        assert notices == ["AGENT_FALLBACK", ""]              # the note is taken down
    finally:
        liveagent.on_notice = None


def test_busy_workers_are_not_a_failure():
    _reset(WAIT_WORKER=0.2)
    _warm("claude-code")
    p = liveagent._pools["claude-code"]
    w = p.take(1)                                            # the only worker is busy with the first request for a line
    try:
        try: liveagent.translate("claude-code", SYSTEM, "hedge", None); assert False
        except liveagent.Fallback as e: assert "busy" in str(e)
        assert p.fails == 0
    finally: p.give(w, True)


def test_worn_session_busy_when_replaced_is_closed():
    _reset(MAX_TURNS=1)
    _warm("claude-code")
    p = liveagent._pools["claude-code"]
    liveagent.translate("claude-code", SYSTEM, "a", None)    # worn now; its replacement starts
    a = p.take(1)                                            # taken again before the replacement is ready
    assert a.worn()
    end = time.time() + 10
    while not p.idle and time.time() < end: time.sleep(0.02)
    assert p.idle, "no replacement"
    p.give(a, True)
    assert a not in p.idle and len(p.idle) == 1
    a.proc.p.wait(5)                                         # closed


def test_agents_without_a_running_mode():
    _reset()
    old = localagent.complete
    localagent.complete = lambda eid, system, user, on_delta=None: "ONCE " + eid
    try:
        try: liveagent.translate("gemini", SYSTEM, "x", None); assert False, "should go to the fallback model"
        except liveagent.Fallback: pass
        assert liveagent.translate("gemini", SYSTEM, "x", None, patient=True) == "ONCE gemini"      # nothing else to use
    finally: localagent.complete = old


def test_agent_changed_mid_meeting():
    _reset()
    _warm("claude-code")
    p = liveagent._pools["claude-code"]
    liveagent.translate("codex", SYSTEM, "x", None, patient=True)
    assert "claude-code" not in liveagent._pools and p.closed and not p.idle


def test_once_per_line_agent_runs_a_repeated_request_once():
    _reset()
    import threading
    runs, old = [], localagent.complete
    def complete(eid, system, user, on_delta=None):
        runs.append(user); time.sleep(0.5); return "ONCE " + user
    localagent.complete = complete
    try:
        got = []
        ts = [threading.Thread(target=lambda: got.append(liveagent.translate("gemini", SYSTEM, "same", None, patient=True))) for _ in range(2)]
        for t in ts: t.start(); time.sleep(0.1)                # the second one is the Translator's hedge, sent while the first runs
        for t in ts: t.join()
        assert got == ["ONCE same", "ONCE same"] and runs == ["same"]
        liveagent.translate("gemini", SYSTEM, "same", None, patient=True)
        assert runs == ["same", "same"]                       # finished runs are not reused
    finally: localagent.complete = old


def test_note_taken_down_when_the_agent_is_changed():
    _reset("slow", FIRST_TIMEOUT=0.3, FAILS_TO_PAUSE=1)
    notices = []
    liveagent.on_notice = notices.append
    old = (localagent.available, core.llm_mode, core._oai_call)
    localagent.available = lambda eid: eid in ("claude-code", "codex")
    core.llm_mode = lambda: "openai"
    core._oai_call = lambda system, user, model, max_tokens, on_delta=None: "MODEL"
    try:
        core.save_settings(work_engine="claude-code")
        _warm("claude-code")
        assert LLM(SYSTEM, "x", model=core.LIVE_MODEL, retries=1) == "MODEL" and notices == ["AGENT_FALLBACK"]
        core.save_settings(work_engine="clarie")             # unpicked mid-meeting
        assert LLM(SYSTEM, "x", model=core.LIVE_MODEL, retries=1) == "MODEL"
        assert notices == ["AGENT_FALLBACK", ""] and not liveagent._pools
        # another agent picked while the note is up
        _reset("slow", FIRST_TIMEOUT=0.3, FAILS_TO_PAUSE=1); notices.clear()
        core.save_settings(work_engine="claude-code"); _warm("claude-code")
        LLM(SYSTEM, "x", model=core.LIVE_MODEL, retries=1)
        os.environ["FAKE_MODE"] = "ok"
        core.save_settings(work_engine="codex")
        assert LLM(SYSTEM, "y", model=core.LIVE_MODEL, retries=1) == '<t id="1">Y</t>'
        assert notices == ["AGENT_FALLBACK", ""] and list(liveagent._pools) == ["codex"]
    finally:
        localagent.available, core.llm_mode, core._oai_call = old
        liveagent.on_notice = None; core.save_settings(work_engine=None)


def test_unpicked_before_the_first_line():
    _reset()
    old = (localagent.available, core.llm_mode, core._oai_call)
    localagent.available = lambda eid: eid == "claude-code"
    core.llm_mode = lambda: "openai"
    core._oai_call = lambda system, user, model, max_tokens, on_delta=None: "MODEL"
    try:
        core.save_settings(work_engine="claude-code")
        _warm("claude-code")                                   # meeting start
        p = liveagent._pools["claude-code"]
        core.save_settings(work_engine="clarie")              # Clarie picked before any line was translated
        assert LLM(SYSTEM, "x", model=core.LIVE_MODEL, retries=1) == "MODEL"
        assert not liveagent._pools and p.closed
        # an agent unavailable for a moment (or settings that couldn't be read) doesn't close the warm workers
        core.save_settings(work_engine="claude-code"); _warm("claude-code")
        localagent.available = lambda eid: False
        assert LLM(SYSTEM, "x", model=core.LIVE_MODEL, retries=1) == "MODEL" and list(liveagent._pools) == ["claude-code"]
    finally:
        localagent.available, core.llm_mode, core._oai_call = old
        core.save_settings(work_engine=None)


def test_not_signed_in():
    _reset("login")
    notices = []
    liveagent.on_notice = notices.append
    old = (localagent.available, core.llm_mode, core._oai_call)
    localagent.available = lambda eid: eid == "claude-code"
    core._oai_call = lambda system, user, model, max_tokens, on_delta=None: "FALLBACK"
    core.save_settings(work_engine="claude-code")
    try:
        core.llm_mode = lambda: None                                          # nothing to fall back to: the sign-in error stands
        try: LLM(SYSTEM, "x", model=core.LIVE_MODEL, retries=1); assert False, "should raise"
        except localagent.AgentLogin as e: assert str(e) == "AGENT_SIGNIN_CLAUDE_CODE"
        assert notices == ["AGENT_DOWN"]
        core.llm_mode = lambda: "openai"
        assert LLM(SYSTEM, "x", model=core.LIVE_MODEL, retries=1) == "FALLBACK"
        assert notices == ["AGENT_DOWN", "AGENT_FALLBACK"]
    finally:
        localagent.available, core.llm_mode, core._oai_call = old
        liveagent.on_notice = None; core.save_settings(work_engine=None)


def test_builtin_and_meeting_work_unchanged():
    _reset()
    old = (localagent.available, core.llm_mode, core._oai_call, liveagent.translate, core._agent_llm)
    localagent.available = lambda eid: eid == "claude-code"
    core.llm_mode = lambda: "openai"
    core._oai_call = lambda system, user, model, max_tokens, on_delta=None: "MODEL"
    def no(*a, **k): raise AssertionError("liveagent used")
    liveagent.translate = no
    core._agent_llm = lambda eng, system, user, retries, on_delta: "AGENT " + eng
    core.save_settings(work_engine="claude-code")
    try:
        assert LLM(SYSTEM, "x", model=core.LIVE_MODEL, builtin=True) == "MODEL"      # Ask Clarie with Clarie picked
        assert LLM(SYSTEM, "x", builtin=True) == "MODEL"
        assert LLM(SYSTEM, "x") == "AGENT claude-code"                                # minutes etc.: as before
        core.save_settings(work_engine="clarie")
        assert LLM(SYSTEM, "x", model=core.LIVE_MODEL) == "MODEL"                     # Clarie picked: no agent
    finally:
        localagent.available, core.llm_mode, core._oai_call, liveagent.translate, core._agent_llm = old
        core.save_settings(work_engine=None)


def teardown_module(_=None):
    liveagent.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"): fn(); print("ok", name)
    teardown_module()
