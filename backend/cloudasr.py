"""Cloud live subtitles: stream the meeting's speech to the clarie-live relay (Clarie cloud, streaming speech recognition)
and hand the recognized text back to live.py.

- Speech only. live.py's loudness check (VAD) marks each 30 ms frame as speech or not; a stretch of speech is sent with
  PREROLL before it and TRAIL of quiet after it (so the recognizer can end the utterance); longer silence is not sent, and not
  paid for (the relay charges by audio sent: 15 credits an hour).
- Time. The relay reports times in seconds of audio sent on the connection; `segs` remembers where each sent stretch sits in
  the meeting, so a result maps back to the meeting clock (and the video).
- Failures. A dropped connection is retried (RETRIES times, backing off), with the speech in between kept (up to BACKLOG s)
  and sent once connected again. No credits / no paid plan / the relay's speech key refused / repeated failure ends cloud
  subtitles for this meeting: on_stop(code) tells live.py, which records on without live subtitles (the recording is
  transcribed after the meeting). Speech that was sent but never came back as text (a recognition session or the connection
  failed after it) also sets `incomplete`, so live.py has the recording transcribed after the meeting.
- Transport. A WebSocket first; when it can't connect twice (company firewalls and proxies often block WebSockets while the
  rest of the app, plain HTTPS, works) the same relay is used over HTTPS requests (wsclient.HTTPStream) for the rest of the
  meeting, and, once HTTPS has got through, for a week of meetings after (settings "live_https_until") before the WebSocket
  is tried again. Being offline (no network, no DNS) says nothing about WebSockets and doesn't count.
- Batch (post.py): a whole recording after the meeting, as fast as the caller feeds it: nothing is dropped from the queue
  (the caller paces it) and the last results are waited for longer."""
import bisect, collections, errno, json, socket, threading, time
import numpy as np
import core, wsclient

SR, FRAME = 16000, 480
FD = FRAME / SR
PREROLL, TRAIL = 0.3, 1.0           # s of audio sent before / after a stretch of speech
BATCH = 3200                        # bytes per message (100 ms)
BACKLOG = 60.0                      # s of unsent speech kept while reconnecting (older is dropped)
RETRIES = (1, 2, 4, 8, 15, 30)      # waits (s) between reconnects; then give up
FATAL = ("INSUFFICIENT_CREDITS", "PLAN_REQUIRED", "UNAUTHORIZED", "PROVIDER_AUTH")
HTTPS_DAYS = 7                      # how long to go straight to HTTPS after WebSockets failed
WS_TRIES = 2                        # failed WebSocket connections before switching to HTTPS
LOST = 2.0                          # s of sent audio with no result when a recognition session or connection fails: speech was lost


def lang_of(text):
    """The language of a recognized line, for the sentence assembler and translation: kana -> ja, other CJK -> zh, else en."""
    if any("぀" <= c <= "ヿ" for c in text): return "ja"
    if any("一" <= c <= "鿿" for c in text): return "zh"
    return "en"


class CloudASR:
    def __init__(self, session, on_partial, on_final, on_stop, on_status=lambda m: None, on_charged=lambda c: None,
                 hotwords=(), url=None, log=core.log, batch=False):
        self.session, self.on_partial, self.on_final, self.on_stop = session, on_partial, on_final, on_stop
        self.on_status, self.on_charged, self.log = on_status, on_charged, log
        self.hotwords = [h for h in hotwords if isinstance(h, str) and h.strip()][:100]
        self.url = (url or core.CLOUD.get("live_url") or "") + "?session=" + session
        self.q = collections.deque()           # (meeting time of the frame, pcm bytes) waiting to be sent
        self.cv = threading.Condition()
        self.pre = collections.deque(maxlen=int(PREROLL / FD))
        self.sending, self.quiet = False, 0.0
        self.partial, self.partial_at = "", 0.0
        self.stopped, self.ending, self.done = False, False, threading.Event()
        self.incomplete = False                 # some speech never reached the recognizer (live.py then has it transcribed later)
        self.ws, self.segs, self.pos, self.next_t, self.heard = None, [], 0.0, None, 0.0
        self.why = ""                           # why the last connection attempt failed, short (shown when subtitles stop)
        self.batch = batch
        self.https = (core.settings().get("live_https_until") or 0) > time.time()     # WebSockets failed here recently
        self.switched = False                   # went to HTTPS in this meeting: remembered once it has connected
        threading.Thread(target=self._run, daemon=True, name="cloud-asr").start()

    # ---------------------------------------------------------------- from live.py's audio loop
    def frame(self, x, speech, t):
        """One 30 ms frame (float32 samples) at meeting time t, and whether it is speech."""
        if self.stopped: return
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        if speech:
            if not self.sending:
                self.sending = True
                for f in self.pre: self._put(*f)
                self.pre.clear()
            self.quiet = 0.0; self._put(t, pcm)
        elif self.sending:
            self.quiet += FD; self._put(t, pcm)
            if self.quiet >= TRAIL: self.sending = False
        else: self.pre.append((t, pcm))

    def pause(self):
        """The recording paused: the audio breaks here."""
        self.sending = False; self.pre.clear()

    def busy(self):
        """Speech is being sent, or the recognizer is still working on a line (live.py's sentence assembler waits for it)."""
        return self.sending or bool(self.partial and time.time() - self.partial_at < 4)

    def end(self, timeout=20):
        """The meeting ended: send what is left, then wait for the last results."""
        with self.cv: self.ending = True; self.cv.notify_all()
        self.done.wait(timeout)
        self.stopped = True
        if self.ws: self.ws.close()

    def _put(self, t, pcm):
        with self.cv:
            self.q.append((t, pcm))
            while not self.batch and self.q and (self.q[-1][0] - self.q[0][0]) > BACKLOG: self.q.popleft(); self.incomplete = True
            self.cv.notify_all()

    # ---------------------------------------------------------------- time mapping
    def _to_meeting(self, s, end=False):
        """Seconds of audio sent on this connection -> meeting time."""
        if not self.segs: return s
        i = bisect.bisect_right([a for a, _ in self.segs], s - (1e-3 if end else 0)) - 1
        a, t = self.segs[max(0, i)]
        return round(t + (s - a), 2)

    # ---------------------------------------------------------------- connection
    def _connect(self):
        h = core._cloud_headers()
        if self.https: return wsclient.HTTPStream(self.url, {"Authorization": h["Authorization"]}, self.hotwords, timeout=20)
        ws = wsclient.WebSocket(self.url, {"Authorization": h["Authorization"]}, timeout=15)
        if self.hotwords: ws.send_text(json.dumps({"type": "start", "hotwords": self.hotwords}, ensure_ascii=False))
        return ws

    def _to_https(self):
        """WebSockets don't get through here: use HTTPS requests for the rest of the meeting (see _https_works)."""
        self.log(f"cloud subtitles: WebSocket failed {WS_TRIES} times ({self.why}); switching to HTTPS")
        self.https = self.switched = True

    def _https_works(self):
        """HTTPS got through where the WebSocket didn't: go straight to it for HTTPS_DAYS of meetings."""
        self.switched = False
        try: core.save_settings(live_https_until=time.time() + HTTPS_DAYS * 86400)
        except Exception as e: self.log("cloud subtitles: settings:", e)

    def _run(self):
        fails = ws_fails = 0
        while not self.stopped:
            try:
                self.on_status("connecting")
                self.ws = self._connect()
            except wsclient.HandshakeError as e:
                code = (_json(e.body).get("error") or f"HTTP_{e.status}")
                if code in FATAL: return self._stop(code)
                self.log("cloud subtitles: connect refused:", e)
                self.why = ("HTTPS · " if self.https else "") + f"HTTP {e.status}" + (" · blocked" if e.blocked else "") \
                           + (f" · {code}" if not code.startswith("HTTP_") else "")
                fails += 1; ws_fails += not self.https
            except Exception as e:
                self.log("cloud subtitles: connect failed:", repr(e)); fails += 1; ws_fails += not self.https and not _offline(e)
                self.why = ("HTTPS · " if self.https else "") + _why(e)
            else:
                t_conn = time.time(); self.segs, self.pos, self.next_t, self.heard = [], 0.0, None, 0.0
                self.on_status("recording")
                if self.switched: self._https_works()
                reader = threading.Thread(target=self._read, args=(self.ws,), daemon=True); reader.start()
                ok = self._send_loop(self.ws)
                if ok:                          # the meeting ended and everything was sent: wait for the last results
                    reader.join(180 if self.batch else 20)
                    if not self.heard and self.pos > 5: self._lost("no text came back")
                    self.done.set(); return
                reader.join(2)
                self._lost("connection lost")
                if self.stopped: return
                if self.fatal: return self._stop(self.fatal)
                # every connection costs a credit up front: one that drops quickly counts as a failure, so retries stay bounded
                fails = fails + 1 if time.time() - t_conn < 10 else 1
                # a proxy that lets the upgrade through, then cuts it; a connection that lasted shows that WebSockets work here
                ws_fails = ws_fails + 1 if not self.https and time.time() - t_conn < 10 else 0
            if not self.https and ws_fails >= WS_TRIES: self._to_https(); fails = ws_fails = 0; continue
            if self.ending and not self.q: self.done.set(); return
            retries = (1, 3) if self.batch else RETRIES      # after the meeting, local recognition takes over sooner
            if fails > len(retries): return self._stop("NETWORK", self.why)
            if fails: time.sleep(retries[min(fails, len(retries)) - 1])

    fatal = None

    def _send_loop(self, ws):
        """Send queued speech until the connection drops (-> False) or the meeting ends (-> True, after {"type": "end"})."""
        try:
            while True:
                with self.cv:
                    while not self.q and not self.ending and not ws.closed: self.cv.wait(0.5)
                    if ws.closed: return False
                    if not self.q and self.ending: ws.send_text('{"type":"end"}'); return True
                    items = []
                    while self.q and sum(len(p) for _, p in items) < BATCH:
                        t, p = self.q[0]
                        if items and abs(t - (items[-1][0] + FD)) > FD / 2: break      # a gap: the next stretch starts a new batch
                        items.append(self.q.popleft())
                t0 = items[0][0]
                if self.next_t is None or abs(t0 - self.next_t) > FD / 2: self.segs.append((self.pos, t0))
                data = b"".join(p for _, p in items)
                ws.send_binary(data)
                self.pos += len(data) / 2 / SR; self.next_t = items[-1][0] + FD
        except wsclient.WSError as e:            # a line or so may be lost; the rest continues after reconnecting
            self.log("cloud subtitles: connection lost:", e)
            return False

    def _read(self, ws):
        try:
            while True:
                m = _json(ws.recv())
                k = m.get("type")
                if k == "partial":
                    self.partial, self.partial_at = m.get("text") or "", time.time()
                    self.on_partial(self.partial)
                elif k == "final" and m.get("text"):
                    # a missing time (an older relay passed one on as null): start where the last line ended
                    t0, t1 = _num(m.get("start"), self.heard), _num(m.get("end"), None)
                    t1 = max(t0, t1 if t1 is not None else t0)
                    self.partial = ""; self.heard = max(self.heard, t1)
                    self.on_final(m["text"], self._to_meeting(t0), self._to_meeting(t1, end=True))
                elif k == "charged": self.on_charged(m.get("credits"))
                elif k == "error":
                    self.log("cloud subtitles:", m.get("code"), m.get("message"))
                    if m.get("code") in FATAL: self.fatal = m["code"]
                    else: self._lost(m.get("code"))
                elif k == "done": break
        except wsclient.WSError: pass
        finally:
            with self.cv: self.cv.notify_all()
            try: ws.close()
            except Exception: pass

    def _lost(self, why):
        """A recognition session or the connection failed: speech sent since the last result won't come back as text."""
        if self.pos - self.heard > LOST and not self.incomplete:
            self.log(f"cloud subtitles: {self.pos - self.heard:.1f}s of speech got no text ({why}); transcribing after the meeting")
            self.incomplete = True
        self.heard = self.pos

    def _stop(self, code, why=""):
        self.log("cloud subtitles stopped:", code, why)
        self.stopped = True; self.incomplete = True; self.done.set()
        self.on_stop(code, why)


OFFLINE = {errno.ENETUNREACH, errno.ENETDOWN, errno.EHOSTUNREACH, errno.EHOSTDOWN, 10050, 10051, 10064, 10065}   # 100xx: Windows


def _offline(e):
    """The computer has no network (Wi-Fi dropped, waking from sleep): nothing gets through, not just WebSockets."""
    return isinstance(e, socket.gaierror) or isinstance(e, OSError) and e.errno in OFFLINE


def _why(e):
    """A connection error in a few words for the user's screenshot: which step failed (name lookup, connect, TLS, proxy)."""
    import ssl
    if isinstance(e, socket.gaierror): return "DNS"
    if isinstance(e, ssl.SSLError) or "certificate" in str(e).lower(): return "TLS · " + (getattr(e, "reason", None) or type(e).__name__)
    if isinstance(e, (TimeoutError, socket.timeout)): return "timeout"
    if isinstance(e, ConnectionRefusedError): return "refused"
    if isinstance(e, ConnectionResetError): return "reset"
    if isinstance(e, wsclient.WSError) and "proxy" in str(e): return "proxy · " + str(e)[15:60]
    return type(e).__name__ + (f" {e.errno}" if getattr(e, "errno", None) else "")


def _num(x, default):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x else default


def _json(s):
    try: d = json.loads(s)
    except Exception: return {}
    return d if isinstance(d, dict) else {}
