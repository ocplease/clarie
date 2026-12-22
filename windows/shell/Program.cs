using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

namespace Clarie
{
    /// Where everything lives.
    /// Packaged (made by windows/package.ps1): <install>\Clarie.exe, <install>\app\{backend,web,config,bin,version.json},
    /// <install>\python\python.exe. Development build: the repo above windows\shell\bin\..., with its .venv and the Python
    /// helpers in windows\helpers.
    static class Paths
    {
        public const int Port = 8765;
        public static readonly string Origin = "http://127.0.0.1:" + Port;
        /// Per-launch secret for the local API (backend/server.py): the backend answers only requests that carry it, so other
        /// programs on this PC (and web pages, through DNS rebinding) can't use it. The web view gets it once, in the first URL.
        public static readonly string Token = NewToken();
        public static string DashboardUrl => Origin + "/?t=" + Token;

        static string NewToken()
        {
            var b = new byte[32];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(b);
            return Hex(b);
        }

        public static string Hex(byte[] b)
        {
            var sb = new StringBuilder(b.Length * 2);
            foreach (var x in b) sb.Append(x.ToString("x2"));
            return sb.ToString();
        }

        /// What the backend answers on /api/ping for this nonce: proof that it is the one started with Token.
        public static string PingMac(string nonce)
        {
            using (var h = new HMACSHA256(Encoding.UTF8.GetBytes(Token))) return Hex(h.ComputeHash(Encoding.UTF8.GetBytes(nonce)));
        }
        public static readonly string Exe = Process.GetCurrentProcess().MainModule.FileName;
        public static readonly string ExeDir = Path.GetDirectoryName(Exe);
        public static readonly string BundledDir = Path.Combine(ExeDir, "app");
        static readonly string bundledPython = Path.Combine(ExeDir, "python", "python.exe");
        public static readonly bool IsPackaged = File.Exists(Path.Combine(BundledDir, "backend", "server.py")) && File.Exists(bundledPython);
        public static readonly string ProjectDir = IsPackaged ? BundledDir : FindRepo();
        public static readonly string Python = IsPackaged ? bundledPython : Path.Combine(ProjectDir, ".venv", "Scripts", "python.exe");
        /// native helpers always come from the install (a hot patch only carries backend/web/config)
        public static readonly string Bin = IsPackaged ? Path.Combine(BundledDir, "bin") : Path.Combine(ProjectDir, "windows", "helpers");

        public static readonly string Local = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Clarie");
        /// In-app hot updates (backend/updater.py) unpack a newer backend + dashboard here, leaving the install untouched.
        public static readonly string PatchDir = Path.Combine(Local, "patch");
        public static readonly string Data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "MeetingPilot-Data");

        static string FindRepo()
        {
            for (var d = new DirectoryInfo(ExeDir); d != null; d = d.Parent)
                if (File.Exists(Path.Combine(d.FullName, "backend", "server.py"))) return d.FullName;
            return ExeDir;
        }

        static (int build, string shell)? VersionInfo(string dir)
        {
            try
            {
                var path = Path.Combine(dir, "version.json");
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return null;   // a link could lead to a pipe and hang the launch
                var j = Json.Obj(File.ReadAllText(path));
                return (Convert.ToInt32(j.TryGetValue("build", out var b) ? b ?? 0 : 0), j.TryGetValue("shell", out var s) ? s as string ?? "" : "");
            }
            catch { return null; }
        }

        /// The patch folder holds exactly a signed hot patch (backend\updsig.py, run from the install, never the patch's own copy).
        /// Any program the user runs can write that folder, and whatever is there would run as Clarie.
        static bool PatchIsSigned()
        {
            try
            {
                var psi = new ProcessStartInfo(Python, "-I " + Q(Path.Combine(BundledDir, "backend", "updsig.py")) + " --check-patch " + Q(PatchDir) + " " + Q(BundledDir))
                { UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true, RedirectStandardOutput = true };
                using (var p = Process.Start(psi))
                {
                    var err = p.StandardError.ReadToEndAsync();      // not ReadToEnd: a stuck check would block before the timeout
                    if (!p.WaitForExit(30_000)) { try { p.Kill(); } catch { } Log.Write("hot patch check timed out"); return false; }
                    if (p.ExitCode != 0) Log.Write(err.Wait(2_000) ? err.Result.Trim() : "hot patch refused");
                    return p.ExitCode == 0;
                }
            }
            catch (Exception e) { Log.Write("hot patch check failed: " + e.Message); return false; }
        }

        static string Q(string a) => "\"" + a + "\"";

        /// Directory the backend runs from: the hot patch when it applies, else the install (packaged) or the repo (dev).
        /// The patch is used only while it matches this install's native shell and is newer than what the install carries;
        /// otherwise it is stale (e.g. left over from before a full update) and removed.
        public static string BackendDir()
        {
            if (!IsPackaged) return ProjectDir;
            var p = VersionInfo(PatchDir);
            var b = VersionInfo(BundledDir);
            if (p != null && b != null)
            {
                if (p.Value.shell == b.Value.shell && p.Value.build > b.Value.build && File.Exists(Path.Combine(PatchDir, "backend", "server.py"))
                    && PatchIsSigned())
                    return PatchDir;
                try { Directory.Delete(PatchDir, true); } catch (Exception e) { Log.Write("stale patch not removed: " + e.Message); }
            }
            return BundledDir;
        }
    }

    static class Json
    {
        static readonly JavaScriptSerializer js = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        public static Dictionary<string, object> Obj(string s) => js.DeserializeObject(s) as Dictionary<string, object> ?? new Dictionary<string, object>();
        public static string Str(object o) => js.Serialize(o);
    }

    /// The shell's own few lines (backend output goes to MeetingPilot-Data\backend.log).
    static class Log
    {
        static readonly object gate = new object();
        static readonly string path = Path.Combine(Paths.Local, "shell.log");

        public static void Write(string line)
        {
            lock (gate)
            {
                try
                {
                    Directory.CreateDirectory(Paths.Local);
                    if (File.Exists(path) && new FileInfo(path).Length > 1 << 20) File.Delete(path);
                    File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + line + Environment.NewLine);
                }
                catch { }
            }
        }
    }

    static class Program
    {
        const string MutexName = @"Local\ClarieApp", ShowEventName = @"Local\ClarieApp.Show";

        [STAThread]
        static int Main(string[] args)
        {
            var hidden = Array.IndexOf(args, "--hidden") >= 0;        // autostart: straight to the tray
            // "relaunch" starts a fresh copy with --wait-pid: let the old one finish quitting before taking over
            var w = Array.IndexOf(args, "--wait-pid");
            if (w >= 0 && w + 1 < args.Length && int.TryParse(args[w + 1], out var pid))
            {
                try { using (var old = Process.GetProcessById(pid)) old.WaitForExit(90_000); } catch (ArgumentException) { }
            }

            // same id as the installer's shortcuts, so the taskbar groups the window with the pinned/Start-menu icon
            try { Win32.SetCurrentProcessExplicitAppUserModelID("Clarie.App"); } catch { }

            // Single instance. A second launch (the user, or the backend running MP_APP_EXE when it notices a meeting)
            // asks the running copy to show its window, and leaves.
            var show = new EventWaitHandle(false, EventResetMode.AutoReset, ShowEventName);
            var mutex = new Mutex(true, MutexName, out var first);
            if (!first)
            {
                Win32.AllowSetForegroundWindow(Win32.ASFW_ANY);     // lets the running copy come to the front
                show.Set();
                return 0;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            // an error in a handler is logged instead of ending Clarie (and with it the recording the backend is making)
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += (s, e) => Log.Write("error: " + e.Exception);
            AppDomain.CurrentDomain.UnhandledException += (s, e) => Log.Write("crash: " + e.ExceptionObject);

            try { CoreWebView2Environment.GetAvailableBrowserVersionString(); }
            catch (WebView2RuntimeNotFoundException)
            {
                if (MessageBox.Show("Clarie 需要 Microsoft Edge WebView2 运行时。\n点「确定」打开下载页面,安装后再打开 Clarie。\n\n"
                                    + "Clarie needs the Microsoft Edge WebView2 Runtime. Click OK to download it, then open Clarie again.",
                                    "Clarie", MessageBoxButtons.OKCancel, MessageBoxIcon.Information) == DialogResult.OK)
                    OpenExternal("https://go.microsoft.com/fwlink/p/?LinkId=2124703");
                return 1;
            }

            Log.Write($"start {(Paths.IsPackaged ? "packaged" : "dev")} {Paths.Exe}");
            var form = new MainForm(hidden);
            // the show request arrives on a pool thread; hand it to the UI thread
            ThreadPool.RegisterWaitForSingleObject(show, (_, __) => { try { form.BeginInvoke((Action)form.ShowMain); } catch { } }, null, -1, false);
            Application.Run(new ApplicationContext());     // no main form: closing the window only hides it; MainForm.Quit ends the loop
            GC.KeepAlive(mutex);
            return 0;
        }

        /// Default browser, for links that leave the dashboard. Only web/mail links.
        public static void OpenExternal(string url)
        {
            if (!Uri.TryCreate(url, UriKind.Absolute, out var u) || (u.Scheme != "https" && u.Scheme != "http" && u.Scheme != "mailto")) return;
            try { Process.Start(new ProcessStartInfo(u.AbsoluteUri) { UseShellExecute = true }); } catch (Exception e) { Log.Write("open " + url + ": " + e.Message); }
        }
    }
}
