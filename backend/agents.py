"""Connect AI agents (Claude Code, Codex, Cursor, Claude Desktop...) to Clarie over MCP.

Each agent starts Clarie's MCP server (mcp_server.py) itself, over stdio, through a small launcher script that Clarie
rewrites every time it starts (LAUNCHER), so agents' configs keep working across app updates and hot patches.
This module adds or removes Clarie in each agent's own config, tells the Connect page which agents are connected,
and keeps the access level (settings.json "agent_access": rw / ro / off) and the log of what agents changed."""
import os, sys, json, re, shlex, shutil, subprocess, datetime, tomllib
import core

NAME = "clarie"                                    # the server's name in every agent's config
HOME = os.path.expanduser("~")
# Windows: a Python file run by the app's python.exe (agents built on Node can't start a .cmd without a shell)
LAUNCHER = os.path.join(HOME, ".clarie", "clarie-mcp.py" if core.IS_WIN else "clarie-mcp")
ACTIVITY = os.path.join(core.DATA, ".agents.json")
HERE = os.path.dirname(os.path.abspath(__file__))
ACCESS = ("rw", "ro", "off")                       # read & write / read only / off
LOG_MAX = 100


def _p(*a): return os.path.join(HOME, *a)


def _codex_home(): return os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex")


APPDATA, LOCAL = os.environ.get("APPDATA") or _p("AppData", "Roaming"), os.environ.get("LOCALAPPDATA") or _p("AppData", "Local")


# kind: "claude-cli" = `claude mcp add` (Claude Code keeps its config in ~/.claude.json, which it rewrites constantly),
# "toml" = Codex's config.toml, "json" = an mcpServers map in a JSON file, "manual" = we only show the snippet.
CLIENTS = [
    {"id": "claude-code", "name": "Claude Code", "kind": "claude-cli", "file": _p(".claude.json"), "detect": [_p(".claude")]},
    {"id": "codex", "name": "Codex", "kind": "toml", "file": os.path.join(_codex_home(), "config.toml"), "detect": [_codex_home()], "cli": "codex"},
    {"id": "claude-desktop", "name": "Claude Desktop", "kind": "json", "restart": True,
     "file": os.path.join(APPDATA, "Claude", "claude_desktop_config.json") if core.IS_WIN else
     _p("Library", "Application Support", "Claude", "claude_desktop_config.json"),
     "detect": [os.path.join(APPDATA, "Claude"), os.path.join(LOCAL, "AnthropicClaude")] if core.IS_WIN else
     ["/Applications/Claude.app", _p("Applications", "Claude.app"), _p("Library", "Application Support", "Claude")]},
    {"id": "cursor", "name": "Cursor", "kind": "json", "file": _p(".cursor", "mcp.json"),
     "detect": ["/Applications/Cursor.app", _p("Applications", "Cursor.app"), os.path.join(LOCAL, "Programs", "cursor"), _p(".cursor")]},
    {"id": "gemini", "name": "Gemini CLI", "kind": "json", "file": _p(".gemini", "settings.json"), "detect": [_p(".gemini")], "cli": "gemini"},
    {"id": "windsurf", "name": "Windsurf", "kind": "json", "restart": True, "file": _p(".codeium", "windsurf", "mcp_config.json"),
     "detect": ["/Applications/Windsurf.app", _p("Applications", "Windsurf.app"), os.path.join(LOCAL, "Programs", "Windsurf"), _p(".codeium", "windsurf")]},
    # Kimi Code CLI reads ~/.kimi/mcp.json (newer builds: ~/.kimi-code/mcp.json); we write whichever exist
    {"id": "kimi", "name": "Kimi", "kind": "json", "file": [_p(".kimi", "mcp.json"), _p(".kimi-code", "mcp.json")],
     "detect": [_p(".kimi"), _p(".kimi-code")], "cli": "kimi"},
    # Tencent WorkBuddy: user-level ~/.workbuddy/mcp.json; a new server must then be trusted in WorkBuddy (插件 → MCP 服务器)
    {"id": "workbuddy", "name": "WorkBuddy", "kind": "json", "file": _p(".workbuddy", "mcp.json"), "after": True,
     "detect": ["/Applications/WorkBuddy.app", _p("Applications", "WorkBuddy.app"), os.path.join(LOCAL, "Programs", "WorkBuddy"), _p(".workbuddy")]},
    # these take a local (stdio) server in their own settings screens, not in a file we can write
    {"id": "doubao", "name": "豆包", "kind": "manual", "steps": True, "apps": ("doubao", "豆包")},
    {"id": "deepseek", "name": "DeepSeek", "kind": "manual", "steps": True, "apps": ("deepseek",)},
    {"id": "other", "name": "Other MCP clients", "kind": "manual"},
]
BY_ID = {c["id"]: c for c in CLIENTS}


# ------------------------------------------------------------------ access level
def access():
    v = core.settings().get("agent_access")
    return v if v in ACCESS else "rw"


def set_access(v):
    if v not in ACCESS: raise ValueError("bad access level")
    core.save_settings(agent_access=v)
    return v


# ------------------------------------------------------------------ launcher
def write_launcher():
    """(Re)write ~/.clarie/clarie-mcp so it runs this Python and this backend (bundle, hot patch or repo)."""
    env = {"MP_DATA": core.DATA, "MP_PORT": os.environ.get("MP_PORT", "8765")}
    if os.environ.get("MP_ARCHIVE"): env["MP_ARCHIVE"] = core.ARCHIVE
    if core.IS_WIN: body = "\n".join([      # run with python -I (no user site, no PYTHONPATH), see entry()
        "# Clarie MCP server: lets AI agents (Claude Code, Codex, Cursor...) read and update your Clarie meetings and to-dos.",
        "# Clarie rewrites this file each time it starts so it points at the installed version. Manage access in Clarie > Connect.",
        "import os, sys, runpy",
        "sys.dont_write_bytecode = True    # -I ignores PYTHONDONTWRITEBYTECODE; a __pycache__ in a hot patch gets it refused",
        f"os.environ.update({env!r}, PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')",
        f"sys.path.insert(0, {HERE!r})",
        f"sys.argv[0] = {os.path.join(HERE, 'mcp_server.py')!r}",
        "runpy.run_path(sys.argv[0], run_name='__main__')", ""])
    else: body = "\n".join([
        "#!/bin/sh",
        "# Clarie MCP server: lets AI agents (Claude Code, Codex, Cursor...) read and update your Clarie meetings and to-dos.",
        "# Clarie rewrites this file each time it starts so it points at the installed version. Manage access in Clarie > Connect.",
        "unset PYTHONPATH PYTHONHOME PYTHONPYCACHEPREFIX",
        "export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 " + " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()),
        f"exec {shlex.quote(sys.executable)} {shlex.quote(os.path.join(HERE, 'mcp_server.py'))} \"$@\"", ""])
    try:
        if open(LAUNCHER, encoding="utf-8").read() == body: return LAUNCHER
    except OSError: pass
    os.makedirs(os.path.dirname(LAUNCHER), exist_ok=True)
    tmp = LAUNCHER + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(body)
    os.chmod(tmp, 0o755); os.replace(tmp, LAUNCHER)
    return LAUNCHER


def entry(cid):
    if core.IS_WIN: return {"command": sys.executable, "args": ["-I", LAUNCHER, "--client", cid]}
    return {"command": LAUNCHER, "args": ["--client", cid]}


def _argv(cid):
    e = entry(cid); return [e["command"]] + e["args"]


def _cmdline(argv): return subprocess.list2cmdline(argv) if core.IS_WIN else " ".join(shlex.quote(a) for a in argv)


# ------------------------------------------------------------------ finding command-line tools from a GUI app (minimal PATH)
_login_path = None


def login_path():
    """PATH of the user's login shell (Homebrew, npm, ~/.local/bin...), which an app opened from Finder doesn't get."""
    global _login_path
    if _login_path is None and core.IS_WIN:      # apps get the user's PATH from Explorer; add where npm / installers put CLIs
        extra = [os.path.join(APPDATA, "npm"), _p(".local", "bin"), _p(".bun", "bin"), os.path.join(LOCAL, "Programs", "claude")]
        _login_path = os.pathsep.join(dict.fromkeys(p for p in os.environ.get("PATH", "").split(os.pathsep) + extra if p))
    if _login_path is None:
        extra = [_p(".local", "bin"), _p(".claude", "local"), _p(".npm-global", "bin"), _p(".bun", "bin"), _p(".volta", "bin"),
                 "/opt/homebrew/bin", "/usr/local/bin"]
        got = ""
        try:
            shell = os.environ.get("SHELL") or "/bin/zsh"
            r = subprocess.run([shell, "-lc", "printf %s \"$PATH\""], capture_output=True, text=True, timeout=6, stdin=subprocess.DEVNULL)
            got = r.stdout.strip() if r.returncode == 0 else ""
        except Exception: pass
        parts = [p for p in (got.split(":") + os.environ.get("PATH", "").split(":") + extra) if p]
        _login_path = ":".join(dict.fromkeys(parts))
    return _login_path


_login_env = {"env": None, "t": 0.0}
_ENV_SKIP = {"PWD", "OLDPWD", "SHLVL", "_", "TERM", "TERM_PROGRAM", "TERM_PROGRAM_VERSION", "TERM_SESSION_ID", "PS1", "PS2", "PROMPT", "RPROMPT"}


def login_env():
    """The environment of the user's interactive login shell (what Terminal gets: ~/.zprofile and ~/.zshrc), on top of the app's.
    Command-line agents often rely on it for their sign-in: API keys, a company gateway, CLAUDE_CONFIG_DIR... An app opened from
    Finder has none of it. Cached for 5 minutes."""
    import time
    if _login_env["env"] is not None and time.time() - _login_env["t"] < 300: return _login_env["env"]
    if core.IS_WIN: return dict(os.environ, PATH=login_path())        # no login shell: the app already has the user's environment
    env, mark = dict(os.environ), "__CLARIE_ENV_7f3a__"
    try:
        shell = os.environ.get("SHELL") or "/bin/zsh"
        r = subprocess.run([shell, "-ilc", f"printf %s {mark}; env -0"], capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
        i = r.stdout.rfind(mark.encode())
        if i >= 0:
            for item in r.stdout[i + len(mark):].split(b"\0"):
                k, sep, v = item.decode("utf-8", "replace").partition("=")
                if sep and k and k not in _ENV_SKIP and "\n" not in k: env[k] = v
    except Exception as e:
        core.log("login shell environment unavailable:", e)
    env["PATH"] = login_path()
    _login_env.update(env=env, t=time.time())
    return env


def find_cli(name):
    return shutil.which(name, path=login_path())


def _run(argv, timeout=40):
    env = dict(os.environ, PATH=login_path())
    r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout + r.stderr).strip()


# ------------------------------------------------------------------ config files
def _read_json(path):
    if not os.path.exists(path): return {}
    txt = open(path, encoding="utf-8").read()
    if not txt.strip(): return {}
    try: d = json.loads(txt)
    except ValueError: raise RuntimeError(f"Couldn't read {path} (not plain JSON). Add Clarie by hand with the snippet below.")
    if not isinstance(d, dict): raise RuntimeError(f"Unexpected content in {path}. Add Clarie by hand with the snippet below.")
    return d


def _backup(path):
    if os.path.exists(path): shutil.copy2(path, path + ".clarie-backup")


def _write_text(path, txt):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".clarie-tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(txt)
    try: shutil.copymode(path, tmp)
    except OSError: pass
    os.replace(tmp, path)


_HDR = re.compile(r"^\s*\[\[?\s*([^\]#]+?)\s*\]\]?")


def _toml_strip(txt):
    """Remove the [mcp_servers.clarie] table (and its sub-tables such as [mcp_servers.clarie.env])."""
    out, skip = [], False
    for line in txt.splitlines(keepends=True):
        m = _HDR.match(line)
        if m:
            h = re.sub(r"\s*\.\s*", ".", m.group(1)).replace('"', "")
            skip = h == f"mcp_servers.{NAME}" or h.startswith(f"mcp_servers.{NAME}.")
        if not skip: out.append(line)
    return "".join(out)


def _toml_has(path):
    try: return NAME in (tomllib.load(open(path, "rb")).get("mcp_servers") or {})
    except Exception: return False


def files(c):
    """Config files to write for a JSON client: those whose folder exists (the agent is installed), else the first."""
    fs = c["file"] if isinstance(c["file"], list) else [c["file"]]
    return [f for f in fs if os.path.isdir(os.path.dirname(f))] or fs[:1]


def configured(c):
    k = c["kind"]
    try:
        if k == "toml": return _toml_has(c["file"])
        if k == "claude-cli": return NAME in ((_read_json(c["file"]).get("mcpServers")) or {})
        if k == "json": return any(NAME in ((_read_json(f).get("mcpServers")) or {}) for f in files(c))
    except Exception: return False
    return False


def _app_installed(words):
    """An app whose name contains one of the words: in /Applications on a Mac, in the per-user and machine program folders on Windows."""
    dirs = [os.path.join(LOCAL, "Programs"), os.environ.get("ProgramFiles") or "", os.environ.get("ProgramFiles(x86)") or ""] if core.IS_WIN \
        else ["/Applications", _p("Applications")]
    for d in filter(None, dirs):
        try: names = os.listdir(d)
        except OSError: continue
        if any((core.IS_WIN or n.endswith(".app")) and any(w in n.lower() for w in words) for n in names): return True
    return False


def detected(c):
    if c.get("apps"): return _app_installed(c["apps"])
    if c["kind"] == "manual": return True
    if c["kind"] == "claude-cli": return bool(find_cli("claude")) or any(os.path.exists(p) for p in c["detect"])
    return any(os.path.exists(p) for p in c.get("detect", [])) or bool(c.get("cli") and find_cli(c["cli"]))


def manual(c):
    """What to paste if automatic setup isn't possible: a command, or a snippet for a config file."""
    cid = c["id"]
    js = json.dumps({"mcpServers": {NAME: entry(cid if cid != "other" else "other")}}, indent=2)
    if c["kind"] == "claude-cli":
        return {"cmd": f"claude mcp add --scope user {NAME} -- {_cmdline(_argv('claude-code'))}"}
    if c["kind"] == "toml":
        e = entry("codex")
        return {"cmd": f"codex mcp add {NAME} -- {_cmdline(_argv('codex'))}", "file": c["file"],
                "snippet": f"[mcp_servers.{NAME}]\ncommand = {json.dumps(e['command'])}\nargs = {json.dumps(e['args'])}\n"}
    if c.get("steps"):           # typed into the app's own form: command and arguments, or the JSON if it takes that
        e = entry(cid)
        return {"fields": {"name": NAME, "command": e["command"], "args": _cmdline(e["args"])}, "snippet": js}
    if cid == "kimi":
        return {"cmd": f"kimi mcp add --transport stdio {NAME} -- {_cmdline(_argv('kimi'))}", "file": files(c)[0], "snippet": js}
    return {"file": files(c)[0] if c.get("file") else None, "snippet": js}


def connect(cid):
    c = BY_ID.get(cid)
    if not c or c["kind"] == "manual": raise ValueError("unknown agent")
    write_launcher()
    k = c["kind"]
    if k == "claude-cli":
        cli = find_cli("claude")
        if not cli: raise RuntimeError("Claude Code's `claude` command wasn't found. Run the command below in Terminal.")
        _run([cli, "mcp", "remove", "--scope", "user", NAME])           # replace an older entry, if any
        code, out = _run([cli, "mcp", "add", "--scope", "user", NAME, "--"] + _argv("claude-code"))
        if code != 0: raise RuntimeError(out[-300:] or "claude mcp add failed")
    elif k == "toml":
        path = c["file"]
        txt = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
        try: tomllib.loads(txt)
        except tomllib.TOMLDecodeError: raise RuntimeError(f"Couldn't read {path}. Add Clarie by hand with the snippet below.")
        new = _toml_strip(txt).rstrip()
        e = entry(cid)
        new = (new + "\n\n" if new else "") + f"[mcp_servers.{NAME}]\ncommand = {json.dumps(e['command'])}\nargs = {json.dumps(e['args'])}\n"
        tomllib.loads(new)                   # never write a config the agent can't read
        _backup(path); _write_text(path, new)
    else:
        for path in files(c):
            d = _read_json(path)
            servers = d.get("mcpServers")
            if not isinstance(servers, dict): servers = d["mcpServers"] = {}
            servers[NAME] = entry(cid)
            _backup(path); _write_text(path, json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    return status_of(c)


def disconnect(cid):
    c = BY_ID.get(cid)
    if not c or c["kind"] == "manual": raise ValueError("unknown agent")
    k = c["kind"]
    if k == "claude-cli":
        cli = find_cli("claude")
        if not cli: raise RuntimeError(f"Claude Code's `claude` command wasn't found. Run `claude mcp remove --scope user {NAME}` in Terminal.")
        code, out = _run([cli, "mcp", "remove", "--scope", "user", NAME])
        if code != 0 and configured(c): raise RuntimeError(out[-300:] or "claude mcp remove failed")
    elif k == "toml":
        path = c["file"]
        if os.path.exists(path):
            txt = open(path, encoding="utf-8").read(); new = _toml_strip(txt)
            if new != txt: _backup(path); _write_text(path, new.rstrip() + "\n")
    else:
        for path in (c["file"] if isinstance(c["file"], list) else [c["file"]]):
            if not os.path.exists(path): continue
            d = _read_json(path)
            if NAME in (d.get("mcpServers") or {}):
                del d["mcpServers"][NAME]
                _backup(path); _write_text(path, json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    return status_of(c)


# ------------------------------------------------------------------ activity (written by mcp_server.py)
def _now(): return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_activity():
    try:
        a = json.load(open(ACTIVITY, encoding="utf-8"))
        return a if isinstance(a, dict) else {}
    except Exception: return {}


def record(client, tool=None, summary=None, session=None, seen_only=False, **detail):
    """Note that an agent used Clarie (last seen) and, for changes, what it changed."""
    with core.data_lock():
        a = read_activity()
        cl = a.setdefault("clients", {}).setdefault(client or "other", {})
        cl["last_seen"] = _now()
        if not seen_only and summary:
            log = a.setdefault("log", [])
            log.append(dict({"t": cl["last_seen"], "client": client or "other", "tool": tool, "summary": summary, "session": session}, **detail))
            del log[:-LOG_MAX]
        core.write_json(ACTIVITY, a)


def client_id(arg=None, info=None):
    """Which agent this is: the launcher's --client argument, else a guess from the MCP clientInfo name.
    "clarie": an agent answering in Ask Clarie, which was handed the server for that answer (chat.py _mcp_entry)."""
    if arg in BY_ID or arg == "clarie": return arg
    n = ((info or {}).get("name") or "").lower()
    for key, cid in (("claude-code", "claude-code"), ("claude code", "claude-code"), ("codex", "codex"), ("cursor", "cursor"),
                     ("gemini", "gemini"), ("windsurf", "windsurf"), ("kimi", "kimi"), ("workbuddy", "workbuddy"), ("codebuddy", "workbuddy"),
                     ("deepseek", "deepseek"), ("dsh", "deepseek"), ("doubao", "doubao"), ("豆包", "doubao"), ("claude", "claude-desktop")):
        if key in n: return cid
    return "other"


# ------------------------------------------------------------------ status for the Connect page
def status_of(c, seen=None):
    seen = (read_activity().get("clients") or {}) if seen is None else seen
    auto = c["kind"] != "manual" and (c["kind"] != "claude-cli" or bool(find_cli("claude")))
    seen_at = (seen.get(c["id"]) or {}).get("last_seen")
    # apps set up by hand in their own settings count as connected once they have called Clarie
    connected = configured(c) or bool(c.get("steps") and seen_at)
    return {"id": c["id"], "name": c["name"], "detected": detected(c), "connected": connected, "auto": auto,
            "restart": bool(c.get("restart")), "after": bool(c.get("after")), "steps": bool(c.get("steps")), "last_seen": (seen.get(c["id"]) or {}).get("last_seen"), "manual": manual(c)}


def status():
    a = read_activity(); seen = a.get("clients") or {}
    return {"access": access(), "launcher": LAUNCHER, "clients": [status_of(c, seen) for c in CLIENTS]}
