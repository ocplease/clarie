"""The updater's background loop backs off after failed manifest checks instead of trying every 5 minutes forever: offline
for days, or behind a company proxy the backend can never get through, that would be 288 tries a day.

Run: python3 tests/test_updater_backoff.py   (or pytest)"""
import os, sys, tempfile
os.environ["MP_DATA"] = tempfile.mkdtemp(prefix="clarie-test-")   # before core: never the real ~/MeetingPilot-Data
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import updater


def test_retry_backoff():
    # after failed checks: 5, 10, 20, 40, 80 min, then CHECK_EVERY; a success (0 fails) starts over
    m = 60
    assert [updater.retry_wait(n) for n in range(7)] == [updater.CHECK_EVERY, 5 * m, 10 * m, 20 * m, 40 * m, 80 * m, updater.CHECK_EVERY]
    assert updater.retry_wait(10 ** 6) == updater.CHECK_EVERY
    # no fast retry while the dashboard is the one fetching the manifest
    assert updater.retry_wait(1, "browser") == updater.CHECK_EVERY


if __name__ == "__main__":
    test_retry_backoff(); print("ok")
