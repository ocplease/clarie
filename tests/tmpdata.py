"""Keeps the tests away from real Clarie data. Without MP_DATA, core.DATA is ~/MeetingPilot-Data: the folder the installed app
uses. A test that empties core.DATA must only ever empty a folder it made itself under the system temp directory.

conftest.py makes pytest use a fresh temporary MP_DATA and HOME for the whole run; wipe() below also guards the files run as
scripts (python3 tests/test_x.py)."""
import os, shutil, tempfile


def _real(p): return os.path.realpath(os.path.abspath(os.path.expanduser(p)))


def check(path):
    """Raise unless path is a folder inside the system temp directory (never the temp directory itself, never real app data)."""
    p, tmp = _real(path), _real(tempfile.gettempdir())
    if not p.startswith(tmp + os.sep):
        raise RuntimeError(f"refusing to use {path!r} as test data: it is not inside the temp directory {tmp!r}. "
                           f"Set MP_DATA to a temporary folder before core is imported.")
    if os.path.basename(p) == "MeetingPilot-Data":
        raise RuntimeError(f"refusing to use {path!r} as test data: that is the app's data folder name")
    return p


def wipe(path):
    """Empty the test data folder path, after check()."""
    p = check(path)
    for x in os.listdir(p):
        f = os.path.join(p, x); shutil.rmtree(f) if os.path.isdir(f) and not os.path.islink(f) else os.remove(f)
