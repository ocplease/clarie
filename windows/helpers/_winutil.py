"""Win32 bits shared by the Windows helpers (capture, overlay, detect): DPI awareness, process -> app info, the process tree
Clarie runs in, monitors, and making a tkinter window a no-focus, no-taskbar, always-on-top panel. Plain ctypes, no pywin32."""
import ctypes, functools, os, winreg
from ctypes import wintypes as W

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32")
dwmapi = ctypes.WinDLL("dwmapi")
version = ctypes.WinDLL("version")
LONG_PTR = ctypes.c_ssize_t


def _sig(fn, res, *args):
    fn.restype, fn.argtypes = res, list(args)


_sig(user32.GetForegroundWindow, W.HWND)
_sig(user32.GetWindowThreadProcessId, W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
_sig(user32.GetWindowLongPtrW, LONG_PTR, W.HWND, ctypes.c_int)
_sig(user32.SetWindowLongPtrW, LONG_PTR, W.HWND, ctypes.c_int, LONG_PTR)
_sig(user32.SetWindowPos, W.BOOL, W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT)
_sig(user32.SetForegroundWindow, W.BOOL, W.HWND)
_sig(user32.SetWindowRgn, ctypes.c_int, W.HWND, W.HRGN, W.BOOL)
_sig(user32.MonitorFromPoint, W.HMONITOR, W.POINT, W.DWORD)
_sig(user32.EnumChildWindows, W.BOOL, W.HWND, ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM), W.LPARAM)
_sig(gdi32.CreateRoundRectRgn, W.HRGN, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
_sig(kernel32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
_sig(kernel32.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD))
_sig(kernel32.CloseHandle, W.BOOL, W.HANDLE)
_sig(kernel32.CreateToolhelp32Snapshot, W.HANDLE, W.DWORD, W.DWORD)
_sig(version.GetFileVersionInfoSizeW, W.DWORD, W.LPCWSTR, ctypes.POINTER(W.DWORD))
_sig(version.GetFileVersionInfoW, W.BOOL, W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p)
_sig(version.VerQueryValueW, W.BOOL, ctypes.c_void_p, W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(W.UINT))

GWL_EXSTYLE = -20
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x8, 0x80, 0x40000, 0x08000000


def dpi_aware():
    """Per-monitor DPI awareness: window sizes, positions and screenshots are real pixels, and text stays sharp."""
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)): return     # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 (1703+)
    except AttributeError: pass
    try: ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError): user32.SetProcessDPIAware()


def window_pid(hwnd):
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def exe_path(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION: works for other users' and elevated processes
    if not h: return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally: kernel32.CloseHandle(h)


@functools.lru_cache(maxsize=512)
def describe(path):
    """Friendly app name: the exe's FileDescription (then ProductName), else the file name without .exe."""
    try:
        n = version.GetFileVersionInfoSizeW(path, None)
        buf = ctypes.create_string_buffer(n) if n else None
        if buf and version.GetFileVersionInfoW(path, 0, n, buf):
            p, ln = ctypes.c_void_p(), W.UINT()
            langs = []
            if version.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(ln)) and ln.value >= 4:
                arr = (W.WORD * (ln.value // 2)).from_address(p.value)
                langs = [(arr[i], arr[i + 1]) for i in range(0, len(arr) - 1, 2)]
            for key in ("FileDescription", "ProductName"):
                for lang, cp in langs + [(0x0409, 0x04B0), (0x0409, 0x04E4)]:
                    if version.VerQueryValueW(buf, f"\\StringFileInfo\\{lang:04x}{cp:04x}\\{key}", ctypes.byref(p), ctypes.byref(ln)) and ln.value > 1:
                        s = ctypes.wstring_at(p.value, ln.value).split("\0")[0].strip()
                        if s: return s
    except OSError: pass
    return os.path.splitext(os.path.basename(path))[0]


def app_info(pid, path=None):
    """{"bundle": "zoom.exe", "name": "Zoom Workplace", "path": "C:\\...\\Zoom.exe", "pid": 123}. bundle is the lowercase exe name: the
    Windows stand-in for a macOS bundle id."""
    path = exe_path(pid) if path is None else path
    return {"bundle": os.path.basename(path).lower(), "name": describe(path) if path else "", "path": path, "pid": pid}


def window_app_pid(hwnd):
    """The process that owns a window. Store (UWP) apps draw inside ApplicationFrameHost's frame: report the app inside it."""
    pid = window_pid(hwnd)
    if not exe_path(pid).lower().endswith("\\applicationframehost.exe"): return pid
    found = []
    def cb(child, _):
        cp = window_pid(child)
        if cp != pid: found.append(cp); return False
        return True
    user32.EnumChildWindows(hwnd, ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)(cb), 0)
    return found[0] if found else pid


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD), ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", W.LONG),
                ("dwFlags", W.DWORD), ("szExeFile", W.WCHAR * 260)]


_sig(kernel32.Process32FirstW, W.BOOL, W.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_sig(kernel32.Process32NextW, W.BOOL, W.HANDLE, ctypes.POINTER(PROCESSENTRY32W))


def processes():
    """{pid: (parent pid, exe file name)} for every running process."""
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)          # TH32CS_SNAPPROCESS
    out = {}
    if not snap or snap == W.HANDLE(-1).value: return out
    try:
        e = PROCESSENTRY32W(); e.dwSize = ctypes.sizeof(e)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
            ok = kernel32.Process32NextW(snap, ctypes.byref(e))
    finally: kernel32.CloseHandle(snap)
    return out


def own_pids():
    """Clarie's processes: this helper, its parents up to Clarie.exe, everything Clarie.exe started (backend, WebView2...), and any
    other Clarie.exe. Run by hand (no Clarie.exe above us) it is just this process: the shell that started us is not ours."""
    procs, me = processes(), os.getpid()
    chain, p = [me], me
    while p in procs and procs[p][0] not in chain and len(chain) < 16:
        p = procs[p][0]; chain.append(p)
    roots = {q for q, (_, exe) in procs.items() if exe.lower() == "clarie.exe"}
    top = next((i for i, q in enumerate(chain) if q in roots), None)
    mine = set(chain[:top + 1]) if top is not None else {me}
    roots |= mine
    grew = True
    while grew:                       # every descendant of a Clarie process
        grew = False
        for q, (pp, _) in procs.items():
            if pp in roots and q not in roots: roots.add(q); grew = True
    return roots


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]


_sig(user32.GetMonitorInfoW, W.BOOL, W.HMONITOR, ctypes.POINTER(MONITORINFO))


def monitor(x=None, y=None):
    """(monitor rect, work area) as (left, top, right, bottom) of the screen at x, y (nearest), or of the primary screen."""
    mon = user32.MonitorFromPoint(W.POINT(int(x or 0), int(y or 0)), 1 if x is None else 2)  # MONITOR_DEFAULTTOPRIMARY / NEAREST
    mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(mi)
    user32.GetMonitorInfoW(mon, ctypes.byref(mi))
    r, w = mi.rcMonitor, mi.rcWork
    return (r.left, r.top, r.right, r.bottom), (w.left, w.top, w.right, w.bottom)


def light_theme():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError: return True


# ---------------------------------------------------------------- tkinter panels
def tk_hwnd(win): return int(win.wm_frame(), 16)      # the top-level wrapper Tk puts around the toplevel's own child window


def make_panel(win, alpha=1.0):
    """Turn a (still unmapped) Tk root into a borderless, always-on-top panel that never takes the focus and has no taskbar
    button, then leave it withdrawn. Tk activates the first window it maps (SetActiveWindow), so map it once off-screen, add
    WS_EX_NOACTIVATE, and hand the foreground back if it got taken. Later deiconify() uses SW_SHOWNOACTIVATE for override-redirect
    windows, and clicks on a WS_EX_NOACTIVATE window don't activate it (Tk passes WM_MOUSEACTIVATE to DefWindowProc)."""
    prev = user32.GetForegroundWindow()
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    if alpha < 1: win.attributes("-alpha", alpha)          # before our style change: Tk rewrites GWL_EXSTYLE when it adds WS_EX_LAYERED
    win.geometry("1x1+-32000+-32000")
    win.update()
    hwnd = tk_hwnd(win)
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, (ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) & ~WS_EX_APPWINDOW)
    if prev and user32.GetForegroundWindow() == hwnd: user32.SetForegroundWindow(prev)
    win.withdraw()
    return hwnd


def round_corners(hwnd, w, h, r):
    """Clip the window to a rounded rectangle (a window region works on Windows 10 and 11, layered or not). The system owns the region
    after SetWindowRgn, so it is not deleted here."""
    user32.SetWindowRgn(hwnd, gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, 2 * r, 2 * r), True)


def blend(fg, bg, a):
    """A colour at alpha a over bg, as #rrggbb (Tk has no per-widget transparency)."""
    f = [int(fg[i:i + 2], 16) for i in (1, 3, 5)]; b = [int(bg[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * a + y * (1 - a)):02x}" for x, y in zip(f, b))
