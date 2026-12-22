"""Live subtitle translation on the user's own agent (Settings, "work_engine"), fast enough to keep up with speech.

localagent.complete() starts the agent's command for every request: 3-7 s a line, mostly startup and sign-in checks before the
model is even asked. Here the agent is started once when the meeting starts and kept running, one request after another:
- Claude Code: one long `claude -p --input-format stream-json --output-format stream-json` session per worker; each line is
  one more user message, the reply streams back word by word. Its fast model, low effort, no tools, no MCP servers, no hooks.
- Codex: `codex app-server` (JSON-RPC on stdin/stdout) with one unsaved thread per worker; each line is one more turn. Codex's
  own extras (plugins, apps, browser, MCP servers, shell) are switched off: with them every request carried ~16k tokens.
- The other agents (agentcli.py) have no mode that stays running: their lines go to the fallback model, or, when there is
  none, one run of the command per line.
Workers warm up (start, sign-in check, one tiny request) as soon as the meeting starts, so the first line doesn't pay for it.
A session's conversation grows by a few hundred tokens a line (cached, so 80 lines measured no slower), and the agent would
compact or refuse it at its context limit, so after MAX_TURNS lines a worker is replaced by a fresh one, warmed up first.

When the agent can't keep up (not signed in, doesn't start, FIRST_TIMEOUT without a word, FAILS_TO_PAUSE failures in a row) the
request raises Fallback and core.llm() sends it to the model Clarie would use without the agent, when there is one; on_notice
tells the dashboard, without naming the agent. After PAUSE seconds the agent is tried again. Without a fallback model the
agent is given longer (PATIENT).
Measured on 20 meeting lines (zh/en/ja), see the PR: Claude Code 3.9 s to the first word before, about 0.6 s now."""
import json, os, queue, re, subprocess, tempfile, threading, time
from concurrent.futures import Future
import agents, localagent

POOL = 2                # workers per agent: sentences.Translator runs 2 requests at once
MAX_TURNS = int(os.environ.get("MP_LIVE_AGENT_TURNS") or 100)   # lines one session translates before a fresh one takes over (~30k tokens)
FIRST_TIMEOUT = 6.0     # seconds to the first word before the line goes to the fallback model (when there is one)
TOTAL_TIMEOUT = 20.0    # seconds for a whole reply (a line is 1-4 short sentences)
WAIT_WORKER = 3.0       # seconds a line waits for a free, warm worker before it goes to the fallback model
PATIENT = (60.0, 30.0, 120.0)   # without a fallback model: seconds to wait for a worker, for the first word, for the whole reply
FAILS_TO_PAUSE = 3      # failures in a row before the agent is left alone for PAUSE seconds
PAUSE = 180.0
WARM_TEXT = "Reply with: OK"
# a warm-up failure that another model may not have: a rate limit, a model at capacity, a model the plan doesn't offer
REFUSED = re.compile(r"\b429\b|too many requests|rate.?limit|capacity|not supported|not available|model_not_found|unknown model|"
                     r"invalid model|does not exist|not have access", re.I)

# Each agent's quickest model for this, overridable with MP_LIVE_AGENT_MODEL
# ("default": the agent's own setting). "haiku" is Claude Code's own alias for its fast
# model. Codex: None = whatever the user's Codex is set to (its fast models change names often), at its lowest effort.
FAST = {"claude-code": "haiku", "codex": None}


class Fallback(RuntimeError):
    """The agent can't do this line now; core.llm() sends it to the fallback model."""


on_notice = None        # f(code): "AGENT_FALLBACK" / "AGENT_DOWN" (no fallback model) / "" (the agent is back); set by live.py
_lock = threading.Lock()
_pools = {}             # agent id -> _Pool
_shown = [""]           # the notice last sent: each is sent once, not for every line
_current = [None]       # the agent the last line went to (switch)
_running = {}           # (agent, system, request) -> Future: runs of an agent that starts once per line (_once)


_nlock = threading.Lock()


def _notice(code):
    with _nlock:
        if code == _shown[0]: return
        _shown[0] = code
    if on_notice:
        try: on_notice(code)
        except Exception: pass


def _env():
    env = dict(agents.login_env())
    for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONNOUSERSITE", "MP_SESSION"): env.pop(k, None)
    return env


def _model(eid):
    m = os.environ.get("MP_LIVE_AGENT_MODEL") or FAST.get(eid)
    return None if m == "default" else m


class _Proc:
    """A running agent command: lines in on stdin, JSON lines out on stdout (read on a thread into self.q)."""
    def __init__(self, argv, cwd):
        self.p = subprocess.Popen(argv, cwd=cwd, env=_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, bufsize=1, encoding="utf-8", errors="replace")
        self.q, self.err = queue.Queue(), []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: [self.err.append(l) for l in self.p.stderr if len(self.err) < 200], daemon=True).start()

    def _read(self):
        for l in self.p.stdout:
            try: e = json.loads(l)
            except ValueError: continue
            if isinstance(e, dict): self.q.put(e)
        self.q.put(None)                     # the command ended

    def send(self, obj):
        self.p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n"); self.p.stdin.flush()

    def next(self, deadline):
        """The next event, or TimeoutError at the deadline, or EOFError when the command has ended."""
        try: e = self.q.get(timeout=max(0.01, deadline - time.time()))
        except queue.Empty: raise TimeoutError
        if e is None: raise EOFError("".join(self.err)[-400:].strip())
        return e

    def alive(self): return self.p.poll() is None

    def close(self):
        try: self.p.stdin.close()
        except Exception: pass
        try: self.p.kill()
        except Exception: pass


class _Claude:
    """One Claude Code session: each ask() is one more user message in it."""
    eid = "claude-code"

    def __init__(self, system, model):
        self.turns, self.f = 0, tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        self.f.write(system); self.f.close()
        argv = [agents.find_cli("claude"), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--no-session-persistence", "--system-prompt-file", self.f.name,
                # a plain model: no built-in tools, none of the user's MCP servers or hooks (which would run on every line)
                "--tools", "", "--strict-mcp-config", "--settings", '{"disableAllHooks": true}', "--effort", "low"]
        if model: argv += ["--model", model]
        self.proc = _Proc(argv, localagent._workdir())

    def others(self, model):
        """Models to try when this one doesn't answer: the user's own setting (a gateway may not offer the fast model)."""
        return [None] if model else []

    def ask(self, user, on_delta, first_timeout, total_timeout):
        self.turns += 1
        self.proc.send({"type": "user", "message": {"role": "user", "content": user}})
        t0 = time.time(); out, got_first = [], False
        while True:
            e = self.proc.next(t0 + (total_timeout if got_first else first_timeout))
            t = e.get("type")
            if t == "stream_event":
                ev = e.get("event") or {}
                if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                    piece = ev["delta"].get("text") or ""
                    if piece:
                        got_first = True; out.append(piece)
                        if on_delta: on_delta(piece)
            elif t == "result":
                if e.get("is_error") or e.get("subtype") != "success":
                    why = str(e.get("result") or e.get("subtype") or "error")
                    if localagent.needs_login(why): raise localagent.AgentLogin(self.eid)
                    raise RuntimeError("Claude Code: " + why[:300])
                return (e.get("result") if e.get("result") is not None else "".join(out)).strip()

    def worn(self): return self.turns >= MAX_TURNS

    def close(self):
        self.proc.close()
        try: os.remove(self.f.name)
        except OSError: pass


class _Codex:
    """One `codex app-server` with one unsaved thread: each ask() is one more turn in it. A fresh thread per request would keep
    the conversation empty, but then nothing is cached and every line pays ~3.5 s for Codex's ~10k-token preamble; on the same
    thread the preamble is cached and a line takes ~1 s."""
    eid = "codex"
    # Codex's extras, off: every one adds tools (and their descriptions to every request) or runs something per turn.
    # Names Codex doesn't know are ignored (-c features.x=false; --disable x would refuse to start).
    OFF = ("apps", "browser_use", "browser_use_external", "computer_use", "code_mode_host", "goals", "hooks", "image_generation",
           "in_app_browser", "multi_agent", "plugins", "remote_plugin", "shell_tool", "unified_exec", "skill_search",
           "skill_mcp_dependency_install", "tool_suggest", "view_image", "workspace_dependencies", "shell_snapshot", "memories",
           "apply_patch_freeform", "web_search_request")

    def __init__(self, system, model):
        self.turns, self.n = 0, 0
        argv = [agents.find_cli("codex"), "app-server"]
        for f in self.OFF: argv += ["-c", f"features.{f}=false"]
        argv += ["-c", "mcp_servers={}", "-c", "project_doc_max_bytes=0", "-c", "include_apply_patch_tool=false",
                 "-c", "tools.web_search=false", "-c", "skills.enabled=false", "-c", 'model_reasoning_effort="low"']
        self.proc = _Proc(argv, localagent._workdir())
        self.call("initialize", {"clientInfo": {"name": "clarie", "version": "1"}}, 20)
        self.proc.send({"method": "initialized"})
        acct = self.call("account/read", {}, 20)
        if acct.get("requiresOpenaiAuth") and not acct.get("account"): raise localagent.AgentLogin(self.eid)
        p = {"cwd": localagent._workdir(), "approvalPolicy": "never", "sandbox": "read-only", "baseInstructions": system,
             "ephemeral": True}
        if model: p["model"] = model
        self.thread = self.call("thread/start", p, 20)["thread"]["id"]

    def others(self, model):
        """Models to try when this one doesn't answer (a ChatGPT plan may refuse the model the user's Codex is set to): the ones
        Codex itself describes as fast, in its order."""
        try: ms = self.call("model/list", {"includeHidden": True}, 10).get("data") or []
        except Exception: return []
        return [m["id"] for m in ms if "fast" in (m.get("description") or "").lower() and not m.get("hidden") and m.get("id") != model]

    def call(self, method, params, timeout):
        self.n += 1; i = self.n
        self.proc.send({"id": i, "method": method, "params": params})
        end = time.time() + timeout
        while True:
            e = self.proc.next(end)
            if e.get("id") == i and "method" not in e:
                if "error" in e:
                    why = str((e["error"] or {}).get("message") or e["error"])
                    if localagent.needs_login(why): raise localagent.AgentLogin(self.eid)
                    raise RuntimeError("Codex: " + why[:300])
                return e.get("result") or {}

    def ask(self, user, on_delta, first_timeout, total_timeout):
        self.turns += 1
        self.n += 1; i = self.n
        self.proc.send({"id": i, "method": "turn/start", "params": {"threadId": self.thread, "effort": "low",
                                                                   "input": [{"type": "text", "text": user}]}})
        t0 = time.time(); out, final, got_first, error = [], None, False, None
        while True:
            e = self.proc.next(t0 + (total_timeout if got_first else first_timeout))
            m, prm = e.get("method"), e.get("params") or {}
            if e.get("id") == i and "error" in e: error = str((e["error"] or {}).get("message") or e["error"]); break
            if m == "item/agentMessage/delta":
                piece = prm.get("delta") or ""
                if piece:
                    got_first = True; out.append(piece)
                    if on_delta: on_delta(piece)
            elif m == "item/completed" and (prm.get("item") or {}).get("type") == "agentMessage":
                final = (prm.get("item") or {}).get("text")
            elif m == "error" and not prm.get("willRetry"):
                error = str((prm.get("error") or {}).get("message") or "error")
            elif m == "turn/completed": break
        if error and not (final or out):
            if localagent.needs_login(error): raise localagent.AgentLogin(self.eid)
            raise RuntimeError("Codex: " + error[:300])
        return (final if final is not None else "".join(out)).strip()

    def worn(self): return self.turns >= MAX_TURNS

    def close(self): self.proc.close()


KINDS = {"claude-code": _Claude, "codex": _Codex}


class _Pool:
    """POOL warm workers of one agent for one system prompt. A worker serves one request at a time. A worn worker (MAX_TURNS)
    keeps serving until a fresh one has warmed up to take its place."""
    def __init__(self, eid, system):
        self.eid, self.system = eid, system
        self.idle, self.cond = [], threading.Condition()
        self.starting, self.busy, self.fresh_busy, self.closed = 0, 0, 0, False
        self.fails, self.paused_until, self.paused, self.login = 0, 0.0, False, False      # changed under self.cond
        self.last_error, self.model = None, _model(eid)

    def fill(self):
        """Start workers until POOL fresh ones are running or starting (each warms up on its own thread)."""
        with self.cond:
            need = POOL - sum(not w.worn() for w in self.idle) - self.fresh_busy - self.starting
            if self.closed or self.login or need <= 0: return
            self.starting += need
        for _ in range(need): threading.Thread(target=self._start, daemon=True).start()

    def _start(self):
        w, ok = None, False
        try: w, ok = self._warm(), True
        except localagent.AgentLogin:
            with self.cond: self.login = True; self.last_error = "login"
        except Exception as e:
            self.last_error = str(e)[:300]
            import core; core.log("live agent: start failed:", self.eid, self.last_error)
        old = None
        with self.cond:
            self.starting -= 1
            if ok and not self.closed:
                self.idle.append(w); w = None
                old = next((x for x in self.idle if x.worn()), None)       # the worn one this one replaces
                if old: self.idle.remove(old)
            self.cond.notify_all()
        for x in (w, old):
            if x: x.close()

    def _warm(self):
        """A started worker that has answered one tiny request: start-up, sign-in and the first connection are done before the
        meeting needs it. A model that doesn't answer is swapped for the next of the agent's others(); the one that works is
        kept for the rest of the meeting."""
        tried, todo, err = set(), [self.model], None
        while todo:
            m = todo.pop(0)
            if m in tried: continue
            tried.add(m); w = None
            try:
                w = KINDS[self.eid](self.system, m)
                w.ask(WARM_TEXT, None, 60, 60)
                if m != self.model: import core; core.log("live agent:", self.eid, "uses model", m or "(default)", "instead")
                w.turns, self.model = 0, m
                return w
            except localagent.AgentLogin:
                if w: w.close()
                raise
            except Exception as e:
                err = e
                import core; core.log("live agent:", self.eid, "model", m or "(default)", "didn't answer:", str(e)[:200])
                if w:
                    if len(tried) == 1 and REFUSED.search(str(e)):
                        try: todo += w.others(m)
                        except Exception: pass
                    w.close()
        raise err

    def take(self, timeout):
        end = time.time() + timeout
        with self.cond:
            while True:
                for w in sorted(self.idle, key=lambda x: x.worn()):     # fresh ones first
                    self.idle.remove(w)
                    if w.proc.alive():
                        w.was_fresh = not w.worn()
                        self.busy += 1; self.fresh_busy += w.was_fresh
                        return w
                    w.close()
                if self.login or self.closed: return None
                if not self.starting: threading.Thread(target=self.fill, daemon=True).start()
                left = end - time.time()
                if left <= 0: return None
                self.cond.wait(min(left, 0.5))

    def give(self, w, ok):
        with self.cond:
            self.busy -= 1; self.fresh_busy -= w.was_fresh
            fresh = sum(not x.worn() for x in self.idle) + self.fresh_busy
            # a worn one is closed once fresh ones are there to take its place (it was busy when its replacement came)
            if ok and w.proc.alive() and not self.closed and not (w.worn() and fresh >= POOL): self.idle.append(w); w = None
            self.cond.notify_all()
        if w: w.close()
        self.fill()

    def close(self):
        with self.cond:
            self.closed = True; ws, self.idle = self.idle, []
        for w in ws: w.close()


def supported(eid):
    """Agents that stay running between lines; the others run once per line."""
    return eid in KINDS


def _pool(eid, system):
    with _lock:
        p = _pools.get(eid)
        if p and p.system != system: p.close(); p = None        # another meeting language or glossary: fresh sessions
        if not p: p = _pools[eid] = _Pool(eid, system)
    return p


def warm(eid, system):
    """Start the agent's workers now (meeting start), so the first line doesn't wait for them."""
    if supported(eid) and localagent.available(eid): _pool(eid, system).fill()


def ready(eid):
    p = _pools.get(eid)
    return bool(p and p.idle)


def translate(eid, system, user, on_delta=None, patient=False):
    """One live translation request on the user's agent. patient: there is no fallback model, so wait longer for the agent
    (PATIENT limits) instead of giving up after FIRST_TIMEOUT. Raises Fallback when the line should go to the fallback model,
    AgentLogin when the agent isn't signed in."""
    switch(eid)
    if not supported(eid):
        # an agent that starts once per line takes 4-13 s: only when there is nothing else
        if not patient: raise Fallback("starts once per line")
        try: return _once(eid, system, user, on_delta)
        except localagent.AgentLogin: raise
        except Exception as e: raise Fallback(str(e)[:300]) from e
    p = _pool(eid, system)
    with p.cond:
        if p.login: raise localagent.AgentLogin(eid)
        if time.time() < p.paused_until and not patient: raise Fallback("paused")
    w = p.take(PATIENT[0] if patient else WAIT_WORKER)
    if w is None:
        with p.cond:
            if p.login: raise localagent.AgentLogin(eid)
            # all workers busy (a second request for a slow line, see sentences.Translator._hedged): not the agent's fault
            if p.busy: raise Fallback("all workers busy")
        _failed(p, "no worker ready" + (f": {p.last_error}" if p.last_error else ""), patient)
    ok = False
    try:
        text = w.ask(user, on_delta, *(PATIENT[1:] if patient else (FIRST_TIMEOUT, TOTAL_TIMEOUT)))
        if not text: raise RuntimeError("empty reply")
        ok = True
    except localagent.AgentLogin:
        with p.cond: p.login = True
        raise
    except TimeoutError:
        _failed(p, "no reply in time", patient)
    except (EOFError, RuntimeError, OSError) as e:
        _failed(p, f"{type(e).__name__}: {e}", patient)
    finally:
        p.give(w, ok)
    with p.cond:
        back, p.fails, p.paused = p.paused, 0, False
    if back: _notice("")            # it was set aside and works again
    return text


def _failed(p, why, patient):
    import core
    with p.cond:
        p.fails += 1; n = p.fails
        pause = n >= FAILS_TO_PAUSE
        if pause: p.paused_until, p.paused, p.fails = time.time() + PAUSE, True, 0       # counted again from 0 after the pause
    core.log("live agent:", p.eid, why[:300], f"({n} in a row)" + (f", set aside for {PAUSE:.0f}s" if pause else ""))
    if pause: _notice("AGENT_DOWN" if patient else "AGENT_FALLBACK")
    raise Fallback(why)


def _once(eid, system, user, on_delta):
    """One run of the agent's command for a line, a few at a time like any model (core.LLM_SLOTS). The same request asked again
    while it runs (sentences.Translator sends a second one when the first takes over 3 s, and a run takes 4-13 s) waits for
    that run instead of starting the command twice."""
    import core
    key = (eid, system, user)
    with _lock:
        f = _running.get(key); mine = f is None
        if mine: f = _running[key] = Future()
    if not mine: return f.result()
    try:
        with core.LLM_SLOTS: text = localagent.complete(eid, system, user, on_delta)
        f.set_result(text)
        return text
    except BaseException as e:
        f.set_exception(e); raise
    finally:
        with _lock: _running.pop(key, None)


def switch(eid):
    """The agent doing live translation is now eid (None: no agent, Clarie's model / your own endpoint). Changed in Settings
    during the meeting: the old agent's workers are closed and its note on the meeting page is taken down."""
    with _lock:
        if _current[0] == eid and all(k == eid for k in _pools): return       # warm() opens pools without setting _current
        prev, _current[0] = _current[0], eid
        ps = [_pools.pop(k) for k in list(_pools) if k != eid]
    for p in ps: p.close()
    if prev is not None: _notice("")


def close():
    with _lock:
        ps = list(_pools.values()); _pools.clear(); _current[0] = None
    for p in ps: p.close()
