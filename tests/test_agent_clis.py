"""The user's other command-line agents (backend/agentcli.py) against fake commands on the PATH that answer in each agent's own
format: the reply, how the prompt and screenshots reach them, that they start without tools, signed-out and failing runs, and that
one never gets a meeting unless the user picked it."""
import json, os, stat, sys, tempfile
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import agentcli, agents, chat, core, localagent

IDS = [a["id"] for a in agentcli.AGENTS]
REPLY = '# Minutes\n\n- 会議 "A"\n\n    indented'
FAKE = r'''#!%s
import json, os, sys
argv = sys.argv[1:]; name = os.path.basename(sys.argv[0]); reply = %r
if argv == ["--version"]: print("1.0"); sys.exit()
mode = os.environ.get("FAKE_MODE", ""); stdin = sys.stdin.buffer.read().decode("utf-8")
files = {a: open(a, encoding="utf-8").read() for a in argv if a.endswith((".md", ".toml"))}
images = [open(a, "rb").read().decode("latin1") for a in argv if a.endswith(".jpg")]
env = {k: os.environ[k] for k in ("GEMINI_SYSTEM_MD", "OPENCODE_CONFIG_CONTENT") if k in os.environ}
if "GEMINI_SYSTEM_MD" in env: files["system"] = open(env["GEMINI_SYSTEM_MD"], encoding="utf-8").read()
if "OPENCODE_CONFIG_CONTENT" in env:
    p = json.loads(env["OPENCODE_CONFIG_CONTENT"])["agent"]["clarie"]["prompt"]; files["system"] = open(p[len("{file:"):-1], encoding="utf-8").read()
open(os.environ["FAKE_LOG"], "a").write(json.dumps(dict(cli=name, argv=argv, stdin=stdin, files=files, images=images, env=env, cwd=os.getcwd())) + "\n")
out = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
sys.stdout.reconfigure(encoding="utf-8")
if mode == "login":
    if name == "gemini":
        print("Warning: 256-color support not detected.", file=sys.stderr)
        print(json.dumps({"session_id": "s", "error": {"type": "Error", "message": "Invalid auth method selected.", "code": 41}}, indent=2), file=sys.stderr); sys.exit(41)
    if name == "opencode": out({"type": "error", "error": {"name": "ProviderAuthError", "data": {"message": "401 Unauthorized"}}}); sys.exit(1)
    if name == "kimi": print("error: failed to run prompt: No model configured. Run `kimi` and use /login to sign in, then retry", file=sys.stderr); sys.exit(1)
    print("Error: Authentication required. Please run the login command", file=sys.stderr); sys.exit(1)
if mode == "fail":
    print("error: quota exceeded", file=sys.stderr); sys.exit(1)
if mode == "silent": sys.exit(0)
if name == "gemini": print("Warning: noise", file=sys.stderr); print(json.dumps({"session_id": "s", "response": reply, "stats": {}}, indent=2, ensure_ascii=False))
elif name == "opencode":
    out({"type": "step_start", "part": {"id": "p0"}}); out({"type": "text", "part": {"id": "p1", "text": "Let me look."}})
    out({"type": "step_start", "part": {"id": "p2"}}); out({"type": "text", "part": {"id": "p3", "text": reply}}); out({"type": "step_finish", "part": {}})
elif name == "kimi":
    out({"role": "meta", "type": "system.version"}); out({"role": "assistant", "content": "thinking", "tool_calls": [{}]})
    out({"role": "assistant", "content": reply}); out({"role": "meta", "content": "To resume this session"})
elif name == "cursor-agent": print("> Auto routed to some-model\n" + reply)
else: print(reply)
''' % (sys.executable, REPLY)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """fake(mode) sets how the agents behave; fake.calls() returns what they were started with since the last look."""
    if core.IS_WIN: pytest.skip("the fake commands are #! scripts")
    log = tmp_path / "log"; names = {a["cli"] for a in agentcli.AGENTS}
    for n in names:
        (tmp_path / n).write_text(FAKE); os.chmod(tmp_path / n, 0o755)
    env = dict(os.environ, FAKE_LOG=str(log)); env.pop("OPENCODE_CONFIG_CONTENT", None)
    monkeypatch.setattr(agents, "find_cli", lambda n: str(tmp_path / n) if n in names else None)
    monkeypatch.setattr(agents, "login_env", lambda: env)
    monkeypatch.setattr(core, "llm_mode", lambda: None)
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    saved = {}
    monkeypatch.setattr(core, "settings", lambda: saved)
    class F:
        settings = saved
        def __call__(self, mode): env["FAKE_MODE"] = mode
        def setenv(self, k, v): env[k] = v
        def calls(self):
            out = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
            log.write_text(""); return out
    return F()


@pytest.mark.parametrize("eid", IDS)
def test_answers(fake, eid):
    fake.settings["work_engine"] = eid
    assert core.work_engine() == eid
    long = "会議の内容 " * 40000              # far past what fits in one argument (128 KB on Linux, 32 KB on Windows)
    got = []
    assert core.llm("SYSTEM ${base_prompt}", long + "END", on_delta=got.append) == REPLY
    assert [g for g in got if g] == [REPLY]
    c, = fake.calls()
    assert sum(len(a.encode()) for a in c["argv"]) < 4000, "the prompt never goes in the arguments"
    seen = c["stdin"] + "".join(c["files"].values())
    assert "SYSTEM" in seen and long + "END" in seen
    assert os.path.realpath(c["cwd"]) == os.path.realpath(os.path.join(core.DATA, ".agent-work"))
    assert not any(os.path.exists(f) for f in c["argv"] if os.path.isabs(f)), "nothing of the meeting is left behind"
    if eid == "gemini": assert "会議" not in c["stdin"] + "".join(c["argv"]), "Gemini CLI opens the files a prompt names like @this"
    if eid in ("gemini", "kimi"): assert "${" not in seen, "these fill in ${...} placeholders of their own"


def test_no_tools(fake):
    got = {}
    for eid in IDS: localagent.complete(eid, "s", "u"); got[eid] = fake.calls()[0]
    policy = next(t for f, t in got["gemini"]["files"].items() if f.endswith(".toml"))
    assert 'toolName = "*"\ndecision = "deny"' in policy and "--admin-policy" in got["gemini"]["argv"]
    a = json.loads(got["opencode"]["env"]["OPENCODE_CONFIG_CONTENT"])["agent"]["clarie"]
    assert a["permission"] == {"*": "deny"} and a["tools"] == {"*": False}
    assert "\ntools: []\n---\n" in next(iter(got["kimi"]["files"].values()))
    assert "--available-tools=" in got["copilot"]["argv"]
    assert got["cursor"]["argv"][got["cursor"]["argv"].index("--mode") + 1] == "ask"


def test_opencode_keeps_the_users_own_config(fake):
    fake.setenv("OPENCODE_CONFIG_CONTENT", json.dumps({"model": "gw/m", "agent": {"mine": {"mode": "primary"}}}))
    localagent.complete("opencode", "s", "u")
    cfg = json.loads(fake.calls()[0]["env"]["OPENCODE_CONFIG_CONTENT"])
    assert cfg["model"] == "gw/m" and set(cfg["agent"]) == {"mine", "clarie"}


@pytest.mark.parametrize("eid", IDS)
def test_signed_out_and_failing(fake, eid):
    fake.settings["work_engine"] = eid; fake("login")
    with pytest.raises(localagent.AgentLogin) as e: core.llm("s", "u")
    assert str(e.value) == "AGENT_SIGNIN_" + eid.upper() and len(fake.calls()) == 1, "no retry when signed out"
    fake("fail")
    with pytest.raises(RuntimeError, match="quota exceeded"): localagent.complete(eid, "s", "u")
    fake("silent")
    with pytest.raises(RuntimeError, match="without an answer"): localagent.complete(eid, "s", "u")


@pytest.mark.parametrize("eid", IDS)
def test_screenshots(fake, eid):
    fake.settings["work_engine"] = eid
    shots = [("Screenshot at 00:01:", b"\xff\xd8one"), ("Screenshot at 00:09:", b"\xff\xd8two")]
    if not localagent.BY_ID[eid]["images"]:
        with pytest.raises(core.VisionUnavailable): core.vision("s", shots, "who?")
        assert not fake.calls(); return
    assert core.vision("s", shots, "who?") == REPLY
    c, = fake.calls()
    assert c["images"] == ["\xff\xd8one", "\xff\xd8two"] and "Image 2: Screenshot at 00:09:" in c["stdin"]


def test_only_when_picked(fake, monkeypatch):
    assert core.work_engine() is None and chat.engine() is None, "installed is not enough"
    monkeypatch.setattr(core, "llm_mode", lambda: "cloud")
    assert core.work_engine() == "clarie" and chat.engine() == "clarie"
    fake.settings.update(work_engine="gemini", chat_engine="kimi")
    assert core.work_engine() == "gemini" and chat.engine() == "kimi"
    es = {e["id"]: e for e in chat.engines()}
    assert list(es)[:2] == ["claude-code", "codex"] and list(es)[-1] == "clarie"
    assert es["gemini"]["available"] and not es["codex"]["available"] and es["kimi"]["login"] == "kimi login"


def test_ask(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(chat, "path", lambda sid: str(tmp_path / "chat.json"))
    fake.settings["chat_engine"] = "gemini"
    answer, eng, acts = chat.ask(None, "What is due?")
    assert (answer, eng, acts) == (REPLY, "gemini", [])
    c, = fake.calls()
    assert "What is due?" in c["files"]["system"] and "can't change anything in Clarie" in c["files"]["system"]
    fake("login")
    with pytest.raises(RuntimeError, match="^AGENT_LOGIN:gemini$"): chat.ask(None, "And now?")
