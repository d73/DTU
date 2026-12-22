using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

static class Dlbd
{
    internal const string Executable = @"C:\Program Files\DLBD\daemon.exe";

    static async Task<bool> Send(string executable, string payload, CancellationToken stop)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(stop);
        timeout.CancelAfter(TimeSpan.FromSeconds(10));
        return await CommandRunner.RunExecutable(executable, "set-ai-usage", async (p, ct) => {
            var response = p.StandardOutput.ReadToEndAsync(ct);
            await p.StandardInput.WriteAsync(payload.AsMemory(), ct);
            p.StandardInput.Close();
            var json = await response;
            await p.WaitForExitAsync(ct);
            using var reply = JsonDocument.Parse(json);
            return p.ExitCode == 0 && reply.RootElement.TryGetProperty("ok", out var ok)
                && ok.ValueKind == JsonValueKind.True;
        }, timeout.Token);
    }

    internal static async Task<int> ReportAsync(IEnumerable<Agent> agents, CancellationToken stop,
        string executable = Executable)
    {
        int accepted = 0;
        foreach (var agent in agents) {
            if (stop.IsCancellationRequested) break;
            if (agent.Error != null || agent.Data is not Reading r) continue;
            if ((r.Session == null && r.Week == null) || string.IsNullOrWhiteSpace(r.Model)) {
                Trace.TraceWarning("Incomplete DLBD reading for {0}", agent.Id);
                continue;
            }
            var record = new Dictionary<string,object?> {
                ["time"] = agent.Last.ToUnixTimeSeconds(),
                ["AI"] = agent.Id,
                ["CurrentModel"] = r.Model,
                ["CurrentEffort"] = string.IsNullOrWhiteSpace(r.Effort) ? null : r.Effort,
                ["5hUsed"] = r.Session?.Used,
                ["5hResets"] = r.Session?.Reset?.ToUnixTimeSeconds(),
                ["WeeklyUsed"] = r.Week?.Used,
                ["WeeklyResets"] = r.Week?.Reset?.ToUnixTimeSeconds()
            };
            try {
                if (await Send(executable, JsonSerializer.Serialize(new[] { record }), stop))
                    accepted++;
                else Trace.TraceWarning("DLBD rejected {0}", agent.Id);
            } catch (Exception e) {
                Trace.TraceWarning("DLBD report failed for {0}: {1}", agent.Id, e.GetType().Name);
            }
        }
        return accepted;
    }
}
