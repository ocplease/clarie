using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

namespace Clarie
{
    /// Windows Credential Manager (generic credentials "MeetingPilot/<key>"): the Keychain of main.swift.
    static class Credentials
    {
        const int CRED_TYPE_GENERIC = 1, CRED_PERSIST_LOCAL_MACHINE = 2;

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct CREDENTIAL
        {
            public int Flags, Type;
            public string TargetName, Comment;
            public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
            public int CredentialBlobSize;
            public IntPtr CredentialBlob;
            public int Persist, AttributeCount;
            public IntPtr Attributes;
            public string TargetAlias, UserName;
        }

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CredReadW(string target, int type, int flags, out IntPtr cred);
        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CredWriteW(ref CREDENTIAL cred, int flags);
        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CredDeleteW(string target, int type, int flags);
        [DllImport("advapi32.dll")]
        static extern void CredFree(IntPtr cred);

        // A generic credential holds at most 2560 bytes; gateway tokens can be longer, so values are stored as UTF-8 in
        // "MeetingPilot/<key>", "MeetingPilot/<key>#1", ... and read back until a part is missing.
        const int MaxBlob = 2560, MaxParts = 32;
        static string Target(string key, int part) => "MeetingPilot/" + key + (part == 0 ? "" : "#" + part);

        static byte[] Read(string target)
        {
            if (!CredReadW(target, CRED_TYPE_GENERIC, 0, out var p)) return null;
            try
            {
                var c = Marshal.PtrToStructure<CREDENTIAL>(p);
                var b = new byte[c.CredentialBlob == IntPtr.Zero ? 0 : c.CredentialBlobSize];
                if (b.Length > 0) Marshal.Copy(c.CredentialBlob, b, 0, b.Length);
                return b;
            }
            finally { CredFree(p); }
        }

        public static string Get(string key)
        {
            var all = new System.IO.MemoryStream();
            for (var i = 0; i < MaxParts; i++)
            {
                var b = Read(Target(key, i));
                if (b == null) break;
                all.Write(b, 0, b.Length);
            }
            return Encoding.UTF8.GetString(all.ToArray());
        }

        public static void Set(string key, string value)
        {
            for (var i = 0; i < MaxParts && CredDeleteW(Target(key, i), CRED_TYPE_GENERIC, 0); i++) { }
            if (string.IsNullOrEmpty(value)) return;
            var b = Encoding.UTF8.GetBytes(value);
            for (int i = 0, off = 0; off < b.Length && i < MaxParts; i++, off += MaxBlob)
            {
                var n = Math.Min(MaxBlob, b.Length - off);
                var blob = Marshal.AllocHGlobal(n);
                try
                {
                    Marshal.Copy(b, off, blob, n);
                    var c = new CREDENTIAL { Type = CRED_TYPE_GENERIC, TargetName = Target(key, i), UserName = key, Persist = CRED_PERSIST_LOCAL_MACHINE,
                                             CredentialBlob = blob, CredentialBlobSize = n };
                    if (!CredWriteW(ref c, 0)) { Log.Write("credential " + key + " not saved: " + new Win32Exception().Message); return; }
                }
                finally { Marshal.FreeHGlobal(blob); }
            }
        }
    }

    /// A job object that takes the backend (and everything it starts) down with the shell, even if the shell crashes.
    /// BREAKAWAY_OK lets the backend start the full-update script outside the job (CREATE_BREAKAWAY_FROM_JOB), so that
    /// script survives our exit and can run the installer.
    sealed class KillOnCloseJob : IDisposable
    {
        const int JobObjectExtendedLimitInformation = 9;
        const uint KILL_ON_JOB_CLOSE = 0x2000, BREAKAWAY_OK = 0x800;

        [StructLayout(LayoutKind.Sequential)]
        struct BASIC_LIMIT
        {
            public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
        }
        [StructLayout(LayoutKind.Sequential)]
        struct IO_COUNTERS { public ulong a, b, c, d, e, f; }
        [StructLayout(LayoutKind.Sequential)]
        struct EXTENDED_LIMIT
        {
            public BASIC_LIMIT Basic;
            public IO_COUNTERS Io;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateJobObjectW(IntPtr attrs, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool SetInformationJobObject(IntPtr job, int cls, ref EXTENDED_LIMIT info, int size);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr h);

        IntPtr handle;

        public KillOnCloseJob()
        {
            handle = CreateJobObjectW(IntPtr.Zero, null);
            if (handle == IntPtr.Zero) throw new Win32Exception();
            var info = new EXTENDED_LIMIT { Basic = new BASIC_LIMIT { LimitFlags = KILL_ON_JOB_CLOSE | BREAKAWAY_OK } };
            if (!SetInformationJobObject(handle, JobObjectExtendedLimitInformation, ref info, Marshal.SizeOf<EXTENDED_LIMIT>()))
                throw new Win32Exception();
        }

        public bool Add(IntPtr process) => AssignProcessToJobObject(handle, process);

        public void Dispose()
        {
            if (handle != IntPtr.Zero) { CloseHandle(handle); handle = IntPtr.Zero; }
        }
    }

    static class Win32
    {
        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        public static extern void SetCurrentProcessExplicitAppUserModelID(string id);
        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hwnd);
        [DllImport("user32.dll")]
        public static extern bool AllowSetForegroundWindow(int pid);
        public const int ASFW_ANY = -1;
    }
}
