"""Sharing a meeting (share.py) against a fake cloud that behaves like the real one (to-dos merge field by field, every change
moves a version, notes are saved against the version they started from): what others change on the web comes down into
the meeting's files, what the owner changes here goes up, and neither side's edit is lost.

Run: python3 tests/test_share.py   (or pytest)"""
import os, sys, json, shutil, tempfile, copy
os.environ["MP_DATA"] = tempfile.mkdtemp(prefix="clarie-test-")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import core, notes, share
import todos as TD

SID = "20261220-100000"
MID = "11111111-1111-1111-1111-111111111111"


class Cloud:
    """The parts of mp-share and the mp_* functions share.py uses, kept in memory."""
    def __init__(self):
        self.m = None; self.todos = {}; self.docs = {}; self.rev = 0; self.title = ""; self.conflict_next = False
        self.calls = []; self.members = [{"role": "owner", "status": "active"}]; self.gone = False

    def bump(self): self.rev += 1

    def rpc(self, name, **a):
        self.calls.append(name)
        if name == "mp_share_get":
            if self.gone: raise share.ShareError(400, "NOT_A_MEMBER")
            return {"meeting": {"id": MID, "title": self.title, "include": {"notes": True, "todos": True}}, "role": "owner",
                    "members": copy.deepcopy(self.members),
                    "docs": {l: dict(d) for l, d in self.docs.items()},
                    "todos": [dict(copy.deepcopy(t["data"]), id=i, _version=t["v"]) for i, t in self.todos.items() if not t["del"]]}
        if name == "mp_todo_save":
            t = self.todos.get(a["p_todo_id"])
            ch = dict(a["p_changes"]); dele = ch.pop("_deleted", False)
            if t is None:
                if dele: return {"deleted": True}
                t = self.todos[a["p_todo_id"]] = {"data": {}, "v": 0, "del": False}
            t["data"].update(ch); t["v"] += 1; t["del"] = t["del"] or dele; self.bump()
            return dict(copy.deepcopy(t["data"]), id=a["p_todo_id"], _version=t["v"], _deleted=t["del"])
        if name == "mp_title_save":
            self.title = a["p_title"]; self.bump(); return {"title": self.title}
        if name == "mp_share_changes":
            return {"rev": self.rev, "meetings": [{"local_sid": SID}] if self.rev > a["p_since"] else []}
        raise AssertionError(name)

    def call(self, action, **b):
        self.calls.append(action)
        if action == "publish":
            snap = b["snapshot"]; self.title = self.title or snap["title"]
            for l, d in (snap.get("docs") or {}).items(): self.docs.setdefault(l, {"content": d, "version": 1})
            for t in snap.get("todos") or []:
                self.todos[t["id"]] = {"data": {k: v for k, v in t.items() if k != "id"}, "v": 1, "del": False}
            self.bump(); return {"id": MID, "url": "https://clarie.card0.app/m/" + MID}
        if action == "doc_save":
            d = self.docs.get(b["lang"]) or {"content": "", "version": 0}
            if d["version"] != b["base_version"]:
                if self.conflict_next:
                    self.conflict_next = False
                    raise share.ShareError(409, "CONFLICT", {"error": "CONFLICT", "latest": dict(d)})
                # (the real mp-share merges here; this fake only needs to show the merged text coming back)
                b["content"] = d["content"] + "\n" + b["content"]
            self.docs[b["lang"]] = {"content": b["content"], "version": d["version"] + 1}; self.bump()
            return dict(self.docs[b["lang"]], merged=False)
        raise AssertionError(action)

    # what people do on the web
    def web_todo(self, tid, **ch): self.rpc("mp_todo_save", p_meeting=MID, p_todo_id=tid, p_changes=ch)
    def web_doc(self, lang, text):
        d = self.docs[lang]; self.docs[lang] = {"content": text, "version": d["version"] + 1}; self.bump()


C = Cloud()
share.rpc, share.call = C.rpc, C.call


def setup():
    for x in os.listdir(core.DATA):
        p = os.path.join(core.DATA, x); shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    json.dump({"ui_lang": "en", "profile": {"name": "Alice Chen", "aliases": []}}, open(core.SETTINGS_FILE, "w"))
    os.makedirs(core.sdir(SID))
    W = lambda f, o: core.write_json(os.path.join(core.sdir(SID), f), o)
    W("meta.json", {"id": SID, "status": "done", "title": "Weekly sync", "started": "2026-12-20T10:00:00", "base_lang": "en", "duration": 1800})
    items = [dict(task="Send the release notes", owner="Carol", due="Friday", priority="中", id="t0000a1", done=False),
             dict(task="Book the demo room", owner="Bob", due="未指定", priority="中", id="t0000a2", done=False),
             dict(task="Order the plants", owner="未指定", due="未指定", priority="低", id="t0000a3", done=False)]
    W("todos.json", items)
    W("minutes.json", {"title": "Weekly sync", "summary": ["Ship 2.0"], "action_items": [{k: t[k] for k in ("task", "owner", "due", "priority")} for t in items]})
    W("cues.json", [{"t0": 1.5, "t1": 3, "orig": "Let's ship on Friday", "who": "Alice"}])
    notes.save(SID, "## Summary\n\nShip 2.0 on Friday.\n\n## Next\n\nWrite docs.", lang="en")


def todo(tid): return next((t for t in TD.load(SID) if t["id"] == tid), None)
def doc(): return share.local_docs(SID)["en"]


def test_share_and_sync_both_ways():
    setup()
    s = share.publish(SID)
    assert s["id"] == MID
    assert share.sync(SID) is False, "nothing to change right after sharing"
    assert C.docs["en"]["content"].startswith("## Summary") and len(C.todos) == 3 and C.title == "Weekly sync"
    n = len(C.calls); share.sync(SID)
    assert [c for c in C.calls[n:] if c != "mp_share_get"] == [], "in step: no writes"

    # On the web: Carol ticks her to-do, Bob adds one and deletes one, someone renames the meeting and edits the notes.
    C.web_todo("t0000a1", done=True)
    C.web_todo("tweb001", task="Write the FAQ", done=False)
    C.web_todo("t0000a3", _deleted=True)
    C.title = "Weekly sync (Dec 20)"; C.bump()
    C.web_doc("en", "## Summary\n\nShip 2.0 on Friday.\n\n## Next\n\nWrite docs.\nRecord the demo.")
    assert share.sync(SID) is True
    assert todo("t0000a1")["done"] is True, "ticked on the web"
    assert todo("tweb001")["task"] == "Write the FAQ" and todo("tweb001")["added_by"] == "shared", "added on the web"
    assert todo("t0000a3") is None, "deleted on the web"
    mn = json.load(open(os.path.join(core.sdir(SID), "minutes.json")))
    assert [a["task"] for a in mn["action_items"]] == [t["task"] for t in TD.load(SID)], "minutes stay aligned with the to-dos"
    assert core.read_meta(SID)["title"] == "Weekly sync (Dec 20)"
    assert doc().endswith("Record the demo."), "notes edited on the web"

    # Here and there at once, on the same to-do: the owner rewords it, Bob sets the due date. Both stay.
    TD.update(SID, "t0000a2", task="Book the big demo room")
    C.web_todo("t0000a2", due="Thursday")
    share.sync(SID)
    t = todo("t0000a2")
    assert (t["task"], t["due"]) == ("Book the big demo room", "Thursday"), t
    assert C.todos["t0000a2"]["data"]["task"] == "Book the big demo room"

    # The owner adds and deletes here; renames; edits the notes.
    TD.add(SID, "Send the survey", owner="me")
    added = TD.load(SID)[-1]["id"]
    TD.delete(SID, "tweb001")
    core.update_meta(SID, title="Weekly sync — launch", title_set=True)
    notes.save(SID, doc() + "\nPublish the post.", lang="en")
    share.sync(SID)
    assert C.todos[added]["data"]["task"] == "Send the survey"
    assert C.todos["tweb001"]["del"] is True
    assert C.title == "Weekly sync — launch"
    assert C.docs["en"]["content"].endswith("Publish the post.")
    n = len(C.calls); share.sync(SID)
    assert [c for c in C.calls[n:] if c != "mp_share_get"] == [], "in step again"

    # Notes edited both here and there since the last sync: the cloud merges (the fake: appends) and that comes back.
    C.web_doc("en", "## Summary\n\nTheirs.")
    notes.save(SID, "## Summary\n\nMine.", lang="en")
    share.sync(SID)
    assert doc() == "## Summary\n\nTheirs.\n## Summary\n\nMine.", doc()

    # A real conflict: theirs becomes the shared text, the owner's is kept beside it.
    C.web_doc("en", "Theirs again.")
    notes.save(SID, "Mine again.", lang="en")
    C.conflict_next = True
    share.sync(SID)
    assert doc() == "Theirs again."
    assert open(os.path.join(core.sdir(SID), "notes.en.mine.md"), encoding="utf-8").read() == "Mine again."

    # Stopped sharing from the web: the meeting here forgets it and keeps everything.
    C.gone = True
    share.sync(SID)
    assert share.info(SID) is None and todo("t0000a1")["done"] is True


def test_snapshot():
    setup()
    s = share.snapshot(SID)
    assert s["local_sid"] == SID and s["base_lang"] == "en" and s["duration_s"] == 1800
    assert s["started"].startswith("2026-12-20T10:00:00") and s["started"][19] in "+-", s["started"]
    assert s["cues"] == [{"t0": 1.5, "t1": 3, "orig": "Let's ship on Friday", "who": "Alice"}]
    assert s["docs"]["en"].startswith("## Summary") and s["minutes"]["en"]["summary"] == ["Ship 2.0"]


def test_ids_from_the_web_must_be_ids():
    """Other people's clients pick the ids of the to-dos they add, and ids end up in the dashboard's markup: one that isn't a
    plain token is never written here."""
    setup(); C.__init__()
    share.publish(SID); share.sync(SID)
    evil = "x');alert(document.domain);('"
    C.web_todo(evil, task="Click me", done=False)
    C.web_todo("tweb002", task="Fine", done=False)
    share.sync(SID)
    ids = [t["id"] for t in TD.load(SID)]
    assert evil not in ids and "tweb002" in ids, ids
    try: TD.upsert(SID, evil, {"task": "x"}); raise AssertionError("upsert took an invalid id")
    except ValueError: pass
    # a to-do that already has such an id (written before this check) gets a fresh one when read
    items = json.load(open(os.path.join(core.sdir(SID), "todos.json")))
    items[0]["id"] = evil; core.write_json(os.path.join(core.sdir(SID), "todos.json"), items)
    assert all(TD.valid_id(t["id"]) for t in TD.load(SID))


def test_every_local_edit_is_announced():
    """The dashboard, Ask Clarie, to-do sync and agents all change to-dos and notes; each change reaches core.changed, which the
    server hooks to share.kick so a shared meeting goes up soon (it used to wait for the next change made in the dashboard)."""
    import mcp_server, todo_sync
    setup(); seen = []
    core.on_change.append(seen.append)
    try:
        TD.add(SID, "Write the FAQ"); TD.update(SID, "t0000a1", done=True); TD.delete(SID, "t0000a2")
        notes.save(SID, "New notes", lang="en")
        mcp_server.t_update_meeting(SID, summary=["Shipped"])
        TD.update(SID, "t0000a3", done=True, resolution="done", closed_by="ai", closed_in=SID)
        todo_sync.undo(SID, {"sid": SID, "id": "t0000a3", "action": "done", "before": {"done": False}})
    finally: core.on_change.remove(seen.append)
    assert seen == [SID] * 7, seen


if __name__ == "__main__":
    test_snapshot(); test_share_and_sync_both_ways(); test_ids_from_the_web_must_be_ids(); test_every_local_edit_is_announced()
    print("share tests passed")
