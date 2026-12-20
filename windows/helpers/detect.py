"""detect (Windows): meeting detection + the small "Meeting detected" bar, a port of src/detect.swift run by backend/detect.py.

How it notices a meeting: Zoom, Teams, Meet in a browser, Slack huddles... all open the microphone, and Windows records who does
(the microphone privacy icon in the taskbar comes from the same data): under HKCU\\...\\CapabilityAccessManager\\ConsentStore\\microphone
each Store app has a subkey named after its package family, and desktop apps sit under NonPackaged with their exe path ('#' for
'\\'). An app is using the mic now when its LastUsedTimeStart > 0 and LastUsedTimeStop == 0. We poll that every second. No
permission is needed.

stdout (one JSON object per line, only on change and once at start):
  {"ev":"mic","precise":true,"any":true,"apps":[{"bundle":"zoom.exe","name":"Zoom Workplace","path":"C:\\...\\Zoom.exe"}],
   "front":{...the foreground window's app, same shape plus "pid"...}}
  {"ev":"click","action":"primary"|"secondary"|"timeout","tag":"..."}   the user answered the bar (timeout: nobody did)
stdin (one JSON object per line; exits when stdin closes):
  {"cmd":"show","tag":"start","title":"...","sub":"...","primary":"...","secondary":"...","brand":"C:\\...\\web\\logo.png","timeout":30}
     secondary goes in the chevron menu; timeout (seconds, optional) runs the countdown line and answers "timeout" when it ends
  {"cmd":"hide"}"""
import ctypes, json, os, queue, sys, threading, time, winreg
import tkinter as tk
import tkinter.font as tkfont
from ctypes import wintypes as W
import _winutil as U
from _winutil import user32, _sig

KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
# Store apps by package family: the exe name their windows have (so the backend can match the app to its window) and a name
PACKAGED = {"MSTeams_8wekyb3d8bbwe": ("ms-teams.exe", "Microsoft Teams"),
            "MicrosoftTeams_8wekyb3d8bbwe": ("msteams.exe", "Microsoft Teams (free)"),
            "Microsoft.SkypeApp_kzf8qxf38zg5c": ("skype.exe", "Skype"),
            "5319275A.WhatsAppDesktop_cv1g1gvanyjgm": ("whatsapp.exe", "WhatsApp")}
HERE = os.path.dirname(os.path.abspath(sys.executable)).lower()      # our bundled Python: capture.py's microphone isn't a meeting
wlock = threading.Lock()


def out(obj):
    with wlock:
        # ASCII JSON: the backend may read this pipe in the ANSI code page or in UTF-8
        try: sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
        except (OSError, ValueError): os._exit(0)


# ------------------------------------------------------------------ who is using the microphone
def in_use(k):
    try: return winreg.QueryValueEx(k, "LastUsedTimeStart")[0] > 0 and winreg.QueryValueEx(k, "LastUsedTimeStop")[0] == 0
    except OSError: return False


def subkeys(k):
    i = 0
    while True:
        try: name = winreg.EnumKey(k, i)
        except OSError: return
        i += 1
        try:
            with winreg.OpenKey(k, name) as s: yield name, s
        except OSError: continue


def mic_users():
    """[(kind, name)] of the entries holding the mic: ("exe", "C:\\...\\Zoom.exe") or ("pkg", "MSTeams_8wekyb3d8bbwe")."""
    res = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as root:
            for name, k in subkeys(root):
                if name == "NonPackaged":
                    res += [("exe", n.replace("#", "\\")) for n, s in subkeys(k) if in_use(s)]
                elif in_use(k): res.append(("pkg", name))
    except OSError: pass
    return res


def app_of(kind, name):
    if kind == "exe": return {"bundle": os.path.basename(name).lower(), "name": U.describe(name), "path": name}
    bundle, nice = PACKAGED.get(name) or (name, name.split("_")[0].split(".")[-1])
    return {"bundle": bundle, "name": nice, "path": ""}


last_report = None


def poll():
    global last_report
    users = [(k, n) for k, n in mic_users()
             if not (k == "exe" and (os.path.dirname(n).lower() == HERE or os.path.basename(n).lower() == "clarie.exe"))]
    if any(k == "exe" for k, _ in users):
        # an app that crashed while on a call never writes LastUsedTimeStop: only count exes that are still running
        running = {exe.lower() for _, exe in U.processes().values()}
        users = [(k, n) for k, n in users if k == "pkg" or os.path.basename(n).lower() in running]
    apps = {}
    for k, n in users:
        a = app_of(k, n); apps.setdefault(a["bundle"], a)
    apps = [apps[b] for b in sorted(apps)]
    msg = {"ev": "mic", "precise": True, "any": bool(users), "apps": apps}
    key = json.dumps(msg, sort_keys=True)      # the foreground app only matters when the source can't say who (never here)
    fg = user32.GetForegroundWindow()
    msg["front"] = U.app_info(U.window_app_pid(fg)) if fg else {}
    if key != last_report: last_report = key; out(msg)


def poller():
    while True:
        try: poll()
        except Exception as e: sys.stderr.write(f"detect: {e!r}\n")
        time.sleep(1.0)


_sig(user32.GetCursorPos, W.BOOL, ctypes.POINTER(W.POINT))


# ------------------------------------------------------------------ the bar
# A white card at the bottom right: title + subtitle on the left, a split button on the right ([Clarie icon  Start recording | ⌄],
# the chevron opening the other choices), and a thin line along the bottom that runs down while the bar waits for an answer
# (only when the backend gives a timeout; hovering pauses it). Same design as src/detect.swift.
class Bar:
    def __init__(self, root):
        self.root, self.tag, self.visible, self.anim, self.photo = root, "", False, None, None
        self.hwnd = U.make_panel(root, 0.99)        # layered from the start, so the fade can change -alpha later
        self.s = root.winfo_fpixels("1i") / 96
        if U.light_theme():
            self.bg, self.fg, self.sub, self.border, self.hover, self.line = "#ffffff", "#1b1b1b", "#6b6b66", "#dadad3", "#f2f2ee", "#b9b9b3"
        else:
            self.bg, self.fg, self.sub, self.border, self.hover, self.line = "#242422", "#ffffff", "#b5b5ad", "#45453f", "#383835", "#6a6a64"
        px = lambda v: -max(1, round(v * self.s))
        self.f_title = tkfont.Font(family="Segoe UI Semibold", size=px(15))
        self.f_sub = tkfont.Font(family="Segoe UI", size=px(13))
        self.f_btn = tkfont.Font(family="Segoe UI Semibold", size=px(14))
        self.f_chev = tkfont.Font(family="Segoe MDL2 Assets", size=px(10))
        root.configure(bg=self.border)
        self.frame = None
        self.secondary, self.total, self.left, self.hovering, self.menu_open, self.tick = "", 0.0, 0.0, False, False, None

    def part(self, parent, build, action):
        """One clickable part of the split button (works although the bar never takes the focus): hover tint, click on release."""
        f = tk.Frame(parent, bg=self.bg, cursor="hand2")
        kids = build(f)
        every = [f] + kids
        def paint(on):
            for w in every: w.configure(bg=self.hover if on else self.bg)
        def release(e):
            x, y = e.x_root - f.winfo_rootx(), e.y_root - f.winfo_rooty()
            if 0 <= x < f.winfo_width() and 0 <= y < f.winfo_height(): action()
        for w in every:
            w.bind("<Enter>", lambda e: paint(True)); w.bind("<Leave>", lambda e: paint(False))
            w.bind("<ButtonRelease-1>", release)
        return f

    def show(self, c):
        s, root = self.s, self.root
        self.tag = str(c.get("tag") or "")
        self.secondary = str(c.get("secondary") or "")
        if self.frame: self.frame.destroy()
        f = self.frame = tk.Frame(root, bg=self.bg)
        f.pack(fill="both", expand=True, padx=1, pady=1)
        row = tk.Frame(f, bg=self.bg)
        row.pack(fill="both", expand=True, padx=(round(22 * s), round(12 * s)))
        texts = tk.Frame(row, bg=self.bg)
        wrap = round(280 * s)
        tk.Label(texts, text=self.trim(c.get("title") or "", self.f_title, wrap), font=self.f_title, fg=self.fg, bg=self.bg, anchor="w").pack(fill="x")
        tk.Label(texts, text=self.trim(c.get("sub") or "", self.f_sub, wrap), font=self.f_sub, fg=self.sub, bg=self.bg, anchor="w").pack(fill="x")
        texts.pack(side="left")
        # the split button: an outlined box holding [icon  label] | ⌄
        box = tk.Frame(row, bg=self.border)
        inner = tk.Frame(box, bg=self.bg)
        inner.pack(padx=1, pady=1)
        self.photo = None
        try:
            from PIL import Image, ImageTk
            n = round(22 * s)
            self.photo = ImageTk.PhotoImage(Image.open(c.get("brand") or "").convert("RGBA").resize((n, n), Image.LANCZOS), master=root)
        except Exception: pass
        bh = round(38 * s)
        def main_part(p):
            kids = []
            if self.photo is not None:
                kids.append(tk.Label(p, image=self.photo, bg=self.bg)); kids[-1].pack(side="left", padx=(round(10 * s), round(8 * s)))
            kids.append(tk.Label(p, text=c.get("primary") or "OK", font=self.f_btn, fg=self.fg, bg=self.bg))
            kids[-1].pack(side="left", padx=(0 if self.photo is not None else round(14 * s), round(14 * s)), ipady=round(6 * s))
            return kids
        self.part(inner, main_part, lambda: self.answer("primary")).pack(side="left", fill="y")
        if self.secondary:
            tk.Frame(inner, bg=self.border, width=1).pack(side="left", fill="y")
            more = None
            def more_part(p):
                l = tk.Label(p, text="\ue70d", font=self.f_chev, fg=self.fg, bg=self.bg, width=3)     # ChevronDown
                l.pack(fill="both", expand=True); return [l]
            more = self.part(inner, more_part, lambda: self.open_menu(more))
            more.pack(side="left", fill="y")
        box.pack(side="right")
        inner.configure(height=bh)
        # the countdown line along the bottom edge
        self.bar = tk.Canvas(f, height=max(2, round(3 * s)), bg=self.bg, highlightthickness=0, bd=0)
        self.bar.place(relx=0, rely=1, anchor="sw", relwidth=1)
        self.bar_rect = self.bar.create_rectangle(0, 0, 0, round(3 * s), fill=self.line, outline="")
        for w in (f, row, texts, box): w.bind("<Enter>", lambda e: self._hover(True), add="+")
        f.bind("<Leave>", lambda e: self._hover(self._inside()), add="+")
        root.update_idletasks()
        w = min(max(row.winfo_reqwidth() + round(34 * s), round(380 * s)), round(620 * s)); h = round(64 * s)
        # bottom right of the screen with the mouse, just above the taskbar (where Windows shows notifications)
        p = W.POINT(); user32.GetCursorPos(ctypes.byref(p))
        _, (l, t, r, b) = U.monitor(p.x, p.y)
        x, y = r - w - round(14 * s), b - h - round(10 * s)
        U.round_corners(self.hwnd, w, h, round(18 * s))
        was = self.visible
        self.visible = True
        if was: root.geometry(f"{w}x{h}+{x}+{y}")
        else: self.animate(x + round(24 * s), x, y, w, h, 0.0, 1.0, 0.22)
        # countdown: the bar answers "timeout" by itself when nobody clicks (the backend treats it like the secondary choice)
        if self.tick: root.after_cancel(self.tick); self.tick = None
        try: self.total = float(c.get("timeout") or 0)
        except (TypeError, ValueError): self.total = 0.0
        self.left, self.hovering, self.menu_open = self.total, False, False
        if self.total > 0:
            self.last = time.monotonic(); self._count()
        else: self.bar.place_forget()
        try:
            import winsound
            winsound.PlaySound("Notification.Default", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception: pass

    def _inside(self):
        r = self.root
        x, y = r.winfo_pointerx() - r.winfo_rootx(), r.winfo_pointery() - r.winfo_rooty()
        return 0 <= x < r.winfo_width() and 0 <= y < r.winfo_height()

    def _hover(self, on): self.hovering = on

    def _count(self):
        now = time.monotonic(); dt, self.last = now - self.last, now
        if not self.visible or self.total <= 0: self.tick = None; return
        if not (self.hovering or self.menu_open): self.left -= dt
        if self.left <= 0: self.tick = None; return self.answer("timeout")
        width = self.bar.winfo_width() or self.root.winfo_width()
        self.bar.coords(self.bar_rect, 0, 0, width * self.left / self.total, self.bar.winfo_height())
        self.tick = self.root.after(33, self._count)

    def open_menu(self, anchor):
        m = tk.Menu(self.root, tearoff=0, font=self.f_sub)
        m.add_command(label=self.secondary, command=lambda: self.answer("secondary"))
        self.menu_open = True
        try: m.tk_popup(anchor.winfo_rootx(), anchor.winfo_rooty() + anchor.winfo_height() + round(4 * self.s))
        finally:
            m.grab_release(); self.menu_open = False

    @staticmethod
    def trim(text, font, width):
        """Single line, cut with an ellipsis (Tk labels can't truncate by themselves)."""
        if font.measure(text) <= width: return text
        while text and font.measure(text + "\u2026") > width: text = text[:-1]
        return text + "\u2026"

    def animate(self, x0, x1, y, w, h, a0, a1, dur, done=None):
        if self.anim: self.root.after_cancel(self.anim); self.anim = None
        start = time.monotonic()
        if self.root.state() == "withdrawn":
            self.root.attributes("-alpha", a0); self.root.geometry(f"{w}x{h}+{x0}+{y}"); self.root.deiconify()
        def step():
            k = min(1.0, (time.monotonic() - start) / dur); e = 1 - (1 - k) ** 3        # ease out
            self.root.attributes("-alpha", a0 + (a1 - a0) * e)
            self.root.geometry(f"{w}x{h}+{round(x0 + (x1 - x0) * e)}+{y}")
            if k < 1: self.anim = self.root.after(15, step)
            else:
                self.anim = None
                if done: done()
        step()

    def hide(self):
        if self.tick: self.root.after_cancel(self.tick); self.tick = None
        if not self.visible: return
        self.visible = False
        r = self.root
        x, y, w, h = r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height()
        self.animate(x, x, y, w, h, 1.0, 0.0, 0.18, done=r.withdraw)

    def answer(self, action):
        out({"ev": "click", "action": action, "tag": self.tag})
        self.hide()


def main():
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError): pass
    U.dpi_aware()
    root = tk.Tk()
    root.title("Clarie")
    bar = Bar(root)
    q = queue.Queue()

    def reader():
        for raw in sys.stdin.buffer:
            try: text = raw.decode("utf-8")
            except UnicodeDecodeError: text = raw.decode("mbcs", "replace")     # a text-mode pipe in the ANSI code page
            try: c = json.loads(text)
            except ValueError: continue
            if isinstance(c, dict): q.put(c)
        q.put(None)                     # the backend went away

    def pump():                         # Tk is driven from its own thread only
        try:
            while True:
                c = q.get_nowait()
                if c is None: os._exit(0)
                if c.get("cmd") == "show": bar.show(c)
                elif c.get("cmd") == "hide": bar.hide()
        except queue.Empty: pass
        root.after(50, pump)

    threading.Thread(target=reader, daemon=True).start()
    threading.Thread(target=poller, daemon=True).start()
    pump()
    root.mainloop()


if __name__ == "__main__":
    main()
