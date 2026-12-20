"""Clarie's long-term memory about the user: short facts that outlast a single meeting (who they are, their role and team,
the projects and goals they are working on, the people they work with, how they like things written).

Agents save facts with the remember tool (Ask Clarie, or any agent connected over MCP) when the user tells them something
lasting; the user sees and deletes them in Settings → Memory. Every Ask Clarie prompt includes them, so answers are tailored
("my to-dos", "the launch I'm running"). Stored in MP_DATA/.memory.json; settings.json "memory": false turns it off."""
import os, re, uuid, datetime
import core

FILE = os.path.join(core.DATA, ".memory.json")
MAX_FACTS = 80
MAX_LEN = 300


def enabled(): return core.settings().get("memory", True) is not False


def set_enabled(on): core.save_settings(memory=bool(on)); return bool(on)


def _read():
    try:
        import json
        d = json.load(open(FILE, encoding="utf-8"))
        return [f for f in d.get("facts", []) if isinstance(f, dict) and f.get("id") and isinstance(f.get("text"), str)]
    except Exception:
        return []


def facts(): return _read()


def _norm(s): return re.sub(r"[\s\W_]+", "", (s or "").lower())


def add(text, source="clarie", session=None):
    """Save one fact (deduplicated). Returns the saved fact; the oldest facts go once there are more than MAX_FACTS."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:MAX_LEN]
    if not text: raise ValueError("the fact is empty")
    with core.data_lock():
        fs = _read()
        same = next((f for f in fs if _norm(f["text"]) == _norm(text)), None)
        if same: return same
        f = {"id": "m" + uuid.uuid4().hex[:6], "text": text, "t": datetime.datetime.now().isoformat(timespec="seconds"), "source": source}
        if session: f["session"] = session
        fs = (fs + [f])[-MAX_FACTS:]
        core.write_json(FILE, {"facts": fs})
    return f


def remove(fid):
    with core.data_lock():
        fs = _read(); gone = next((f for f in fs if f["id"] == fid), None)
        if gone: core.write_json(FILE, {"facts": [f for f in fs if f["id"] != fid]})
    return gone


def clear():
    with core.data_lock(): core.write_json(FILE, {"facts": []})


def prompt_block():
    """The facts as a prompt section ("" when memory is off or empty)."""
    if not enabled(): return ""
    fs = _read()
    return ("\n".join(f"- [{f['id']}] {f['text']}" for f in fs)) if fs else ""
