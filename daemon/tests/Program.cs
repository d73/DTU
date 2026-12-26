using System.IO.Pipes;
using System.Text;

var pipe = "dlbd-test-" + Guid.NewGuid().ToString("N");
var root = Path.Combine(AppContext.BaseDirectory, pipe);
Directory.CreateDirectory(root);
using var service = new DlbdService(root, pipe);
try
{
    File.WriteAllText(Path.Combine(root, "jobs.json"), "{}");

    if (service.ServiceName != "DLBD" || !service.CanStop || !service.CanShutdown)
        throw new Exception("Service metadata");
    // Simulate the journal owner handling another request after a full frame arrived.
    await using (var listener = new DaemonHost.Listener(() => new NamedPipeServerStream(
        pipe, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
        PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly), CancellationToken.None))
    using (var queued = Connect())
    {
        await queued.WriteAsync("[\"status\"]\n"u8.ToArray());
        await listener.Ready.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.Delay(1700);
        using var reader = new StreamReader(queued);
        var response = reader.ReadLineAsync();
        bool dispatched = false;
        await listener.Reply(request => { dispatched = true; return request.Single(); });
        if (!dispatched || await response.WaitAsync(TimeSpan.FromSeconds(3)) != "status")
            throw new Exception("Complete request expired while waiting for dispatch");
    }
    service.StartHost();
    using var duplicate = new DlbdService(root, pipe);
    try
    {
        duplicate.StartHost();
        throw new Exception("Duplicate host accepted");
    }
    catch (IOException) { }

    using (var stalled = Connect())
    {
        stalled.WriteByte((byte)'[');
        service.StopHost();
    }
    service.StartHost();
    using (var client = Connect())
    {
        client.Write(Encoding.UTF8.GetBytes("[\"status\"]\n"));
        using var reader = new StreamReader(client);
        var line = await reader.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(3));
        if (line?.StartsWith("loaded") != true) throw new Exception("Restart failed");
    }
    using (var probe = new NamedPipeClientStream(".", pipe + "-reports", PipeDirection.InOut))
    {
        probe.Connect(3000);
        probe.Write(Encoding.UTF8.GetBytes("[\"status\"]\n"));
        using var reader = new StreamReader(probe);
        if (reader.ReadLine()?.Contains("invalid_request") != true) throw new Exception("Control command accepted");
    }
    async Task<string?> Dtu(params string[] fields)
    {
        using var client = new NamedPipeClientStream(".", pipe + "-reports", PipeDirection.InOut, PipeOptions.Asynchronous);
        await client.ConnectAsync(3000);
        await client.WriteAsync(Encoding.UTF8.GetBytes(System.Text.Json.JsonSerializer.Serialize(fields) + "\n"));
        using var reader = new StreamReader(client);
        return await reader.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(5));
    }
    using (var partial = Connect())
    {
        partial.WriteByte((byte)'[');
        await Task.Delay(100);
        var elapsed = System.Diagnostics.Stopwatch.StartNew();
        var status = await Dtu("dtu-status");
        Console.WriteLine($"Report during partial control request: {elapsed.ElapsedMilliseconds} ms");
        if (status != "[]" || elapsed.ElapsedMilliseconds >= 1000)
            throw new Exception("Partial control request delayed independent reporting");
    }
    using (var helper = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(
        Path.Combine(Environment.SystemDirectory, "cmd.exe"), "/d /q") {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true
        })!)
    {
        var pid = Environment.ProcessId.ToString();
        var other = helper.Id.ToString();
        if (await Dtu("set-dtu", "Team A", pid, "52001", other, "52002") != AiReports.Success ||
            (await Dtu("dtu-status"))?.Contains("Team A") != true ||
            await Dtu("set-dtu", "Team A", pid, "52002", other, "52002") == AiReports.Success)
            throw new Exception("DTU endpoint report");
        helper.StandardInput.Close();
        await helper.WaitForExitAsync();
        if (await Dtu("dtu-status") != "[]") throw new Exception("Stale DTU process");
    }
    Console.WriteLine("PASS DTU team registration, invalid ports and stale process removal");
    const string sample = """{"time":1700000000,"AI":"example","CurrentModel":"demo","CurrentEffort":"high","5hUsed":0,"5hResets":1700000100,"WeeklyUsed":100,"WeeklyResets":1700010000}""";
    async Task Submit(string batch, string? expected = null, bool control = false)
    {
        using var client = new NamedPipeClientStream(".", control ? pipe : pipe + "-reports", PipeDirection.InOut, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
        await client.ConnectAsync(5000);
        var frame = System.Text.Json.JsonSerializer.Serialize(new[] { "set-ai-usage", batch });
        await client.WriteAsync(Encoding.UTF8.GetBytes(frame + "\n"));
        using var reader = new StreamReader(client);
        var reply = await reader.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(5));
        if (expected == null && reply == AiReports.Success) return;
        using var response = System.Text.Json.JsonDocument.Parse(reply!);
        var error = response.RootElement;
        if (expected == null || error.GetProperty("ok").GetBoolean() || error.GetProperty("code").GetString() != expected
            || string.IsNullOrWhiteSpace(error.GetProperty("error").GetString())) throw new Exception(reply);
    }
    await Submit("{", "invalid_json");
    await Submit("[]", "invalid_batch");
    await Submit($"[{sample},{{}}]", "invalid_field");
    await Submit($"[{sample},{sample}]", "invalid_field");
    foreach (var bad in new[] { sample.Replace("\"WeeklyUsed\":100", "\"WeeklyUsed\":101"), sample.Replace("1700000000", "1.5"), sample.Replace("demo", " ") })
        await Submit($"[{bad}]", "invalid_field");
    const string codex = """{"time":1700000000,"AI":"Codex","CurrentModel":"demo","CurrentEffort":null,"5hUsed":null,"5hResets":null,"WeeklyUsed":35.5,"WeeklyResets":1700010000}""";
    const string claude = """{"time":1700000000,"AI":"Claude","CurrentModel":"demo","CurrentEffort":"default","5hUsed":0,"5hResets":null,"WeeklyUsed":null,"WeeklyResets":null}""";
    var gemini = sample.Replace("example", "Gemini");
    foreach (var bad in new[] {
        codex.Replace("35.5", "null"), codex.Replace("35.5", "\"35\""),
        codex.Replace("1700000000", "null"), codex.Replace("\"Codex\"", "null"),
        codex.Replace("\"demo\"", "null"), codex.Replace("\"CurrentEffort\":null,", ""),
        codex.Replace("\"5hResets\":null,", ""), codex.Replace("\"5hUsed\":null,", ""),
        codex.Replace("\"CurrentEffort\":null", "\"CurrentEffort\":false"),
        codex.Replace("1700010000", "-1"), claude.Replace("\"default\"", "\" \"")
    })
        await Submit($"[{gemini},{bad}]", "invalid_field");

    var folder = Path.Combine(root, "ai-usage-data");
    foreach (var unsafeName in new[] { "../escape", @"..\\escape", "C:other", "NUL", "con.txt", "COM1", "trailing." })
        await Submit($"[{gemini},{codex.Replace("Codex", unsafeName)}]", "invalid_field");
    if (Directory.Exists(folder)) throw new Exception("Invalid batch produced files");
    // Compare every stored batch verbatim below, including nulls, explicit effort and zero.
    var batches = Enumerable.Range(0, 9).Select(i => "[" + sample.Replace("example", $"test{i}") + "]")
        .Concat(new[] { $"[{codex}]", $"[{claude}]", $"[{gemini}]" }).ToArray();
    // Windows pipe ConnectAsync waits on pool workers. Leave capacity for the
    // in-process server even when every test client connects at once.
    ThreadPool.GetMinThreads(out var workers, out var io);
    ThreadPool.SetMinThreads(Math.Max(workers, batches.Length + 2), io);
    await Task.WhenAll(batches.Select((batch, index) => Submit(batch, control: index % 2 == 0)));
    using (var db = new Microsoft.Data.Sqlite.SqliteConnection($"Data Source={Path.Combine(root, "journal.db")};Pooling=False"))
    {
        db.Open();
        using var command = db.CreateCommand();
        command.CommandText = "SELECT batch FROM ai_usage";
        using (var rows = command.ExecuteReader())
        {
            var actual = new List<string>();
            while (rows.Read()) actual.Add(rows.GetString(0));
            if (!actual.Order().SequenceEqual(batches.Order())) throw new Exception("Unexpected quota history");
        }
        string Read(string name) => File.ReadAllText(Path.Combine(folder, name + ".json"));
        if (Directory.GetFiles(folder).Length != 12 || Read("Codex") != codex ||
            Read("Claude") != claude || Read("Gemini") != gemini)
            throw new Exception("Expected one JSON object per provider");
        var updated = codex.Replace("35.5", "12");
        await Submit($"[{updated},{claude}]");
        if (Read("Codex") != updated || Read("Gemini") != gemini) throw new Exception("Replacement failed");
        await Submit($"[{codex},{{}}]", "invalid_field");
        using (File.Open(Path.Combine(folder, "Codex.json"), FileMode.Open, FileAccess.Read, FileShare.Read))
            await Submit($"[{codex}]", "export_error");
        if (Read("Codex") != updated || Directory.GetFiles(folder, "*.tmp").Length != 0)
            throw new Exception("Failed export damaged snapshot or left temporary files");
        command.CommandText = "CREATE TRIGGER fail BEFORE INSERT ON ai_usage BEGIN SELECT RAISE(ABORT,'test'); END";
        command.ExecuteNonQuery();
        await Submit($"[{codex}]", "storage_error");
        if (Read("Codex") != updated) throw new Exception("Uncommitted snapshot");
        Console.WriteLine("PASS per-provider snapshots, replacement, safe filenames and failed writes");
    }
    Console.WriteLine("PASS nullable Codex/Claude/Gemini reports, quota validation, atomic rejection, 12 concurrent clients, storage errors");
    service.StopHost();
    using var owner = File.Open(Path.Combine(root, "owner.lock"), FileMode.Open, FileAccess.ReadWrite, FileShare.None);
    Console.WriteLine("PASS DLBD metadata, duplicate exclusion, stalled client stop, restart, status and lock release");
}
finally { service.StopHost(); Directory.Delete(root, true); }

NamedPipeClientStream Connect()
{
    var client = new NamedPipeClientStream(".", pipe, PipeDirection.InOut, PipeOptions.Asynchronous);
    client.Connect(3000);
    return client;
}
