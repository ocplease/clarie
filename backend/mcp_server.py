"""Clarie's MCP server: lets AI agents (Claude Code, Codex, Cursor, Claude Desktop...) read and update meetings and to-dos.

Agents start it themselves over stdio (the MCP stdio transport: one JSON-RPC 2.0 message per line) through the launcher
that agents.py writes. It works on the meeting folders in MP_DATA directly, so agents can use it whether or not Clarie
is open; when Clarie is open it is told about each change and refreshes the dashboard. Clarie's Connect page sets what
agents may do (settings.json "agent_access": rw = read & write, ro = read only, off).

Meeting files it reads: meta.json, minutes.json (+ minutes.<lang>.json translations), todos.json, cues.json (+ cues.<lang>.json)."""
import os, sys, json, re, base64, threading, urllib.request
import datetime
import core, agents, dates, memory, focus
import todos as TD

OUT = sys.stdout                      # main() points sys.stdout at stderr: stdout carries protocol messages only
VERSION = "1.0"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
PORT = os.environ.get("MP_PORT", "8765")
CLIENT = {"arg": None, "id": "other"}


def _icons():
    """Clarie's logo for agents that show server icons (MCP 2025-11-25). Inlined as a data URI so it works offline."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp-icon.png"), "rb") as f:
            return [{"src": "data:image/png;base64," + base64.b64encode(f.read()).decode(), "mimeType": "image/png", "sizes": ["64x64"]}]
    except OSError: return []


ICONS = _icons()
for i, a in enumerate(sys.argv):
    if a == "--client" and i + 1 < len(sys.argv): CLIENT["arg"] = CLIENT["id"] = sys.argv[i + 1]

PRI_IN = {"high": "高", "medium": "中", "low": "低", "高": "高", "中": "中", "低": "低"}
PRI_OUT = {"高": "high", "中": "medium", "低": "low"}
BUSY = ("recording", "paused", "starting", "stopping", "processing")
TRANSCRIPT_INLINE = 300


class ToolError(Exception):
    pass


def unset(v): return v in (None, "", core.KEEP, "未明确")


def opt(v): return None if unset(v) else v


# ------------------------------------------------------------------ reading meetings
def _j(sid, name, default=None):
    try: return json.load(open(os.path.join(core.sdir(sid), name), encoding="utf-8"))
    except Exception: return default


def meta(sid):
    if not isinstance(sid, str) or not re.fullmatch(r"[\w\-]+", sid): raise ToolError(f"Invalid meeting_id {sid!r}. Use list_meetings to find ids.")
    m = core.read_meta(sid)
    if not m: raise ToolError(f"No meeting with id {sid!r}. Use list_meetings to find ids.")
    return m


def meetings():
    out = []
    for d in os.listdir(core.DATA):
        if d.startswith(".") or not os.path.isdir(core.sdir(d)): continue
        m = core.read_meta(d)
        if m and m.get("id"): out.append(m)
    out.sort(key=lambda m: m.get("started") or "", reverse=True)
    return out


def base_lang(m): return m.get("base_lang") or "zh"


def minutes_langs(m):
    b = base_lang(m)
    return [b] + [l for l in core.MINUTES_LANGS if l != b and os.path.exists(os.path.join(core.sdir(m["id"]), f"minutes.{l}.json"))]


def minutes_file(m, lang): return "minutes.json" if lang == base_lang(m) else f"minutes.{lang}.json"


def title_of(m): return m.get("title") or m.get("window_title") or m["id"]


_ORIG = {}


def orig_of(m):
    """The language the meeting was held in. Meetings followed up before this was stored get it from their transcript."""
    l = m.get("orig_lang") or m.get("lang")
    if l: return l
    if m["id"] not in _ORIG:
        cues = cues_of(m["id"])
        _ORIG[m["id"]] = core.orig_lang(cues, None) if any(c.get("lang") for c in cues) else None
    return _ORIG[m["id"]]


def brief(m, todos=None):
    todos = TD.load(m["id"]) if todos is None else todos
    dur = m.get("duration")
    b = {"meeting_id": m["id"], "title": title_of(m), "date": m.get("started"), "duration_minutes": max(1, round(dur / 60)) if dur else None,
         "status": m.get("status"), "source_app": (m.get("window_title") or "").split(" — ")[0] or None,
         "original_language": orig_of(m), "open_todos": sum(1 for t in todos if not t.get("done")), "total_todos": len(todos)}
    if m.get("sample"): b["sample"] = True
    if m.get("kind") == "note": b["kind"] = "note"          # a note the user wrote (Quick note), no recording
    return b


def todo_view(sid, i, t, m, tr=None, keys=None):
    v = TD.view(t, i, m, keys, tr)
    out = {"todo_id": f"{sid}#{t.get('id') or i}", "task": v["task"], "owner": v["owner"], "owner_is_me": v["owner_is_me"],
           "due": v["due"], "due_date": v["due_date"], "status": v["status"],
           "priority": PRI_OUT.get(t.get("priority"), opt(t.get("priority"))), "done": v["done"],
           "context": opt(v["context"]), "time": opt(v["ts"])}
    if "days_overdue" in v: out["days_overdue"] = v["days_overdue"]
    if v.get("resolution"): out.update(resolution=v["resolution"], close_reason=v.get("close_reason"), closed_in=v.get("closed_in"))
    return out


def todos_in(m, lang=None, keys=None):
    """The meeting's to-dos; in another language, the wording comes from that language's minutes (as the dashboard shows it)."""
    sid = m["id"]; todos = TD.load(sid)
    tr = None
    if lang and lang != base_lang(m):
        ai = (_j(sid, minutes_file(m, lang), {}) or {}).get("action_items") or []
        if len(ai) == len(todos): tr = ai
    keys = TD.me_keys() if keys is None else keys
    return [todo_view(sid, i, t, m, tr[i] if tr else None, keys) for i, t in enumerate(todos)]


def cues_of(sid):
    return _j(sid, "cues.json") or _j(sid, "live_cues.json") or _j(sid, "live_cues.partial.json") or []


def cue_translations(sid, cues):
    """{lang: [line per cue]} for every translation of the transcript."""
    out = {}
    for l in core.MINUTES_LANGS:
        x = _j(sid, f"cues.{l}.json")
        if isinstance(x, list) and len(x) == len(cues): out[l] = x
    for l in {k for c in cues for k in (c.get("tr") or {})}:
        out.setdefault(l, [(c.get("tr") or {}).get(l) or "" for c in cues])
    if "zh" not in out and any(c.get("zh") for c in cues): out["zh"] = [c.get("zh") or "" for c in cues]
    return out


def transcript_lines(sid, translation=None):
    cues = cues_of(sid)
    tr = cue_translations(sid, cues).get(translation) if translation else None
    lines = []
    for i, c in enumerate(cues):
        ln = {"index": i, "start": core.mmss(c.get("t0") or 0), "end": core.mmss(c.get("t1") or 0), "text": core.clean_sub(c.get("orig") or "")}
        if c.get("spk") == "me": ln["speaker"] = "user"
        elif c.get("who"): ln["speaker"] = c["who"]          # from the meeting app's active-speaker highlight (speakers.py)
        elif c.get("spk"): ln["speaker"] = "other"
        if tr and tr[i]: ln["translation"] = core.clean_sub(tr[i])
        lines.append(ln)
    return lines


def items(v, *keys):
    return [{k: (opt(x.get(k)) if k != "time" else opt(x.get("ts"))) for k in keys} for x in (v or []) if isinstance(x, dict)]


# ------------------------------------------------------------------ read tools
def t_list_meetings(query=None, from_date=None, to_date=None, limit=30):
    q = (query or "").lower().strip()
    out = []
    for m in meetings():
        day = (m.get("started") or "")[:10]
        if from_date and day < from_date: continue
        if to_date and day > to_date: continue
        if q and q not in title_of(m).lower(): continue
        out.append(brief(m))
    return {"total": len(out), "meetings": out[:max(1, int(limit or 30))]}


def t_get_meeting(meeting_id, language=None, include_transcript=False):
    m = meta(meeting_id); langs = minutes_langs(m)
    lang = language if language in langs else base_lang(m)
    mn = _j(meeting_id, minutes_file(m, lang), {}) or {}
    out = brief(m)
    out.update({"minutes_language": lang, "minutes_languages": langs,
                "summary": mn.get("summary") or [],
                "topics": [{"title": x.get("title"), "points": x.get("points") or []} for x in mn.get("topics") or [] if isinstance(x, dict)],
                "decisions": items(mn.get("decisions"), "text", "time"),
                "risks": items(mn.get("risks"), "text", "time"),
                "open_questions": items(mn.get("open_questions"), "text", "owner", "time"),
                "people": items(mn.get("people"), "name", "role", "involvement"),
                "todos": todos_in(m, lang)})
    if language and language not in langs: out["note"] = f"No minutes in {language!r}; showing {lang!r}. Available: {', '.join(langs)}."
    if not mn: out["note"] = "This meeting has no minutes yet (status: %s)." % m.get("status")
    if include_transcript:
        lines = transcript_lines(meeting_id)
        out["transcript"] = lines[:TRANSCRIPT_INLINE]
        if len(lines) > TRANSCRIPT_INLINE:
            out["transcript_note"] = f"Showing the first {TRANSCRIPT_INLINE} of {len(lines)} lines; use get_transcript with offset for the rest."
    return out


def t_get_transcript(meeting_id, translation=None, query=None, offset=0, limit=200):
    m = meta(meeting_id)
    cues = cues_of(meeting_id)
    avail = sorted(cue_translations(meeting_id, cues))
    lines = transcript_lines(meeting_id, translation)
    terms = (query or "").lower().split()
    if terms: lines = [x for x in lines if all(t in (x["text"] + " " + x.get("translation", "")).lower() for t in terms)]
    offset = max(0, int(offset or 0)); limit = max(1, min(1000, int(limit or 200)))
    page = lines[offset:offset + limit]
    out = {"meeting_id": meeting_id, "title": title_of(m), "original_language": orig_of(m),
           "available_translations": avail, "total": len(lines), "offset": offset, "returned": len(page), "lines": page}
    if offset + len(page) < len(lines): out["next_offset"] = offset + len(page)
    if translation and translation not in avail: out["note"] = f"No {translation!r} translation; available: {', '.join(avail) or 'none'}."
    return out


def t_search(query, limit=20, meeting_id=None):
    terms = (query or "").lower().split()
    if not terms: raise ToolError("query is empty")
    limit = max(1, min(200, int(limit or 20)))
    hits, total = [], 0
    for m in ([meta(meeting_id)] if meeting_id else meetings()):
        sid = m["id"]; seen = set(); base = {"meeting_id": sid, "meeting_title": title_of(m), "date": m.get("started")}

        def add(kind, text, **extra):
            nonlocal total
            if not text or (kind, text) in seen: return
            if all(t in text.lower() for t in terms):
                seen.add((kind, text)); total += 1
                if len(hits) < limit: hits.append(dict(base, kind=kind, text=text[:400], **extra))
        add("title", title_of(m))
        for l in minutes_langs(m):
            mn = _j(sid, minutes_file(m, l), {}) or {}
            for x in mn.get("summary") or []: add("summary", x)
            for tp in mn.get("topics") or []:
                for p in tp.get("points") or []: add("topic", f"{tp.get('title')}: {p}")
            for k, kind in (("decisions", "decision"), ("risks", "risk"), ("open_questions", "open_question")):
                for x in mn.get(k) or []: add(kind, x.get("text"), time=opt(x.get("ts")))
            for p in mn.get("people") or []:
                add("person", " — ".join(str(v) for v in (p.get("name"), opt(p.get("role")), p.get("involvement")) if v))
        for t in todos_in(m):
            add("todo", " — ".join(v for v in (t["task"], t["owner"], t["context"]) if v), todo_id=t["todo_id"], done=t["done"])
        cues = cues_of(sid); trs = cue_translations(sid, cues)
        for i, c in enumerate(cues):
            txt = " / ".join(x for x in [core.clean_sub(c.get("orig") or "")] + [core.clean_sub(v[i]) for v in trs.values() if v[i]] if x)
            add("transcript", txt, time=core.mmss(c.get("t0") or 0), line=i)
    return {"query": query, "total_matches": total, "returned": len(hits), "results": hits}


TODO_FIELDS = ("todo_id", "task", "owner", "owner_is_me", "due", "due_date", "status", "days_overdue", "priority", "done", "context", "time",
               "meeting_id", "meeting_title", "meeting_date", "focus", "rank", "project", "short")
DATE_RE = re.compile(r"\d{4}-\d\d-\d\d")


def _date_arg(v, name):
    if v is None: return None
    if not DATE_RE.fullmatch(str(v)): raise ToolError(f"{name} must be a date like 2026-12-01")
    return str(v)


def t_list_todos(status="open", owner=None, meeting_id=None, query=None, from_date=None, to_date=None, due_before=None, due_after=None,
                 priority_=None, sort="meeting", offset=0, limit=50, fields=None, focus_=None):
    status = status or "open"
    if focus_ not in (None, "", "list", "mine", "follow"): raise ToolError("focus must be list, mine or follow")
    fd = focus.snapshot(); raw = {}
    if status not in ("open", "done", "all", "overdue", "stale"): raise ToolError("status must be open, done, all, overdue or stale")
    from_date, to_date = _date_arg(from_date, "from_date"), _date_arg(to_date, "to_date")
    due_before, due_after = _date_arg(due_before, "due_before"), _date_arg(due_after, "due_after")
    pri = priority(priority_) if priority_ else None
    own = (owner or "").lower().strip(); terms = (query or "").lower().split()
    keys = TD.me_keys(); out = []; counts = {"overdue": 0, "today": 0, "stale": 0, "mine": 0}
    for m in ([meta(meeting_id)] if meeting_id else meetings()):
        day = TD.meeting_day(m) or ""
        if from_date and day < from_date or to_date and day > to_date: continue
        raw = {f"{m['id']}#{x.get('id')}": x for x in TD.load(m["id"])}
        for t in todos_in(m, keys=keys):
            if status in ("open", "overdue", "stale") and t["done"] or status == "done" and not t["done"]: continue
            f = focus.look(fd, m["id"], raw.get(t["todo_id"]) or {}, t["owner_is_me"]) if not t["done"] else {}
            if f.get("focus") in ("mine", "follow"):      # on the user's short list (Clarie's home page)
                t.update(focus=f["focus"], rank=f["rank"] or None, project=f["project"] or None, short=f["title"] or None)
            if focus_ and (t.get("focus") is None or focus_ != "list" and t["focus"] != focus_): continue
            if status in ("overdue", "stale") and t["status"] != status: continue
            if own == "me" and not t["owner_is_me"] or own == "unassigned" and t["owner"] \
                    or own not in ("", "me", "unassigned") and own not in (t["owner"] or "").lower(): continue
            if due_before and not (t["due_date"] and t["due_date"] <= due_before) or due_after and not (t["due_date"] and t["due_date"] >= due_after): continue
            if pri and PRI_OUT.get(pri) != t["priority"]: continue
            if terms and not all(x in (t["task"] + " " + (t["context"] or "")).lower() for x in terms): continue
            if t["status"] in counts: counts[t["status"]] += 1
            counts["mine"] += t["owner_is_me"]
            out.append(dict(t, meeting_id=m["id"], meeting_title=title_of(m), meeting_date=day))
    if sort == "due": out.sort(key=lambda t: (t["due_date"] is None, t["due_date"] or "", "high medium low".find(t["priority"] or "medium")))
    elif sort != "meeting": raise ToolError("sort must be meeting or due")
    offset = max(0, int(offset or 0)); limit = max(1, min(500, int(limit or 50)))
    page = out[offset:offset + limit]
    if fields:
        bad = [f for f in fields if f not in TODO_FIELDS]
        if bad: raise ToolError(f"Unknown field(s) {', '.join(bad)}; use: {', '.join(TODO_FIELDS)}")
        keep = {"todo_id", *fields}
        page = [{k: v for k, v in t.items() if k in keep} for t in page]
    r = {"total": len(out), "counts": counts, "offset": offset, "returned": len(page), "todos": page}
    if offset + len(page) < len(out): r["next_offset"] = offset + len(page)
    if own == "me" and not TD.profile()["name"]:
        r["note"] = "The user hasn't told Clarie their name (Clarie > Settings > You), so only to-dos assigned with owner 'me' count as theirs."
    return r


# ------------------------------------------------------------------ write tools
def writable(m):
    if m.get("status") in BUSY:
        raise ToolError(f"This meeting is still being recorded or processed (status: {m.get('status')}). Try again once it is done.")
    if not os.path.exists(os.path.join(core.sdir(m["id"]), "minutes.json")) and m.get("status") != "done":
        raise ToolError("This meeting hasn't been followed up yet, so it has no minutes or to-dos to edit.")


def parse_todo_id(todo_id):
    """(meeting id, key): the key is the to-do's own id ("t3fa9c1"), or its position in older ids ("…#2")."""
    mt = re.fullmatch(r"([\w\-]+)#(\w+)", str(todo_id or ""))
    if not mt: raise ToolError(f"Invalid todo_id {todo_id!r}; it looks like '<meeting_id>#t3fa9c1'. Use list_todos.")
    return mt.group(1), mt.group(2)


def find_todo(sid, key, todo_id):
    items = TD.load(sid); i = TD.find(items, key)
    if i is None: raise ToolError(f"No to-do {todo_id!r}. Use list_todos for current ids.")
    return items, i


def owner_arg(v):
    """'me' (any case) = the user; '' = unassigned."""
    v = v.strip()
    return TD.me_name() if v.lower() == "me" else (v or core.KEEP)


def minutes_versions(m):
    """Every language version of the minutes: [(file name, minutes)]. Edits go to all of them, so the change shows
    whichever language the meeting is viewed in."""
    return [(f, mn) for f in (minutes_file(m, l) for l in minutes_langs(m)) if isinstance(mn := _j(m["id"], f), dict)]


def save(sid, name, obj): core.write_json(os.path.join(core.sdir(sid), name), obj)


def clean_text(v, field, maxlen=2000):
    if not isinstance(v, str) or not v.strip(): raise ToolError(f"{field} must be a non-empty string")
    return v.strip()[:maxlen]


def priority(v):
    if v is None: return None
    p = PRI_IN.get(str(v).strip().lower())
    if not p: raise ToolError("priority must be high, medium or low")
    return p


def t_add_todo(meeting_id, task, owner=None, due=None, due_date=None, priority_=None, context=None):
    m = meta(meeting_id); writable(m)
    dd = _date_arg(due_date, "due_date") if due_date else None
    i, t = TD.add(meeting_id, clean_text(task, "task"), owner or "", (due or "").strip() or (dd or ""), dd,
                  priority(priority_) or "中", context or "", added_by=CLIENT["id"])
    changed(m, "add_todo", "add", t["task"], f"Added “{t['task']}” to {title_of(m)}")
    return {"ok": True, "todo": dict(todo_view(meeting_id, i, t, m), meeting_id=meeting_id, meeting_title=title_of(m))}


def t_update_todo(todo_id, done=None, task=None, owner=None, due=None, due_date=None, priority_=None, context=None):
    sid, key = parse_todo_id(todo_id); m = meta(sid); writable(m)
    edits = {}
    if task is not None: edits["task"] = clean_text(task, "task")
    if owner is not None: edits["owner"] = owner_arg(owner); edits["mine"] = owner.strip().lower() == "me" or TD.is_me(edits["owner"])
    if due is not None: edits["due"] = due.strip() or core.KEEP
    if due_date is not None: edits["due_date"] = _date_arg(due_date, "due_date") if due_date else ""
    if due_date and due is None: edits["due"] = due_date
    if context is not None: edits["context"] = context.strip()
    if priority_ is not None: edits["priority"] = priority(priority_)
    if done is None and not edits: raise ToolError("Nothing to change: pass done and/or task, owner, due, due_date, priority, context.")
    find_todo(sid, key, todo_id)
    try: i, t = TD.update(sid, key, done=done, **edits)
    except KeyError: raise ToolError(f"No to-do {todo_id!r}. Use list_todos for current ids.")
    act = ("done" if done else "reopen") if done is not None and not edits else "edit"
    what = {"done": "Checked off", "reopen": "Reopened", "edit": "Updated"}[act]
    changed(m, "update_todo", act, t.get("task"), f"{what} “{t.get('task')}” in {title_of(m)}")
    return {"ok": True, "todo": dict(todo_view(sid, i, t, m), meeting_id=sid, meeting_title=title_of(m))}


def t_delete_todo(todo_id):
    sid, key = parse_todo_id(todo_id); m = meta(sid); writable(m)
    find_todo(sid, key, todo_id)
    try: gone = TD.delete(sid, key)
    except KeyError: raise ToolError(f"No to-do {todo_id!r}. Use list_todos for current ids.")
    changed(m, "delete_todo", "delete", gone.get("task"), f"Deleted “{gone.get('task')}” from {title_of(m)}")
    return {"ok": True, "deleted": gone.get("task"), "todo_id": todo_id}


def _texts(v, field):
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v): raise ToolError(f"{field} must be a list of strings")
    return [x.strip() for x in v if x.strip()]


def _txt(x): return x if isinstance(x, str) else (x.get("text") if isinstance(x, dict) else None)


def _merge_section(versions, k, new):
    """Replace section k with the list `new` in every language version of the minutes. The agent edited one version's wording
    (the one sharing the most items with `new`); items it kept stay in each version's own language (matched by position),
    and only new or reworded items take the agent's text, so a translation isn't overwritten with another language."""
    src = max(versions, key=lambda v: sum(1 for s in new if s in [_txt(x) for x in v[1].get(k) or []]))[1]
    src_t = [_txt(x) for x in src.get(k) or []]
    for _, mn in versions:
        old = mn.get(k) or []
        aligned = len(old) == len(src_t)
        mine = {_txt(x): x for x in old}
        out = []
        for s in new:
            j = src_t.index(s) if s in src_t else -1
            prev = old[j] if aligned and j >= 0 else mine.get(s)      # the same item, in this version's language
            if k == "summary": out.append(_txt(prev) if prev is not None else s)
            elif isinstance(prev, dict): out.append(dict(prev))
            else: out.append({"text": s, "ts": ""} if k != "open_questions" else {"text": s, "owner": core.KEEP, "ts": ""})
        mn[k] = out


def t_update_meeting(meeting_id, title=None, summary=None, decisions=None, risks=None, open_questions=None):
    m = meta(meeting_id); writable(m)
    lists = {k: _texts(v, k) for k, v in (("summary", summary), ("decisions", decisions), ("risks", risks), ("open_questions", open_questions)) if v is not None}
    if title is not None: title = clean_text(title, "title", 200)
    if title is None and not lists: raise ToolError("Nothing to change: pass title, summary, decisions, risks or open_questions.")
    with core.data_lock():
        versions = minutes_versions(m)
        for k, new in lists.items(): _merge_section(versions, k, new)
        for f, mn in versions:
            if title: mn["title"] = title
            save(meeting_id, f, mn)
    if title: core.update_meta(meeting_id, title=title)
    core.changed(meeting_id)
    parts = (["title"] if title else []) + [k.replace("_", " ") for k in lists]
    changed(dict(m, title=title or title_of(m)), "update_meeting", "meeting", ", ".join(parts), f"Edited the {', '.join(parts)} of {title or title_of(m)}")
    return dict(t_get_meeting(meeting_id), ok=True)


# ------------------------------------------------------------------ long-term memory about the user (memory.py)
def t_get_memory():
    return {"enabled": memory.enabled(), "facts": [{"memory_id": f["id"], "fact": f["text"], "saved": f.get("t")} for f in memory.facts()]}


def t_remember(fact):
    if not memory.enabled(): raise ToolError("The user has turned Clarie's memory off (Settings → Memory).")
    try: f = memory.add(fact, source=CLIENT["id"])
    except ValueError as e: raise ToolError(str(e))
    return {"ok": True, "memory_id": f["id"], "fact": f["text"]}


def t_forget(memory_id):
    f = memory.remove(str(memory_id or ""))
    if not f: raise ToolError(f"No memory {memory_id!r}. Use get_memory for current ids.")
    return {"ok": True, "forgot": f["text"]}


# ------------------------------------------------------------------ after a change
def notify_app(sid):
    """Ask a running Clarie to refresh (nothing happens if it is closed)."""
    def go():
        try:
            try:
                with open(os.path.join(core.DATA, ".api_token"), encoding="utf-8") as f: tok = f.read().strip()     # server.TOKEN_FILE
            except OSError: return                                                                          # Clarie isn't running
            req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/notify", method="POST",
                                         headers={"Content-Type": "application/json", "X-Clarie-Token": tok},
                                         data=json.dumps({"ev": "agent_changed", "session": sid}).encode())
            urllib.request.urlopen(req, timeout=2).read()
        except Exception: pass
    th = threading.Thread(target=go, daemon=True); th.start(); th.join(2.5)


def changed(m, tool, act, item, summary):
    """Log what the agent changed (the Connect page shows it in the user's language from act/item) and refresh Clarie."""
    try: agents.record(CLIENT["id"], tool, summary, m["id"], act=act, item=item, title=title_of(m))
    except Exception as e: core.log("activity log failed:", e)
    notify_app(m["id"])


# ------------------------------------------------------------------ tool definitions
S = lambda d: {"type": "string", "description": d}
MID = S("Meeting id from list_meetings / search / list_todos.")
LANG = "Language code: zh, en, ja, ko, fr, de, es, pt, ru, it, vi, th, id, zh-Hant (only those the meeting has)."
RO = {"readOnlyHint": True, "openWorldHint": False}
TOOLS = [
    {"name": "list_meetings", "title": "List meetings", "annotations": RO, "fn": t_list_meetings,
     "description": "List the user's Clarie meetings, newest first, with date, duration, status and to-do counts. "
                    "Use it to find meeting ids; filter by title text or by date (YYYY-MM-DD).",
     "inputSchema": {"type": "object", "properties": {"query": S("Only meetings whose title contains this text."),
                                                       "from_date": S("Earliest meeting date, YYYY-MM-DD."), "to_date": S("Latest meeting date, YYYY-MM-DD."),
                                                       "limit": {"type": "integer", "description": "Max meetings to return (default 30)."}}}},
    {"name": "get_meeting", "title": "Get meeting notes", "annotations": RO, "fn": t_get_meeting,
     "description": "The minutes of one meeting: summary, topics, decisions, risks, open questions, people and to-dos (with todo_ids). "
                    "Minutes are written in the meeting's original language; some meetings also have translations (see minutes_languages).",
     "inputSchema": {"type": "object", "required": ["meeting_id"], "properties": {"meeting_id": MID, "language": S("Minutes language. " + LANG + " Default: the original."),
                                                                                  "include_transcript": {"type": "boolean", "description": f"Also return the first {TRANSCRIPT_INLINE} transcript lines."}}}},
    {"name": "get_transcript", "title": "Get transcript", "annotations": RO, "fn": t_get_transcript,
     "description": "The time-stamped transcript of a meeting (with speakers where Clarie could identify them), optionally with a translation per line, "
                    "filtered by words and paged with offset/limit.",
     "inputSchema": {"type": "object", "required": ["meeting_id"], "properties": {"meeting_id": MID, "translation": S("Add this translation to each line. " + LANG),
                                                                                  "query": S("Only lines containing all these words."), "offset": {"type": "integer"},
                                                                                  "limit": {"type": "integer", "description": "Lines per page (default 200, max 1000)."}}}},
    {"name": "search", "title": "Search meetings", "annotations": RO, "fn": t_search,
     "description": "Search all meetings (titles, summaries, topics, decisions, risks, open questions, people, to-dos and transcripts, "
                    "in every language the meeting has). Every word must match. Returns snippets with meeting ids, times and todo_ids.",
     "inputSchema": {"type": "object", "required": ["query"], "properties": {"query": S("Words to find (case-insensitive)."), "meeting_id": S("Only search this meeting."),
                                                                             "limit": {"type": "integer", "description": "Max results (default 20)."}}}},
    {"name": "list_todos", "title": "List to-dos", "annotations": RO, "fn": t_list_todos,
     "description": "To-dos from the user's meetings, newest meeting first (or by due date), with todo_id, owner, whether it's the user's own "
                    "(owner_is_me), the deadline as said (due) and as a date (due_date), status (open, today, overdue, stale, done) and priority. "
                    "A team's meetings produce far more to-dos than the user should look at: focus=\"list\" gives the short list Clarie keeps for "
                    "the user (what they must do = mine, what they are waiting on = follow), each with its rank (today / week / later), project "
                    "and a one-line wording in the user's language (short). "
                    "Filter by owner ('me' = the user), status, meeting or due dates, page with offset, and pick fields to keep results small. "
                    "counts gives how many matches are overdue, due today, stale and the user's own.",
     "inputSchema": {"type": "object", "properties": {
         "focus": {"type": "string", "enum": ["list", "mine", "follow"],
                   "description": "Only to-dos on the user's short list: list = all of it, mine = what the user does, follow = what they are waiting on."},
         "status": {"type": "string", "enum": ["open", "done", "all", "overdue", "stale"],
                    "description": "Default: open (includes overdue and stale). stale = open, no due date, from a meeting over two weeks old."},
         "owner": S("'me' = the user's own to-dos; 'unassigned' = no owner; otherwise to-dos whose owner contains this name."),
         "meeting_id": S("Only this meeting."), "query": S("Only to-dos containing all these words."),
         "from_date": S("Only meetings on or after this date, YYYY-MM-DD."), "to_date": S("Only meetings on or before this date, YYYY-MM-DD."),
         "due_before": S("Only to-dos due on or before this date (YYYY-MM-DD); to-dos without a date are left out."),
         "due_after": S("Only to-dos due on or after this date (YYYY-MM-DD)."),
         "priority": {"type": "string", "enum": ["high", "medium", "low"]},
         "sort": {"type": "string", "enum": ["meeting", "due"], "description": "meeting = newest meeting first (default); due = earliest due date first, undated last."},
         "offset": {"type": "integer", "description": "Skip this many (use next_offset from the previous page)."},
         "limit": {"type": "integer", "description": "Default 50, max 500."},
         "fields": {"type": "array", "items": {"type": "string", "enum": list(TODO_FIELDS)},
                    "description": "Only return these fields (todo_id is always included), e.g. [\"task\", \"due_date\", \"status\"]."}}}},
    {"name": "add_todo", "title": "Add to-do", "write": True, "fn": t_add_todo,
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
     "description": "Add a to-do to a meeting. It shows up in Clarie's to-do list and home page. First check list_todos / search for an open "
                    "to-do that already covers the same outcome and update that one instead; one outcome is one to-do (steps go in context); "
                    "word it so it makes sense on its own a week later.",
     "inputSchema": {"type": "object", "required": ["meeting_id", "task"], "properties": {
         "meeting_id": MID, "task": S("What needs to be done."), "owner": S("Who owns it ('me' = the user)."),
         "due": S("Deadline as free text (e.g. 'Friday', 'end of December'); dated from today."), "due_date": S("Deadline as YYYY-MM-DD."),
         "priority": {"type": "string", "enum": ["high", "medium", "low"], "description": "Default: medium."}, "context": S("One sentence on why.")}}},
    {"name": "update_todo", "title": "Update to-do", "write": True, "fn": t_update_todo,
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
     "description": "Check off / reopen a to-do (done) or change its task, owner, due date, priority or context. Only the fields you pass change.",
     "inputSchema": {"type": "object", "required": ["todo_id"], "properties": {
         "todo_id": S("From list_todos / get_meeting, e.g. '20261118-101500#t3fa9c1'."), "done": {"type": "boolean"}, "task": S("New wording."),
         "owner": S("New owner ('me' = the user, '' = unassigned)."), "due": S("New deadline as free text, dated from today ('' = none)."),
         "due_date": S("New deadline as YYYY-MM-DD ('' = none)."), "priority": {"type": "string", "enum": ["high", "medium", "low"]},
         "context": S("New context sentence.")}}},
    {"name": "delete_todo", "title": "Delete to-do", "write": True, "fn": t_delete_todo,
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
     "description": "Delete a to-do. Other to-dos keep their todo_ids.",
     "inputSchema": {"type": "object", "required": ["todo_id"], "properties": {"todo_id": S("From list_todos / get_meeting.")}}},
    {"name": "update_meeting", "title": "Edit meeting notes", "write": True, "fn": t_update_meeting,
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
     "description": "Edit a meeting's title or replace its summary, decisions, risks or open questions. Each list you pass replaces the whole "
                    "section in every language version of the minutes, so call get_meeting first and send the complete new list. "
                    "Sections you don't pass are kept.",
     "inputSchema": {"type": "object", "required": ["meeting_id"], "properties": {
         "meeting_id": MID, "title": S("New meeting title."),
         "summary": {"type": "array", "items": {"type": "string"}, "description": "Summary bullet points."},
         "decisions": {"type": "array", "items": {"type": "string"}}, "risks": {"type": "array", "items": {"type": "string"}},
         "open_questions": {"type": "array", "items": {"type": "string"}}}}},
]
TOOLS += [
    {"name": "get_memory", "title": "What Clarie knows about the user", "annotations": RO, "fn": t_get_memory,
     "description": "Long-term facts about the user (name, role, team, projects, goals, people they work with, preferences), saved from "
                    "earlier conversations. Read it to tailor answers, e.g. to tell which to-dos are the user's.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "remember", "title": "Remember about the user", "write": True, "fn": t_remember,
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
     "description": "Save one lasting fact about the user that will help in future conversations: who they are, their role and team, the "
                    "projects and goals they're working on, people they work with, how they like things written. One short fact per call, "
                    "written from the user's point of view ('The user is ...'). Don't save one-off requests, things already in the meeting "
                    "notes, or sensitive data (passwords, health, finances).",
     "inputSchema": {"type": "object", "required": ["fact"], "properties": {"fact": S("The fact, one sentence.")}}},
    {"name": "forget", "title": "Forget about the user", "write": True, "fn": t_forget,
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
     "description": "Delete a saved fact that is wrong or out of date (memory_id from get_memory).",
     "inputSchema": {"type": "object", "required": ["memory_id"], "properties": {"memory_id": S("e.g. 'm3fa21c'.")}}},
]
TOOL = {t["name"]: t for t in TOOLS}
ARGMAP = {"priority": "priority_", "focus": "focus_"}          # schema name -> Python parameter name

INSTRUCTIONS = """Clarie records and transcribes the user's meetings (Zoom, Teams, Meet...) and writes minutes, to-dos and a list of people.
Use these tools to answer questions about past meetings and to manage the to-dos that came out of them.
- Start with search (for a topic, person or phrase) or list_meetings / list_todos, then get_meeting for the full notes.
- For "what do I need to do": list_todos with focus="list" (sort="due"): the short list Clarie keeps for the user, ranked today / week /
  later. owner="me" gives everything assigned to them by name; status="overdue" what is late.
- Times like "12:34" are positions in the recording. Transcript lines have a speaker when Clarie could tell: "user" (from the
  microphone), a name (read from the meeting app's active-speaker highlight in the video; usually right, may be off at speaker
  changes) or "other". Lines without one: unknown.
- A to-do with resolution "done" / "obsolete" / "merged" was closed (close_reason says why): a later meeting finished or cancelled
  it, or another to-do covers the same outcome.
- Relative deadlines ("tomorrow", "this week") are dated from the meeting's day: use due_date, not today's reading of due.
- To-dos have ids like "<meeting_id>#t3fa9c1"; they don't change when other to-dos are added or deleted.
- Minutes are generated automatically; when quoting them, say they come from Clarie's notes of that meeting.
- get_memory has lasting facts about the user (role, projects, people); save new ones with remember when the user tells you something lasting.
""" + TD.AGENT_RULES


def instructions():
    p = TD.profile()
    if not p["name"]: return INSTRUCTIONS + "\n- The user hasn't set their name in Clarie yet, so few to-dos have them as owner."
    al = f" (also called {', '.join(p['aliases'])})" if p["aliases"] else ""
    return INSTRUCTIONS + f"\n- The user is {p['name']}{al}. Today is {datetime.date.today().isoformat()}."


def visible_tools():
    a = agents.access()
    if a == "off": return []
    return [t for t in TOOLS if a == "rw" or not t.get("write")]


def call_tool(name, args):
    t = TOOL.get(name)
    if not t: raise LookupError(name)
    a = agents.access()
    if a == "off": raise ToolError("Agent access to Clarie is turned off. The user can turn it on in Clarie → Connect.")
    if t.get("write") and a != "rw": raise ToolError("Clarie is connected read-only, so agents can't change meetings or to-dos. The user can allow edits in Clarie → Connect.")
    props = t["inputSchema"].get("properties", {})
    kw = {ARGMAP.get(k, k): v for k, v in (args or {}).items() if k in props and v is not None}
    for r in t["inputSchema"].get("required", []):
        if r not in (args or {}): raise ToolError(f"Missing required argument: {r}")
    return t["fn"](**kw)


# ------------------------------------------------------------------ JSON-RPC over stdio
def result(mid, r): return {"jsonrpc": "2.0", "id": mid, "result": r}


def error(mid, code, msg): return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}


def handle(msg):
    if not isinstance(msg, dict): return error(None, -32600, "Invalid request")
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if method is None: return None                 # a response to something we never send
    if "id" not in msg:                            # notification
        return None
    try:
        if method == "initialize":
            CLIENT["id"] = agents.client_id(CLIENT["arg"], params.get("clientInfo"))
            try: agents.record(CLIENT["id"], seen_only=True)
            except Exception: pass
            pv = params.get("protocolVersion")
            return result(mid, {"protocolVersion": pv if pv in PROTOCOLS else PROTOCOLS[0],
                                "capabilities": {"tools": {"listChanged": False}},
                                "serverInfo": {"name": "clarie", "title": "Clarie", "version": VERSION, "icons": ICONS}, "instructions": instructions()})
        if method == "ping": return result(mid, {})
        if method == "tools/list":
            return result(mid, {"tools": [{k: v for k, v in t.items() if k not in ("fn", "write")} for t in visible_tools()]})
        if method == "tools/call":
            name = params.get("name")
            if name not in TOOL: return error(mid, -32602, f"Unknown tool: {name}")
            try:
                out = call_tool(name, params.get("arguments") or {})
                if not TOOL[name].get("write"):
                    try: agents.record(CLIENT["id"], seen_only=True)
                    except Exception: pass
                return result(mid, {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, separators=(",", ":"))}], "isError": False})
            except (ToolError, TypeError, ValueError) as e:
                return result(mid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
        if method in ("resources/list",): return result(mid, {"resources": []})
        if method in ("resources/templates/list",): return result(mid, {"resourceTemplates": []})
        if method in ("prompts/list",): return result(mid, {"prompts": []})
        return error(mid, -32601, f"Method not found: {method}")
    except Exception as e:
        core.log("mcp error:", repr(e))
        return error(mid, -32603, f"Internal error: {e}")


def send(obj):
    OUT.write(json.dumps(obj, ensure_ascii=False) + "\n"); OUT.flush()


def main():
    sys.stdout = sys.stderr           # anything printed by accident goes to stderr, not into the protocol stream
    for raw in sys.stdin.buffer:
        raw = raw.strip()
        if not raw: continue
        try: msg = json.loads(raw)
        except ValueError:
            send(error(None, -32700, "Parse error")); continue
        if isinstance(msg, list):
            out = [r for r in (handle(x) for x in msg) if r]
            if out: send(out)
        else:
            r = handle(msg)
            if r: send(r)


if __name__ == "__main__":
    main()
