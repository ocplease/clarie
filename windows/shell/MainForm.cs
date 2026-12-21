using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32;

namespace Clarie
{
    /// The window: the dashboard (served by the backend on 127.0.0.1:8765) in a WebView2, plus the tray icon.
    /// Closing the window only hides it: Clarie keeps running to notice meetings (backend/detect.py).
    sealed class MainForm : Form
    {
        /// Gives the dashboard the same `window.webkit.messageHandlers.<name>.postMessage(x)` bridge WKWebView gives it on
        /// the Mac, carried over chrome.webview. The root class lets the page adjust for Windows; it isn't plain "win"
        /// because the dashboard already styles `.win` (the window-picker cards).
        const string Shim = @"(()=>{const v=window.chrome&&chrome.webview;if(!v)return;
const h=n=>({postMessage:b=>v.postMessage({name:n,body:b===undefined?null:b})});
window.webkit={messageHandlers:{settings:h('settings'),relaunch:h('relaunch'),update:h('update')}};
const mark=()=>document.documentElement&&document.documentElement.classList.add('platform-win');
mark();document.addEventListener('DOMContentLoaded',mark,{once:true});})();";

        static readonly HttpClient http = new HttpClient(new HttpClientHandler { UseProxy = false }) { Timeout = TimeSpan.FromSeconds(1.5) };
        static readonly string windowFile = Path.Combine(Paths.Local, "window.json");
        static readonly bool dark = SystemUsesDarkTheme();

        readonly WebView2 web = new WebView2 { Dock = DockStyle.Fill };
        readonly NotifyIcon tray;
        readonly Backend backend = new Backend();
        readonly SemaphoreSlim restartGate = new SemaphoreSlim(1, 1);
        bool webReady, webInitStarted, backendUp, startFailed, quitting, hinted;
        int waitGen;                                   // bumps on every (re)start, so an older readiness poll gives up
        string splashCaption = "";
        // HTML fullscreen (the video player)
        bool fullScreen; FormBorderStyle prevBorder; FormWindowState prevState; Rectangle prevBounds;

        public MainForm(bool hidden)
        {
            Text = "Clarie";
            Icon = LoadIcon(new Size(256, 256));
            AutoScaleMode = AutoScaleMode.None;        // sizes below are computed in pixels for the current DPI
            BackColor = dark ? Color.FromArgb(0x1b, 0x1b, 0x19) : Color.FromArgb(0xf6, 0xf6, 0xf0);
            // outer size: ~960x600 of page plus the frame and title bar (same minimum as the macOS app)
            MinimumSize = new Size(Px(980), Px(640));
            web.DefaultBackgroundColor = BackColor;    // no white flash before the first page paints
            Controls.Add(web);
            RestoreWindow();

            var menu = new ContextMenuStrip();
            menu.Items.Add("打开 Clarie", null, (s, e) => ShowMain());
            menu.Items.Add("退出 Clarie", null, (s, e) => Quit());
            tray = new NotifyIcon { Icon = LoadIcon(SystemInformation.SmallIconSize), Text = "Clarie", ContextMenuStrip = menu, Visible = true };
            tray.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) ShowMain(); };
            tray.DoubleClick += (s, e) => ShowMain();

            var _ = Handle;                            // a window handle even while hidden, so other threads can BeginInvoke
            StartBackend();
            if (!hidden) Show();
        }

        // ------------------------------------------------------------------ window

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            if (dark) { int on = 1; DwmSetWindowAttribute(Handle, 20, ref on, 4); }     // DWMWA_USE_IMMERSIVE_DARK_MODE: title bar follows the theme
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            InitWeb();
        }

        /// Bring the window forward: tray, a second launch, or the backend running MP_APP_EXE (a detected meeting whose
        /// window needs picking).
        public void ShowMain()
        {
            if (quitting) return;
            if (!Visible) Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            TopMost = true; TopMost = false;           // on top even when Windows refuses to hand over the focus
            Win32.SetForegroundWindow(Handle);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (!quitting && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                SaveWindow(); Hide();
                if (!hinted)
                {
                    hinted = true; SaveWindow();
                    tray.ShowBalloonTip(5000, "Clarie", "Clarie 仍在后台运行,开会时会提醒你。右键托盘图标可退出。", ToolTipIcon.None);
                }
                return;
            }
            if (!quitting)
            {
                // logoff / shutdown, or the installer's Restart Manager: no time for a long goodbye
                quitting = true; SaveWindow(); tray.Visible = false;
                backend.Stop(4_000); backend.Dispose();
            }
            base.OnFormClosing(e);
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            base.OnFormClosed(e);
            tray.Dispose();
            Application.ExitThread();
        }

        void RestoreWindow()
        {
            StartPosition = FormStartPosition.Manual;
            try
            {
                var j = Json.Obj(File.ReadAllText(windowFile));
                hinted = j.TryGetValue("hinted", out var h) && h is bool hb && hb;
                var r = new Rectangle(Convert.ToInt32(j["x"]), Convert.ToInt32(j["y"]), Convert.ToInt32(j["w"]), Convert.ToInt32(j["h"]));
                // only if it is still (mostly) on a connected screen
                if (r.Width >= MinimumSize.Width && r.Height >= MinimumSize.Height &&
                    Screen.AllScreens.Any(s => { var i = Rectangle.Intersect(s.WorkingArea, r); return i.Width >= 200 && i.Height >= 120; }))
                {
                    Bounds = r;
                    if (j.TryGetValue("max", out var m) && m is bool mb && mb) WindowState = FormWindowState.Maximized;
                    return;
                }
            }
            catch { }
            var wa = Screen.PrimaryScreen.WorkingArea;
            var size = new Size(Math.Min(Px(1360), wa.Width * 95 / 100), Math.Min(Px(880), wa.Height * 95 / 100));
            Bounds = new Rectangle(wa.Left + (wa.Width - size.Width) / 2, wa.Top + (wa.Height - size.Height) / 2, size.Width, size.Height);
        }

        void SaveWindow()
        {
            if (!IsHandleCreated) return;
            var r = fullScreen ? prevBounds : WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            var max = fullScreen ? prevState == FormWindowState.Maximized : WindowState == FormWindowState.Maximized;
            try
            {
                Directory.CreateDirectory(Paths.Local);
                File.WriteAllText(windowFile, Json.Str(new Dictionary<string, object> { ["x"] = r.X, ["y"] = r.Y, ["w"] = r.Width, ["h"] = r.Height, ["max"] = max, ["hinted"] = hinted }));
            }
            catch { }
        }

        void SetFullScreen(bool on)
        {
            if (on == fullScreen) return;
            if (on)
            {
                prevBorder = FormBorderStyle; prevState = WindowState;
                prevBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
                fullScreen = true;
                FormBorderStyle = FormBorderStyle.None; WindowState = FormWindowState.Normal;
                Bounds = Screen.FromControl(this).Bounds;      // the whole monitor, taskbar included
            }
            else
            {
                fullScreen = false;
                FormBorderStyle = prevBorder; Bounds = prevBounds; WindowState = prevState;
            }
        }

        // ------------------------------------------------------------------ web view

        async void InitWeb()
        {
            if (webInitStarted) return;
            webInitStarted = true;
            try
            {
                var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Paths.Local, "WebView2"));
                await web.EnsureCoreWebView2Async(env);
                var core = web.CoreWebView2;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.AreDevToolsEnabled = !Paths.IsPackaged;
                core.Settings.AreBrowserAcceleratorKeysEnabled = !Paths.IsPackaged;     // no F5 / Ctrl+P etc. in the app (copy/paste still work)
                core.Settings.IsPasswordAutosaveEnabled = false;
                await core.AddScriptToExecuteOnDocumentCreatedAsync(Shim);
                core.WebMessageReceived += OnWebMessage;
                core.NavigationStarting += (s, e) =>
                {
                    if (Allowed(e.Uri)) return;
                    e.Cancel = true; Program.OpenExternal(e.Uri);
                };
                core.NewWindowRequested += (s, e) => { e.Handled = true; Program.OpenExternal(e.Uri); };    // target=_blank, window.open
                core.ContainsFullScreenElementChanged += (s, e) => SetFullScreen(web.CoreWebView2.ContainsFullScreenElement);
                core.DocumentTitleChanged += (s, e) => Text = "Clarie";
                core.ProcessFailed += (s, e) =>
                {
                    Log.Write("web view process failed: " + e.ProcessFailedKind);
                    if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited || e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessUnresponsive)
                        try { web.CoreWebView2.Reload(); } catch { }
                };
                webReady = true;
                if (backendUp) web.CoreWebView2.Navigate(Paths.DashboardUrl);
                else ShowHtml(startFailed ? Pages.Message(Pages.StartFailed) : Pages.Splash(splashCaption));
            }
            catch (Exception e)
            {
                Log.Write("web view failed: " + e);
                MessageBox.Show(this, "Clarie 无法打开窗口(WebView2 出错)。请重新安装 Microsoft Edge WebView2 运行时后再试。\n\n" + e.Message, "Clarie",
                                MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        /// The dashboard and the shell's own pages; everything else opens in the default browser.
        static bool Allowed(string uri) =>
            uri == Paths.Origin || uri.StartsWith(Paths.Origin + "/", StringComparison.Ordinal) ||
            uri.StartsWith("blob:" + Paths.Origin + "/", StringComparison.Ordinal) ||
            uri.StartsWith("data:", StringComparison.Ordinal) || uri == "about:blank";

        void ShowHtml(string html)
        {
            if (webReady) try { web.CoreWebView2.NavigateToString(html); } catch (Exception e) { Log.Write("page: " + e.Message); }
        }

        /// From the dashboard (see Shim): mirrors userContentController in main.swift.
        void OnWebMessage(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            if (!e.Source.StartsWith(Paths.Origin + "/", StringComparison.Ordinal)) return;
            Dictionary<string, object> m;
            try { m = Json.Obj(e.WebMessageAsJson); } catch { return; }
            var name = m.TryGetValue("name", out var n) ? n as string : null;
            m.TryGetValue("body", out var body);
            switch (name)
            {
                case "relaunch":        // "Quit & Reopen"
                    Quit(relaunch: true);
                    break;
                case "update":          // backend/updater.py finished: "reload" = hot patch installed, "quit" = installer staged (it reopens Clarie)
                    if (body as string == "reload") StartBackend("正在更新…");
                    else if (body as string == "quit") Quit(confirm: false);
                    break;
                case "settings":        // credentials -> Credential Manager -> restart the backend with them
                    if (!(body is Dictionary<string, object> d)) return;
                    string V(string k) => d.TryGetValue(k, out var v) ? v as string ?? "" : "";
                    if (V("gateway_url") != "") Credentials.Set("gateway_url", V("gateway_url"));
                    if (V("token") != "") Credentials.Set("gateway_token", V("token"));
                    if (V("api_key") != "") Credentials.Set("api_key", V("api_key"));
                    StartBackend();
                    break;
            }
        }

        // ------------------------------------------------------------------ backend

        /// (Re)start the backend from BackendDir() (which may now be a fresh hot patch) and show the dashboard when it answers.
        async void StartBackend(string caption = "")
        {
            await restartGate.WaitAsync();
            try
            {
                if (quitting) return;
                var gen = ++waitGen;
                backendUp = false; startFailed = false; splashCaption = caption;
                ShowHtml(Pages.Splash(caption));
                if (backend.Running) await Task.Run(() => backend.Stop());
                if (quitting) return;
                if (!backend.Start(Paths.BackendDir())) { Fail(); return; }
                WaitReady(gen);
            }
            finally { restartGate.Release(); }
        }

        async void WaitReady(int gen)
        {
            var deadline = DateTime.UtcNow.AddSeconds(90);        // first start after install: Defender scans the bundled Python
            while (gen == waitGen && !quitting)
            {
                if (await IsOursAsync())
                {
                    if (gen != waitGen) return;
                    backendUp = true;
                    if (webReady) web.CoreWebView2.Navigate(Paths.DashboardUrl);
                    return;
                }
                if (!backend.Running || DateTime.UtcNow > deadline) { if (gen == waitGen) Fail(); return; }
                await Task.Delay(500);
            }
        }

        void Fail()
        {
            startFailed = true;
            Log.Write("backend not ready; see MeetingPilot-Data\\backend.log");
            ShowHtml(Pages.Message(Pages.StartFailed));
        }

        /// The server on the port is the backend started here (it knows the token), not another program that took the port first:
        /// only then does the web view, and the sign-in with it, go there.
        static async Task<bool> IsOursAsync()
        {
            try
            {
                var nonce = Guid.NewGuid().ToString("N");
                using (var r = await http.GetAsync(Paths.Origin + "/api/ping?n=" + nonce))
                {
                    if (!r.IsSuccessStatusCode) return false;
                    var j = Json.Obj(await r.Content.ReadAsStringAsync());
                    return j.TryGetValue("mac", out var mac) && mac as string == Paths.PingMac(nonce);
                }
            }
            catch { return false; }
        }

        static async Task<Dictionary<string, object>> StateAsync()
        {
            try
            {
                using (var q = new HttpRequestMessage(HttpMethod.Get, Paths.Origin + "/api/state"))
                {
                    q.Headers.TryAddWithoutValidation("X-Clarie-Token", Paths.Token);
                    using (var r = await http.SendAsync(q))
                        return r.IsSuccessStatusCode ? Json.Obj(await r.Content.ReadAsStringAsync()) : null;
                }
            }
            catch { return null; }
        }

        // ------------------------------------------------------------------ quit

        /// Tray "退出 Clarie", "Quit & Reopen", or an update. While recording, ask first (unless an update's installer is
        /// already waiting for us to exit).
        async void Quit(bool confirm = true, bool relaunch = false)
        {
            if (quitting) return;
            if (confirm)
            {
                var st = await StateAsync();
                if (st != null && st.TryGetValue("live_sid", out var sid) && sid is string)
                {
                    ShowMain();
                    if (!Ask("正在录制中,退出会中断本次录制。\n建议先在窗口里点「停止录制」。仍要退出吗?", "取消", "仍然退出")) return;
                }
                if (quitting) return;
            }
            quitting = true;
            waitGen++;
            SaveWindow(); Hide(); tray.Visible = false;
            await restartGate.WaitAsync();               // never race a restart in progress
            await Task.Run(() => backend.Stop());
            backend.Dispose();
            if (relaunch)
                try { Process.Start(new ProcessStartInfo(Paths.Exe, "--wait-pid " + Process.GetCurrentProcess().Id) { UseShellExecute = false }); }
                catch (Exception e) { Log.Write("relaunch: " + e.Message); }
            Close();
        }

        /// A two-button question ("cancel" is the default and Esc). MessageBox can't name its buttons.
        bool Ask(string text, string cancel, string ok)
        {
            using (var f = new Form { Text = "Clarie", FormBorderStyle = FormBorderStyle.FixedDialog, MaximizeBox = false, MinimizeBox = false, ShowInTaskbar = false,
                                      StartPosition = FormStartPosition.CenterParent, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
                                      Font = SystemFonts.MessageBoxFont, AutoScaleMode = AutoScaleMode.None, Padding = new Padding(Px(12)) })
            {
                var label = new Label { Text = text, AutoSize = true, MaximumSize = new Size(Px(420), 0), Margin = new Padding(0, 0, 0, Px(16)) };
                var bCancel = new Button { Text = cancel, DialogResult = DialogResult.Cancel, AutoSize = true, MinimumSize = new Size(Px(88), 0) };
                var bOk = new Button { Text = ok, DialogResult = DialogResult.OK, AutoSize = true, MinimumSize = new Size(Px(88), 0) };
                var buttons = new FlowLayoutPanel { FlowDirection = FlowDirection.RightToLeft, AutoSize = true, Dock = DockStyle.Fill, Margin = Padding.Empty };
                buttons.Controls.Add(bCancel); buttons.Controls.Add(bOk);
                var layout = new TableLayoutPanel { ColumnCount = 1, AutoSize = true, Dock = DockStyle.Fill };
                layout.Controls.Add(label); layout.Controls.Add(buttons);
                f.Controls.Add(layout);
                f.AcceptButton = bCancel; f.CancelButton = bCancel;
                return f.ShowDialog(this) == DialogResult.OK;
            }
        }

        // ------------------------------------------------------------------ helpers

        int Px(int px) => (int)Math.Round(px * DeviceDpi / 96.0);

        static Icon LoadIcon(Size size)
        {
            using (var s = typeof(MainForm).Assembly.GetManifestResourceStream("Clarie.ico")) return new Icon(s, size);
        }

        static bool SystemUsesDarkTheme()
        {
            try { return Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1) is int v && v == 0; }
            catch { return false; }
        }

        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);
    }
}
