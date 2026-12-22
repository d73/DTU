using System.Text.Json;
using System.Text.RegularExpressions;
using System.Security.Cryptography;

sealed class Manager(Journal db, string root)
{
    readonly Dictionary<string, Run> active = new();
    readonly Dictionary<string, Child> children = new();
    Dictionary<string, Job> catalog = new();
    string revision = "none";
    string config = "missing";
    static DateTimeOffset Now => DateTimeOffset.UtcNow;
    static bool Valid(string id) => Regex.IsMatch(id, @"\A[a-zA-Z0-9_.-]{1,80}\z");
    static readonly JsonSerializerOptions CatalogOptions = new()
    {
        UnmappedMemberHandling = System.Text.Json.Serialization.JsonUnmappedMemberHandling.Disallow
    };

    string Reload()
    {
        try
        {
            var bytes = File.ReadAllBytes(Path.Combine(root, "jobs.json"));
            using var doc = JsonDocument.Parse(bytes);
            var next = new Dictionary<string, Job>();
            foreach (var item in doc.RootElement.EnumerateObject())
            {
                var job = item.Value.Deserialize<Job>(CatalogOptions)!;
                if (!Valid(item.Name) || !Path.IsPathFullyQualified(job.Exe) || !File.Exists(job.Exe)
                    || job.Args.Any(a => a == null || a.Contains('\0'))
                    || job.Directory != null && (!Path.IsPathFullyQualified(job.Directory) || !Directory.Exists(job.Directory))
                    || new[] { job.IdleSeconds, job.LeaseSeconds, job.GraceSeconds, job.StopSeconds }.Any(n => n < 1 || n > 86400)
                    || job.Output != null && !Valid(job.Output)) throw new InvalidDataException();
                next.Add(item.Name, job with { Exe = Path.GetFullPath(job.Exe) });
            }
            catalog = next;
            revision = Convert.ToHexString(SHA256.HashData(bytes));
            return config = "loaded";
        }
        catch (Exception ex) when (ex is not OutOfMemoryException) { return config = "invalid or missing; retained " + revision; }
    }

    void Block(Run r, string reason)
    {
        if (r.State == "uncertain" && r.Block != null) return;
        r.State = "uncertain";
        r.Block = reason + "; verify ownership and reconcile manually before retry";
        db.Save(r);
    }

    public void Recover()
    {
        Reload();
        var saved = db.Runs().ToList();
        foreach (var r in saved.Where(r => r.Publication != "none").GroupBy(r => r.Policy.Output, StringComparer.OrdinalIgnoreCase).Select(g => g.Last()))
            if (r.Publication is "pending" or "failed") Publish(r);
        foreach (var r in saved.Where(r => r.Active))
        {
            active.Add(r.Name, r);
            if (r.State != "running") { Block(r, "Interrupted " + r.State); continue; }
            try { children[r.Id] = Child.Recover(r); }
            catch { Block(r, "Cannot verify saved process"); continue; }
            r.Verified = Now;
            if (r.Policy.Reusable && r.Leases.Count > 0)
            {
                var until = Now.AddSeconds(r.Policy.GraceSeconds);
                foreach (var key in r.Leases.Keys.ToList())
                    if (r.Reconnecting.Add(key)) r.Leases[key] = until;
            }
            db.Save(r);
        }
    }

    void Stop(Run r)
    {
        r.State = "stopping";
        r.Deadline = Now.AddSeconds(r.Policy.StopSeconds);
        db.Save(r);
        var child = children[r.Id];
        if (!child.Matches(r)) { Block(r, "Stop identity mismatch"); return; }
        child.Process.CloseMainWindow();
    }

    public void Tick()
    {
        foreach (var r in active.Values.ToArray())
        {
            if (!children.TryGetValue(r.Id, out var child)) continue;
            try
            {
                if (child.Process.HasExited)
                {
                    if (!child.Empty)
                    {
                        Block(r, "Waiting for owned descendants to exit");
                        continue;
                    }
                    r.State = "exited";
                    r.ExitCode = child.Process.ExitCode;
                    r.Verified = Now;
                    r.Block = null;
                    r.Leases.Clear();
                    r.Deadline = null;
                    if (r.Policy.Output != null) r.Publication = "pending";
                    db.Save(r);
                    active.Remove(r.Name);
                    children.Remove(r.Id);
                    child.Dispose();
                    Publish(r);
                    continue;
                }
                if (r.State == "uncertain") continue;
                var now = Now;
                if (r.State == "stopping" && now >= r.Deadline)
                {
                    if (r.Policy.AllowForce && child.Matches(r))
                    {
                        child.Process.Kill();
                        r.Deadline = null;
                        db.Save(r);
                    }
                    else Block(r, "Graceful stop timed out or ownership lost");
                    continue;
                }
                if (r.State != "running") continue;
                bool changed = false;
                if (r.Policy.Reusable)
                {
                    foreach (var pair in r.Leases.Where(p => p.Value <= now).ToArray())
                    { changed |= r.Leases.Remove(pair.Key); r.Reconnecting.Remove(pair.Key); }
                    if (r.Leases.Count == 0)
                    {
                        if (r.Deadline == null) { r.Deadline = now.AddSeconds(r.Policy.IdleSeconds); changed = true; }
                        if (now >= r.Deadline) { Stop(r); continue; }
                    }
                }
                if (changed || now - r.Verified >= TimeSpan.FromSeconds(5))
                {
                    if (!child.Matches(r)) { Block(r, "Identity mismatch"); continue; }
                    r.Verified = now;
                    db.Save(r, log: changed);
                }
            }
            catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception)
            { Block(r, "Process check failed"); }
        }
    }

    // First output type: an opt-in completion receipt, serialized by the host.
    void Publish(Run r)
    {
        if (r.Policy.Output == null) return;
        try
        {
            var folder = Directory.CreateDirectory(Path.Combine(root, "shared")).FullName;
            var path = Path.Combine(folder, r.Policy.Output + ".json");
            long generation = 0;
            try
            {
                using var prior = JsonDocument.Parse(File.ReadAllBytes(path));
                generation = prior.RootElement.GetProperty("generation").GetInt64();
                if (prior.RootElement.GetProperty("Id").GetString() == r.Id) { r.Publication = "published"; db.Save(r); return; }
            }
            catch (FileNotFoundException) { }
            generation = checked(generation + 1);
            using (var stream = File.Create(path + ".tmp"))
            {
                JsonSerializer.Serialize(stream, new { generation, r.Id, r.Name, r.ExitCode });
                stream.Flush(true);
            }
            File.Move(path + ".tmp", path, true);
            r.Publication = "published";
        }
        catch (Exception ex) when (ex is not Microsoft.Data.Sqlite.SqliteException) { r.Publication = "failed"; }
        db.Save(r);
    }

    readonly DtuReports dtu = new();

    public string Report(string[] args) => args is [DtuReports.Command or DtuReports.Query, ..]
        ? dtu.Handle(args) : AiReports.Handle(db, args);

    public string Handle(string[] a)
    {
        if (a is [AiReports.Command or DtuReports.Command or DtuReports.Query, ..]) return Report(a);
        if (a is ["reload"]) return Reload();
        if (a is ["status"]) return config + " | " + string.Join(" / ", active.Values.Select(r => r.Report()));
        if (a.Length < 3 || a.Any(v => v == null || !Valid(v))) return "error invalid request";
        var (op, name, id) = (a[0], a[1], a[2]);
        var fingerprint = string.Join(" ", a);
        var prior = db.Replay(id, fingerprint);
        if (prior != null) return prior;
        active.TryGetValue(name, out var run);
        string result;
        if (op == "start" && a.Length == 3)
        {
            if (!catalog.TryGetValue(name, out var job)) return "error unknown job";
            if (run == null)
            {
                run = new Run { Name = name, Policy = job, Revision = revision };
                active.Add(name, run);
                db.Save(run, id, fingerprint, "error interrupted launch " + run.Id);
                try { children.Add(run.Id, Child.Launch(run, () => db.Save(run))); }
                catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception)
                {
                    run.State = "failed";
                    active.Remove(name);
                    db.Save(run, id, fingerprint, "error launch failed");
                    return "error launch failed";
                }
                run.State = "running";
            }
            else if (run.State != "running" || !run.Policy.Reusable || run.Revision != revision)
                return "error busy " + run.Report();
            if (run.Policy.Reusable)
            {
                run.Leases[id] = Now.AddSeconds(run.Policy.LeaseSeconds);
                run.Deadline = null;
            }
            result = "ok " + run.Id + " " + run.Pid;
        }
        else if (run == null || run.State != "running") return "error unavailable";
        else if (op == "stop" && a.Length == 4 && a[3] == run.Id)
        {
            db.Save(run, id, fingerprint, "error interrupted stop " + run.Id);
            Stop(run);
            result = "ok stopping";
        }
        else if (a.Length == 4 && (op == "release" || op == "renew") && run.Leases.ContainsKey(a[3]))
        {
            run.Reconnecting.Remove(a[3]);
            if (op == "release") run.Leases.Remove(a[3]);
            else run.Leases[a[3]] = Now.AddSeconds(run.Policy.LeaseSeconds);
            result = "ok " + run.Id + " " + run.Pid;
        }
        else return "error invalid operation or lease";
        db.Save(run, id, fingerprint, result);
        return result;
    }
}
