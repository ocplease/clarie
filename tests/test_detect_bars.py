"""The detection bars ("meeting detected [Not now] [Start]", "Meeting ended? [Keep recording] [Stop & generate notes]")
must not come back after the user answered them. What a click starts (listing windows, the picker, starting or saving a
recording) takes a while, and Detector re-evaluates every second meanwhile; these tests run those ticks in the middle of
each slow step.

Run: python3 tests/test_detect_bars.py   (or pytest)"""
import os, sys, tempfile, time
os.environ["MP_DATA"] = tempfile.mkdtemp(prefix="clarie-test-")   # before core: never the real ~/MeetingPilot-Data
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import detect

detect.active = lambda: True
detect.enabled = lambda: True
detect.cal_enabled = lambda: False
SAVED = {}                                   # "Not now" backoff state, instead of settings.json
detect.load_snoozes = lambda: dict(SAVED)
detect.save_snoozes = lambda s: (SAVED.clear(), SAVED.update(s))
APP = "feishu.exe" if detect.core.IS_WIN else "com.bytedance.macos.feishu"
WIN = [{"id": 1, "bundle": APP, "title": "飞书会议"}]


def make(windows=WIN, start_ok=True, keep_saved=False):
    if not keep_saved: SAVED.clear()
    S = {"sid": None, "stopping": None}
    log = []

    def ticks(n=3):
        for _ in range(n): d.evaluate()

    def list_windows():
        ticks(); return windows

    def start(w, app, title):
        ticks()
        if not start_ok: raise RuntimeError("start failed")
        S["sid"] = "s1"; d.notify_recording_changed(); return "s1"

    def stop():          # like server.stop_live: the recording stays live until live.py has saved it
        ticks(); S["stopping"] = S["sid"]; d.notify_recording_changed(); ticks()

    d = detect.Detector({"recording": lambda: S["sid"], "rec_bundle": lambda: APP if S["sid"] else None,
                         "stopping": lambda: bool(S["sid"]) and S["stopping"] == S["sid"], "stop": stop, "windows": list_windows,
                         "start": start, "open_picker": lambda b: log.append("picker"), "open_url": lambda u: None,
                         "broadcast": lambda e: log.append(e["ev"])})
    d.proc = object()
    d.send = lambda c: log.append(c["cmd"] + ":" + c.get("tag", ""))
    mic(d, on=True)
    return d, S, log


def mic(d, on):
    d.on_event({"ev": "mic", "apps": [{"bundle": APP, "name": "Feishu"}] if on else []})
    if on: d.since[APP] -= detect.START_AFTER + 1


def shows(log, tag): return log.count("show:" + tag)


def app_left_mic(d):
    mic(d, on=False); d.off_since = time.time() - detect.END_AFTER - 1; d.evaluate()


def test_start_then_stop_each_bar_once():
    d, S, log = make(); d.evaluate()
    d.on_click("start", "primary")
    assert S["sid"] == "s1" and shows(log, "start") == 1
    app_left_mic(d)
    assert shows(log, "end") == 1
    d.on_click("end", "primary")
    assert shows(log, "end") == 1 and d.prompt is None          # not again while the recording is saved
    S["sid"] = None; d.notify_recording_changed(); d.evaluate()
    assert d.prompt is None


def test_start_without_an_obvious_window_opens_the_picker_only():
    d, S, log = make(windows=[]); d.evaluate()
    d.on_click("start", "primary")
    for _ in range(5): d.evaluate()
    assert "picker" in log and shows(log, "start") == 1


def test_failed_start_does_not_ask_again():
    d, S, log = make(start_ok=False); d.evaluate()
    d.on_click("start", "primary")
    for _ in range(5): d.evaluate()
    assert "error" in log and shows(log, "start") == 1


def test_not_now_lasts_until_the_app_releases_the_mic():
    d, S, log = make(); d.evaluate()
    d.on_click("start", "secondary")
    for _ in range(5): d.evaluate()
    assert shows(log, "start") == 1
    mic(d, on=False); d.off_mic[APP] -= detect.RELEASE_GRACE + 1
    mic(d, on=True); d.evaluate()                           # the next call
    assert shows(log, "start") == 2


def left_mic_for(d, secs, app=APP):
    mic(d, on=False) if app == APP else d.on_event({"ev": "mic", "apps": []})
    d.off_mic[app] -= secs


def test_not_now_survives_a_short_mic_gap():
    d, S, log = make(); d.evaluate()
    d.on_click("start", "secondary")
    for gap in (2, 30, detect.RELEASE_GRACE - 5):          # mute/unmute, a headset switch, the call's audio restarting
        left_mic_for(d, gap); d.evaluate(); mic(d, on=True)
        for _ in range(3): d.evaluate()
    assert shows(log, "start") == 1


def test_start_bar_stays_up_through_a_short_mic_gap():
    d, S, log = make(); d.evaluate()
    mic(d, on=False); d.evaluate()
    assert d.prompt and d.prompt["tag"] == "start"
    d.off_mic[APP] -= detect.BLIP + 1; d.evaluate()
    assert d.prompt is None


def test_repeated_not_now_backs_off():
    d, S, log = make(); d.evaluate()
    d.on_click("start", "secondary")                        # 1st: this call only
    left_mic_for(d, detect.RELEASE_GRACE + 1); mic(d, on=True); d.evaluate()
    assert shows(log, "start") == 2
    d.on_click("start", "timeout")                          # 2nd (ignored): an hour
    left_mic_for(d, detect.RELEASE_GRACE + 1); mic(d, on=True); d.evaluate()
    assert shows(log, "start") == 2
    assert d.snoozed[APP] - time.time() > 3500


def test_backoff_survives_a_restart():
    d, S, log = make(); d.evaluate()
    d.on_click("start", "secondary")
    left_mic_for(d, detect.RELEASE_GRACE + 1); mic(d, on=True); d.evaluate()
    d.on_click("start", "secondary")                        # quiet for an hour now
    d2, S2, log2 = make(keep_saved=True); d2.evaluate()     # Clarie restarted (or hot-patched) during the call
    assert shows(log2, "start") == 0
    d2.on_click("start", "secondary")                       # no bar, nothing counted
    assert SAVED[APP]["n"] == 2


def test_not_now_clicked_as_the_bar_goes_away_still_counts():
    d, S, log = make(); d.evaluate()
    d.hide()                                                # the bar went away just before the click arrived
    d.on_click("start", "secondary")
    mic(d, on=True); d.evaluate()
    assert shows(log, "start") == 1 and SAVED[APP]["n"] == 1


def test_unanswered_start_bar_times_out_like_not_now():
    d, S, log = make(); sent = []
    send = d.send; d.send = lambda c: (sent.append(c), send(c))
    d.evaluate()
    assert sent[-1]["timeout"] == detect.BAR_TIMEOUT and sent[-1]["brand"].endswith("logo.png")
    d.on_click("start", "timeout")                          # the bar's countdown ran out
    for _ in range(5): d.evaluate()
    assert shows(log, "start") == 1 and S["sid"] is None
    d.on_click("start", "primary"); assert S["sid"] is None  # a late click on a bar that's gone does nothing


def test_end_bar_waits_for_an_answer():
    d, S, log = make(); sent = []
    d.evaluate(); d.on_click("start", "primary")
    send = d.send; d.send = lambda c: (sent.append(c), send(c))
    app_left_mic(d)
    assert [c for c in sent if c.get("tag") == "end"][0]["timeout"] == 0


def test_keep_recording_is_not_asked_again():
    d, S, log = make(); d.evaluate()
    d.on_click("start", "primary")
    app_left_mic(d)
    d.on_click("end", "secondary")
    for _ in range(5): d.evaluate()
    assert shows(log, "end") == 1


def test_recording_an_app_that_never_used_the_mic_is_not_ended():
    d, S, log = make(); mic(d, on=False)
    S["sid"] = "s1"; d.notify_recording_changed(); d.evaluate()           # a video in the browser, started from the picker
    d.off_since = time.time() - detect.END_AFTER - 1; d.evaluate()
    assert shows(log, "end") == 0
    mic(d, on=True); app_left_mic(d)                                       # it joins a call after all, then leaves it
    assert shows(log, "end") == 1


# ---------------------------------------------------------------- only a meeting asks (Detector.is_call)
W = detect.core.IS_WIN
IME = "sogouimebroker.exe" if W else "com.sogou.inputmethod.sogou"      # voice typing in an input method
CHAT = "weixin.exe" if W else "com.tencent.xinWeChat"                   # voice messages
BROWSER = "chrome.exe" if W else "com.google.Chrome"


def asks(bundle, held, windows=(), events=()):
    """Whether the start bar shows for `bundle` after it has held the mic for `held` seconds."""
    d, S, log = make()
    d.h["windows"] = lambda: list(windows)       # no ticks inside: the tick thread waits on the lock in the app
    d.on_event({"ev": "mic", "apps": [{"bundle": bundle, "name": bundle}]})
    d.since[bundle] = time.time() - held
    d.events = list(events)
    d.evaluate()
    return shows(log, "start") == 1


def test_call_app_asks():
    assert asks(APP, 3)


def test_other_app_on_the_mic_does_not_ask():
    assert not asks(IME, 60)


def test_other_app_asks_during_a_calendar_meeting():
    now = time.time()
    ev = {"id": "e1", "title": "Weekly", "start": now - 60, "end": now + 1800, "meeting": True, "apps": set(), "provider": ""}
    assert asks(IME, 3, events=[ev])


def test_voice_message_does_not_ask_a_call_does():
    assert not asks(CHAT, 8)
    assert not asks(CHAT, 55)                                # a long voice message, voice typing: no call window
    assert asks(CHAT, detect.CHAT_AFTER + 1, windows=[{"id": 3, "bundle": CHAT, "title": "语音通话"}])
    assert asks(CHAT, detect.VOICE_MAX + 1)                  # longer than any voice message: a call


def test_browser_asks_only_with_a_meeting_tab():
    assert not asks(BROWSER, 30, windows=[{"id": 2, "bundle": BROWSER, "title": "Gmail - Google Chrome"}])
    assert asks(BROWSER, 3, windows=[{"id": 2, "bundle": BROWSER, "title": "Meet - abc-defg-hij - Google Chrome"}])


if __name__ == "__main__":
    tests = [(k, f) for k, f in sorted(globals().items()) if k.startswith("test_")]
    for k, f in tests: f(); print("ok  ", k)
    print(len(tests), "passed")
