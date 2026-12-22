using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using System.Security.Cryptography;

var options = args.ToList();
var root = ProviderFiles.DefaultRoot;
if (options.Count >= 2 && options[0] == "--root")
{
    root = Path.GetFullPath(options[1]);
    options.RemoveRange(0, 2);
}
if (options is ["help", ..]) return CommandHelp.Show(options);
bool isReport = options is [AiReports.Command or DtuReports.Command, ..];
bool queryDtu = options is [DtuReports.Query];
var pipe = "daemon-" + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(Path.TrimEndingDirectorySeparator(root).ToUpperInvariant())));
try
{
    if (options is ["inspect"] or ["inspect", "--history", _])
    {
        using var journal = new Journal(root, true);
        journal.Inspect(options.Count == 3 ? options[2] : null);
        return 0;
    }
    if (options is ["serve"])
    {
        await DaemonHost.RunAsync(root, pipe, CancellationToken.None);
        return 0;
    }
    if (options is ["service"])
    {
        if (Environment.UserInteractive || !Path.IsPathFullyQualified(root)) return 2;
        using var service = new DlbdService(root, pipe);
        System.ServiceProcess.ServiceBase.Run(service);
        return service.ExitCode;
    }
    if (options.Count == 0) { Console.Error.WriteLine("Expected a command. Run daemon help."); return 2; }
    if (options is [AiReports.Command])
    {
        Console.InputEncoding = new UTF8Encoding(false, true);
        var buffer = new char[DaemonHost.MaxRequest];
        int count = await Console.In.ReadBlockAsync(buffer, 0, buffer.Length);
        options.Add(new string(buffer, 0, count));
    }
    var frame = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(options) + "\n");
    if (isReport && frame.Length > DaemonHost.MaxRequest)
    {
        Console.WriteLine(AiReports.Error("too_large", "The encoded report exceeds 64 KiB. Split it into smaller provider batches."));
        return 1;
    }
    using var client = await ConnectAsync(pipe, isReport || queryDtu);
    await client.WriteAsync(frame);
    using var reader = new StreamReader(client);
    var response = await reader.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(5));
    if (isReport && response != AiReports.Success && response?.StartsWith("{\"ok\":false,") != true)
        response = AiReports.Error("unexpected_reply", "DLBD did not confirm the write. Check that the running host supports the requested report.");
    Console.WriteLine(response);
    bool success = queryDtu ? response?.StartsWith('[') == true : isReport ? response == AiReports.Success : response != null && !response.StartsWith("error");
    return success ? 0 : 1;
}
catch (Exception ex)
{
    if (isReport) Console.WriteLine(ex is DecoderFallbackException
        ? AiReports.Error("invalid_json", "The report contains invalid UTF-8. Send UTF-8 encoded JSON.")
        : AiReports.Error("unavailable", "Could not confirm the write. Check that DLBD is running under this account with the same root."));
    Console.Error.WriteLine("Daemon unavailable: " + ex.GetType().Name);
    return 1;
}

static async Task<NamedPipeClientStream> ConnectAsync(string pipe, bool isReport)
{
    static async Task<NamedPipeClientStream> Open(string name)
    {
        var client = new NamedPipeClientStream(".", name, PipeDirection.InOut,
            PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly,
            System.Security.Principal.TokenImpersonationLevel.Identification);
        try
        {
            await client.ConnectAsync(3000);
            return client;
        }
        catch
        {
            client.Dispose();
            throw;
        }
    }

    if (isReport)
    {
        try { return await Open(pipe + AiReports.PipeSuffix); }
        catch (UnauthorizedAccessException)
        {
            // An elevated token may match only the original pipe owner.
            // No request has been sent, so this cannot duplicate a write.
        }
    }
    return await Open(pipe);
}
