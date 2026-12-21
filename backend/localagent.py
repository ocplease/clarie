"""The user's own command-line agents on this computer (Claude Code, Codex), run headless with their own account: no Clarie credits.

Two kinds of use:
- Ask Clarie (chat.py) runs them with Clarie's MCP tools, so they can look into meetings and change to-dos.
- Clarie's AI work after a meeting (minutes, subtitle translation, notes, to-do sync, what Clarie learns about the user, reading
  speakers' names from screenshots of the meeting window) runs on one of them as a plain model when the user picks it in Settings,
  or when it is all there is (core.work_engine): core.llm() hands the request to complete(), core.vision() to vision().
  Live subtitles never come here; a run takes seconds to start.

They are found on the login shell's PATH (agents.find_cli) and run with the login shell's environment (agents.login_env), where
their sign-in often lives."""
import os, json, subprocess, threading, tempfile
import agents

# In order of preference; "clarie" (Clarie's own model, core.llm_mode()) is offered after them.
LOCAL = [{"id": "claude-code", "name": "Claude Code", "cli": "claude", "login": "claude auth login"},
         {"id": "codex", "name": "Codex", "cli": "codex", "login": "codex login"}]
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
    AGENT_SIGNIN_CLAUDE_CODE / AGENT_SIGNIN_CODEX."""
    def __init__(self, eid):
        self.engine = eid
        super().__init__("AGENT_SIGNIN_" + eid.upper().replace("-", "_"))


def run(argv, stdin_text, cwd, on_line, timeout=TIMEOUT):
    """Run an agent CLI, feed it the prompt on stdin, pass each stdout line to on_line. Returns (exit code, stderr tail)."""
    env = dict(agents.login_env())            # the user's shell environment: agents' sign-in often lives there (API keys, gateways)
    for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONNOUSERSITE", "MP_SESSION"): env.pop(k, None)
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         bufsize=1, encoding="utf-8", errors="replace")
    err = []
    threading.Thread(target=lambda: err.extend(p.stderr), daemon=True).start()
    timer = threading.Timer(timeout, p.kill); timer.start()
    try:
        try: p.stdin.write(stdin_text); p.stdin.close()
        except BrokenPipeError: pass
        for line in p.stdout:
            line = line.strip()
            if line: on_line(line)
        p.wait()
    finally:
        timer.cancel()
        if p.poll() is None: p.kill()
    return p.returncode, "".join(err)[-400:].strip()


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
    raise ValueError("unknown agent " + str(eid))


def vision(eid, system, images, text):
    """Ask about screenshots on one of the user's agents: images = [(label, jpeg bytes)], each shown after its label, then text.
    Claude Code gets them as image blocks in a stream-json message, Codex as image files (-i). No tools, nothing saved."""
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
            order = "\n".join(f"Image {i + 1}: {label}" for i, (label, _) in enumerate(images))
            return _codex(system, f"The attached images, in order:\n{order}\n\n{text}", None, files)
    raise ValueError("unknown agent " + str(eid))


# ------------------------------------------------------------------ one runner and one parser per CLI
# Used both for Clarie's AI work (complete / vision above: a plain model, no tools) and by Ask Clarie (chat.py: with Clarie's
# MCP tools, passed in `extra`), so the two never drift apart in how they read the CLI's output or report a missing sign-in.

# Words in an agent's error that mean it refused Clarie's MCP server on its command line (an older version that lacks the flag
# or the setting, or an organization's settings that forbid it).
MCP_REFUSED = ("mcp", "unknown option", "unexpected argument", "unrecognized", "configuration")


def refused_mcp(text):
    t = (text or "").lower()
    return any(w in t for w in MCP_REFUSED)


def run_claude(system, prompt, cwd, on_delta=None, extra=(), stream_json=False, on_event=None, timeout=WORK_TIMEOUT):
    """`claude -p` headless with streamed JSON output, built-in tools off. extra: more arguments (Clarie's MCP server for Ask
    Clarie; without it, --strict-mcp-config keeps the user's own servers out). on_delta(piece) gets the text as it streams,
    on_delta(None) when a new turn starts (after a tool call: only the latest turn is the answer). on_event(e) sees every
    JSON event (Ask Clarie follows Clarie's tool calls with it). stream_json: prompt is one stream-json message line (images).
    Returns {"text", "error", "stderr", "code"}."""
    out = {"text": [], "result": None, "error": None, "started": False}
    def line(l):
        try: e = json.loads(l)
        except ValueError: return
        if on_event: on_event(e)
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
        argv = [agents.find_cli("claude"), "-p", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
                "--system-prompt-file", f.name, "--tools", ""] + (list(extra) or ["--strict-mcp-config"])
        if on_delta: argv.append("--include-partial-messages")
        if stream_json: argv += ["--input-format", "stream-json"]
        code, err = run(argv, prompt, cwd, line, timeout)
    finally: os.remove(f.name)
    text = out["result"] if out["result"] is not None else "".join(out["text"])
    return {"text": text or "", "error": out["error"], "stderr": err, "code": code}


def run_codex(prompt, cwd, extra=(), images=(), on_message=None, on_event=None, timeout=WORK_TIMEOUT):
    """`codex exec --json` in a read-only sandbox. extra: more arguments (-c overrides for Clarie's MCP server); images: files
    shown to the model (-i). on_message(text) gets each whole message (Codex doesn't stream words); on_event(e) every event.
    Returns {"text", "error", "stderr", "code"}."""
    out = {"text": None, "error": None}
    def line(l):
        try: e = json.loads(l)
        except ValueError: return
        if on_event: on_event(e)
        t, item, msg = e.get("type"), e.get("item") or {}, e.get("msg") or {}
        text = None
        if t == "item.completed" and item.get("type") in ("agent_message", "assistant_message"): text = item.get("text")
        elif msg.get("type") == "agent_message": text = msg.get("message")              # older Codex versions
        elif t in ("error", "turn.failed") or msg.get("type") == "error":
            out["error"] = (e.get("error") or {}).get("message") if isinstance(e.get("error"), dict) else (e.get("message") or msg.get("message") or "error")
        if text:
            out["text"] = text
            if on_message: on_message(text)
    argv = [agents.find_cli("codex"), "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never", "-C", cwd]
    argv += list(extra)
    for f in images: argv += ["-i", f]
    argv += ["--", "-"]                       # "--": the "-" (prompt on stdin) is not taken as one more image
    code, err = run(argv, prompt, cwd, line, timeout)
    return {"text": out["text"] or "", "error": out["error"], "stderr": err, "code": code}


def claude_answer(r, refusable=False):
    """The answer in a run_claude result. Raises AgentLogin when Claude Code isn't signed in. refusable: None (instead of an
    error) when it refused Clarie's MCP server and gave nothing, so the caller can try again without it."""
    text = r["text"]
    if r["error"]:
        if needs_login(r["error"]): raise AgentLogin("claude-code")
        if refusable and not text.strip() and refused_mcp(r["error"]): return None
        raise RuntimeError("Claude Code: " + r["error"][:300])
    if not text.strip():
        if needs_login(r["stderr"]): raise AgentLogin("claude-code")
        if refusable and refused_mcp(r["stderr"]): return None
        raise RuntimeError(f"Claude Code exited ({r['code']}) without an answer. {r['stderr']}".strip()[:400])
    return text.strip()


def codex_answer(r, refusable=False):
    """The answer in a run_codex result (see claude_answer)."""
    if r["text"].strip(): return r["text"].strip()
    why = str(r["error"] or "") + " " + r["stderr"]
    if needs_login(why): raise AgentLogin("codex")
    if refusable and refused_mcp(why): return None
    raise RuntimeError("Codex: " + str(r["error"] or r["stderr"] or f"exited ({r['code']}) without an answer")[:300])


def _claude(system, user, on_delta, stream_json=False):
    return claude_answer(run_claude(system, user, _workdir(), on_delta, stream_json=stream_json))


def _codex(system, user, on_delta, images=()):
    text = codex_answer(run_codex(system + "\n\n" + user, _workdir(), images=images))
    if on_delta: on_delta(text)
    return text
