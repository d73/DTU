using System.Diagnostics;

namespace DTU;

internal static class Checks
{
    [STAThread]
    static void Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        if (args is ["--desktop-build"])
        {
            using var fixtureRoot = new TemporaryDesktop();
            var startup = new Startup(fixtureRoot.Root);
            string Build()
            {
                startup.PrepareDesktop(Console.WriteLine).GetAwaiter().GetResult();
                var key = startup.Batch(null, false, 0).Environment["DTU_DESKTOP_VERSION"]!;
                return Path.Combine(startup.Grid, "desktop", "bin", "versions", key, "TermGrid.exe");
            }
            File.WriteAllText(Path.Combine(startup.Grid, "start.bat"), "");
            var first = Build();
            using var locked = File.OpenRead(first);
            File.AppendAllText(Path.Combine(startup.Grid, "desktop", "Program.cs"), "\n// new revision\n");
            var second = Build();
            if (second == first || !File.Exists(second) || Build() != second)
                throw new Exception("Expected a new desktop build and subsequent reuse");
            return;
        }
        if (args is ["--builder"])
        {
            CheckBuilder();
            return;
        }
        var fixture = Directory.CreateTempSubdirectory("DTU-check-");
        try
        {
            var startup = new Startup(Path.Combine(fixture.FullName, "DTU"));
            if (Team.Find(startup.Config).Length != 0) throw new Exception("Expected empty picker");
            foreach (var name in new[] { "Zed", "A & B! %PATH%", "Incomplete" })
            {
                var dir = Directory.CreateDirectory(Path.Combine(TeamImport.Destination(startup, name), "TermGrid"));
                File.WriteAllText(Path.Combine(dir.FullName, "start.jsonc"), "{}");
                if (name != "Incomplete") File.WriteAllText(Path.Combine(dir.FullName, "config.jsonc"), "{}");
            }
            Directory.CreateDirectory(startup.Config);
            int attempts = 0;
            var notices = new List<string>();
            Startup.Recover(() => ++attempts == 1 ? Task.FromException(new TimeoutException()) :
                Task.CompletedTask, notices.Add).GetAwaiter().GetResult();
            if (attempts != 2) throw new Exception("Startup retry count");
            var hung = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "cmd.exe"),
                "/d /c for /L %i in (1,1,2147483647) do @rem")
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true,
                RedirectStandardOutput = true, RedirectStandardError = true
            };
            notices.Clear();
            Startup.Recover(() => startup.Register(hung, "fixture", notices.Add, 1), notices.Add)
                .GetAwaiter().GetResult();
            if (notices.Count != 1 || !notices[0].Contains("registration failed"))
                throw new Exception("Registration must only warn");
            // No desktop folder in this fixture. Startup must surface a retryable error.
            using (var feedback = new Picker(startup, workspaceImport: true)
                   { Opacity = 0, ShowInTaskbar = false })
            {
                feedback.Show();
                var timeout = Stopwatch.StartNew();
                while ((feedback.AcceptButton as Button)?.Text != "Retry" && timeout.Elapsed < TimeSpan.FromSeconds(10))
                {
                    Application.DoEvents();
                    Thread.Sleep(10);
                }
                var panel = feedback.Controls.OfType<Panel>().Single(c => c.Visible);
                if (!panel.Controls.OfType<TextBox>().Single().Text.Contains("Starting Team Builder...") ||
                    !panel.Controls.OfType<Button>().Any(b => b.Text == "Retry" && b.Visible) ||
                    panel.Controls.OfType<Button>().Any(b => b.Text == "Back" && b.Visible))
                    throw new Exception("Workspace startup feedback");
                feedback.Close();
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
    private static void CheckBuilder()
    {
        var clock = Stopwatch.StartNew();
        var startup = new Startup(Directory.GetCurrentDirectory());
        using var window = new BuilderWindow(startup, false) { Opacity = 0, ShowInTaskbar = false };
        using var timer = new System.Windows.Forms.Timer { Interval = 100 };
        bool ready = false;
        window.Shown += (_, _) => Console.WriteLine($"Window shown at {clock.ElapsedMilliseconds} ms");
        timer.Tick += async (_, _) => {
            if (clock.Elapsed.TotalSeconds > 55 || window.Controls.OfType<Button>().Any(b => b.Visible))
            {
                ready = false;
                window.Close();
                return;
            }
            if (ready || window.Controls[0] is not Microsoft.Web.WebView2.WinForms.WebView2 view
                || view.CoreWebView2?.DocumentTitle.Contains("Team Builder") != true) return;
            timer.Stop();
            ready = await view.ExecuteScriptAsync("!!document.querySelector('[data-do=exit]')") == "true";
            timer.Start();
            if (ready) await view.ExecuteScriptAsync("document.querySelector('[data-do=exit]').click()");
        };
        timer.Start();
        Application.Run(window);
        if (!ready) throw new Exception("Builder failed to load. See picker.log.");
        Console.WriteLine($"PASS: Team Builder loaded and Exit closed the original window by {clock.ElapsedMilliseconds} ms");
    }
}

internal sealed class TemporaryDesktop : IDisposable
{
    private readonly DirectoryInfo folder = Directory.CreateTempSubdirectory("DTU-build-");
    public string Root => folder.FullName;

    public TemporaryDesktop()
    {
        foreach (var path in new[] { @"TermGrid\desktop", @"assets\brand" })
        {
            var destination = Directory.CreateDirectory(Path.Combine(Root, path));
            foreach (var file in Directory.EnumerateFiles(path))
                File.Copy(file, Path.Combine(destination.FullName, Path.GetFileName(file)));
        }
    }

    public void Dispose() => folder.Delete(true);
}
