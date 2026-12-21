"""pytest runs with its own temporary MP_DATA and HOME, set here before any test module imports core: core.DATA falls back to
~/MeetingPilot-Data (the installed app's data) and some tests empty core.DATA. If core.DATA still ends up outside that temporary
folder, the run stops before the first test."""
import os, sys, tempfile
import pytest

ROOT = tempfile.mkdtemp(prefix="clarie-pytest-")
for k, sub in (("MP_DATA", "data"), ("HOME", "home"), ("USERPROFILE", "home")):
    os.makedirs(os.path.join(ROOT, sub), exist_ok=True)
    os.environ[k] = os.path.join(ROOT, sub)
for k in ("APPDATA", "LOCALAPPDATA", "MP_ARCHIVE", "CODEX_HOME"): os.environ.pop(k, None)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tmpdata


@pytest.fixture(scope="session", autouse=True)
def _test_data_is_temporary():
    core = sys.modules.get("core")
    if core is not None:
        try:
            tmpdata.check(core.DATA)
        except RuntimeError as e:
            pytest.exit(f"core.DATA is not a temporary folder: {e}", returncode=3)
    yield
