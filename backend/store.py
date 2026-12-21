"""Meetings on disk, as every part of Clarie reads them: one folder per meeting in MP_DATA (the folder name is the meeting id)
with its meta.json and the meeting's other files. The server, the MCP server (one process per agent), chat, focus, share and
to-do sync all list and read meetings through here, so they agree on what a meeting is (folders starting with "." are Clarie's
own, a folder without a readable meta.json isn't a meeting) and in what order they come (newest first).

meta.json is kept in memory until the file changes (its mtime and size; every writer replaces the file, see core.update_meta),
because the list is read on every page refresh. What meta() and meetings() return must not be changed in place."""
import json, os, threading
import core

_cache, _lock = {}, threading.Lock()


def meta(sid):
    """The meeting's meta.json, or None."""
    try: st = os.stat(os.path.join(core.sdir(sid), "meta.json"))
    except OSError:
        with _lock: _cache.pop(sid, None)
        return None
    key = (st.st_mtime_ns, st.st_size)
    with _lock: hit = _cache.get(sid)
    if hit and hit[0] == key: return hit[1]
    m = core.read_meta(sid)
    if m is not None:
        with _lock: _cache[sid] = (key, m)
    return m


def ids():
    """Every folder in MP_DATA that could be a meeting."""
    try: names = os.listdir(core.DATA)
    except OSError: return []
    return [d for d in names if not d.startswith(".") and os.path.isdir(core.sdir(d))]


def meetings():
    """Every meeting's meta (a copy, with "id" set to its folder), newest first."""
    out = []
    for d in ids():
        m = meta(d)
        if m: out.append(dict(m, id=m.get("id") or d))
    out.sort(key=lambda m: (m.get("started") or "", m["id"]), reverse=True)
    return out


def read_json(sid, name, default=None):
    """A JSON file of the meeting (minutes.json, cues.json, todos.json...), or default when it is missing or unreadable."""
    try:
        with open(os.path.join(core.sdir(sid), name), encoding="utf-8") as f: return json.load(f)
    except Exception: return default
