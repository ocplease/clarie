"""The user's own command-line agents on this computer, run headless with their own account: no Clarie credits. Claude Code and Codex
are run from here; Gemini CLI, Cursor, OpenCode, Kimi Code and GitHub Copilot are described in agentcli.py.

Two kinds of use:
- Ask Clarie (chat.py) runs Claude Code and Codex with Clarie's MCP tools, so they can look into meetings and change to-dos; the
  others answer from the prompt alone.
- Clarie's AI work after a meeting (minutes, subtitle translation, notes, to-do sync, what Clarie learns about the user, reading
  speakers' names from screenshots of the meeting window) runs on one of them as a plain model when the user picks it in Settings,
  or when it is all there is (core.work_engine): core.llm() hands the request to complete(), core.vision() to vision().
  Live subtitles go to liveagent.py instead, which keeps Claude Code and Codex running between lines (a run takes seconds to start).

They are found on the login shell's PATH (agents.find_cli) and run with the login shell's environment (agents.login_env), where
their sign-in often lives."""
import os, json, subprocess, threading, tempfile
import agents, agentcli

# "default": used without being picked when Clarie's own model isn't there, in this order (Ask Clarie: before Clarie's model). The
# others only run when the user picks them, so an installed command never starts receiving meetings by itself.
# "tools": acts in Clarie from Ask Clarie. "images": can be shown screenshots.
LOCAL = [{"id": "claude-code", "name": "Claude Code", "cli": "claude", "login": "claude auth login", "default": True, "tools": True, "images": True},
         {"id": "codex", "name": "Codex", "cli": "codex", "login": "codex login", "default": True, "tools": True, "images": True}]
LOCAL += [{k: a[k] for k in ("id", "name", "cli", "login", "images")} for a in agentcli.AGENTS]
BY_ID = {e["id"]: e for e in LOCAL}
TIMEOUT = 300                # seconds an Ask Clarie answer may take
WORK_TIMEOUT = 900           # seconds one piece of meeting work may take (minutes of a long meeting with a slow model)
LOGIN_HINTS = ("not logged in", "/login", "please run", "invalid api key", "authentication", "unauthorized", "401", "oauth", "log in", "login")


def available(eid):
    e = BY_ID.get(eid)
    return bool(e and agents.find_cli(e["cli"]))


def needs_login(text):
    t = (text or "").lower()
    return any(h in t for h in LOGIN_HINTS)


class AgentLogin(RuntimeError):
    """The agent isn't signed in. The message is a code word the dashboard words in the user's language (errT):
    AGENT_SIGNIN_CLAUDE_CODE, AGENT_SIGNIN_CODEX, AGENT_SIGNIN_GEMINI..."""
    def __init__(self, eid):
        self.engine = eid
        super().__init__("AGENT_SIGNIN_" + eid.upper().replace("-", "_"))


def run(argv, stdin_text, cwd, on_line, timeout=TIMEOUT, env=None, raw=False, tail=400):
    """Run an agent CLI, feed it the prompt on stdin, pass each stdout line to on_line. Returns (exit code, stderr tail).
    env: extra variables for this run. raw: lines as they are, blank ones too (for an agent that answers in plain text)."""
    extra = env
    env = dict(agents.login_env())            # the user's shell environment: agents' sign-in often lives there (API keys, gateways)
    for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONNOUSERSITE", "MP_SESSION"): env.pop(k, None)
    env.update(extra or {})
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         bufsize=1, encoding="utf-8", errors="replace")
    err = []
    threading.Thread(target=lambda: err.extend(p.stderr), daemon=True).start()
    timer = threading.Timer(timeout, p.kill); timer.start()
    try:
        try: p.stdin.write(stdin_text); p.stdin.close()
        except BrokenPipeError: pass
        for line in p.stdout:
            if not raw: line = line.strip()
            if line: on_line(line)
        p.wait()
    finally:
        timer.cancel()
        if p.poll() is None: p.kill()
    return p.returncode, "".join(err)[-tail:].strip()


def dialogue(turns, own="You"):
    """A conversation as one prompt, for agents that take a single message per run (each answer is a fresh, stateless run)."""
    who = {"user": "User", "assistant": own}
    hist = "\n\n".join(f"### {who[t['role']]}\n{t['content']}" for t in turns[:-1])
    return ((f"# Conversation so far\n\n{hist}\n\n" if hist else "") +
            f"# The user's new message\n\n{turns[-1]['content']}\n\nWrite only your reply to this message, in the language it is written in.")


def _workdir():
    """An empty folder of Clarie's own to run in, so no project's instructions (CLAUDE.md, AGENTS.md) or files come along."""
    import core
    d = os.path.join(core.DATA, ".agent-work")
    os.makedirs(d, exist_ok=True)
    return d


def complete(eid, system, user, on_delta=None):
    """Clarie's AI work on one of the user's agents, as a plain model: system prompt and message (or a conversation, as a list
    of {"role", "content"}) in, the reply's text out. No tools, no MCP servers, nothing saved in the agent's history.
    on_delta(piece) streams the reply (Claude Code word by word; Codex in one piece). Raises AgentLogin when it isn't signed in."""
    user = dialogue(user) if isinstance(user, list) else user
    if eid == "claude-code": return _claude(system, user, on_delta)
    if eid == "codex": return _codex(system, user, on_delta)
    if eid in agentcli.BY_ID: return agentcli.complete(eid, system, user, on_delta)
    raise ValueError("unknown agent " + str(eid))


def vision(eid, system, images, text):
    """Ask about screenshots on one of the user's agents: images = [(label, jpeg bytes)], each shown after its label, then text.
    Claude Code gets them as image blocks in a stream-json message, Codex as image files (-i), the others as agentcli.py says. No tools.
    Raises core.VisionUnavailable for an agent that can't be shown images."""
    if eid in BY_ID and not BY_ID[eid]["images"]:
        import core
        raise core.VisionUnavailable(f"{BY_ID[eid]['name']} can't be shown images")
    order = "\n".join(f"Image {i + 1}: {label}" for i, (label, _) in enumerate(images))
    if eid == "claude-code":
        import base64
        content = []
        for label, jpg in images:
            content += [{"type": "text", "text": label},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpg).decode()}}]
        content.append({"type": "text", "text": text})
        msg = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
        return _claude(system, msg, None, stream_json=True)
    if eid == "codex":
        with tempfile.TemporaryDirectory(prefix="clarie-shots-") as d:
            files = []
            for i, (label, jpg) in enumerate(images):
                files.append(os.path.join(d, f"{i + 1:02d}.jpg"))
                with open(files[-1], "wb") as f: f.write(jpg)
            return _codex(system, f"The attached images, in order:\n{order}\n\n{text}", None, files)
    if eid in agentcli.BY_ID:
        return agentcli.complete(eid, system, f"The attached images, in order:\n{order}\n\n{text}", images=[jpg for _, jpg in images])
    raise ValueError("unknown agent " + str(eid))


def _claude(system, user, on_delta, stream_json=False):
    """stream_json: user is one stream-json message line (--input-format stream-json), which can carry images."""
    out = {"text": [], "result": None, "error": None, "started": False}
    def line(l):
        try: e = json.loads(l)
        except ValueError: return
        t = e.get("type")
        if t == "stream_event":
            ev = e.get("event") or {}
            if ev.get("type") == "message_start":
                if out["started"]: out["text"] = []; on_delta and on_delta(None)
                out["started"] = True
            elif ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                piece = ev["delta"].get("text") or ""
                out["text"].append(piece)
                if on_delta: on_delta(piece)
        elif t == "result":
            if e.get("is_error") or e.get("subtype") != "success": out["error"] = str(e.get("result") or e.get("subtype") or "error")
            else: out["result"] = e.get("result")
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f: f.write(system)
    try:
        # no built-in tools, none of the user's MCP servers (--strict-mcp-config with no --mcp-config): a plain model
        argv = [agents.find_cli("claude"), "-p", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
                "--system-prompt-file", f.name, "--tools", "", "--strict-mcp-config"]
        if on_delta: argv.append("--include-partial-messages")
        if stream_json: argv += ["--input-format", "stream-json"]
        code, err = run(argv, user, _workdir(), line, WORK_TIMEOUT)
    finally: os.remove(f.name)
    text = out["result"] if out["result"] is not None else "".join(out["text"])
    if out["error"]:
        if needs_login(out["error"]): raise AgentLogin("claude-code")
        raise RuntimeError("Claude Code: " + out["error"][:300])
    if not text.strip():
        if needs_login(err): raise AgentLogin("claude-code")
        raise RuntimeError(f"Claude Code exited ({code}) without an answer. {err}".strip()[:400])
    return text.strip()


def _codex(system, user, on_delta, images=()):
    """images: image files to attach (-i), shown to the model before the prompt."""
    out = {"text": None, "error": None}
    def line(l):
        try: e = json.loads(l)
        except ValueError: return
        t, item, msg = e.get("type"), e.get("item") or {}, e.get("msg") or {}
        if t == "item.completed" and item.get("type") in ("agent_message", "assistant_message"): out["text"] = item.get("text")
        elif msg.get("type") == "agent_message": out["text"] = msg.get("message")              # older Codex versions
        elif t in ("error", "turn.failed") or msg.get("type") == "error":
            out["error"] = (e.get("error") or {}).get("message") if isinstance(e.get("error"), dict) else (e.get("message") or msg.get("message") or "error")
    wd = _workdir()
    argv = [agents.find_cli("codex"), "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never", "-C", wd]
    for f in images: argv += ["-i", f]
    argv += ["--", "-"]                       # "--": the "-" (prompt on stdin) is not taken as one more image
    code, err = run(argv, system + "\n\n" + user, wd, line, WORK_TIMEOUT)
    if out["text"]:
        if on_delta: on_delta(out["text"])
        return out["text"].strip()
    if needs_login(str(out["error"] or "") + " " + err): raise AgentLogin("codex")
    raise RuntimeError("Codex: " + str(out["error"] or err or f"exited ({code}) without an answer")[:300])
