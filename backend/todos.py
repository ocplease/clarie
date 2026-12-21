"""To-dos across meetings, as the dashboard and AI agents (mcp_server.py) both see them.

A to-do lives in its meeting's todos.json (and, worded per language, in each minutes.<l>.json "action_items", same order).
On top of what the minutes model wrote, this adds:
- a stable id ("t" + 6 hex), so a to-do keeps its id when others are added or deleted (older to-dos get one the first time
  they are read);
- whether it is the user's own: its owner matches the name or one of the other names in the user's profile (Settings > You).
  This is worked out on every read, so meetings recorded before the profile was filled in count too;
- due_date: the deadline as a date, from what was said ("tomorrow", "今週か来週") counted from the meeting's day (dates.py),
  unless a date was stored when the to-do was written or edited;
- status: done, overdue, today, open, or stale (open, no date, and its meeting is more than STALE_DAYS old).
A to-do closed by a later meeting (todo_sync.py) is done, with resolution "done" / "obsolete" / "merged", the meeting that
closed it (closed_in) and why (close_reason)."""
import os, re, json, secrets, datetime, unicodedata
import core, dates

STALE_DAYS = 14
UNSET = ("", None, core.KEEP, "未定", "未明确", "unassigned")

# How Clarie's AI writes a to-do. One text for every place a model writes one (post.py and notes.py: the minutes; chat.py: Ask
# Clarie; mcp_server.py: outside agents), so they all hold the same bar. Which of them reach the user's list is secretary.py.
# No braces in these texts: notes.py puts them through str.format.
WRITE_RULES = """Action items: hold a high bar. A short list that gets done is worth more than a long one nobody reads.
- An action item is a commitment: someone said they will do it, was asked and accepted, or the meeting decided it must be done, and it takes real work after the meeting. These are NOT action items (they belong in topics, decisions, risks or open_questions): ideas and options ("we could", "consider", "think about"), points to keep in mind, waiting for someone else's result, things done during the meeting itself, routine courtesies (sharing these minutes, re-sending an invite), and status reports.
- One outcome is one action item. Steps toward the same deliverable (draft it, check it with someone, then send it) are ONE item, worded as the outcome, with the steps in context. The same task said twice is one item. A typical meeting has 0 to 5; more than 7 almost always means steps or discussion points were listed. No action items at all is a valid result.
- Each one must make sense on its own, a week later, to someone who was not in the meeting: verb first, then the object by name (which document, system, customer or decision) and who it is for or with. Never "this issue", "the earlier matter", "that scenario", "as discussed".
- Owner: the person who took it or was asked, as named. Only when nobody was named or implied, 未指定; keep an ownerless item only when the meeting clearly needs it done.
- Deadline: only what was said. A deadline inside the sentence ("by end of December", "before the 14 Dec release") also goes into due and due_date.
- Priority 高 only for a stated deadline, something that blocks other people, or a request from a decision-maker; 低 for nice-to-haves; otherwise 中."""

# The short form, for an assistant that adds or edits to-dos when the user asks (Ask Clarie, agents over MCP).
AGENT_RULES = """Keeping the user's to-do list short and usable:
- Before adding a to-do, look for an open one that already covers the same outcome (list_todos / search); update that one instead of adding another.
- One outcome is one to-do: don't add a to-do per step. Put the steps in its context.
- Word it so it makes sense on its own a week later: verb first, the object by name, who it is for or with. No "this issue" or "as discussed".
- Give it an owner and a due_date whenever they are known. Don't add ideas, things to keep in mind, or "wait for X" as to-dos.
- When a to-do is finished, replaced by another, or no longer needed, close it (done=true) rather than leaving it open."""


# ------------------------------------------------------------------ the user's profile
def profile():
    p = core.settings().get("profile") or {}
    return {"name": str(p.get("name") or "").strip(), "aliases": [str(a).strip() for a in p.get("aliases") or [] if str(a).strip()]}


def save_profile(name=None, aliases=None):
    p = profile()
    if name is not None: p["name"] = str(name).strip()[:80]
    if aliases is not None:
        if isinstance(aliases, str): aliases = re.split(r"[,，、;；\n]", aliases)
        p["aliases"] = list(dict.fromkeys(a.strip()[:80] for a in aliases if isinstance(a, str) and a.strip() and a.strip() != p["name"]))[:20]
    core.save_settings(profile=p)
    return p


def _norm(x):
    """A name as compared: case, width, spacing and honorifics ("Taito-san", "池原さん", "王老师") don't count."""
    x = unicodedata.normalize("NFKC", str(x or "")).strip().lower()
    x = re.sub(r"[\s\-_]+(san|sama|kun|chan|sensei)$", "", x)
    x = re.sub(r"(さん|さま|様|くん|君|ちゃん|先生|老师|老師|桑|氏)$", "", x)
    return re.sub(r"[\s・·.\-_]+", "", x)


def me_keys(p=None):
    p = p or profile()
    keys = {_norm(n) for n in [p["name"]] + p["aliases"] if n}
    first = p["name"].split()[0] if p["name"].split() else ""
    if len(first) >= 3 and first != p["name"]: keys.add(_norm(first))     # "Nisa" when the profile says "Nisa Tran"
    return {k for k in keys if k} | {"me"}                                   # "me": a to-do taken before a name was set


_SPLIT = re.compile(r"[,，、/／&＆;；()（）+]|\band\b|和|与|及|と")


def unassigned(owner): return owner in UNSET or str(owner).strip().startswith(core.KEEP)


def is_me(owner, keys=None):
    """True when the owner, or one of several owners ("Miura、Taito", "Nisa (Ninhs)"), is the user."""
    if unassigned(owner): return False
    keys = me_keys() if keys is None else keys
    return any(_norm(part) in keys for part in _SPLIT.split(str(owner)) if part.strip())


# ------------------------------------------------------------------ reading
def new_id(): return "t" + secrets.token_hex(3)


ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,40}")


def valid_id(tid):
    """A to-do id is a short token (Clarie makes "t" + 6 hex). Ids also come from the shared copy of a meeting, where other
    people's clients choose them, and they end up in the dashboard's markup, so anything else is refused."""
    return isinstance(tid, str) and bool(ID_RE.fullmatch(tid))


def _read(sid):
    try: return json.load(open(os.path.join(core.sdir(sid), "todos.json"), encoding="utf-8")) or []
    except Exception: return []


def load(sid):
    """The meeting's to-dos, each with an id (missing ones are given one and saved)."""
    items = _read(sid)
    if items and not all(isinstance(t, dict) and valid_id(t.get("id")) for t in items):
        with core.data_lock():
            items = [t for t in _read(sid) if isinstance(t, dict)]
            if not all(valid_id(t.get("id")) for t in items):
                taken = {t.get("id") for t in items}
                for t in items:
                    if not valid_id(t.get("id")):          # missing (older to-dos), or not an id Clarie would make: a fresh one
                        while (i := new_id()) in taken: pass
                        t["id"] = i; taken.add(i)
                core.write_json(os.path.join(core.sdir(sid), "todos.json"), items)
    return items


def find(items, key):
    """Index of the to-do with this id (or, for older callers, this position)."""
    key = str(key if key is not None else "").strip()
    for i, t in enumerate(items):
        if t.get("id") == key: return i
    if key.isdigit() and int(key) < len(items): return int(key)
    return None


def meeting_day(m):
    s = (m or {}).get("started") or ""
    if re.match(r"\d{4}-\d\d-\d\d", s): return s[:10]
    mt = re.match(r"(\d{4})(\d\d)(\d\d)", (m or {}).get("id") or "")
    return f"{mt[1]}-{mt[2]}-{mt[3]}" if mt else None


def due_date(t, m):
    """The stored date, else the one worked out from what was said, counted from the meeting's day."""
    if "due_date" in t: return t.get("due_date") or None
    return dates.resolve_iso(t.get("due"), meeting_day(m))


def status(t, due, day, today=None):
    today = today or datetime.date.today().isoformat()
    if t.get("done"): return "done"
    if due: return "overdue" if due < today else "today" if due == today else "open"
    if day and (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(day)).days > STALE_DAYS: return "stale"
    return "open"


def view(t, i, m, keys=None, tr=None, today=None):
    """One to-do as shown: the wording from `tr` (that language's minutes) when given, dates and owner from the to-do itself."""
    today = today or datetime.date.today().isoformat()
    v = tr or t; due = due_date(t, m); day = meeting_day(m); st = status(t, due, day, today)
    mine = t.get("mine") if isinstance(t.get("mine"), bool) else is_me(t.get("owner"), keys)   # set when the user took / gave it back
    out = {"id": t.get("id"), "index": i, "task": v.get("task"), "owner": None if unassigned(t.get("owner")) else t.get("owner"),
           "owner_is_me": mine, "due": None if unassigned(v.get("due")) else v.get("due"), "due_date": due,
           "status": st, "priority": t.get("priority"), "done": bool(t.get("done")), "context": v.get("context") or None, "ts": t.get("ts") or None}
    if t.get("done") and t.get("resolution"):
        out.update(resolution=t["resolution"], closed_by=t.get("closed_by"), closed_in=t.get("closed_in"), close_reason=t.get("close_reason"))
    if st == "overdue": out["days_overdue"] = (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(due)).days
    return out


# ------------------------------------------------------------------ writing
def minutes_versions(sid):
    """Every language version of the meeting's minutes: [(file name, minutes)]. To-do edits go to all of them, so the change
    shows whichever language the meeting is viewed in."""
    out = []
    for f in sorted(os.listdir(core.sdir(sid))):
        if f == "minutes.json" or re.fullmatch(r"minutes\.[\w-]+\.json", f):
            try: mn = json.load(open(os.path.join(core.sdir(sid), f), encoding="utf-8"))
            except Exception: continue
            if isinstance(mn, dict): out.append((f, mn))
    return out


def update(sid, key, done=None, **edits):
    """Change one to-do (done, and/or task, owner, due, due_date, priority, context). Returns (index, to-do) or raises KeyError.
    A new `due` without a `due_date` is dated from today (it was said now, not in the meeting). A new owner also records
    whether it is the user ("mine"), so a to-do the user took stays theirs if they later change the name in their profile."""
    edits = {k: v for k, v in edits.items() if v is not None}
    if "owner" in edits and "mine" not in edits: edits["mine"] = is_me(edits["owner"])
    if "due" in edits and "due_date" not in edits:
        edits["due_date"] = dates.resolve_iso(edits["due"], datetime.date.today()) or ""
    load(sid)
    with core.data_lock():
        items = _read(sid); i = find(items, key)
        if i is None: raise KeyError(key)
        shared = {k: v for k, v in edits.items() if k in ("task", "owner", "due", "priority", "context")}
        if shared:
            for f, mn in minutes_versions(sid):
                ai = mn.get("action_items") or []
                if len(ai) == len(items): ai[i].update(shared); core.write_json(os.path.join(core.sdir(sid), f), mn)
        items[i].update(edits)
        if done is not None: items[i]["done"] = bool(done)
        core.write_json(os.path.join(core.sdir(sid), "todos.json"), items)
        core.changed(sid)
        return i, items[i]


def me_name():
    """What to write as the owner when the user takes a to-do: their name, or "me" until they have set one."""
    return profile()["name"] or "me"


def add(sid, task, owner="", due="", due_date=None, priority="中", context="", added_by="user"):
    """Add a to-do to a meeting (and to every language version of its minutes, so they stay aligned). Returns (index, to-do)."""
    task = str(task or "").strip()[:2000]
    if not task: raise ValueError("task is empty")
    owner = str(owner or "").strip()
    own = me_name() if owner.lower() == "me" else (owner[:80] or core.KEEP)
    due = str(due or "").strip()
    dd = due_date if due_date is not None else (dates.resolve_iso(due, datetime.date.today()) or "")
    t = {"task": task, "owner": own, "due": due or dd or core.KEEP, "priority": priority if priority in ("高", "中", "低") else "中",
         "ts": "", "context": str(context or "").strip()[:2000]}
    load(sid)                                # gives older to-dos their ids first
    with core.data_lock():
        items = _read(sid)
        for f, mn in minutes_versions(sid):
            ai = mn.setdefault("action_items", [])
            if len(ai) == len(items): ai.append(dict(t)); core.write_json(os.path.join(core.sdir(sid), f), mn)
        taken = {x.get("id") for x in items}
        while (i := new_id()) in taken: pass
        items.append(dict(t, id=i, due_date=dd, mine=owner.lower() == "me" or is_me(own), done=False, added_by=added_by))
        core.write_json(os.path.join(core.sdir(sid), "todos.json"), items)
        core.changed(sid)
        return len(items) - 1, items[-1]


def delete(sid, key):
    """Remove a to-do (and its line in every language version of the minutes). Returns the removed to-do or raises KeyError."""
    load(sid)
    with core.data_lock():
        items = _read(sid); i = find(items, key)
        if i is None: raise KeyError(key)
        for f, mn in minutes_versions(sid):
            ai = mn.get("action_items") or []
            if len(ai) == len(items): ai.pop(i); core.write_json(os.path.join(core.sdir(sid), f), mn)
        gone = items.pop(i)
        core.write_json(os.path.join(core.sdir(sid), "todos.json"), items)
        core.changed(sid)
        return gone


def upsert(sid, tid, fields):
    """Write a to-do as the shared copy of its meeting has it (share.py): change the one with this id, or add it."""
    if not valid_id(tid): raise ValueError(f"invalid to-do id {tid!r}")
    fields = {k: v for k, v in fields.items() if k != "id"}
    load(sid)
    with core.data_lock():
        items = _read(sid)
        i = next((n for n, x in enumerate(items) if x.get("id") == tid), None)
        shared = {k: v for k, v in fields.items() if k in ("task", "owner", "due", "priority", "context")}
        if i is None:
            t = dict({"task": "", "owner": core.KEEP, "due": core.KEEP, "priority": "中", "ts": "", "context": "", "done": False},
                     **fields, id=tid, added_by="shared")
            t["mine"] = is_me(t.get("owner"))
            for f, mn in minutes_versions(sid):
                ai = mn.setdefault("action_items", [])
                if len(ai) == len(items): ai.append({k: t.get(k) for k in ("task", "owner", "due", "priority", "ts", "context")}); core.write_json(os.path.join(core.sdir(sid), f), mn)
            items.append(t); i = len(items) - 1
        else:
            if shared:
                for f, mn in minutes_versions(sid):
                    ai = mn.get("action_items") or []
                    if len(ai) == len(items): ai[i].update(shared); core.write_json(os.path.join(core.sdir(sid), f), mn)
            items[i].update(fields)
            if "owner" in fields: items[i]["mine"] = is_me(fields["owner"])
        core.write_json(os.path.join(core.sdir(sid), "todos.json"), items)
        return i, items[i]
