using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

record Quota(double Used, DateTimeOffset? Reset)
{
    public double Left => 100 - Used;
    public string Time => Reset?.ToLocalTime().ToString("MMM d, h:mm tt") ?? "unavailable";
}
record Reading(string Model, string Effort, Quota? Session, Quota? Week, bool Unlimited = false);

sealed class UsageCapture
{
    public string? Command { get; set; }
    public string? Request { get; set; }
    public string? RawOutput { get; set; }
}

static class Providers
{
    static readonly string Home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
    static readonly JsonArray Empty = new();
    static string Clean(string s) => Regex.Replace(s, @"\x1b\[[0-?]*[ -/]*[@-~]", "");
    static JsonNode? Settings(string path)
    {
        try { return JsonNode.Parse(File.ReadAllText(Path.Combine(Home, path))); }
        catch { return null; }
    }

    static async Task<T> Run<T>(string name, string args, Func<Process,CancellationToken,Task<T>> action, CancellationToken stop)
    {
        var exe = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')
            .Select(p => p.Trim().Trim('"')).Where(Path.IsPathFullyQualified)
            .Select(p => Path.Combine(p, name + ".exe")).FirstOrDefault(File.Exists)
            ?? throw new FileNotFoundException(name + ".exe missing");
        return await RunExecutable(exe, args, action, stop);
    }

    internal static async Task<T> RunExecutable<T>(string exe, string args,
        Func<Process,CancellationToken,Task<T>> action, CancellationToken stop)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(stop);
        timeout.CancelAfter(TimeSpan.FromSeconds(30));
        using var p = Process.Start(new ProcessStartInfo(exe, args) {
            WorkingDirectory = Home, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardInputEncoding = new UTF8Encoding(false)
        })!;
        p.BeginErrorReadLine();
        try { return await action(p, timeout.Token); }
        finally
        {
            try { if (!p.HasExited) p.Kill(true); }
            catch (InvalidOperationException) { }
        }
    }

    internal static async Task<string> FormatUsageAsync(string raw)
    {
        JsonDocument document;
        try { document = JsonDocument.Parse(raw); }
        catch (JsonException) { return raw; }

        using (document)
        using (var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(5))) {
            try {
                return await Run("jq", "-M .", async (p, ct) => {
                    var output = p.StandardOutput.ReadToEndAsync(ct);
                    await p.StandardInput.WriteAsync(raw.AsMemory(), ct);
                    p.StandardInput.Close();
                    var formatted = await output;
                    await p.WaitForExitAsync(ct);
                    if (p.ExitCode != 0 || string.IsNullOrWhiteSpace(formatted)) throw new IOException();
                    return formatted;
                }, timeout.Token);
            } catch (Exception e) when (e is IOException or OperationCanceledException or
                                         System.ComponentModel.Win32Exception or UnauthorizedAccessException) {
                return JsonSerializer.Serialize(document, new JsonSerializerOptions { WriteIndented = true });
            }
        }
    }

    static Task<string> Command(string name, string args, CancellationToken stop, UsageCapture? usage = null) =>
        Run(name, args, async (p, ct) => {
            if (usage != null) usage.Command = $"{name} {args}";
            p.StandardInput.Close();
            var output = await p.StandardOutput.ReadToEndAsync(ct);
            if (usage != null) usage.RawOutput = output;
            await p.WaitForExitAsync(ct);
            if (p.ExitCode != 0) throw new IOException();
            return Clean(output);
        }, stop);

    public static async Task<Reading> Read(string id, CancellationToken stop, UsageCapture usage)
    {
        var r = id switch {
            "Claude" => await Claude(stop,usage),
            "Codex" => await Run("codex", "app-server", (p,ct) => Codex(p,ct,usage), stop),
            _ => await Gemini(stop,usage)
        };
        if ((r.Session == null && r.Week == null) ||
            new[]{r.Session, r.Week}.Any(q => q != null && !(q.Used >= 0 && q.Used <= 100)))
            throw new InvalidDataException();
        return r;
    }

    static async Task<Reading> Codex(Process p, CancellationToken ct, UsageCapture usage)
    {
        async Task<JsonNode?> Request(int id, string method, object? param = null)
        {
            var request = JsonSerializer.Serialize(new {jsonrpc="2.0",id,method,@params=param});
            // Never dump unrelated traffic such as config/read or notifications.
            bool isUsage = method == "account/rateLimits/read";
            if (isUsage) {
                usage.Command = "codex app-server";
                usage.Request = request;
            }
            await p.StandardInput.WriteLineAsync(request);
            while (await p.StandardOutput.ReadLineAsync(ct) is string line)
            {
                var msg = JsonNode.Parse(line);
                if (msg?["id"]?.ToString() == id.ToString()) {
                    if (isUsage) usage.RawOutput = line;
                    return msg["result"];
                }
            }
            throw new IOException();
        }
        await Request(1,"initialize",new {clientInfo=new {name="AITray",version="1.0.0"}});
        await p.StandardInput.WriteLineAsync("""{"jsonrpc":"2.0","method":"initialized"}""");
        var result = await Request(2,"account/rateLimits/read");
        var limits = result?["rateLimitsByLimitId"]?["codex"] ?? result?["rateLimits"];
        Quota? Window(int mins)
        {
            var item = new[]{limits?["primary"],limits?["secondary"]}.FirstOrDefault(x => (int?)x?["windowDurationMins"] == mins);
            return item == null ? null : new((double)item["usedPercent"]!,
                (long?)item["resetsAt"] is long t ? DateTimeOffset.FromUnixTimeSeconds(t) : null);
        }
        var config = (await Request(3,"config/read",new {includeLayers=false}))?["config"];
        var model = (string?)config?["model"];
        var models = (await Request(4,"model/list",new {includeHidden=true}))?["data"]?.AsArray() ?? Empty;
        var row = models.FirstOrDefault(m => model == null ? (bool?)m?["isDefault"] == true :
            (string?)m?["model"] == model || (string?)m?["id"] == model);
        p.StandardInput.Close();
        var session = Window(300);
        return new((string?)row?["displayName"] ?? model ?? "Unknown",
            (string?)config?["model_reasoning_effort"] ?? (string?)row?["defaultReasoningEffort"] ?? "",
            session, Window(10080), session == null);
    }

    static async Task<Reading> Gemini(CancellationToken stop, UsageCapture usage)
    {
        var doc = JsonNode.Parse(await Command("agy","--print /usage --output-format json",stop,usage));
        var buckets = doc?["command"]?["data"]?["groups"]?.AsArray()
            .FirstOrDefault(g => (string?)g?["name"] == "Gemini Models")?["buckets"]?.AsArray() ?? Empty;
        Quota? Window(string key)
        {
            var b = buckets.FirstOrDefault(x => (string?)x?["window"] == key);
            return b == null ? null : new(100*(1-(double)b["remaining_fraction"]!),
                DateTimeOffset.TryParse((string?)b["reset_time"],out var t) && t > DateTimeOffset.UnixEpoch ? t : null);
        }
        var model = (string?)Settings(".gemini/antigravity-cli/settings.json")?["model"] ?? "Unknown";
        var suffix = Regex.Match(model,@"(?: \(|-)(none|minimal|low|medium|high|xhigh|max|ultra)\)?$",RegexOptions.IgnoreCase);
        var effort = suffix.Groups[1].Value;
        try {
            var text = await Command("agy","--print /effort",stop);
            var m = Regex.Match(text,@"(?im)^\s*reasoning effort\s+(\w+)");
            if (m.Success) effort = m.Groups[1].Value;
        } catch when (!stop.IsCancellationRequested) { }
        return new(suffix.Success ? model[..suffix.Index] : model,effort,Window("5h"),Window("weekly"));
    }

    internal static DateTimeOffset? ClaudeTime(string s)
    {
        var parts = Regex.Match(s,@"^(.+?)\s*\(([^)]+)\)$");
        if (!parts.Success) return null;
        try {
            var zone = TimeZoneInfo.FindSystemTimeZoneById(parts.Groups[2].Value);
            var now = TimeZoneInfo.ConvertTime(DateTimeOffset.Now,zone);
            if (!DateTime.TryParseExact(parts.Groups[1].Value,
                new[]{"MMM d, h:mmtt","MMM d, htt","MMM d, yyyy, h:mmtt","MMM d, yyyy, htt"},
                CultureInfo.InvariantCulture,DateTimeStyles.AllowWhiteSpaces,out var date)) return null;
            if (!Regex.IsMatch(s,@", \d{4},"))
                date = new[]{now.Year-1,now.Year,now.Year+1}.Select(y => date.AddYears(y-date.Year))
                    .MinBy(d => Math.Abs((d-now.DateTime).TotalDays));
            return new DateTimeOffset(date,zone.GetUtcOffset(date));
        } catch (TimeZoneNotFoundException) { return null; }
    }

    static async Task<Reading> Claude(CancellationToken stop, UsageCapture usage)
    {
        var text = await Command("claude","--print /usage",stop,usage);
        Quota? Window(string key)
        {
            var m = Regex.Match(text,@"(?im)^\s*Current "+key+@":\s*([\d.]+)% used(.*)$");
            if (!m.Success) return null;
            var reset = Regex.Match(m.Groups[2].Value,@"(?i)resets\s+(.+)");
            return new(double.Parse(m.Groups[1].Value,CultureInfo.InvariantCulture),ClaudeTime(reset.Groups[1].Value.Trim()));
        }
        var settings = Settings(".claude/settings.json");
        var model = (string?)settings?["model"] ?? "Unknown";
        var effort = (string?)settings?["modelSettings"]?[model]?["effortLevel"] ?? "";
        try {
            var output = await Command("claude","--print /model --output-format json",stop);
            var label = (string?)JsonNode.Parse(output)?["result"] ?? "";
            var m = Regex.Match(label,@"(?i)Current model:\s*\x60([^\x60]+)\x60(?:\s*\(effort:\s*([\w-]+)\))?");
            if (m.Success) model = m.Groups[1].Value;
            if (m.Groups[2].Success) effort = m.Groups[2].Value;
        } catch when (!stop.IsCancellationRequested) { }
        return new(model,effort,Window("session"),Window(@"week(?: \(all models\))?"));
    }
}
