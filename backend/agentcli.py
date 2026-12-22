"""More of the user's command-line agents as plain models: Gemini CLI, Cursor, OpenCode, Kimi Code, GitHub Copilot CLI.

localagent.py runs Claude Code and Codex itself and hands these here. Each agent is one entry of AGENTS: how it is found and signed
in to, whether it takes images, how one run is put together (build) and how its output is read (parse). To add an agent, add an entry.

What every entry must keep: a meeting's transcript is text from strangers, so the agent runs without tools (no files, no commands, no
web, none of the user's MCP servers), in an empty folder. An agent that can't be started that way doesn't belong here: Qwen Code
(0.30) ignores its tool list in --safe-mode, and without it starts a memory helper that can write files.
The flags were checked against Gemini CLI 0.74, OpenCode 1.19, Kimi Code 2.9 and Copilot CLI 1.0.129 by what they really send to the
model. Cursor's follow Orca's (its installer couldn't be reached then): "ask" mode reads but doesn't change or run anything."""
import json, os, re, tempfile
import agents


class Run:
    """One run: the arguments after the command, what goes to stdin, extra environment variables."""
    def __init__(self, args, stdin="", env=None): self.args, self.stdin, self.env = args, stdin, env or {}


def _file(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f: f.write(text)
    return p


def _plain(text):
    """Text for a file in which the agent fills in ${...} placeholders of its own: what the meeting says must stay as it is."""
    return text.replace("${", "$ {")


GO = "Do what your instructions ask now. Reply with the result only."      # the prompt, when everything else is in a file


def _json_lines(out):
    for l in out.splitlines():
        try: e = json.loads(l)
        except ValueError: continue
        if isinstance(e, dict): yield e


# ------------------------------------------------------------------ Gemini CLI
# One tool stays allowed: with none, Gemini CLI sends an empty tool declaration, which the API may refuse. update_topic only names
# what the agent is doing.
GEMINI_POLICY = """[[rule]]
toolName = "*"
decision = "deny"
priority = 900
[[rule]]
toolName = "update_topic"
decision = "allow"
priority = 999
"""


def _gemini(system, user, images, d):
    # in its prompt Gemini CLI opens the files named like @this, tools or not, and anyone can say or paste that in a meeting:
    # everything goes in the system prompt file, where it is only text
    return Run(["-p", GO, "--output-format", "json", "--skip-trust", "--admin-policy", _file(d, "policy.toml", GEMINI_POLICY),
                "-e", "none", "--allowed-mcp-server-names", "none"], "", {"GEMINI_SYSTEM_MD": _file(d, "system.md", _plain(system + "\n\n" + user))})


def _gemini_out(out, err):
    def obj(t):
        a, b = t.find("{\n"), t.rfind("}")
        try: return json.loads(t[a:b + 1]) if a >= 0 else {}
        except ValueError: return {}
    o = obj(out) if out.strip() else {}
    e = o.get("error") or obj(err[err.rfind('{\n  "session_id"'):] if '{\n  "session_id"' in err else "").get("error")
    return o.get("response") or "", (e.get("message") if isinstance(e, dict) else e) or None


# ------------------------------------------------------------------ Cursor
def _cursor(system, user, images, d):
    return Run(["--print", "--mode", "ask", "--trust", "--output-format", "text"], system + "\n\n" + user)


def _cursor_out(out, err): return re.sub(r"^\s*> Auto routed to [^\r\n]+(?:\r?\n|$)", "", out), None


# ------------------------------------------------------------------ OpenCode
def _opencode(system, user, images, d):
    # an agent of Clarie's own for this run: its prompt replaces OpenCode's, every tool (the user's MCP servers' too) is off
    try: cfg = json.loads(agents.login_env().get("OPENCODE_CONFIG_CONTENT") or "{}")      # the user's own, when they use it, stays
    except ValueError: cfg = {}
    if not isinstance(cfg, dict): cfg = {}
    path = _file(d, "system.md", system).replace("\\", "/")
    cfg.update(share="disabled", autoupdate=False)
    cfg["agent"] = dict(cfg.get("agent") or {}, clarie={"mode": "primary", "prompt": "{file:" + path + "}", "permission": {"*": "deny"}, "tools": {"*": False}})
    args = ["run", "--agent", "clarie", "--format", "json", "--title", "Clarie"]
    for f in images: args += ["-f", f]
    return Run(args, user, {"OPENCODE_CONFIG_CONTENT": json.dumps(cfg)})


def _opencode_out(out, err):
    parts, error = {}, None
    for e in _json_lines(out):
        p = e.get("part") or {}
        if e.get("type") == "step_start": parts = {}                # only the last step's text is the answer
        elif e.get("type") == "text": parts[p.get("id")] = p.get("text") or ""
        elif e.get("type") == "error":
            x = e.get("error") or {}
            error = ((x.get("data") or {}).get("message") or x.get("message") or x.get("name") or "error") if isinstance(x, dict) else str(x)
    return "".join(parts.values()), error


# ------------------------------------------------------------------ Kimi Code
def _kimi(system, user, images, d):
    # Kimi takes its prompt only as an argument, where a long transcript doesn't fit: everything goes in the agent file instead
    profile = _file(d, "clarie.md", "---\nname: clarie\ndescription: Clarie\ntools: []\n---\n" + _plain(system + "\n\n" + user) + "\n")
    return Run(["--agent-file", profile, "--output-format", "stream-json", "-p", GO])


def _kimi_out(out, err):
    text = ""
    for e in _json_lines(out):
        if e.get("role") == "assistant" and not e.get("tool_calls"):
            c = e.get("content")
            text = c if isinstance(c, str) else "".join(x.get("text") or "" for x in c or [] if isinstance(x, dict))
    m = re.findall(r"^error: (?:failed to run prompt: )?(.+)$", err, re.M)
    return text, m[-1] if m else None


# ------------------------------------------------------------------ GitHub Copilot CLI
def _copilot(system, user, images, d):
    args = ["--silent", "--stream", "off", "--no-custom-instructions", "--disable-builtin-mcps", "--no-ask-user", "--no-auto-update",
            "--available-tools="]
    for f in images: args += ["--attachment", f]
    return Run(args, system + "\n\n" + user)


def _text_out(out, err): return out, None


# "login": the command that signs in, run in Terminal. "images": it can be shown screenshots (speakers.py).
AGENTS = [
    {"id": "gemini", "name": "Gemini CLI", "cli": "gemini", "login": "gemini", "images": False, "build": _gemini, "parse": _gemini_out},
    {"id": "cursor", "name": "Cursor", "cli": "cursor-agent", "login": "cursor-agent login", "images": False, "build": _cursor, "parse": _cursor_out},
    {"id": "opencode", "name": "OpenCode", "cli": "opencode", "login": "opencode auth login", "images": True, "build": _opencode, "parse": _opencode_out},
    {"id": "kimi", "name": "Kimi Code", "cli": "kimi", "login": "kimi login", "images": False, "build": _kimi, "parse": _kimi_out},
    {"id": "copilot", "name": "GitHub Copilot", "cli": "copilot", "login": "copilot login", "images": True, "build": _copilot, "parse": _text_out},
]
BY_ID = {a["id"]: a for a in AGENTS}
SIGNED_OUT = re.compile(r"not (?:logged|signed) in|/login|\blog ?in\b|sign in|authenticat|unauthorized|\b401\b|api key|auth method|"
                        r"no (?:model|provider) configured|no credential", re.I)


def signed_out(error, code):
    return code == 41 or bool(SIGNED_OUT.search(error or ""))        # 41: Gemini CLI's exit code for "no sign-in"


def complete(eid, system, user, on_delta=None, images=(), timeout=None):
    """One prompt in, the reply's text out (in one piece: on_delta gets it at the end). images: jpeg bytes.
    Raises localagent.AgentLogin when the agent isn't signed in, RuntimeError when it fails."""
    import localagent
    a = BY_ID[eid]
    exe = agents.find_cli(a["cli"])
    if not exe: raise RuntimeError(f"{a['name']} isn't installed")
    lines = []
    with tempfile.TemporaryDirectory(prefix="clarie-agent-") as d:       # readable by this user only
        files = []
        for i, jpg in enumerate(images):
            files.append(os.path.join(d, f"{i + 1:02d}.jpg"))
            with open(files[-1], "wb") as f: f.write(jpg)
        r = a["build"](system, user, files, d)
        code, err = localagent.run([exe, *r.args], r.stdin, localagent._workdir(), lines.append, timeout or localagent.WORK_TIMEOUT,
                                   env=r.env, raw=True, tail=4000)
    text, error = a["parse"]("".join(lines), err)
    text = re.sub(r"^\s*<think>.*?</think>", "", text or "", flags=re.S).strip()          # some models think out loud first
    if text and code == 0 and not error:
        if on_delta: on_delta(text)
        return text
    why = str(error or err[-400:] or "").strip()
    if signed_out(why, code): raise localagent.AgentLogin(eid)
    raise RuntimeError(f"{a['name']}: {why or f'exited ({code}) without an answer'}"[:400])
