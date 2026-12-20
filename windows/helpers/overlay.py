"""overlay (Windows): the always-on-top subtitle bar, a tkinter port of src/overlay.swift. Drag it anywhere (the spot is remembered
in %LOCALAPPDATA%\\Clarie\\overlay.json); the corner button collapses it to a small pill, and clicking the pill expands it again.
Reads JSON lines on stdin, exits when stdin closes:
{"lines":[{"orig":"...","zh":"...","fin":true}, ...]}   up to 4 finished sentences (oldest first), then optionally the sentence
still being spoken (fin=false, original only). The newest finished sentence is full size; older ones are smaller and dimmed.
Options: --width <fraction of the screen> --bottom <px from the bottom> --hide <seconds without updates> --zh-size --orig-size.
The bar never takes the focus (WS_EX_NOACTIVATE) and has no taskbar button, so the meeting app keeps the keyboard."""
import json, os, queue, sys, threading
import tkinter as tk
import tkinter.font as tkfont
import _winutil as U

opts = {"--width": 0.72, "--bottom": 130.0, "--hide": 12.0, "--zh-size": 26.0, "--orig-size": 17.0}
_a = sys.argv[1:]
for k, v in zip(_a, _a[1:]):
    if k in opts:
        try: opts[k] = float(v)
        except ValueError: pass
MAX_LINES, OLDER_SCALE, OLDER_ALPHA, ALPHA = 5, 0.82, 0.6, 0.86
BG, ORIG, ZH = "#0b0b0b", "#ffeb4d", "#ffffff"
STATE = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Clarie", "overlay.json")


class Overlay:
    def __init__(self, root):
        self.root, self.last, self.hide_job, self.drag, self.size = root, None, None, None, (0, 0)
        self.hwnd = U.make_panel(root, ALPHA)
        self.s = s = root.winfo_fpixels("1i") / 96           # Tk sizes are pixels here (DPI aware): scale the macOS point sizes
        root.configure(bg=BG, cursor="fleur")
        st = self.load()
        self.collapsed = bool(st.get("collapsed"))
        (ml, mt, mr, mb), _ = U.monitor()
        self.anchor = ((ml + mr) // 2, mb - round(opts["--bottom"] * s))      # bottom-centre of the bar; it grows upward
        a = st.get("anchor")
        if isinstance(a, list) and len(a) == 2:
            (l, t, r, b), _ = U.monitor(*a)
            if l + 20 <= a[0] <= r - 20 and t + 20 <= a[1] <= b - 20: self.anchor = (int(a[0]), int(a[1]))
        px = lambda size: -max(1, round(size * s))           # negative = pixels
        zh, og = opts["--zh-size"], opts["--orig-size"]
        self.fonts = {False: (tkfont.Font(family="Segoe UI", size=px(og)), tkfont.Font(family="Microsoft YaHei UI", size=px(zh), weight="bold")),
                      True: (tkfont.Font(family="Segoe UI", size=px(og * OLDER_SCALE)),
                             tkfont.Font(family="Microsoft YaHei UI", size=px(zh * OLDER_SCALE), weight="bold"))}
        self.body = tk.Frame(root, bg=BG)
        self.slots = []
        for _ in range(MAX_LINES):
            f = tk.Frame(self.body, bg=BG)
            o = tk.Label(f, bg=BG, justify="center"); z = tk.Label(f, bg=BG, justify="center")
            o.pack(); self.slots.append((f, o, z))
        d = round(22 * s)
        self.toggle = tk.Canvas(root, width=d, height=d, bg=BG, highlightthickness=0, cursor="hand2")
        self.toggle.create_oval(0, 0, d - 1, d - 1, fill=U.blend("#ffffff", BG, 0.16), outline="")
        self.toggle_mark = self.toggle.create_line(d * 0.3, d / 2, d * 0.7, d / 2, fill="#ffffff", width=max(1, round(1.6 * s)))
        self.pill = tk.Label(root, text="CC", bg=BG, fg="#ffffff", font=tkfont.Font(family="Segoe UI", size=px(13), weight="bold"))
        root.bind_all("<ButtonPress-1>", self.press)
        root.bind_all("<B1-Motion>", self.motion)
        root.bind_all("<ButtonRelease-1>", self.release)
        root.bind_all("<Enter>", lambda e: root.after(30, self.hover))
        root.bind_all("<Leave>", lambda e: root.after(30, self.hover))
        self.hovering = False
        self.hover_paint(False)

    # ------------------------------------------------------------ state
    def load(self):
        try:
            with open(STATE, encoding="utf-8") as f: return json.load(f)
        except (OSError, ValueError): return {}

    def save(self):
        try:
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            with open(STATE, "w", encoding="utf-8") as f: json.dump({"anchor": list(self.anchor), "collapsed": self.collapsed}, f)
        except OSError: pass

    # ------------------------------------------------------------ mouse
    def press(self, e):
        self.drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y(), False, e.widget is self.toggle)

    def motion(self, e):
        if not self.drag: return
        x0, y0, wx, wy, moved, on_toggle = self.drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) + abs(dy) > 3: moved = True
        self.drag = (x0, y0, wx, wy, moved, on_toggle)
        if moved and not on_toggle: self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def release(self, e):
        if not self.drag: return
        x0, y0, wx, wy, moved, on_toggle = self.drag
        self.drag = None
        if on_toggle:
            if not moved: self.set_collapsed(True)
        elif moved:
            w, h = self.size
            self.anchor = (wx + e.x_root - x0 + w // 2, wy + e.y_root - y0 + h)
            self.save()
        elif self.collapsed: self.set_collapsed(False)

    def hover(self):
        x, y = self.root.winfo_pointerxy()
        on = self.root.winfo_containing(x, y) is not None
        if on == self.hovering: return
        self.hovering = on
        if self.collapsed: return
        self.hover_paint(on)
        if on: self.cancel_hide()                  # don't vanish under the pointer
        else: self.arm_hide()

    def hover_paint(self, on):
        bg = U.blend("#ffffff", BG, 0.3 if on else 0.16)
        self.toggle.itemconfigure(1, fill=bg if on else U.blend(bg, BG, 0.35))
        self.toggle.itemconfigure(self.toggle_mark, fill="#ffffff" if on else U.blend("#ffffff", BG, 0.35))

    # ------------------------------------------------------------ layout
    def set_collapsed(self, c):
        self.collapsed = c
        self.save()
        self.hover_paint(False)
        self.render()

    def cancel_hide(self):
        if self.hide_job: self.root.after_cancel(self.hide_job); self.hide_job = None

    def arm_hide(self):
        self.cancel_hide()
        if not self.collapsed:          # the pill stays so the bar can always be brought back
            self.hide_job = self.root.after(int(opts["--hide"] * 1000), self.root.withdraw)

    def place(self, w, h, radius):
        """Put the bar on its anchor, kept inside the work area of the screen the anchor is on."""
        _, (l, t, r, b) = U.monitor(*self.anchor)
        x = min(max(self.anchor[0] - w // 2, l), r - w)
        y = min(max(self.anchor[1] - h, t), b - h)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.size = (w, h)
        U.round_corners(self.hwnd, w, h, radius)
        if self.root.state() == "withdrawn": self.root.deiconify()

    def update(self, st):
        self.last = st
        self.render()

    def render(self):
        if self.last is None: return
        s = self.s
        if self.collapsed:
            self.body.pack_forget(); self.toggle.place_forget()
            self.pill.pack(expand=True, fill="both")
            self.cancel_hide()
            self.place(round(46 * s), round(34 * s), round(17 * s))
            return
        self.pill.pack_forget()
        lines = [l for l in self.last.get("lines") or [] if isinstance(l, dict)][-MAX_LINES:]
        if not lines: self.root.withdraw(); return
        (ml, _, mr, _), _ = U.monitor(*self.anchor)
        w = round((mr - ml) * opts["--width"])
        wrap = w - round(68 * s)
        newest = max((i for i, l in enumerate(lines) if l.get("fin")), default=-1)
        for f, _, _ in self.slots: f.pack_forget()
        for i, l in enumerate(lines):
            f, o, z = self.slots[i]
            dim = bool(l.get("fin")) and i != newest
            a = OLDER_ALPHA if dim else 1.0
            fo, fz = self.fonts[dim]
            # one style for the original whether it's still being spoken or finished: the line grows in place and its
            # translation appears below it when done
            o.configure(text=l.get("orig") or "", font=fo, fg=U.blend(ORIG, BG, a), wraplength=wrap)
            if l.get("zh"):
                z.configure(text=l["zh"], font=fz, fg=U.blend(ZH, BG, a), wraplength=wrap); z.pack()
            else: z.pack_forget()
            f.pack(pady=(0, round(8 * s) if i < len(lines) - 1 else 0))
        self.body.pack(padx=round(34 * s), pady=round(10 * s), fill="x")
        self.toggle.place(relx=1.0, x=-round(6 * s), y=round(6 * s), anchor="ne")
        self.root.update_idletasks()
        h = max(self.body.winfo_reqheight() + round(20 * s), round(34 * s))
        self.place(w, h, round(12 * s))
        if not self.hovering: self.arm_hide()


def main():
    U.dpi_aware()
    root = tk.Tk()
    root.title("Clarie subtitles")
    ov = Overlay(root)
    q = queue.Queue()

    def reader():
        for raw in sys.stdin.buffer:
            try: st = json.loads(raw)
            except ValueError: continue
            if isinstance(st, dict): q.put(st)
        q.put(None)                     # the backend went away

    def pump():                         # Tk is driven from its own thread only; draw just the newest state
        st = None
        try:
            while True:
                st = q.get_nowait()
                if st is None: os._exit(0)
        except queue.Empty: pass
        if st: ov.update(st)
        root.after(50, pump)

    threading.Thread(target=reader, daemon=True).start()
    pump()
    root.mainloop()


if __name__ == "__main__":
    main()
