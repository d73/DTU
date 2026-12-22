using System.Diagnostics;
using System.Text.Json;

sealed class DtuReports
{
    public const string Command = "set-dtu";
    public const string Query = "dtu-status";
    record Endpoint(int Pid, int Port, long Started);
    record Session(string Team, Endpoint AiChat, Endpoint TermGrid);
    readonly Dictionary<string, Session> sessions = new(StringComparer.OrdinalIgnoreCase);

    static long Started(int pid)
    {
        if (pid <= 0) return 0;
        try
        {
            using var process = Process.GetProcessById(pid);
            return process.HasExited ? 0 : process.StartTime.ToUniversalTime().Ticks;
        }
        catch (Exception ex) when (ex is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception)
        {
            return 0;
        }
    }

    public string Handle(string[] args)
    {
        foreach (var (key, session) in sessions.ToArray())
            if (Started(session.AiChat.Pid) != session.AiChat.Started ||
                Started(session.TermGrid.Pid) != session.TermGrid.Started)
                sessions.Remove(key);
        if (args is [Query]) return JsonSerializer.Serialize(sessions.Values);
        if (args is not [Command, string team, string a, string b, string c, string d] ||
            string.IsNullOrWhiteSpace(team) || team.Length > 255 || team.Any(char.IsControl) ||
            !int.TryParse(a, out int chat) || !int.TryParse(b, out int web) ||
            !int.TryParse(c, out int grid) || !int.TryParse(d, out int port) ||
            web is < 1024 or > 65535 || port is < 1024 or > 65535 || chat == grid || web == port)
            return AiReports.Error("invalid_request", "Expected team, aiChat PID and port, TermGrid PID and port.");
        var first = Started(chat);
        var second = Started(grid);
        if (first == 0 || second == 0)
            return AiReports.Error("not_running", "Both processes must be running.");
        foreach (var (key, session) in sessions.ToArray())
            if (session.TermGrid.Pid == grid || session.AiChat.Pid == chat) sessions.Remove(key);
        sessions[team] = new(team, new(chat, web, first), new(grid, port, second));
        return AiReports.Success;
    }
}
