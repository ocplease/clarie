"""Live subtitles, step 2 and 3: join recognizer pieces into whole sentences, then translate them a few at a time.

The recognizer cuts the audio at short pauses (Whisper lines end after 0.7 s of silence; the macOS recognizer closes a phrase
once its text has been stable for ~1 s), so a "line" is often half a sentence: "so what we need to", "check before Friday".
Translated alone, such a piece is guesswork. Here pieces are held back and joined until the sentence looks finished, and
every translation request carries the last few sentences, so the model reads them together and may correct the subtitle
of an earlier sentence once the next one makes its meaning clear. The price is 1-2 s more lag before a subtitle appears.
"""
import re, threading, time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

import core

# A piece that ends like this is still going ("... we need to", "... 因为", "... ので"). Checked on the last word with
# punctuation removed: Whisper often puts a full stop after a fragment.
_DANGLING_EN = set("""a an the and or but so because if when while that which who whose whom to of for with from in on at by as
than then into about like is are was were be been being have has had do does did will would can could should shall may might
must not also just very really our my your their his her its this these those we i you they he she it there here um uh""".split())
_DANGLING_CJK = re.compile(r"(的|地|得|和|与|跟|但是|但|可是|而且|并且|因为|所以|如果|然后|就是|就|在|把|被|对|给|是|要|会|还|也|"
                           r"然后呢|那个|这个|嗯|啊|て|で|が|けど|けれど|けれども|ので|から|と|に|を|は|も|や|し|ため|ように|という|って)$")
_END = re.compile(r"[.!?。！？…]+[\"'”’」』)）]*$")
_STRIP = re.compile(r"[\s.,!?;:，。！？、；：…\"'”’「」『』()（）-]+$")
_CJK = re.compile(r"[぀-ヿ㐀-鿿]")
# a sentence end inside a longer text: . ! ? 。 ！ ？ (plus closing quotes) followed by a space, a CJK character or the end;
# "3.5" and "e.g." in the middle of a word don't match
_BOUND = re.compile(r"[.!?。！？]+[\"'”’」』)）]*(?=\s|$|[぀-ヿ㐀-鿿])")


def join_text(a, b):
    """Join two recognizer pieces: no space between Chinese/Japanese characters, a space otherwise."""
    if not a or not b: return a or b
    return a + ("" if _CJK.match(a[-1]) or _CJK.match(b[0]) else " ") + b


def dangling(text):
    t = _STRIP.sub("", text or "")
    if not t: return False
    if _CJK.match(t[-1]): return bool(_DANGLING_CJK.search(t))
    w = re.findall(r"[A-Za-z']+$", t)
    return bool(w) and w[0].lower() in _DANGLING_EN


class Assembler:
    """Collects recognizer pieces and closes a sentence when it looks finished.

    clock()    -> audio time now (s);  speaking() -> True while audio that may continue the sentence is still being heard
    or recognized.  on_progress(text) shows the sentence being built;  on_sentence(text, lang, t0, t1) gets a finished one.
    Call tick() a few times per second; it closes a sentence once the speaker has been quiet long enough.
    """
    END_PAUSE = 0.8        # s of quiet that close a sentence ending in . ? ! (and not in "to", "因为", ...)
    PLAIN_PAUSE = 1.2      # ... one without end punctuation
    HARD_PAUSE = 2.0       # ... anything, even "we need to"
    MIN_SEC = 1.5          # shorter than this ("Yes.", "OK.") waits for PLAIN_PAUSE in case more follows
    SOFT_MAX, HARD_MAX = 8.0, 15.0   # a sentence this long closes at the next piece that ends cleanly / at the next piece
    GROUP_MIN = 3.0        # when a long sentence is split at its full stops, each part covers at least this many seconds
    STALE_PARTIAL = 4.0    # in-progress text unchanged this long is not waited for (a phrase the recognizer never finalized)

    PER_PIECE = False      # True: every recognizer piece is a subtitle of its own (the recognizer's pause / length cut decides)

    def __init__(self, clock, speaking, on_progress, on_sentence):
        self.clock, self.speaking, self.on_progress, self.on_sentence = clock, speaking, on_progress, on_sentence
        self.lock = threading.RLock()
        self.parts, self.partial, self.partial_at, self.last_voice = [], "", 0.0, 0.0

    def text(self, with_partial=False):
        t = ""
        for p in self.parts: t = join_text(t, p[0])
        return join_text(t, self.partial) if with_partial else t

    def voice(self, t=None):
        """Speech was heard at audio time t (default: now)."""
        with self.lock: self.last_voice = max(self.last_voice, self.clock() if t is None else t)

    def set_partial(self, text, voice=False):
        """The recognizer's still-changing text for the speech after the last piece ("" = none)."""
        with self.lock:
            self.partial, self.partial_at = text or "", self.clock()
            if voice and text: self.voice()
            self.on_progress(self.text(True))

    def piece(self, text, lang, t0, t1):
        with self.lock:
            self.parts.append((text, lang, t0, t1)); self.partial = ""
            self.last_voice = max(self.last_voice, t1)
            if self.PER_PIECE: return self._close()
            dur, done = t1 - self.parts[0][2], _END.search(text) and not dangling(text)
            # A long sentence: close it now. Someone talking without pauses runs several sentences together, so it is split at
            # its full stops; the part after the last one stays open and continues with the next piece.
            if dur >= self.SOFT_MAX and done: self._close()
            elif dur >= self.SOFT_MAX and self._close(final=False): pass
            elif dur >= self.HARD_MAX: self._close()
            if self.parts: self.on_progress(self.text(True)); self.tick()

    def tick(self):
        with self.lock:
            if not self.parts or self.speaking(): return
            if self.partial and self.clock() - self.partial_at < self.STALE_PARTIAL: return
            txt, pause = self.text(), self.clock() - self.last_voice
            dur = self.parts[-1][3] - self.parts[0][2]
            if dangling(txt): need = self.HARD_PAUSE
            elif _END.search(txt): need = self.END_PAUSE if dur >= self.MIN_SEC else self.PLAIN_PAUSE
            else: need = self.PLAIN_PAUSE
            if pause >= need: self._close()

    def flush(self):
        """End of the meeting: whatever is collected becomes the last sentence."""
        with self.lock:
            self.partial = ""
            if self.parts: self._close()
            else: self.on_progress("")

    def _spans(self):
        """The joined text and, per piece, (start, end, t0, t1) of its characters in it."""
        t, spans = "", []
        for txt, _, a, b in self.parts:
            n = join_text(t, txt); spans.append((len(n) - len(txt), len(n), a, b)); t = n
        return t, spans

    @staticmethod
    def _time_at(spans, i):
        """Audio time of character i, interpolated within its piece."""
        for s, e, a, b in spans:
            if i <= e: return a if i <= s else a + (b - a) * (i - s) / max(1, e - s)
        return spans[-1][3]

    def _close(self, final=True):
        """Hand out what is collected as finished sentence(s). Up to SOFT_MAX it is one sentence; a longer one is split at its
        full stops into parts of at least GROUP_MIN seconds. final=False (still talking) keeps the text after the last full stop
        open and returns whether anything was handed out."""
        txt, spans = self._spans(); lang = self.parts[-1][1]
        t_of = lambda i: self._time_at(spans, i)
        cuts = []
        if self.parts[-1][3] - self.parts[0][2] >= self.SOFT_MAX:
            start = 0
            for m in _BOUND.finditer(txt):
                c = m.end()
                if c >= len(txt.rstrip()) and not final: break                   # the end is not a sentence end until it is final
                if t_of(c) - t_of(start) >= self.GROUP_MIN and not dangling(txt[start:c]): cuts.append(c); start = c
        if not final and not cuts: return False
        bounds = [0] + cuts
        if final:
            if len(cuts) and t_of(len(txt)) - t_of(cuts[-1]) < self.GROUP_MIN: bounds.pop()     # a short tail joins the part before
            bounds.append(len(txt))
        for s_, e_ in zip(bounds, bounds[1:]):
            if txt[s_:e_].strip(): self.on_sentence(txt[s_:e_].strip(), lang, t_of(s_), t_of(e_))
        rest = txt[bounds[-1]:].strip() if not final else ""
        self.parts = [(rest, lang, t_of(bounds[-1]), self.parts[-1][3])] if rest else []
        if final or not rest: self.on_progress(self.text(True))
        return True



def window_prompt(target, glossary=()):
    return f"""You are a live subtitle translation engine, not an assistant. You never converse, explain, comment, apologize, ask questions or add notes.
You get the last few sentences of a meeting, numbered, oldest first. They come from speech recognition and may contain mistakes.
Translate them into natural, concise spoken {target} for on-screen subtitles. Read them together, so every sentence is translated with the meaning the whole passage gives it.
- Sentences marked NEW need a translation.
- The others show the subtitle viewers already see after "shown:". Check it against the sentences after it: when a sentence was cut off and continues in the next one ("run it" + "by the legal team" = have legal review it), or the next sentences otherwise show it was mistranslated, give the corrected translation. Otherwise repeat it exactly.
- Each sentence's translation covers only that sentence: never move words between sentences or repeat one sentence's content in another.
- If a part is unintelligible, translate the clear parts only. If a sentence is only noise, filler, bare keywords or something unrelated to the meeting (such as a video outro), give it an empty translation.
- Keep product names, code names, abbreviations and people's names in their original form.
- A sentence already in {target} is repeated unchanged.
Output one line per sentence, in order, nothing else: <t id="N">translation</t>""" + (f"\n\nNames and terms used: {', '.join(glossary)}" if glossary else "")


_T_ID = re.compile(r'<t\s+id="?(\d+)"?\s*>(.*?)(?=</t>|<t\s+id=|$)', re.S)
# replies that talk about the text instead of translating it (only phrases that don't occur in ordinary speech)
_META = re.compile(r"(抱歉|无法翻译|译文|原文[:：是]|翻译[:：]|[（(]注|^注[:：]|识别有误|识别错误)")


def parse_window(out):
    got = {}
    for k, v in _T_ID.findall(out or ""):
        v = core.clean_sub(v)
        got[int(k)] = "" if _META.search(v) else v
    return got


_EX = ThreadPoolExecutor(max_workers=8, thread_name_prefix="translate")


class Translator:
    """Translates finished lines in order. Each request holds every line still waiting plus earlier ones up to WINDOW in
    total, with their current subtitles; the reply may revise those (on_update(id, text, revised)).

    Speed: a request usually takes 1.3-2 s, but now and then the model stalls halfway through its reply (measured: 4 of 40
    over 3 s, up to 8 s; up to 20 s in replays). So
      - up to WORKERS requests run at once: lines that finish while one request is slow go out in the next one instead of
        waiting behind it (the slow request's lines are then context, marked as still being translated);
      - a request with no reply after HEDGE_AFTER s is sent a second time, and whichever reply comes first is used."""
    WINDOW, WORKERS, HEDGE_AFTER = 4, 2, 3.0

    def __init__(self, target, on_update, on_error, enabled=lambda: True, glossary=()):
        self.system, self.on_update, self.on_error, self.enabled = window_prompt(target, glossary), on_update, on_error, enabled
        self.rows, self.cond, self.stopping = [], threading.Condition(), False
        self.ths = [threading.Thread(target=self._run, daemon=True) for _ in range(self.WORKERS)]
        for t in self.ths: t.start()

    def add(self, k, text):
        with self.cond:
            self.rows.append({"id": k, "orig": text, "zh": None, "done": False, "busy": False})
            self.rows = self.rows[-40:]
            self.cond.notify()

    def stop(self, timeout=60):
        """Finish what is queued (or give up after timeout)."""
        with self.cond: self.stopping = True; self.cond.notify_all()
        end = time.time() + timeout
        for t in self.ths: t.join(max(0.1, end - time.time()))

    def _run(self):
        while True:
            with self.cond:
                while not any(not r["done"] and not r["busy"] for r in self.rows):
                    if self.stopping and not any(r["busy"] for r in self.rows): return
                    self.cond.wait(0.5)
                new = [r for r in self.rows if not r["done"] and not r["busy"]]
                for r in new: r["busy"] = True
                first = self.rows.index(new[0])
                before = [r for r in self.rows[:first] if r["done"] or r["busy"]]    # done, or in another request right now
                ctx = before[-(self.WINDOW - len(new)):] if len(new) < self.WINDOW else []
                win = [dict(r, new=False) for r in ctx] + [dict(r, new=True) for r in new]
            if not self.enabled():
                with self.cond:
                    for r in new: r["done"], r["busy"] = True, False
                    self.cond.notify_all()
                continue
            got = self._ask(win)
            with self.cond:
                for r in new:
                    r["done"], r["busy"] = True, False; z = got.get(r["id"]) or None; r["zh"] = z
                    self.on_update(r["id"], z, False)
                for w, r in zip(win, ctx):
                    z = got.get(r["id"])     # revise only lines that were already shown when this request was built
                    if w["done"] and z and z != r["zh"]: r["zh"] = z; self.on_update(r["id"], z, True)
                self.cond.notify_all()

    def _hedged(self, fn):
        """fn() once; if it hasn't returned after HEDGE_AFTER s, once more in parallel. The first good result wins (the
        other call is left to finish on its own)."""
        fs, err = [_EX.submit(fn)], None
        done, _ = wait(fs, timeout=self.HEDGE_AFTER)
        if not done: fs.append(_EX.submit(fn))
        while fs:
            done, _ = wait(fs, return_when=FIRST_COMPLETED)
            for f in done:
                fs.remove(f); e = f.exception()
                if e is None: return f.result()
                if isinstance(e, core.CreditError): raise e
                err = e
        raise err

    def _ask(self, win):
        lines = []
        for i, r in enumerate(win, 1):
            if r["new"]: lines.append(f'{i} (NEW): {r["orig"]}')
            else: lines.append(f'{i}: {r["orig"]}\n   shown: {r["zh"] if r["done"] and r["zh"] else "(none)"}')
        user = "\n".join(lines)
        want = [i for i, r in enumerate(win, 1) if r["new"]]
        call = lambda: core.llm(self.system, user, model=core.LIVE_MODEL, max_tokens=300 + 160 * len(win), effort="low", retries=2)
        got = {}
        for attempt in range(2):     # the model occasionally drops a line; one retry fixes almost all of these
            try:
                got = parse_window(self._hedged(call))
            except core.CreditError:
                self.on_error("translation: INSUFFICIENT_CREDITS"); break
            except Exception as e:
                if attempt: core.log("live translation failed:", str(e)[:300]); self.on_error("translation: " + core.user_error(e))
                continue
            if all(i in got for i in want): break
        return {win[i - 1]["id"]: v for i, v in got.items() if 1 <= i <= len(win)}
