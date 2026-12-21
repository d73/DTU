using Microsoft.Data.Sqlite;
using System.Text.Json;
using System.Text.Json.Serialization;

record Job(string Exe, string[] Args, bool Reusable = false, int IdleSeconds = 60,
           int LeaseSeconds = 60, int GraceSeconds = 30, bool AllowForce = false,
           int StopSeconds = 5, string? Output = null, string? Directory = null);

record Run
{
    public required string Name { get; init; }
    public required string Revision { get; init; }
    public required Job Policy { get; init; }
    public string Id { get; init; } = Guid.NewGuid().ToString("N");
    public int Pid { get; set; }
    public long Created { get; set; }
    public string State { get; set; } = "launching";
    public DateTimeOffset? Verified { get; set; }
    public DateTimeOffset? Deadline { get; set; }
    public Dictionary<string, DateTimeOffset> Leases { get; set; } = new();
    public HashSet<string> Reconnecting { get; set; } = new();
    public string? Block { get; set; }
    public int? ExitCode { get; set; }
    public string Publication { get; set; } = "none";
    [JsonIgnore]
    public bool Active => State != "exited" && State != "failed";
    public string Report() => $"{Name} | run {Id} | PID {Pid} | {State} | last verified {Verified?.ToString("O") ?? "never"} | leases {Leases.Count} | deadline {Deadline?.ToString("O") ?? "-"} | exit {ExitCode?.ToString() ?? "-"} | output {Publication} | {Block ?? (State == "launching" ? "pending launch; verify before retry" : State == "stopping" ? "waiting for exit" : "unblocked")}";
}

sealed class Journal : IDisposable
{
    readonly SqliteConnection db;
    public string ReportFolder { get; }
    public Journal(string root, bool readOnly)
    {
        ReportFolder = ProviderFiles.Folder(root);
        db = new(new SqliteConnectionStringBuilder
        {
            DataSource = Path.Combine(root, "journal.db"),
            Pooling = false,
            Mode = readOnly ? SqliteOpenMode.ReadOnly : SqliteOpenMode.ReadWriteCreate
        }.ToString());
        db.Open();
        if (readOnly) return;
        using var schema = Command("""
                PRAGMA synchronous=FULL;
                CREATE TABLE IF NOT EXISTS ai_usage(seq INTEGER PRIMARY KEY, batch TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, name TEXT, stamp TEXT, report TEXT);
                CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, fingerprint TEXT, result TEXT);
                """);
        schema.ExecuteNonQuery();
    }

    public void AppendReport(string batch)
    {
        using var insert = Command("INSERT INTO ai_usage(batch) VALUES ($p0)", batch);
        insert.CommandTimeout = 1;
        insert.ExecuteNonQuery();
    }

    SqliteCommand Command(string sql, params string[] values)
    {
        var cmd = db.CreateCommand();
        cmd.CommandText = sql;
        for (int i = 0; i < values.Length; i++) cmd.Parameters.AddWithValue("$p" + i, values[i]);
        return cmd;
    }

    public IEnumerable<Run> Runs()
    {
        using var cmd = Command("SELECT data FROM runs ORDER BY rowid");
        using var reader = cmd.ExecuteReader();
        while (reader.Read()) yield return JsonSerializer.Deserialize<Run>(reader.GetString(0))!;
    }

    public void Inspect(string? history)
    {
        Console.WriteLine("Recorded state only (offline snapshot). No live PID checks.");
        if (history == null)
        {
            foreach (var run in Runs()) Console.WriteLine(run.Report());
            return;
        }
        using var cmd = Command("SELECT stamp,report FROM events WHERE name=$p0 ORDER BY seq", history);
        using var reader = cmd.ExecuteReader();
        while (reader.Read()) Console.WriteLine($"{reader.GetString(0)} | {reader.GetString(1)}");
    }

    public string? Replay(string id, string fingerprint)
    {
        using var cmd = Command("SELECT fingerprint,result FROM requests WHERE id=$p0", id);
        using var row = cmd.ExecuteReader();
        return !row.Read() ? null : row.GetString(0) == fingerprint ? row.GetString(1) : "error request ID conflict";
    }

    public void Save(Run run, string? request = null, string fingerprint = "", string result = "", bool log = true)
    {
        using var tx = db.BeginTransaction();
        void Write(string sql, params string[] values)
        {
            using var cmd = Command(sql, values);
            cmd.Transaction = tx;
            cmd.ExecuteNonQuery();
        }
        Write("INSERT OR REPLACE INTO runs VALUES($p0,$p1)", run.Id, JsonSerializer.Serialize(run with { Policy = run.Policy with { Args = [] } }));
        if (log) Write("INSERT INTO events(name,stamp,report) VALUES($p0,$p1,$p2)",
            run.Name, DateTimeOffset.UtcNow.ToString("O"), run.Report());
        if (request != null) Write("INSERT OR REPLACE INTO requests VALUES($p0,$p1,$p2)", request, fingerprint, result);
        tx.Commit();
    }
    public void Dispose() => db.Dispose();
}
