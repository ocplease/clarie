"""meta.json and settings.json are written by several processes at once (the server and its share sync, live.py, post.py, every
agent's MCP server): each change is made under core.data_lock and the file replaced atomically, so no change is lost and no
reader ever sees half a file (which used to make a meeting drop out of the list, or reset every setting).

Run: python3 tests/test_concurrent_writes.py   (or pytest)"""
import json, os, subprocess, sys, tempfile, threading
os.environ["MP_DATA"] = DATA = tempfile.mkdtemp(prefix="clarie-test-")
BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend")
sys.path.insert(0, BACKEND)
import core

SID = "20261220-100000"
WRITERS, EACH = 4, 60

CHILD = """
import sys; sys.path.insert(0, %r)
import core
w = int(sys.argv[1])
for i in range(%d):
    core.update_meta(%r, **{f"w{w}_{i}": i}, stages={f"s{w}": {"pct": i}})
    core.save_settings(**{f"w{w}_{i}": i})
"""


def test_no_lost_or_torn_writes():
    os.makedirs(core.sdir(SID), exist_ok=True)
    core.update_meta(SID, id=SID, status="processing")
    code = CHILD % (BACKEND, EACH, SID)
    procs = [subprocess.Popen([sys.executable, "-c", code, str(w)], env=dict(os.environ)) for w in range(WRITERS)]
    torn, stop = [], threading.Event()

    def reader():               # what list_sessions / settings() see while the writers run
        while not stop.is_set():
            for f in (os.path.join(core.sdir(SID), "meta.json"), core.SETTINGS_FILE):
                try: json.load(open(f, encoding="utf-8"))
                except FileNotFoundError: pass
                except ValueError: torn.append(f)
    th = threading.Thread(target=reader, daemon=True); th.start()
    try: codes = [p.wait(120) for p in procs]
    finally: stop.set(); th.join()
    assert codes == [0] * WRITERS, f"a writer failed: {codes}"
    m, s = core.read_meta(SID), core.settings()
    missing_m = [f"w{w}_{i}" for w in range(WRITERS) for i in range(EACH) if f"w{w}_{i}" not in m]
    missing_s = [f"w{w}_{i}" for w in range(WRITERS) for i in range(EACH) if f"w{w}_{i}" not in s]
    assert not torn, f"a reader saw half a file {len(torn)} times"
    assert not missing_m and not missing_s, (len(missing_m), len(missing_s))
    assert m["status"] == "processing" and len(m["stages"]) == WRITERS
    assert not [f for f in os.listdir(core.sdir(SID)) if f.endswith(".tmp")]


def test_data_lock_is_reentrant():
    with core.data_lock():
        core.update_meta(SID, nested=True)          # update_meta takes the lock too
        core.save_settings(nested=True)
    assert core.read_meta(SID)["nested"] and core.settings()["nested"]


def test_archive_index():
    core.ARCHIVE = tempfile.mkdtemp()
    core.update_archive_index(add="| 2026-12-02 | B | 10:00 | [b.md](b.md) | `-` |")
    core.update_archive_index(add="| 2026-12-01 | A | 10:00 | [a.md](a.md) | `-` |")
    core.update_archive_index(drop=["b"])
    rows = [l for l in open(os.path.join(core.ARCHIVE, "README.md"), encoding="utf-8").read().splitlines() if l.startswith("| 2026")]
    assert rows == ["| 2026-12-01 | A | 10:00 | [a.md](a.md) | `-` |"]


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"): f(); print("ok", k)
