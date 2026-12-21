"""The secretary (todo_sync.py, secretary.py) with a scripted model: a to-do is closed only on what a later meeting said, never for
its age; what a milestone depends on can't fall off the list; the user is asked nothing.

Run: python3 tests/test_secretary.py   (or pytest)"""
import os, sys, json, re, shutil, tempfile, datetime
os.environ["MP_DATA"] = tempfile.mkdtemp(prefix="clarie-test-")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tmpdata
import core, focus, secretary as SE, todo_sync as TS, todos as TD

TODAY = datetime.date.today()
def sid(n): return (TODAY - datetime.timedelta(days=n)).strftime("%Y%m%d") + "-100000"
OLD, NEW = sid(30), sid(1)
SAID = ["Good morning everyone.", "The pricing page copy was published yesterday, so that one is finished.", "We still plan to send the launch checklist next week."]
quiet = lambda *a: None


def setup():
    tmpdata.wipe(core.DATA)        # refuses anything outside the temp directory (never ~/MeetingPilot-Data)
    json.dump({"ui_lang": "en", "profile": {"name": "Ana Ito", "aliases": []}}, open(core.SETTINGS_FILE, "w"))
    def meeting(s, items, lines):
        os.makedirs(core.sdir(s))
        W = lambda f, o: core.write_json(os.path.join(core.sdir(s), f), o)
        W("meta.json", {"id": s, "status": "done", "title": s, "started": f"{s[:4]}-{s[4:6]}-{s[6:8]}T10:00:00"})
        W("todos.json", [dict(task=t, owner=o, due="未指定", priority="中", id=i, done=False) for i, t, o in items])
        W("cues.json", [{"t0": 10 * i, "orig": x} for i, x in enumerate(lines)]); W("minutes.json", {"title": s, "summary": ["Spring launch"]})
    meeting(OLD, [("o1", "Publish the pricing page copy", "未指定"), ("o2", "Send the launch checklist", "Ken"), ("o3", "Order the office plants", "未指定"),
                  ("o4", "Get legal approval for the launch terms", "未指定"), ("o5", "Write the release note", "Ana Ito")], ["hello"])
    meeting(NEW, [("n1", "Draft the launch release note", "Ana Ito")], SAID)


F = {"done": {"work": "Pricing page copy", "state": "done", "how": "published", "quote": SAID[1], "ts": "00:10"}}


def scripted(**reply):
    """core.llm replaced. Each step's reply is a function of {task: ref}; a step without one answers with nothing."""
    steps = {"You read a meeting": "facts", "You bring a team": "match", "You check claims": "verify", "You keep track of what a team": "goals",
             "You judge a team": "triage", "You tidy a person's": "merge", "You are the user's secretary": "edit"}
    calls = []
    def llm(system, user, **kw):
        step = next(v for k, v in steps.items() if system.startswith(k)); calls.append(step)
        refs = {m[2].strip(): m[1] for m in re.finditer(r"^([AT]\d+)\b.*?task: (.*?)(?: \| context:.*)?$", str(user), re.M)}
        return json.dumps(reply[step](refs) if step in reply else {})
    core.llm = llm
    return calls


def todo(s, i): return next(t for t in TD.load(s) if t["id"] == i)
def entry(k): return focus.snapshot()["todos"].get(k) or {}


GOALS = lambda r: {"projects": [{"id": "new", "name": "Spring launch", "outcome": "Launch live", "state": "active", "health": "at_risk", "risk": "Legal",
                                 "milestones": [{"what": "Launch", "date": (TODAY + datetime.timedelta(days=9)).isoformat(), "state": "ahead"}]}]}
def TRIAGE(r):
    v = {"Get legal approval for the launch terms": ("blocks", "nobody"), "Send the launch checklist": ("blocks", "other"), "Order the office plants": ("none", "nobody"),
         "Write the release note": ("moves", "user"), "Draft the launch release note": ("moves", "user"), "Publish the pricing page copy": ("moves", "other")}
    return {"items": [{"ref": ref, "now": "n", "live": "yes", "goal": "p1" if v[t][0] != "none" else "", "value": v[t][0], "who": v[t][1]} for t, ref in r.items()]}


def match_done(r): return {"items": [{"fact": "F1", "todos": [{"ref": r["Publish the pricing page copy"], "effect": "done", "confidence": "high", "reason": "Published."}]}]}


def test_closed_only_on_evidence():
    setup(); scripted(facts=lambda r: {"facts": [F["done"]]}, match=match_done, verify=lambda r: {"items": [{"n": 1, "answer": "yes"}]})
    TS.run(NEW, quiet)
    t = todo(OLD, "o1"); assert t["done"] and t["resolution"] == "done" and t["closed_in"] == NEW
    assert not todo(OLD, "o3")["done"]                        # 30 days old, no owner, no date: still open
    # a quote that isn't in the transcript changes nothing
    setup(); scripted(facts=lambda r: {"facts": [dict(F["done"], quote="Everything on the list was completed by Friday")]}, match=match_done)
    TS.run(NEW, quiet); assert not todo(OLD, "o1")["done"]
    # the second look says the passage doesn't show it: nothing; unclear: kept as a mention for the secretary to weigh, nothing for the user to do
    setup(); scripted(facts=lambda r: {"facts": [F["done"]]}, match=match_done, verify=lambda r: {"items": [{"n": 1, "answer": "no"}]})
    d = TS.run(NEW, quiet); assert not todo(OLD, "o1")["done"] and not d["updates"]
    setup(); scripted(facts=lambda r: {"facts": [F["done"]]}, match=match_done, verify=lambda r: {"items": [{"n": 1, "answer": "unclear"}]})
    d = TS.run(NEW, quiet); assert not todo(OLD, "o1")["done"] and not d["updates"] and d["mentions"][0]["unsure"]
    # finished only by inference (the fact itself says "active"): the same
    setup(); scripted(facts=lambda r: {"facts": [dict(F["done"], state="active")]}, match=match_done, verify=lambda r: {"items": [{"n": 1, "answer": "yes"}]})
    TS.run(NEW, quiet); assert not todo(OLD, "o1")["done"]


def test_no_date_on_either_side():
    setup(); scripted(facts=lambda r: {"facts": [dict(F["done"], state="changed")]},
                      match=lambda r: {"items": [{"fact": "F1", "todos": [{"ref": r["Publish the pricing page copy"], "effect": "update", "confidence": "high", "reason": "x"}]}]})
    assert TS.run(NEW, quiet)["mentions"][0]["state"] == "active"      # an update without a change is only a mention


def test_value_decides_the_list():
    setup(); calls = scripted(goals=GOALS, triage=TRIAGE, edit=lambda r: {       # the model leaves out and merges what it may not
        "list": [{"ref": r[x], "rank": "week", "title": "Write the launch release note", "why": "For the launch"} for x in r if x == "Draft the launch release note"]},
        merge=lambda r: {"merge": [{"into": r["Draft the launch release note"], "from": [r["Write the release note"], r["Send the launch checklist"]], "reason": "Same note"}]})
    ms = focus._meetings(); SE.run(ms, log=quiet)
    assert entry(f"{OLD}#o4")["v"] == "mine"     # blocks a milestone, nobody owns it: on the list though the model left it out
    assert entry(f"{OLD}#o2")["v"] == "follow" and not todo(OLD, "o2")["done"]             # Ken's: on the list, not merged into Ana's
    assert entry(f"{OLD}#o3")["v"] == "none" and not todo(OLD, "o3")["done"]               # serves no goal: off the list, not closed
    assert todo(OLD, "o5")["resolution"] == "merged"
    assert not SE.needs(focus.snapshot(), ms)                                              # nothing left to do


def test_settled_work_leaves_the_list_by_itself():
    def triage(r): return {"items": [dict(x, live="no") if r.get("Write the release note") == x["ref"] else x for x in TRIAGE(r)["items"]]}
    setup(); scripted(goals=GOALS, triage=triage); SE.run(focus._meetings(), log=quiet)
    look = lambda i: focus.look(focus.snapshot(), OLD, todo(OLD, i), True)["focus"]
    assert look("o5") == "none" and not todo(OLD, "o5")["done"]                            # the user's, but settled: off the list, nothing asked
    TD.update(OLD, "o5", owner="Ana Ito", mine=True); assert look("o5") == "mine"          # they take it themselves: it stays


def test_ask_clarie_sees_the_list_first():
    import chat
    setup(); scripted(goals=GOALS, triage=TRIAGE); SE.run(focus._meetings(), log=quiet)
    L = chat.recent_work().split("## Open to-dos")[1].splitlines()[1:]
    on = ["on the user's list" in x for x in L]; assert on[0] and on == sorted(on, reverse=True) and not all(on)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"): fn(); print("ok", name)
