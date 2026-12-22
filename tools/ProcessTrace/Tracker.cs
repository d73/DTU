using System.Diagnostics;
using System.Management;
using System.Text.Json;
using System.Text.RegularExpressions;

record Spawn(int Pid, int ParentPid, string Name, DateTime StartedUtc, string? Command);
record Entry(int Id, Spawn Child, string? ParentName, int? ParentId)
{
    public (int Handles, int Threads, long Bytes)? Baseline { get; set; }
}

sealed class Tracker(TextWriter output, HashSet<int> roots, bool commands)
{
    readonly Dictionary<int, Entry> active = [];
    readonly Dictionary<int, string> names = [];
    int starts, exits;

    public static IEnumerable<Spawn> Snapshot(int session)
    {
        using var search = new ManagementObjectSearcher(
            "SELECT ProcessId,ParentProcessId,Name,CreationDate,CommandLine FROM Win32_Process WHERE SessionId=" + session);
        using var rows = search.Get();
        foreach (ManagementObject row in rows)
        using (row)
        {
            if (row["CreationDate"] is not string created) continue;
            yield return new((int)(uint)row["ProcessId"], (int)(uint)row["ParentProcessId"],
                (string)row["Name"], ManagementDateTimeConverter.ToDateTime(created).ToUniversalTime(),
                row["CommandLine"] as string);
        }
    }

    public void Seed(IEnumerable<Spawn> snapshot)
    {
        var rows = snapshot.ToDictionary(p => p.Pid);
        var seen = new HashSet<int>();
        void Visit(Spawn p)
        {
            if (!seen.Add(p.Pid)) return;
            if (rows.TryGetValue(p.ParentPid, out var parent) && parent.StartedUtc <= p.StartedUtc)
                Visit(parent);
            Start(p, true);
        }
        foreach (var p in rows.Values.OrderBy(p => p.StartedUtc)) Visit(p);
        roots.Clear(); // A selected PID is valid only for its original lifetime.
    }

    // The log is local. Mask common credentials even in explicit command mode.
    static readonly Regex Secret = new(
        """(?i)((?:token|password|passwd|secret|api[-_]?key|bearer)["']*[\s:=]+)(?:"[^"]*"|'[^']*'|[^\s]+)""",
        RegexOptions.NonBacktracking);

    void Write(object row) => output.WriteLine(JsonSerializer.Serialize(row));

    public void Start(Spawn p, bool existing = false)
    {
        if (active.Remove(p.Pid, out var stale))
            Write(new { Kind = "missingExit", stale.Id, p.Pid });
        names[p.Pid] = p.Name;
        active.TryGetValue(p.ParentPid, out var parent);
        if (parent == null && !roots.Contains(p.Pid) &&
            !p.Name.Equals("DTU.exe", StringComparison.OrdinalIgnoreCase)) return;
        p = p with { Command = commands && p.Command != null ? Secret.Replace(p.Command, "$1[masked]") : null };
        var entry = new Entry(++starts, p, names.GetValueOrDefault(p.ParentPid), parent?.Id);
        active.Add(p.Pid, entry);
        Write(new { Kind = existing ? "existing" : "start", entry.Id, entry.ParentId,
            entry.ParentName, p.ParentPid, p.Name, p.Pid, p.StartedUtc, p.Command });
    }

    public void Stop(int pid, DateTime exitedUtc, int exitCode)
    {
        names.Remove(pid);
        if (!active.Remove(pid, out var entry)) return;
        exits++;
        Write(new { Kind = "exit", entry.Id, Pid = pid, ExitedUtc = exitedUtc, ExitCode = exitCode });
    }

    public void Report(int lost, bool final = false)
    {
        var now = DateTime.UtcNow;
        foreach (var entry in active.Values)
        {
            var p = entry.Child;
            var parentGone = entry.ParentId is int id && active.GetValueOrDefault(p.ParentPid)?.Id != id;
            try
            {
                using var proc = Process.GetProcessById(p.Pid);
                if (Math.Abs((proc.StartTime.ToUniversalTime() - p.StartedUtc).TotalSeconds) > 1)
                    throw new InvalidOperationException();
                var handles = proc.HandleCount;
                var threads = proc.Threads.Count;
                var bytes = proc.PrivateMemorySize64;
                var first = entry.Baseline ??= (handles, threads, bytes);
                Write(new { Kind = "sample", AtUtc = now, entry.Id, p.Name, p.Pid, ParentExited = parentGone,
                    Handles = handles, Threads = threads, PrivateBytes = bytes,
                    HandleChange = handles - first.Handles, ThreadChange = threads - first.Threads,
                    PrivateByteChange = bytes - first.Bytes });
                if (final)
                    Console.WriteLine($"{p.Name} ({p.Pid}){(parentGone ? " [parent exited]" : "")}  " +
                        $"{handles} handles ({handles - first.Handles:+0;-0;0}), " +
                        $"{threads} threads ({threads - first.Threads:+0;-0;0}), " +
                        $"{bytes / 1048576.0:F1} MiB ({(bytes - first.Bytes) / 1048576.0:+0.0;-0.0;0.0})");
            }
            catch (Exception ex) when (ex is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                Write(new { Kind = "unavailable", AtUtc = now, entry.Id, p.Pid });
            }
        }
        Write(new { Kind = final ? "end" : "summary", AtUtc = now, Starts = starts, Exits = exits,
            OpenIds = active.Values.Select(e => e.Id).ToArray(), EventsLost = lost });
        Console.WriteLine($"{now:T} UTC   {starts} seen   {exits} exited   {active.Count} open   {lost} events lost");
    }
}
