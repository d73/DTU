using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

internal static class CommandRunner
{
    internal static async Task<T> Run<T>(string name, string args, Func<Process,CancellationToken,Task<T>> action, CancellationToken stop)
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
            WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            UseShellExecute = false, CreateNoWindow = true,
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
}
