using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

// A child-held query handle keeps the name available for recovery.
sealed class Child : IDisposable
{
    const string Kernel = "kernel32.dll";
    [StructLayout(LayoutKind.Sequential)]
    struct Startup
    {
        public int Size;
        public IntPtr Reserved, Desktop, Title;
        public int X, Y, Width, Height, Cols, Rows, Fill, Flags;
        public short Show, Bytes;
        public IntPtr Data, Input, Output, Error;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct Info { public IntPtr Process, Thread; public int Pid, Tid; }

    [DllImport(Kernel, CharSet = CharSet.Unicode)]
    static extern bool CreateProcess(string file, StringBuilder command, IntPtr p, IntPtr t,
        bool inherit, uint flags, IntPtr env, string cwd, ref Startup startup, out Info info);
    [DllImport(Kernel, CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateJobObject(IntPtr attr, string name);
    [DllImport(Kernel, CharSet = CharSet.Unicode)]
    static extern SafeFileHandle OpenJobObject(uint access, bool inherit, string name);
    [DllImport(Kernel)] static extern IntPtr GetCurrentProcess();
    [DllImport(Kernel)]
    static extern bool DuplicateHandle(IntPtr source, SafeFileHandle handle, IntPtr target,
        out IntPtr copy, uint access, bool inherit, uint options);
    [DllImport(Kernel)] static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr process);
    [DllImport(Kernel)] static extern bool IsProcessInJob(SafeProcessHandle process, SafeFileHandle job, out bool member);
    [DllImport(Kernel)] static extern uint ResumeThread(IntPtr thread);
    [DllImport(Kernel)] static extern bool TerminateProcess(IntPtr process, uint code);
    [DllImport(Kernel)] static extern bool CloseHandle(IntPtr handle);
    [DllImport(Kernel)] static extern bool QueryInformationJobObject(SafeFileHandle job, int type, [Out] byte[] data, int size, IntPtr returned);

    readonly SafeFileHandle group;
    public Process Process { get; }
    Child(SafeFileHandle job, Process process) { group = job; Process = process; }
    static string Group(Run r) => @"Local\Daemon-" + r.Id;
    public bool Empty
    {
        get
        {
            // JOBOBJECT_BASIC_ACCOUNTING_INFORMATION.ActiveProcesses
            var buffer = new byte[48];
            return QueryInformationJobObject(group, 1, buffer, buffer.Length, IntPtr.Zero) &&
                   BitConverter.ToUInt32(buffer, 40) == 0;
        }
    }
    [DllImport(Kernel, CharSet = CharSet.Unicode)]
    static extern bool QueryFullProcessImageName(SafeProcessHandle process, uint flags, StringBuilder path, ref int length);
    string Image()
    {
        int length = 32768;
        var path = new StringBuilder(length);
        return QueryFullProcessImageName(Process.SafeHandle, 0, path, ref length) ? path.ToString() : "";
    }
    [DllImport("advapi32.dll")]
    static extern bool OpenProcessToken(SafeProcessHandle process, uint access, out SafeAccessTokenHandle token);
    bool SameUser()
    {
        if (!OpenProcessToken(Process.SafeHandle, 8, out var token)) return false;
        using (token)
        using (var child = new System.Security.Principal.WindowsIdentity(token.DangerousGetHandle()))
        using (var host = System.Security.Principal.WindowsIdentity.GetCurrent())
            return host.User != null && child.User != null && host.User.Equals(child.User);
    }
    public bool Matches(Run r) => !group.IsInvalid && Process.Id == r.Pid && SameUser() &&
        IsProcessInJob(Process.SafeHandle, group, out var member) && member &&
        Process.StartTime.ToFileTimeUtc() == r.Created &&
        string.Equals(Image(), r.Policy.Exe, StringComparison.OrdinalIgnoreCase);

    public static Child Recover(Run r)
    {
        var process = Process.GetProcessById(r.Pid);
        var child = new Child(OpenJobObject(4, false, Group(r)), process);
        try
        {
            if (!child.Matches(r)) throw new InvalidOperationException();
            return child;
        }
        catch { child.Dispose(); throw; }
    }

    static string Quote(string arg)
    {
        var b = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in arg)
        {
            if (c == '\\') { slashes++; continue; }
            b.Append('\\', c == '"' ? slashes * 2 + 1 : slashes).Append(c);
            slashes = 0;
        }
        return b.Append('\\', slashes * 2).Append('"').ToString();
    }

    public static Child Launch(Run r, Action persist)
    {
        var job = CreateJobObject(IntPtr.Zero, Group(r));
        var startup = new Startup { Size = Marshal.SizeOf<Startup>(), Flags = 1 };
        var policy = r.Policy;
        var line = new StringBuilder(string.Join(" ", policy.Args.Prepend(policy.Exe).Select(Quote)));
        if (job.IsInvalid || !CreateProcess(policy.Exe, line, IntPtr.Zero, IntPtr.Zero, false,
            0x08000004, IntPtr.Zero, policy.Directory ?? Path.GetDirectoryName(policy.Exe)!, ref startup, out var info))
        {
            job.Dispose();
            throw new InvalidOperationException();
        }
        Process? process = null;
        try
        {
            if (!AssignProcessToJobObject(job, info.Process)) throw new InvalidOperationException();
            // Keep the named object discoverable across host crashes. JOB_OBJECT_QUERY only.
            if (!DuplicateHandle(GetCurrentProcess(), job, info.Process, out _, 4, false, 0)) throw new InvalidOperationException();
            process = Process.GetProcessById(info.Pid);
            r.Pid = info.Pid;
            r.Created = process.StartTime.ToFileTimeUtc();
            var child = new Child(job, process);
            if (!child.Matches(r)) throw new InvalidOperationException();
            r.Verified = DateTimeOffset.UtcNow;
            persist();
            if (ResumeThread(info.Thread) == uint.MaxValue) throw new InvalidOperationException();
            return child;
        }
        catch
        {
            TerminateProcess(info.Process, 1);
            process?.Dispose();
            job.Dispose();
            throw;
        }
        finally { CloseHandle(info.Thread); CloseHandle(info.Process); }
    }

    public void Dispose() { Process.Dispose(); group.Dispose(); }
}
