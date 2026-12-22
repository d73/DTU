using System.Text.Json;

static class Checks
{
    public static int Run()
    {
        var now = DateTime.UtcNow;
        using var writer = new StringWriter();
        var t = new Tracker(writer, [90], true);
        t.Seed([
            new(11, 10, "shell.exe", now, "shell --token=privateValue"),
            new(10, 2, "DTU.exe", now, "DTU.exe"),
            new(2, 1, "explorer.exe", now, "unrelated"),
            new(90, 1, "extra.exe", now, null)
        ]);
        t.Stop(10, now, 7);
        t.Start(new(10, 2, "unrelated.exe", now, null));
        t.Start(new(12, 10, "unrelated.exe", now, null));
        t.Start(new(13, 11, "agent.exe", now, "agent --task work"));
        t.Stop(11, now, 0);
        t.Stop(90, now, 0);
        t.Start(new(90, 2, "unrelated.exe", now, null));
        var json = writer.ToString();
        var rows = json.Split(Environment.NewLine, StringSplitOptions.RemoveEmptyEntries)
            .Select(s => JsonSerializer.Deserialize<JsonElement>(s)).ToArray();
        if (rows.Length != 7 || json.Contains("privateValue") || json.Contains("unrelated") ||
            rows[0].GetProperty("ParentName").GetString() != "explorer.exe" ||
            rows[3].GetProperty("ExitCode").GetInt32() != 7 ||
            rows[4].GetProperty("ParentId").GetInt32() != 2 ||
            rows[4].GetProperty("Command").GetString() != "agent --task work")
            throw new Exception("Lineage, filtering or masking failed");
        using var safe = new StringWriter();
        new Tracker(safe, [], false).Start(new(1, 0, "DTU.exe", now, "sensitive"));
        if (safe.ToString().Contains("sensitive")) throw new Exception("Default command privacy failed");
        Console.WriteLine("Tracker checks passed.");
        return 0;
    }
}
