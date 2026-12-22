using System.Diagnostics;

namespace DTU;

internal record Team(string Name, string Relative, string Path)
{
    public static Team[] Find(string config)
    {
        var teams = System.IO.Path.Combine(config, "teams");
        if (!Directory.Exists(teams)) return [];
        return Directory.EnumerateDirectories(teams)
            .Where(dir => File.Exists(System.IO.Path.Combine(dir, "config.jsonc")))
            .Select(dir => System.IO.Path.Combine(dir, "start.jsonc"))
            .Where(File.Exists)
            .Select(file => new Team(Directory.GetParent(file)!.Name,
                System.IO.Path.GetRelativePath(config, file), file))
            .OrderBy(team => team.Name, StringComparer.OrdinalIgnoreCase).ToArray();
    }
}

internal sealed class Startup(string root, bool standalone = false)
{
    public bool Standalone => standalone;
    public string Grid => standalone ? Path.GetFullPath(@"..\TermGrid", root) : Path.Combine(root, "TermGrid");
    public string Config => Path.Combine(Grid, "config");
    public string Logs => Path.Combine(Grid, "logs");
    public string History => Path.Combine(Logs, "last-picker-profile.txt");
    public string Log => Path.Combine(Logs, "picker.log");

    private ProcessStartInfo Hidden(string file) => new(file)
    {
        WorkingDirectory = Grid, UseShellExecute = false, CreateNoWindow = true,
        RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
    };

    private ProcessStartInfo Python()
    {
        var candidates = new[] {
            Environment.GetEnvironmentVariable("TERMGRID_PYTHONW"),
            Path.Combine(Grid, @"data\.venv\Scripts\pythonw.exe"),
            Environment.GetEnvironmentVariable("TERMGRID_SETUP_PYTHONW")
        };
        var dirs = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')
            .Select(s => s.Trim().Trim('"')).Where(Path.IsPathFullyQualified)
            .Where(s => !s.Contains(@"\WindowsApps", StringComparison.OrdinalIgnoreCase));
        foreach (var path in candidates.Concat(new[] { "pythonw.exe", "pyw.exe" }
                     .SelectMany(name => dirs.Select(dir => Path.Combine(dir, name)))))
        {
            if (!File.Exists(path)) continue;
            var info = Hidden(path);
            if (Path.GetFileName(path).Equals("pyw.exe", StringComparison.OrdinalIgnoreCase))
                info.ArgumentList.Add("-3");
            return info;
        }
        throw new FileNotFoundException("Install Python 3.12+ or configure TERMGRID_PYTHONW.");
    }

    internal ProcessStartInfo Batch(Team? team, bool chatFirst, nint window)
    {
        var batch = Path.Combine(Grid, "start.bat");
        if (!File.Exists(batch)) throw new FileNotFoundException($"Missing {batch}");
        var info = Hidden(Path.Combine(Environment.SystemDirectory, "cmd.exe"));
        info.Environment["TERMGRID_PICKER_BATCH"] = batch;
        info.Environment["TERMGRID_PICKER_CONFIG"] = team?.Path;
        info.Environment["TERMGRID_PICKER_WINDOW"] = team == null ? null : $"{Environment.ProcessId}:{window}";
        info.Environment["TERMGRID_CHAT_FIRST"] = team != null && chatFirst ? "1" : null;
        // Expand paths once, including profiles containing %, & or !.
        var args = team == null ? "--team-builder" : "--config \"%TERMGRID_PICKER_CONFIG%\"";
        info.Arguments = $"/d /v:off /s /c \"\"%TERMGRID_PICKER_BATCH%\" {args}\"";
        return info;
    }

    private static async Task Run(ProcessStartInfo info, Action? progress = null)
    {
        using var child = Process.Start(info) ?? throw new InvalidOperationException("Cannot start " + info.FileName);
        child.StandardInput.Close();
        var stdout = child.StandardOutput.ReadToEndAsync();
        var stderr = child.StandardError.ReadToEndAsync();
        var exit = child.WaitForExitAsync();
        while (!exit.IsCompleted && progress != null)
        {
            await Task.WhenAny(exit, Task.Delay(120));
            progress();
        }
        await exit.ConfigureAwait(false);
        if (child.ExitCode != 0)
            throw new InvalidOperationException($"Startup failed (exit {child.ExitCode}).\r\n{await stdout.ConfigureAwait(false)}\r\n{await stderr.ConfigureAwait(false)}");
    }

    public async Task ImportProfiles(params string[] copied)
    {
        if (Standalone) return;
        var registry = Path.GetFullPath(@"..\TermGrid\config\teams.jsonc", root);
        if (copied.Length == 0 && (!File.Exists(registry) ||
            (File.Exists(Path.Combine(Config, "teams.jsonc")) &&
             File.Exists(Path.Combine(Config, "state", ".standalone-settings-v1"))))) return;
        var python = Python();
        python.ArgumentList.Add("-B");
        python.ArgumentList.Add("-m");
        python.ArgumentList.Add("backend.import_standalone");
        foreach (var name in copied) python.ArgumentList.Add(name);
        await Run(python).ConfigureAwait(false);
    }

    public async Task Launch(Team? team, bool chatFirst, nint window, Action<string> report)
    {
        var batch = Batch(team, chatFirst, window);
        if (team != null)
        {
            var python = Python();
            var output = Path.GetTempFileName();
            try
            {
                foreach (var arg in new[] { "-B", "-m", "backend.picker", "--config", team.Path, "--output", output })
                    python.ArgumentList.Add(arg);
                var consumed = 0;
                void ReadProgress() {
                    try
                    {
                        var text = File.ReadAllText(output);
                        if (text.Length <= consumed) return;
                        report(text[consumed..].TrimEnd().ReplaceLineEndings());
                        consumed = text.Length;
                    }
                    catch (IOException) { /* The reporter may still be writing. */ }
                }
                try { await Run(python, ReadProgress); }
                finally { ReadProgress(); }
            }
            finally { File.Delete(output); }
        }
        report(team == null ? "Opening Team Builder…" : "Opening TermGrid…");
        await Run(batch);
    }
}
