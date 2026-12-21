using System.Diagnostics;

namespace DTU;

internal static class Checks
{
    [STAThread]
    static void Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        var fixture = Directory.CreateTempSubdirectory("DTU-check-");
        try
        {
            var startup = new Startup(fixture.FullName);
            if (Team.Find(startup.Config).Length != 0) throw new Exception("Expected empty picker");
            foreach (var name in new[] { "Zed", "A & B! %PATH%", "Incomplete" })
            {
                var dir = Directory.CreateDirectory(Path.Combine(startup.Config, "teams", name));
                File.WriteAllText(Path.Combine(dir.FullName, "start.jsonc"), "{}");
                if (name != "Incomplete") File.WriteAllText(Path.Combine(dir.FullName, "config.jsonc"), "{}");
            }
            var teams = Team.Find(startup.Config);
            if (teams.Length != 2 || teams[1].Name != "Zed") throw new Exception("Team discovery");
            File.WriteAllText(Path.Combine(startup.Grid, "start.bat"),
                "@echo off\r\necho %1\r\necho %2\r\necho [%TERMGRID_CHAT_FIRST%]\r\n");
            using var picker = new Picker(startup);
            var hwnd = picker.Handle;
            foreach (var first in new[] { true, false })
            {
                using var child = Process.Start(startup.Batch(teams[0], first, hwnd))!;
                var actual = child.StandardOutput.ReadToEnd().Trim();
                child.WaitForExit();
                var expected = $"--config\r\n\"{teams[0].Path}\"\r\n[{(first ? "1" : "")}]";
                if (actual != expected || child.ExitCode != 0) throw new Exception(actual);
            }
            var check = new ProcessStartInfo(args[0]) {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = "TermGrid",
                ArgumentList = { "-B", "-c",
                    "from backend.launcher import picker_notifier as notify; " +
                    $"assert notify('0:{hwnd}') is None; notify('{Environment.ProcessId}:{hwnd}')()" }
            };
            using var python = Process.Start(check)!;
            python.WaitForExit();
            if (python.ExitCode != 0) throw new Exception("Splash handoff failed");
            Console.WriteLine("PASS: discovery, quoted paths, chat-first options, hidden native picker handoff");
        }
        finally { fixture.Delete(true); }
    }
}
