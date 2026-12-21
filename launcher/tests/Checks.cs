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
            var startup = new Startup(Path.Combine(fixture.FullName, "DTU"));
            if (Team.Find(startup.Config).Length != 0) throw new Exception("Expected empty picker");
            foreach (var name in new[] { "Zed", "A & B! %PATH%", "Incomplete" })
            {
                var dir = Directory.CreateDirectory(Path.Combine(startup.Config, "teams", name));
                File.WriteAllText(Path.Combine(dir.FullName, "start.jsonc"), "{}");
                if (name != "Incomplete") File.WriteAllText(Path.Combine(dir.FullName, "config.jsonc"), "{}");
            }
            var teams = Team.Find(startup.Config);
            if (teams.Length != 2 || teams[1].Name != "Zed") throw new Exception("Team discovery");
            if (TeamImport.Missing(startup, teams).Length != 0) throw new Exception("Absent standalone");
            var standalone = Path.Combine(fixture.FullName, "TermGrid", "config", "teams");
            foreach (var name in new[] { "zed", "Incomplete", "Alpha", "Beta", "Missing catalog" })
            {
                var dir = Directory.CreateDirectory(Path.Combine(standalone, name));
                File.WriteAllText(Path.Combine(dir.FullName, "start.jsonc"), "{}");
                if (name != "Missing catalog") File.WriteAllText(Path.Combine(dir.FullName, "config.jsonc"), "{}");
                File.WriteAllText(Path.Combine(dir.FullName, "member-1.md"), name);
            }
            var direct = new Startup(Path.Combine(fixture.FullName, "DTU"), standalone: true);
            var directTeams = Team.Find(direct.Config);
            if (directTeams.Length != 4 || directTeams[0].Path != Path.Combine(standalone, "Alpha", "start.jsonc"))
                throw new Exception("Standalone profile discovery");
            File.WriteAllText(Path.Combine(direct.Grid, "start.bat"), "@echo off");
            var batch = direct.Batch(directTeams[0], true, 0);
            if (batch.WorkingDirectory != Path.Combine(fixture.FullName, "TermGrid") ||
                batch.Environment["TERMGRID_PICKER_CONFIG"] != directTeams[0].Path)
                throw new Exception("Standalone launch paths");
            var missing = TeamImport.Missing(startup, teams);
            if (!missing.Select(t => t.Name).SequenceEqual(new[] { "Alpha", "Beta" }))
                throw new Exception("Missing profile filter");
            using (var dialog = new ImportDialog(missing))
            {
                var list = dialog.Controls.OfType<CheckedListBox>().Single();
                var copy = dialog.Controls.OfType<Button>().Single(b => b.DialogResult == DialogResult.OK);
                if (dialog.Selected.Length != 0 || copy.Enabled) throw new Exception("Default selection");
                list.SetItemChecked(1, true);
                list.SetItemChecked(1, false);
                if (copy.Enabled) throw new Exception("Uncheck");
                list.SetItemChecked(0, true);
                if (!copy.Enabled) throw new Exception("Check");
                TeamImport.Copy(startup, dialog.Selected.Single());
            }
            var imported = Team.Find(startup.Config);
            var alpha = imported.Single(t => t.Name == "Alpha");
            if (File.ReadAllText(Path.Combine(Path.GetDirectoryName(alpha.Path)!, "member-1.md")) != "Alpha" ||
                !File.Exists(missing[0].Path) || TeamImport.Missing(startup, imported).Single().Name != "Beta")
                throw new Exception("Selective copy");
            File.WriteAllText(alpha.Path, "local");
            try { TeamImport.Copy(startup, missing[0]); throw new Exception("Overwrite permitted"); }
            catch (IOException) { }
            if (File.ReadAllText(alpha.Path) != "local") throw new Exception("Overwrite");
            Console.WriteLine("PASS: missing profiles, default unchecked, check/uncheck, selective copy, no overwrite");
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
