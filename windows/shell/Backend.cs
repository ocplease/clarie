using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;

namespace Clarie
{
    /// The Python backend (backend/server.py). It runs with a hidden console, its output appended to
    /// MeetingPilot-Data\backend.log, and its stdin is a pipe that stays open: closing it is how the shell asks it to stop
    /// (it finishes a running recording first). It sits in a kill-on-close job so it never outlives the shell.
    sealed class Backend : IDisposable
    {
        readonly KillOnCloseJob job;
        readonly object logGate = new object();
        Process proc;
        FileStream log;

        public Backend()
        {
            try { job = new KillOnCloseJob(); } catch (Exception e) { Log.Write("job object unavailable: " + e.Message); }
        }

        public bool Running { get { try { return proc != null && !proc.HasExited; } catch { return false; } } }

        public bool Start(string dir)
        {
            var psi = new ProcessStartInfo(Paths.Python, Quote(Path.Combine(dir, "backend", "server.py")))
            {
                WorkingDirectory = Path.Combine(dir, "backend"),
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            };
            var env = psi.EnvironmentVariables;
            env["MP_PORT"] = Paths.Port.ToString();
            env["MP_TOKEN"] = Paths.Token;
            env["PYTHONUNBUFFERED"] = "1";
            env["PYTHONIOENCODING"] = "utf-8";
            env["PYTHONUTF8"] = "1";                   // open() and pipes default to UTF-8, not the ANSI code page
            env["MP_PLATFORM"] = "windows";
            env["MP_BIN"] = Paths.Bin;
            env["MP_APP_EXE"] = Paths.Exe;
            if (Paths.IsPackaged) env["MP_BUNDLE_DIR"] = Paths.BundledDir;   // update keys come from the install, never from a hot patch             // the backend runs it to bring the window forward (and to find the install for updates)
            if (Paths.IsPackaged)
            {
                env["PYTHONDONTWRITEBYTECODE"] = "1"; env["PYTHONNOUSERSITE"] = "1";
                env.Remove("PYTHONPATH"); env.Remove("PYTHONHOME"); env.Remove("PYTHONPYCACHEPREFIX");   // a cache prefix is read even with DONTWRITEBYTECODE
            }
            string url = Credentials.Get("gateway_url"), tok = Credentials.Get("gateway_token"), key = Credentials.Get("api_key");
            if (url != "" && tok != "") { env["ANTHROPIC_BEDROCK_BASE_URL"] = url; env["AWS_BEARER_TOKEN_BEDROCK"] = tok; }
            if (key != "") env["ANTHROPIC_API_KEY"] = key;

            OpenLog();
            try
            {
                var p = Process.Start(psi);
                if (job != null && !job.Add(p.Handle)) Log.Write("backend not added to the job object");
                Pump(p.StandardOutput.BaseStream);
                Pump(p.StandardError.BaseStream);
                proc = p;
                Log.Write($"backend {p.Id} from {dir}");
                return true;
            }
            catch (Exception e)
            {
                Log.Write($"backend failed to start: {e.Message} ({Paths.Python}, {dir})");
                return false;
            }
        }

        /// Close stdin and give the backend time to wrap up (a recording in progress needs a while to finalize); kill it if
        /// it doesn't exit. Blocking: call it off the UI thread.
        public void Stop(int waitMs = 60_000)
        {
            var p = proc; proc = null;
            if (p == null) return;
            try
            {
                if (!p.HasExited)
                {
                    try { p.StandardInput.Close(); } catch { }
                    if (!p.WaitForExit(waitMs)) { Log.Write("backend did not exit, killing it"); p.Kill(); p.WaitForExit(5_000); }
                }
            }
            catch (Exception e) { Log.Write("backend stop: " + e.Message); }
            finally { p.Dispose(); }
        }

        /// The job closes with the shell; this makes it explicit on a normal quit (also ends anything the backend left behind).
        public void Dispose() => job?.Dispose();

        void OpenLog()
        {
            lock (logGate)
            {
                if (log != null) return;
                try
                {
                    Directory.CreateDirectory(Paths.Data);
                    var path = Path.Combine(Paths.Data, "backend.log");
                    if (File.Exists(path) && new FileInfo(path).Length > 20 << 20)        // keep one old log, not an ever-growing one
                    {
                        File.Copy(path, path + ".1", true); File.Delete(path);
                    }
                    log = new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete);
                    var head = Encoding.UTF8.GetBytes($"\r\n---- Clarie {DateTime.Now:yyyy-MM-dd HH:mm:ss}\r\n");
                    log.Write(head, 0, head.Length); log.Flush();
                }
                catch (Exception e) { Log.Write("backend.log: " + e.Message); }
            }
        }

        /// Copy one of the backend's output pipes into the log as raw bytes (stdout and stderr share the file).
        void Pump(Stream s) => Task.Run(() =>
        {
            var buf = new byte[8192];
            try
            {
                int n;
                while ((n = s.Read(buf, 0, buf.Length)) > 0)
                    lock (logGate) { if (log != null) { log.Write(buf, 0, n); log.Flush(); } }
            }
            catch { }
        });

        static string Quote(string a) => "\"" + a + "\"";
    }
}
