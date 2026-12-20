"""Cloud live subtitles: live.py cuts the speech into short lines (the same way as for Whisper on a Mac) and each line goes to
the clarie-live relay (Clarie cloud) as one ordinary HTTPS request, whose answer is its text. Compared with streaming the
audio (cloudasr.py, still used for the recording after the meeting), a line appears 1-2 s after it was cut even when nobody
pauses, lines stay short, and networks that block WebSockets don't matter.

- Up to WORKERS lines are on their way at once; their text is handed on in the order it was spoken.
- A failed request is sent again (RETRIES, about a minute in all; speech goes on being collected meanwhile), and its audio is
  not charged twice. When that doesn't help, or the credits are used up, cloud subtitles end for this meeting: on_stop(code,
  why). A line the speech service can't recognize is skipped. Either way `incomplete` is set: live.py then has the recording
  transcribed after the meeting."""
import json, queue, threading, time
import numpy as np
import core, wsclient
from cloudasr import FATAL, _json, _why

WORKERS = 3
RETRIES = (0, 1, 2, 4, 8, 15, 30)   # waits (s) before sending a failed request again; the first at once (an idle connection was closed)
LINE_TRIES = 2                      # ... for a line the speech service failed on (the relay has tried it twice each time)
MAX_LOST = 3                        # lines in a row it failed on: the service is down


class LineASR:
    def __init__(self, session, on_line, on_stop, on_status=lambda m: None, on_charged=lambda c: None, hotwords=(), url=None, log=core.log):
        self.on_line, self.on_stop, self.on_status, self.on_charged, self.log = on_line, on_stop, on_status, on_charged, log
        self.hotwords = [h for h in hotwords if isinstance(h, str) and h.strip()][:100]
        self.url = (url or core.CLOUD.get("live_url") or "") + "?session=" + session
        self.q, self.cv, self.halt = queue.Queue(), threading.Condition(), threading.Event()
        self.sent, self.shown, self.ready = 0, 0, {}       # lines handed over; lines finished in order; finished early: n -> (text, t0, t1)
        self.relay, self.opening = None, threading.Lock()  # (connection id, key) at the relay
        self.stopped, self.incomplete, self.lost, self.credits = False, False, 0, None
        for i in range(WORKERS): threading.Thread(target=self._work, args=(i == 0,), daemon=True, name=f"cloud-line-{i}").start()

    # ---------------------------------------------------------------- from live.py
    def line(self, audio, t0, t1):
        """One line of speech (float32 samples), spoken at meeting time t0..t1."""
        if self.stopped: return
        with self.cv:
            self.sent += 1
            self.q.put((self.sent, (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), t0, t1))

    def busy(self):
        return self.shown < self.sent

    def end(self, timeout=30):
        """The meeting ended: wait for the last lines."""
        with self.cv: done = self.cv.wait_for(lambda: self.stopped or self.shown >= self.sent, timeout)
        if not done: self.log("cloud subtitles: the last lines didn't come back in time"); self.incomplete = True
        self.stopped = True; self.halt.set()

    # ---------------------------------------------------------------- one line at a time per worker
    def _work(self, first):
        http = wsclient.HTTPClient(self.url, timeout=25)
        if first: self._try(lambda: self._open(http))      # ready before the first line
        while True:
            n, pcm, t0, t1 = self.q.get()
            text = self._try(lambda: self._recognize(http, pcm))
            if text is None: self.incomplete = True
            with self.cv:
                self.ready[n] = (text, t0, t1)
                while self.shown + 1 in self.ready:
                    text, t0, t1 = self.ready.pop(self.shown + 1)
                    if text and not self.halt.is_set():
                        try: self.on_line(text, t0, t1)
                        except Exception as e: self.log("cloud subtitles: line:", repr(e))
                    self.shown += 1
                self.cv.notify_all()

    def _try(self, call):
        """call(), again after a failure. None: given up (this line, or the whole meeting)."""
        bad = 0
        for wait in RETRIES + (None,):
            if self.stopped: return None
            try: return call()
            except wsclient.HandshakeError as e:
                code = _json(e.body).get("error") or ""
                why = f"HTTP {e.status}" + (" · blocked" if e.blocked else "") + (f" · {code}" if code else "")
                self.log("cloud subtitles:", e)
                if code in FATAL: self._stop(code); return None
                if code == "PROVIDER":
                    bad += 1
                    if bad >= LINE_TRIES:
                        self.lost += 1
                        if self.lost >= MAX_LOST: self._stop("NETWORK", why)
                        return None
            except Exception as e:
                why = _why(e); self.log("cloud subtitles: request failed:", repr(e))
            if wait is None: self._stop("NETWORK", why); return None
            self.halt.wait(wait)

    def _post(self, http, path, body, headers):
        status, h, data = http._request("POST", path, body, headers)
        if status != 200: raise wsclient.HandshakeError(status, data.decode("utf-8", "replace"), h)
        return json.loads(data)

    def _open(self, http):
        with self.opening:
            if self.relay: return self.relay
            self.on_status("connecting")
            d = self._post(http, f"{http.base}/lines/open?{http.query}", json.dumps({"hotwords": self.hotwords}, ensure_ascii=False).encode(),
                           {"Authorization": core._cloud_headers()["Authorization"], "Content-Type": "application/json"})
            self.relay = (d["conn"], d["key"]); self.credits = d.get("credits")
            self.on_status("recording")
            return self.relay

    def _recognize(self, http, pcm):
        relay = self._open(http)
        try: d = self._post(http, f"{http.base}/lines/push?c={relay[0]}", pcm, {"X-Clarie-Key": relay[1], "Content-Type": "application/octet-stream"})
        except wsclient.HandshakeError as e:
            if e.status == 410:
                with self.opening:
                    if self.relay == relay: self.relay = None          # the relay no longer knows this meeting: open again
            raise
        self.lost = 0
        if d.get("credits") not in (None, self.credits): self.credits = d["credits"]; self.on_charged(self.credits)
        return d.get("text") or ""

    def _stop(self, code, why=""):
        with self.cv:
            if self.stopped: return
            self.stopped = True; self.incomplete = True; self.cv.notify_all()
        self.halt.set()
        self.log("cloud subtitles stopped:", code, why)
        self.on_stop(code, why)
