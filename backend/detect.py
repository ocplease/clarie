"""Meeting detection and calendar reminders: a small bar offers to record when a meeting starts, and to stop when it ends.

bin/detect (src/detect.swift) reports which apps are using the microphone (Zoom, Teams, a browser running Meet, FaceTime,
Slack...), reads upcoming events from the macOS Calendar, and draws the bar; this module decides what the bar says and
what a click does:
- calendar: shortly before a meeting (one with a meeting link or other people) -> "Weekly sync · starts in 1 min
  [Dismiss] [Join & record]". Join opens the meeting link; the recording then starts by itself once the meeting app opens
  the microphone, and is named after the event.
- a meeting app keeps the mic open for a couple of seconds while nothing is recording -> "Zoom meeting detected  [Not now] [Start]"
  (named after the calendar event happening now, if any). Only a meeting asks (is_call): a call app; a chat app that also
  records voice messages once it has held the mic for CHAT_AFTER with a call window open, or for VOICE_MAX without one; a
  browser with a meeting tab in front (window title) or during a calendar meeting; any other app (input methods' voice typing, recorders, dictation...) only during a calendar meeting.
  Start finds that app's meeting window and records it; if the window isn't obvious (several browser windows...), Clarie comes forward with the picker open and that app preselected.
- the recorded app stops using the mic for a while -> "Meeting ended?  [Keep recording] [Stop & generate notes]"
  (not for an app that never used it during the recording: a video, a webinar you only listen to...)
"Not now" (or letting the bar time out) quiets an app for the rest of that call: until it has been off the mic for RELEASE_GRACE
(a mute or a device switch is not a new call). Asked again and dismissed again within a day, it stays quiet for an hour, then
until midnight (SNOOZE_BACKOFF), and these survive a restart (settings.json "detect_snooze").
Settings: settings.json "auto_detect", "cal_remind", "remind_before"."""
import os, json, re, threading, subprocess, time, datetime
import core

START_AFTER = 2.0       # seconds an app must hold the mic before we ask (skips a quick mic check)
CHAT_AFTER = 15.0       # chat apps also use the mic for voice messages: a call holds it longer
VOICE_MAX = 65.0        # ...but a voice message lasts at most 60 s: without a call window, a chat app asks only after this
RELEASE_GRACE = 120.0   # an app off the mic for less than this is still on the same call (mute, device switch, audio restart)
BLIP = 5.0              # an unanswered start bar stays up through mic gaps shorter than this
SNOOZE_BACKOFF = [0, 3600]   # a 2nd "Not now" for the same app within SNOOZE_WINDOW: quiet 1 h; a 3rd or later: until midnight
SNOOZE_WINDOW = 24 * 3600
END_AFTER = 10.0        # seconds the recorded app has been off the mic before we ask whether the meeting ended
EARLY = 10 * 60         # a calendar meeting counts as "now" from 10 min before its start until its end
LATE_REMIND = 5 * 60    # still remind about a meeting that started up to 5 min ago (e.g. Clarie was just opened)
BAR_TIMEOUT = 30        # seconds the "start" / "remind" bar waits for a click before it goes away (= "Not now" / "Dismiss")
BRAND = os.path.join(core.ROOT, "web", "logo.png")      # Clarie's icon on the bar's button
# apps whose mic use means a call; other apps get a softer "is using your microphone" prompt
MEETING_APPS = {"us.zoom.xos": "Zoom", "com.microsoft.teams2": "Teams", "com.microsoft.teams": "Teams", "com.cisco.webexmeetingsapp": "Webex",
                "com.cisco.webex.meetings": "Webex", "com.tinyspeck.slackmacgap": "Slack", "com.apple.FaceTime": "FaceTime",
                "com.tencent.meeting": "腾讯会议", "com.tencent.xinWeChat": "WeChat", "com.electron.lark": "Lark", "com.bytedance.macos.feishu": "飞书",
                "com.alibaba.DingTalkMac": "DingTalk", "com.hnc.Discord": "Discord", "net.whatsapp.WhatsApp": "WhatsApp", "com.skype.skype": "Skype",
                "com.google.Chrome": "Chrome", "com.apple.Safari": "Safari", "com.microsoft.edgemac": "Edge", "company.thebrowser.Browser": "Arc",
                "org.mozilla.firefox": "Firefox", "com.brave.Browser": "Brave"}
BROWSERS = {"com.google.Chrome", "com.apple.Safari", "com.microsoft.edgemac", "company.thebrowser.Browser", "org.mozilla.firefox", "com.brave.Browser"}
if core.IS_WIN:      # windows/helpers/detect.py names apps by their lowercase exe name
    MEETING_APPS = {"zoom.exe": "Zoom", "ms-teams.exe": "Teams", "teams.exe": "Teams", "webexmta.exe": "Webex", "ciscocollabhost.exe": "Webex",
                    "atmgr.exe": "Webex", "slack.exe": "Slack", "wemeetapp.exe": "腾讯会议", "weixin.exe": "WeChat", "wechat.exe": "WeChat",
                    "lark.exe": "Lark", "feishu.exe": "飞书", "dingtalk.exe": "DingTalk", "discord.exe": "Discord", "whatsapp.exe": "WhatsApp",
                    "skype.exe": "Skype", "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "brave.exe": "Brave",
                    "arc.exe": "Arc", "opera.exe": "Opera", "welink.exe": "WeLink", "telegram.exe": "Telegram"}
    BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "arc.exe", "opera.exe"}
# chat apps whose mic use may be a voice message rather than a call (CHAT_AFTER)
VOICE_NOTES = {"com.tencent.xinWeChat", "net.whatsapp.WhatsApp", "com.hnc.Discord", "com.tinyspeck.slackmacgap", "ru.keepcoder.Telegram",
               "weixin.exe", "wechat.exe", "whatsapp.exe", "discord.exe", "slack.exe", "telegram.exe"}
# window titles of a meeting in progress (apps and browser tabs)
MEETING_TITLE = re.compile(r"\b(meeting|meet|teams|webex|huddle|call|whereby|jitsi)\b|ミーティング|通话|会议|會議|会議|通話", re.I)
# apps that use the mic without a call: never prompt for them
IGNORE = {"local.meetingpilot", "clarie.exe", "soundrecorder.exe", "voicerecorder.exe", "obs64.exe", "audacity.exe", "com.apple.VoiceMemos", "com.apple.dt.Xcode", "com.apple.Siri", "com.apple.garageband10", "com.apple.logic10",
          "com.apple.QuickTimePlayerX", "com.apple.PhotoBooth", "com.apple.Dictation"}
CALENDAR_APP = {"bundle": "com.apple.iCal", "name": "Calendar", "path": "/System/Applications/Calendar.app"}

# meeting links in an event's URL, location or notes: (pattern, provider, apps that run it)
LINKS = [
    (r"https://[\w.-]*zoom\.(?:us|com|com\.cn)/(?:j|my|w|s)/[^\s<>\"')\]]+", "Zoom", {"us.zoom.xos"}),
    (r"https://meet\.google\.com/[a-z]{3,4}-[a-z]{3,4}-[a-z]{3,4}", "Google Meet", BROWSERS),
    (r"https://teams\.(?:microsoft|live)\.com/(?:l/meetup-join|meet)/[^\s<>\"')\]]+", "Teams", {"com.microsoft.teams2", "com.microsoft.teams"} | BROWSERS),
    (r"https://[\w.-]+\.webex\.com/[^\s<>\"')\]]+", "Webex", {"com.cisco.webexmeetingsapp", "com.cisco.webex.meetings"} | BROWSERS),
    (r"https://(?:meeting\.tencent\.com|voovmeeting\.com)/[^\s<>\"')\]]+", "腾讯会议", {"com.tencent.meeting"} | BROWSERS),
    (r"https://vc\.(?:feishu\.cn|larksuite\.com)/j/\d+", "飞书", {"com.electron.lark", "com.bytedance.macos.feishu"} | BROWSERS),
    (r"https://meeting\.dingtalk\.com/[^\s<>\"')\]]+", "钉钉", {"com.alibaba.DingTalkMac"} | BROWSERS),
    (r"https://(?:app\.slack\.com/huddle|whereby\.com|meet\.jit\.si)/[^\s<>\"')\]]+", "", BROWSERS | {"com.tinyspeck.slackmacgap"}),
]

# AI note-takers, dictation and noise-cancelling tools also hold the mic during a call. They aren't the call: recording
# their window captures no meeting audio (Granola has none of its own), so never offer them. Matched on bundle id or app name.
NOT_A_CALL = ("granola", "otter", "fireflies", "fathom", "tldv", "tl;dv", "krisp", "superwhisper", "wispr", "macwhisper",
              "whisper", "rewind", "limitless", "aiko", "voiceink", "talktastic", "notta", "jamie", "bluedot", "circleback", "read.ai")


def ignored(a):
    b = a.get("bundle") or ""
    if b in IGNORE: return True
    if b in MEETING_APPS: return False
    s = (b + " " + (a.get("name") or "") + " " + os.path.basename(a.get("path") or "")).lower()
    return any(k in s for k in NOT_A_CALL)

TEXT = {
    "zh": dict(detected="检测到会议", mic="{0} 正在使用麦克风", sub="用 Clarie 录制:实时字幕、纪要和待办", start="开始录制", later="暂不",
               ev="录制「{0}」?", ev_sub="检测到 {0} 会议", end="会议结束了吗?", end_sub="{0} 已停止使用麦克风", stop="停止并生成纪要", keep="继续录制",
               soon="{0} 分钟后开始", now="现在开始", join="加入并录制", arm="开始时录制", dismiss="忽略"),
    "en": dict(detected="Meeting detected", mic="{0} is using your microphone", sub="Record with Clarie for live subtitles, notes and to-dos", start="Start recording",
               later="Not now", ev="Record “{0}”?", ev_sub="{0} meeting detected", end="Meeting ended?", end_sub="{0} stopped using the microphone",
               stop="Stop & generate notes", keep="Keep recording", soon="Starts in {0} min", now="Starting now", join="Join & record",
               arm="Record when it starts", dismiss="Dismiss"),
    "ja": dict(detected="会議を検出しました", mic="{0} がマイクを使用中です", sub="Clarie で録画:リアルタイム字幕・議事録・To-do", start="録画を開始", later="今はしない",
               ev="「{0}」を録画しますか?", ev_sub="{0} の会議を検出しました", end="会議は終わりましたか?", end_sub="{0} がマイクの使用を終了しました",
               stop="停止して議事録を作成", keep="録画を続ける", soon="{0} 分後に開始", now="まもなく開始", join="参加して録画", arm="開始したら録画", dismiss="閉じる"),
}


def load_snoozes():
    s = core.settings().get("detect_snooze")
    return s if isinstance(s, dict) else {}


def save_snoozes(s): core.save_settings(detect_snooze=s)


def enabled(): return core.settings().get("auto_detect", True) is not False


def cal_enabled(): return core.settings().get("cal_remind", True) is not False


def remind_before():
    v = core.settings().get("remind_before", 1)
    return v if v in (0, 1, 2, 5, 10) else 1


def helper(): return core.helper("detect")


def available(): return os.path.isfile(helper()[-1]) and (core.IS_WIN or os.access(helper()[-1], os.X_OK))


def active(): return available() and (enabled() or cal_enabled())


def app_name(a): return MEETING_APPS.get(a.get("bundle")) or a.get("name") or a.get("bundle") or "?"


def _ts(s):
    try: return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError: return None


def hhmm(ts): return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")


def meeting_link(e):
    """(link, provider, apps) for the first known meeting link in the event's URL, location or notes."""
    for field in ("url", "location", "notes"):
        txt = e.get(field) or ""
        for pat, prov, apps in LINKS:
            m = re.search(pat, txt, re.I)
            if m: return m.group(0).rstrip(".,;"), prov, apps
    return None, "", set()


def parse_event(e):
    s, t = _ts(e.get("start")), _ts(e.get("end"))
    if s is None or t is None: return None
    link, prov, apps = meeting_link(e)
    return {"id": str(e.get("id") or ""), "title": (e.get("title") or "").strip() or "—", "start": s, "end": t, "link": link, "provider": prov,
            "apps": apps, "calendar": e.get("calendar") or "", "color": e.get("color") or "", "attendees": int(e.get("attendees") or 0),
            # what counts as a meeting: a call link, or other people invited (not a focus block or lunch)
            "meeting": bool(link) or int(e.get("attendees") or 0) > 0}


class Detector:
    """hooks: recording() -> sid or None, rec_bundle() -> bundle of the recorded window's app, stopping() -> stop sent, still saving, windows() -> list,
    start(window, app, title) -> sid, stop(), open_picker(bundle), open_url(url), broadcast(ev)"""

    def __init__(self, hooks):
        self.h = hooks
        self.proc = None
        self.lock = threading.RLock()
        self.wlock = threading.Lock()
        self.apps = {}            # bundle -> app info, apps using the mic now
        self.since = {}           # bundle -> when it started using the mic
        self.precise = True       # False: macOS < 14.2, we only know "someone is using the mic" + the frontmost app
        self.snoozed = {}         # bundle -> quiet until (also while it is on the mic, or was off it for < RELEASE_GRACE)
        self.dismissals = {}      # bundle -> {"n": "Not now" count, "at": last one, "until": ...}: backoff, kept in settings.json
        self.off_mic = {}         # bundle -> when it left the mic
        self.last_start = None    # the app the last start bar asked about (a click can arrive just after the bar went away)
        self.prompt = None        # {"tag": "start"|"end"|"remind", "app": {...}, "event": {...}|None}
        self.off_since = None     # when the recorded app stopped using the mic
        self.end_dismissed = False
        self.rec_on_mic = False   # the recorded app has used the mic during this recording
        self.rec_app = None       # the app the current recording follows
        self.cal_status = ""      # granted / denied / unknown / restricted / writeonly ("" = helper not running)
        self.events = []          # parsed calendar events, soonest first
        self.reminded = set()     # event ids already reminded about
        self.armed = {}           # event id -> event: record automatically when its meeting opens the mic
        self.stopped = False
        self.browser_seen = {}    # bundle -> (when checked, its meeting window or None): browser / chat window titles, checked every few s
        now = time.time()
        try:
            for b, d in load_snoozes().items():
                d = {"n": int(d.get("n", 0)), "at": float(d.get("at", 0)), "until": float(d.get("until", 0))}
                if now - d["at"] < SNOOZE_WINDOW or d["until"] > now:
                    self.dismissals[b] = d
                    if d["until"] > now: self.snoozed[b] = d["until"]
        except Exception as e: core.log("detect snooze state unreadable:", repr(e))

    # -------------------------------------------------------------- "Not now"
    def is_snoozed(self, b, now):
        if b not in self.snoozed: return False
        if now < self.snoozed[b] or b in self.apps or now - self.off_mic.get(b, 0) < RELEASE_GRACE: return True
        del self.snoozed[b]
        return False

    def snooze(self, b, now, dismissed=False):
        """Quiet app b for this call; dismissed (Not now / timeout): also back off if the user keeps saying no."""
        until = now
        if dismissed:
            d = self.dismissals.get(b) or {"n": 0, "at": 0}
            n = d["n"] + 1 if now - d["at"] < SNOOZE_WINDOW else 1
            if n - 1 < len(SNOOZE_BACKOFF): until = now + SNOOZE_BACKOFF[n - 1]
            else: until = datetime.datetime.combine(datetime.date.fromtimestamp(now) + datetime.timedelta(days=1), datetime.time()).timestamp()
            self.dismissals[b] = {"n": n, "at": now, "until": until}
            self.dismissals = {k: v for k, v in self.dismissals.items() if now - v["at"] < SNOOZE_WINDOW or v["until"] > now}
            try: save_snoozes(self.dismissals)
            except Exception as e: core.log("detect snooze state not saved:", repr(e))
        self.snoozed[b] = max(self.snoozed.get(b, 0), until)

    # -------------------------------------------------------------- helper process
    def run(self):
        threading.Thread(target=self._tick, daemon=True).start()
        backoff = 2
        while not self.stopped:
            if not active():
                time.sleep(3); continue
            try:
                self.proc = subprocess.Popen(helper(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1)
            except OSError as e:
                core.log("detect helper failed to start:", e); time.sleep(30); continue
            t0 = time.time()
            for line in self.proc.stdout:
                try: ev = json.loads(line)
                except ValueError: continue
                try: self.on_event(ev)
                except Exception as e: core.log("detect event error:", repr(e))
                if not active(): break
            p, self.proc = self.proc, None
            try: p.kill()
            except Exception: pass
            with self.lock: self.apps, self.prompt, self.cal_status = {}, None, ""
            backoff = 2 if time.time() - t0 > 60 else min(backoff * 2, 60)
            if active(): time.sleep(backoff)

    def _restart_if_idle(self):
        if not active() and self.proc:
            self.hide()
            try: self.proc.kill()
            except Exception: pass

    def set_enabled(self, on):
        core.save_settings(auto_detect=bool(on))
        if not on and self.prompt and self.prompt["tag"] in ("start", "end"): self.hide()
        self._restart_if_idle()

    def set_calendar(self, remind=None, before=None):
        kw = {}
        if remind is not None: kw["cal_remind"] = bool(remind)
        if before is not None and int(before) in (0, 1, 2, 5, 10): kw["remind_before"] = int(before)
        if kw: core.save_settings(**kw)
        if remind is False and self.prompt and self.prompt["tag"] == "remind": self.hide()
        self._restart_if_idle()

    def request_calendar(self):
        """Ask macOS for Calendar access (shows the system prompt the first time)."""
        if not self.proc: return False
        self.send({"cmd": "cal_request"}); return True

    def send(self, cmd):
        p = self.proc
        if not p: return
        with self.wlock:
            try: p.stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n"); p.stdin.flush()
            except Exception: pass

    def show(self, tag, app, title, sub, primary, secondary, event=None):
        """The bar: title and subtitle, the primary choice as a button with Clarie's icon, the secondary one in its chevron menu.
        "start" and "remind" go away by themselves after BAR_TIMEOUT (the line along the bottom runs down; hovering pauses it),
        which counts as the secondary choice; "end" waits for an answer."""
        self.prompt = {"tag": tag, "app": app, "event": event}
        icon = app.get("path") or os.environ.get("MP_APP_EXE" if core.IS_WIN else "MP_APP_BUNDLE", "")
        self.send({"cmd": "show", "tag": tag, "title": title, "sub": sub, "primary": primary, "secondary": secondary, "icon": icon,
                   "brand": BRAND, "timeout": BAR_TIMEOUT if tag in ("start", "remind") else 0})

    def hide(self):
        if self.prompt: self.prompt = None; self.send({"cmd": "hide"})

    # -------------------------------------------------------------- events
    def on_event(self, ev):
        k = ev.get("ev")
        if k == "mic":
            with self.lock:
                self.precise = bool(ev.get("precise", True))
                apps = {a["bundle"]: a for a in ev.get("apps") or [] if a.get("bundle") and not ignored(a)}
                if not self.precise and ev.get("any") and (f := ev.get("front") or {}).get("bundle") in MEETING_APPS:
                    apps = {f["bundle"]: f}          # older macOS: the mic is busy and a call app is in front
                now = time.time()
                for b in apps:
                    if b in self.off_mic: self.is_snoozed(b, now)        # back on the mic after a long gap: a new call, the snooze is over
                    self.since.setdefault(b, now); self.off_mic.pop(b, None)
                for b in list(self.since):
                    if b not in apps: self.since.pop(b, None); self.off_mic[b] = now      # a snooze outlives short gaps (is_snoozed)
                self.apps = apps
            self.evaluate()
        elif k == "calendar":
            with self.lock:
                self.cal_status = ev.get("status") or "unknown"
                self.events = sorted(filter(None, (parse_event(e) for e in ev.get("events") or [])), key=lambda e: e["start"])
                ids = {e["id"] for e in self.events}
                self.armed = {i: e for i, e in self.armed.items() if i in ids}
            self.h["broadcast"]({"ev": "calendar"})
            self.evaluate()
        elif k == "click":
            self.on_click(ev.get("tag"), ev.get("action"))

    def _tick(self):
        while not self.stopped:
            time.sleep(1)
            try: self.evaluate()
            except Exception as e: core.log("detect tick error:", repr(e))

    def notify_recording_changed(self):
        """The server started or stopped a recording: drop a prompt that no longer fits."""
        with self.lock:
            self.off_since = None; self.end_dismissed = False
            self.hide()
        self.evaluate()

    # -------------------------------------------------------------- calendar
    def event_now(self, bundle=None, now=None):
        """The calendar meeting happening around now (from 10 min before its start to its end): an armed one first, then one
        whose link the app runs (a Zoom link for Zoom...), then the one starting closest to now."""
        now = now or time.time()
        cur = [e for e in self.events if e["meeting"] and e["start"] - EARLY <= now <= e["end"]]
        if not cur: return None
        cur.sort(key=lambda e: (e["id"] not in self.armed, not (bundle and bundle in e["apps"]), abs(e["start"] - now)))
        return cur[0]

    def calendar_state(self):
        now = time.time()
        with self.lock:
            up = [{"id": e["id"], "title": e["title"], "start": e["start"], "end": e["end"], "calendar": e["calendar"], "color": e["color"],
                   "provider": e["provider"], "link": bool(e["link"]), "attendees": e["attendees"], "meeting": e["meeting"],
                   "armed": e["id"] in self.armed, "now": e["start"] <= now <= e["end"]}
                  for e in self.events if e["end"] > now]
        return {"available": available(), "status": self.cal_status, "remind": cal_enabled(), "before": remind_before(), "events": up}

    def join(self, eid):
        """Home page "Join": open the meeting link and record once the meeting opens the microphone."""
        with self.lock:
            e = next((x for x in self.events if x["id"] == eid), None)
            if not e: return False
            self.armed[eid] = e; self.reminded.add(eid)
            if self.prompt and self.prompt["tag"] == "remind" and (self.prompt.get("event") or {}).get("id") == eid: self.hide()
        if e["link"]: self.h["open_url"](e["link"])
        self.h["broadcast"]({"ev": "calendar"})
        return True

    def _remind(self, L, now):
        before = remind_before() * 60
        for e in self.events:
            if not e["meeting"] or e["id"] in self.reminded or e["id"] in self.armed: continue
            if e["start"] - before - 5 <= now <= e["start"] + LATE_REMIND and now < e["end"]:
                self.reminded.add(e["id"])
                mins = max(0, round((e["start"] - now) / 60))
                when = L["soon"].format(mins) if mins >= 1 else L["now"]
                sub = " · ".join(x for x in (when, e["provider"], f'{hhmm(e["start"])}–{hhmm(e["end"])}') if x)
                self.show("remind", CALENDAR_APP, e["title"], sub, L["join"] if e["link"] else L["arm"], L["dismiss"], event=e)
                return

    # -------------------------------------------------------------- deciding what the bar shows
    def evaluate(self):
        if not self.proc: return
        L = TEXT.get(core.ui_lang(), TEXT["en"])
        auto = None
        with self.lock:
            now = time.time()
            p = self.prompt
            if p and p["tag"] == "remind" and (not cal_enabled() or now > (p["event"] or {}).get("end", 0)): self.hide()
            if self.h["recording"]():
                if self.prompt and self.prompt["tag"] in ("start", "remind"): self.hide()
                if enabled(): self._recording(L, now)
                return
            self.off_since = None; self.rec_on_mic = False
            if self.rec_app:      # a recording just ended (stopped, or failed) while its app may still be on the call: don't offer it again
                if self.rec_app in self.apps: self.snooze(self.rec_app, now)
                self.rec_app = None
            if self.prompt and self.prompt["tag"] == "end": self.hide()
            if self.prompt and self.prompt["tag"] == "start":      # the call ended unanswered (not a short gap: a mute, a device switch)
                b = self.prompt["app"]["bundle"]
                if b not in self.apps and now - self.off_mic.get(b, 0) >= BLIP: self.hide()
            if enabled():
                ready = [a for b, a in self.apps.items() if not self.is_snoozed(b, now) and self.is_call(a, now)]
                if ready and (not self.prompt or self.prompt["tag"] == "remind"):
                    ready.sort(key=lambda a: (a["bundle"] not in MEETING_APPS, a["bundle"] in BROWSERS))   # real call apps first
                    app = ready[0]; ev = self.event_now(app["bundle"], now)
                    # the user asked to record this meeting, and this is the app its link opens (any call app if it has no link)
                    if ev and ev["id"] in self.armed and (not ev["apps"] or app["bundle"] in ev["apps"]):
                        auto = (app, ev)         # the user asked to record this meeting: start without asking
                        self.snooze(app["bundle"], now)      # no "start" bar for it while that recording starts
                    else:
                        if self.prompt: self.hide()          # the meeting is starting: the reminder gives way to the record prompt
                        self._ask_start(L, app, ev)
            if not auto and not self.prompt and cal_enabled(): self._remind(L, now)
        if auto: self._auto_start(*auto)

    def is_call(self, a, now):
        """Whether this app holding the mic is a meeting worth asking about (not voice typing, a voice message, a recorder...)."""
        b, held = a["bundle"], now - self.since.get(a["bundle"], now)
        if held < START_AFTER: return False
        if b in BROWSERS:
            return bool(self.event_now(b, now)) or bool(self._call_window(a, now))
        if b in VOICE_NOTES:            # a voice message (<= 60 s) or voice typing: ask only with a call window, or once it's surely a call
            return held >= CHAT_AFTER and (held >= VOICE_MAX or bool(self.event_now(b, now)) or bool(self._call_window(a, now)))
        if b in MEETING_APPS: return True
        return bool(self.event_now(b, now))     # an app we don't know: only while a calendar meeting is on

    def _call_window(self, a, now):
        """The app's window whose title looks like a meeting/call, or None. Listing windows isn't free: looked up every 5 s at most."""
        b = a["bundle"]
        t, w = self.browser_seen.get(b, (0, None))
        if now - t >= 5:
            self.browser_seen[b] = (now, w)          # first, so a tick meanwhile doesn't list the windows again
            w = self.find_window(a, strict=True); self.browser_seen[b] = (now, w)
        return w

    def _ask_start(self, L, app, ev):
        if ev:
            title, sub = L["ev"].format(ev["title"]), L["ev_sub"].format(ev["provider"] or app_name(app))
        elif app["bundle"] in MEETING_APPS and app["bundle"] not in BROWSERS:
            title, sub = L["detected"], app_name(app)          # "Meeting detected" / "Zoom"
        else:
            title, sub = L["mic"].format(app_name(app)), L["sub"]
            if app["bundle"] in BROWSERS:
                w = self.find_window(app, strict=True)
                if w: title, sub = L["detected"], meeting_label(w.get("title") or "") or app_name(app)
        self.last_start = app["bundle"]
        self.show("start", app, title, sub, L["start"], L["later"], event=ev)

    def _recording(self, L, now):
        rb = self.rec_app = self.h["rec_bundle"]()
        if not rb: return
        if self.h.get("stopping", lambda: False)():      # already stopping (saving can take a while): the question is answered
            if self.prompt and self.prompt["tag"] == "end": self.hide()
            return
        if rb in self.apps:
            self.off_since = None; self.end_dismissed = False; self.rec_on_mic = True
            if self.prompt and self.prompt["tag"] == "end": self.hide()
            return
        if not self.rec_on_mic: return
        if self.off_since is None: self.off_since = now
        if now - self.off_since >= END_AFTER and not self.prompt and not self.end_dismissed:
            app = {"bundle": rb, "name": MEETING_APPS.get(rb, rb), "path": ""}
            self.show("end", app, L["end"], L["end_sub"].format(app_name(app)), L["stop"], L["keep"])

    def _auto_start(self, app, ev):
        with self.lock: self.armed.pop(ev["id"], None)
        w = self.find_window(app, strict=app["bundle"] in BROWSERS)
        if not w:      # can't tell which window: ask, so the click can open the picker
            with self.lock:
                if not self.prompt: self._ask_start(TEXT.get(core.ui_lang(), TEXT["en"]), app, ev)
            return
        self._start(w, app, ev)

    def _start(self, w, app, ev):
        try: self.h["start"](w, app, ev["title"] if ev else None)
        except Exception as e:
            core.log("auto start failed:", e)
            self.h["broadcast"]({"ev": "error", "msg": str(e)})
            if "SIGN_IN" in str(e): self.h["open_picker"](app["bundle"])

    def on_click(self, tag, action):
        # Any answer settles the bar in the same step that clears it: the work a click starts (finding the window, the picker,
        # starting or saving a recording) takes a while, and the 1 s tick must not ask the same question again meanwhile.
        with self.lock:
            p, self.prompt = self.prompt, None
            if not p or p["tag"] != tag:
                # "Not now" on a start bar that went away just before the click: still a no to that app
                if tag == "start" and action != "primary" and self.last_start and not p: self.snooze(self.last_start, time.time(), dismissed=True)
                self.last_start = None
                return
            self.last_start = None
            if tag == "start": self.snooze(p["app"]["bundle"], time.time(), dismissed=action != "primary")   # for this call at least
            elif tag == "end": self.end_dismissed = True                # until the recorded app is back on the mic
        app, ev = p["app"], p.get("event")
        if tag == "start":
            if action != "primary": return
            w = self.find_window(app, strict=app["bundle"] in BROWSERS)
            if not w: return self.h["open_picker"](app["bundle"])
            self._start(w, app, ev)
        elif tag == "remind":
            if action == "primary" and ev: self.join(ev["id"])
        elif tag == "end":
            if action == "primary":
                try: self.h["stop"]()
                except Exception as e: core.log("auto stop failed:", e)

    # -------------------------------------------------------------- which window to record
    def find_window(self, app, strict=False):
        """The app's meeting window. strict (browsers): only a window whose title looks like a meeting."""
        try: wins = self.h["windows"]()
        except Exception as e:
            core.log("window list failed:", e); return None
        b = app["bundle"]
        mine = [w for w in wins if w.get("bundle") == b or str(w.get("bundle") or "").startswith(b + ".")]
        if not mine: return None
        meet = [w for w in mine if MEETING_TITLE.search(w.get("title") or "")]
        if meet: return meet[0]
        if strict: return None
        return mine[0] if len(mine) == 1 or b in ("us.zoom.xos", "com.apple.FaceTime") else None


def meeting_label(title):
    """A short name for a browser meeting from its tab title ('Meet – abc-defg-hij' -> 'Google Meet')."""
    t = title.lower()
    for k, v in (("meet", "Google Meet"), ("teams", "Teams"), ("zoom", "Zoom"), ("webex", "Webex"), ("whereby", "Whereby"), ("jitsi", "Jitsi")):
        if k in t: return v
    return ""
