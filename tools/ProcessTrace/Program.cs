using System.Diagnostics;
using Microsoft.Diagnostics.Tracing.Parsers;
using Microsoft.Diagnostics.Tracing.Session;

var roots = new HashSet<int>();
foreach (var arg in args)
{
    if (arg is "--commands" or "--snapshot" or "--test") continue;
    if (int.TryParse(arg, out var pid) && pid > 0) roots.Add(pid);
    else
    {
        Console.Error.WriteLine("Usage: ProcessTrace [--commands] [--snapshot] [extra-root-pid ...]");
        return 2;
    }
}
if (args.Contains("--test")) return Checks.Run();

using var self = Process.GetCurrentProcess();
var once = args.Contains("--snapshot");
if (!once && TraceEventSession.IsElevated() != true)
{
    Console.Error.WriteLine("Run the tracer in an Administrator terminal for live events, or use --snapshot.");
    return 1;
}
var directory = Path.GetFullPath(@"..\..\..\traces", AppContext.BaseDirectory);
Directory.CreateDirectory(directory);
var path = Path.Combine(directory, $"{DateTime.UtcNow:yyyyMMdd-HHmmss}-{self.Id}.jsonl");
using var log = new StreamWriter(File.Open(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read)) { AutoFlush = true };
Console.WriteLine(path);
var tracker = new Tracker(log, roots, args.Contains("--commands"));
var sessionId = self.SessionId;
if (once)
{
    tracker.Seed(Tracker.Snapshot(sessionId));
    tracker.Report(0, true);
    return 0;
}

using var session = new TraceEventSession($"DTU-ProcessTrace-{self.Id}");
using var stop = new ManualResetEventSlim();
Console.CancelKeyPress += (_, e) => { e.Cancel = true; stop.Set(); };
session.EnableKernelProvider(KernelTraceEventParser.Keywords.Process);
var boundary = DateTime.UtcNow;
var source = session.Source;
// Seed older processes while ETW buffers new launches. Only retain names for unrelated processes.
tracker.Seed(Tracker.Snapshot(sessionId).Where(p => p.StartedUtc < boundary));
source.Kernel.ProcessStart += e =>
{
    if (e.SessionID != sessionId || e.TimeStamp.ToUniversalTime() < boundary) return;
    lock (tracker)
        tracker.Start(new(e.ProcessID, e.ParentID, Path.GetFileName(e.ImageFileName),
            e.TimeStamp.ToUniversalTime(), e.CommandLine));
};
source.Kernel.ProcessStop += e =>
{
    if (e.SessionID != sessionId || e.TimeStamp.ToUniversalTime() < boundary) return;
    lock (tracker) tracker.Stop(e.ProcessID, e.TimeStamp.ToUniversalTime(), e.ExitStatus);
};

tracker.Report(session.EventsLost);
var reader = Task.Run(() => { try { source.Process(); } finally { stop.Set(); } });
Console.WriteLine("Tracing DTU. Launch normally. Press Ctrl+C here to finish.");
while (!stop.Wait(TimeSpan.FromSeconds(10)))
{
    lock (tracker) tracker.Report(session.EventsLost);
}
var lost = session.EventsLost;
session.Stop();
await reader;
tracker.Report(lost, true);
return 0;
