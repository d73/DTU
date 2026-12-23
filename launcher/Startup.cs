using System.Diagnostics;
using System.Text.Json;

namespace DTU;

internal record Team(string Name, string Relative, string Path)
{
    public static string Profiles(string config) => System.IO.Path.GetFullPath(@"..\..\profiles", config);

    public static Team[] Find(string config, bool importSource = false)
    {
        var teams = importSource ? System.IO.Path.Combine(config, "teams") : Profiles(config);
        if (!Directory.Exists(teams)) return [];
        return Directory.EnumerateDirectories(teams)
            .Where(dir => !File.GetAttributes(dir).HasFlag(FileAttributes.ReparsePoint))
            .Where(dir => importSource || System.Text.RegularExpressions.Regex.IsMatch(
                System.IO.Path.GetFileName(dir), @"^.+ \[team-[0-9a-f]{20}\]$"))
            .Select(dir => importSource ? dir : System.IO.Path.Combine(dir, "TermGrid"))
            .Where(dir => File.Exists(System.IO.Path.Combine(dir, "config.jsonc")))
            .Select(dir => System.IO.Path.Combine(dir, "start.jsonc"))
            .Where(File.Exists)
            .Select(file => {
                var folder = Directory.GetParent(file)!;
                var name = importSource ? folder.Name : folder.Parent!.Name;
                if (!importSource) name = name[..name.LastIndexOf(" [team-", StringComparison.Ordinal)];
                return new Team(name, System.IO.Path.GetRelativePath(teams, file), file);
            })
            .OrderBy(team => team.Name, StringComparer.OrdinalIgnoreCase).ToArray();
    }
}

internal sealed class Startup(string root)
{
    public string Grid => Path.Combine(root, "TermGrid");
    public string Config => Path.Combine(Grid, "config");
    public string Logs => Path.Combine(Grid, "logs");
    public string History => Path.Combine(Logs, "last-picker-profile.txt");
    public string Log => Path.Combine(Logs, "picker.log");

    private ProcessStartInfo Hidden(string file) => new(file)
    {
        WorkingDirectory = Grid, UseShellExecute = false, CreateNoWindow = true,
        RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
    };

    private ProcessStartInfo Python(bool setup = false)
    {
        var candidates = new[] {
            setup ? null : Environment.GetEnvironmentVariable("TERMGRID_PYTHONW"),
            setup ? null : Path.Combine(Grid, @"data\.venv\Scripts\pythonw.exe"),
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

    private const string DesktopVersion = "DTU_DESKTOP_VERSION";
    private string? version;

    internal async Task PrepareDesktop(Action<string> report)
    {
        var desktop = Path.Combine(Grid, "desktop");
        using var hash = System.Security.Cryptography.IncrementalHash.CreateHash(
            System.Security.Cryptography.HashAlgorithmName.SHA256);
        foreach (var file in Directory.EnumerateFiles(desktop)
            .Where(f => Path.GetExtension(f) is ".cs" or ".csproj" or ".props" or ".targets")
            .Order(StringComparer.Ordinal).Append(Path.Combine(root, "assets", "brand", "dtu.ico")))
        {
            hash.AppendData(System.Text.Encoding.UTF8.GetBytes(Path.GetFileName(file)));
            hash.AppendData(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(file)));
        }
        var key = Convert.ToHexString(hash.GetHashAndReset())[..24];
        var cache = Path.Combine(desktop, "bin", "versions");
        var target = Path.Combine(cache, key);
        var exe = Path.Combine(target, "TermGrid.exe");
        if (!File.Exists(exe))
        {
            report("Building the workspace window...");
            // Publish only complete builds. Simultaneous launches can race safely.
            var staging = Directory.CreateDirectory(Path.Combine(cache, Guid.NewGuid().ToString("N")));
            try
            {
                var output = Path.Combine(staging.FullName, "host");
                var build = Hidden("dotnet");
                foreach (var arg in new[] { "build", "desktop", "-c", "Release", "--nologo",
                    "--artifacts-path", staging.FullName, "-o", output })
                    build.ArgumentList.Add(arg);
                await Run(build);
                try { Directory.Move(output, target); }
                catch (IOException) when (File.Exists(exe)) { }
            }
            finally { staging.Delete(true); }
        }
        version = key;
    }

    internal async Task PrepareBuilder(Action<string> report)
    {
        await PrepareDesktop(report);
        var runtime = Environment.GetEnvironmentVariable("TERMGRID_PYTHONW")
            ?? Path.Combine(Grid, @"data\.venv\Scripts\pythonw.exe");
        if (!File.Exists(runtime) || File.Exists(Path.Combine(Grid, @"data\.termgrid-setup-pending")))
        {
            report("Installing TermGrid dependencies. This can take a few minutes...");
            var install = Python(setup: true);
            install.Environment["DTU_SETUP_ONLY"] = "1";
            install.Environment["TERMGRID_INTERACTIVE"] = "0";
            install.ArgumentList.Add("-B");
            install.ArgumentList.Add(@"scripts\setup\setup-termgrid.pyw");
            await Run(install);
        }
    }

    internal async Task OpenWorkspace(bool import, Action<string> report)
    {
        await PrepareBuilder(report);
        if (import)
        {
            report("Checking team profiles...");
            await ImportProfiles();
        }
        report("Opening the DTU workspace...");
        var info = Python();
        info.Environment[DesktopVersion] = version;
        info.Environment["TERMGRID_INTERACTIVE"] = "0";
        foreach (var arg in new[] { "-B", "-m", "backend.launch_entry", "--config", Path.Combine(Config, "dtu.jsonc") })
            info.ArgumentList.Add(arg);
        await Run(info).ConfigureAwait(false);
    }

    internal Process StartBuilder(string id)
    {
        var info = Python();
        info.Environment["DTU_BUILDER_LAUNCHER"] = Environment.ProcessPath;
        info.Environment["DTU_BUILDER_ID"] = id;
        info.Environment[DesktopVersion] = version;
        info.Environment["TERMGRID_INTERACTIVE"] = "0";
        info.Environment.Remove("TERMGRID_LAUNCH_CONFIG");
        info.Environment["PYTHONDONTWRITEBYTECODE"] = "1";
        foreach (var arg in new[] { "-B", "-m", "backend.launch_entry", "--team-builder" })
            info.ArgumentList.Add(arg);
        return Process.Start(info) ?? throw new InvalidOperationException("Cannot start Team Builder");
    }

    internal ProcessStartInfo Batch(Team? team, bool chatFirst, nint window)
    {
        var batch = Path.Combine(Grid, "start.bat");
        if (!File.Exists(batch)) throw new FileNotFoundException($"Missing {batch}");
        var info = Hidden(Path.Combine(Environment.SystemDirectory, "cmd.exe"));
        info.Environment["DTU_BUILDER_LAUNCHER"] = team == null ? Environment.ProcessPath : null;
        info.Environment[DesktopVersion] = version;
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
        await PrepareDesktop(report);
        var batch = Batch(team, chatFirst, window);
        var handoff = Directory.CreateTempSubdirectory("DTU-");
        try { await LaunchTeam(team, batch, handoff.FullName, report); }
        finally { handoff.Delete(true); }
    }

    private async Task LaunchTeam(Team? team, ProcessStartInfo batch, string folder, Action<string> report)
    {
        var chatFile = Path.Combine(folder, "chat.json");
        var gridFile = Path.Combine(folder, "grid.json");
        if (team != null)
        {
            var python = Python();
            var output = Path.GetTempFileName();
            try
            {
                foreach (var arg in new[] { "-B", "-m", "backend.picker", "--config", team.Path, "--output", output })
                    python.ArgumentList.Add(arg);
                python.ArgumentList.Add("--endpoint");
                python.ArgumentList.Add(chatFile);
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
                batch.Environment["DTU_CHAT_ENDPOINT"] = File.ReadAllText(chatFile);
                batch.Environment["DTU_GRID_REPORT"] = gridFile;
            }
            finally { File.Delete(output); }
        }
        report(team == null ? "Opening Team Builder..." : "Opening TermGrid...");
        await Run(batch);
        if (team == null) return;
        var timeout = Stopwatch.StartNew();
        while (!File.Exists(gridFile))
        {
            if (timeout.Elapsed > TimeSpan.FromSeconds(90))
                throw new TimeoutException("TermGrid did not report its endpoint. Check the TermGrid launcher log.");
            await Task.Delay(100);
        }
        using var chat = JsonDocument.Parse(File.ReadAllText(chatFile));
        using var grid = JsonDocument.Parse(File.ReadAllText(gridFile));
        int chatPort = chat.RootElement.GetProperty("port").GetInt32();
        int chatPid = chat.RootElement.GetProperty("pid").GetInt32();
        int gridPort = grid.RootElement.GetProperty("port").GetInt32();
        int gridPid = grid.RootElement.GetProperty("pid").GetInt32();
        if (grid.RootElement.GetProperty("chatPort").GetInt32() != chatPort)
            throw new InvalidOperationException("TermGrid connected to a different aiChat port.");
        report($"TermGrid PID {gridPid} ready on port {gridPort}");
        var daemon = Hidden(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "DLBD", "daemon.exe"));
        foreach (var arg in new[] { "set-dtu", team.Name, chatPid.ToString(), chatPort.ToString(), gridPid.ToString(), gridPort.ToString() })
            daemon.ArgumentList.Add(arg);
        try { await Run(daemon); }
        catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception)
        {
            var warning = $"DTU started, but DLBD registration failed for {team.Name}. {ex.Message}";
            report(warning);
            Directory.CreateDirectory(Logs);
            File.AppendAllText(Log, $"{DateTime.Now:u} {warning}{Environment.NewLine}");
        }
    }
}
