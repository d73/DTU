using System.Security.AccessControl;
using System.Security.Principal;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;

static class DaemonHost
{
    public static async Task RunAsync(string root, string pipe, CancellationToken stop)
    {
        Directory.CreateDirectory(root);
        using var owner = new FileStream(Path.Combine(root, "owner.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        using var journal = new Journal(root, false);
        var manager = new Manager(journal, root);
        manager.Recover();
        await using var controls = new Listener(() => new NamedPipeServerStream(pipe, PipeDirection.InOut, 1,
            PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly), stop);
        await using var reports = new Listener(() => OpenReports(pipe + AiReports.PipeSuffix), stop);
        while (!stop.IsCancellationRequested)
        {
            manager.Tick();
            var ready = await Task.WhenAny(controls.Ready, reports.Ready, Task.Delay(150, stop));
            if (stop.IsCancellationRequested) return;
            if (ready == controls.Ready)
                await controls.Reply(manager.Handle);
            else if (ready == reports.Ready)
                await reports.Reply(manager.Report);
        }
    }

    static NamedPipeServerStream OpenReports(string name)
    {
        using var identity = WindowsIdentity.GetCurrent();
        var user = identity.User!;
        var security = new PipeSecurity();
        security.SetOwner(user);
        security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null),
            PipeAccessRights.FullControl, AccessControlType.Deny));
        security.AddAccessRule(new PipeAccessRule(user, PipeAccessRights.FullControl, AccessControlType.Allow));
        return NamedPipeServerStreamAcl.Create(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
            PipeOptions.Asynchronous, 0, 0, security);
    }

    // Wait independently, but dispatch both endpoints on the same journal owner.
    internal sealed class Listener : IAsyncDisposable
    {
        readonly Func<NamedPipeServerStream> open;
        readonly CancellationToken stop;
        NamedPipeServerStream server;
        readonly byte[] buffer = new byte[MaxRequest];
        readonly CancellationTokenSource lifetime;
        const int TimeoutMs = 1500;
        public Task<string[]> Ready { get; private set; }

        public Listener(Func<NamedPipeServerStream> open, CancellationToken stop)
        {
            this.open = open;
            this.stop = stop;
            server = open();
            lifetime = CancellationTokenSource.CreateLinkedTokenSource(stop);
            Ready = Receive();
        }

        async Task<string[]> Receive()
        {
            await server.WaitForConnectionAsync(lifetime.Token);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
            timeout.CancelAfter(TimeoutMs);
            return await ReadRequest(server, buffer, timeout.Token);
        }

        public async Task Reply(Func<string[], string> handle)
        {
            try
            {
                var request = await Ready;
                if (stop.IsCancellationRequested) return;
                // Waiting for the journal owner must not consume the reply deadline.
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(stop);
                timeout.CancelAfter(TimeoutMs);
                var reply = handle(request);
                await server.WriteAsync(Encoding.UTF8.GetBytes(reply + "\n"), timeout.Token);
            }
            catch (Exception ex) when (ex is IOException or OperationCanceledException or JsonException) { }
            if (stop.IsCancellationRequested) return;
            server.Dispose();
            server = open();
            Ready = Receive();
        }

        public async ValueTask DisposeAsync()
        {
            lifetime.Cancel();
            try { await Ready; }
            catch (Exception ex) when (ex is IOException or OperationCanceledException or JsonException) { }
            finally
            {
                server.Dispose();
                lifetime.Dispose();
            }
        }
    }

    public const int MaxRequest = 64 * 1024;

    static async Task<string[]> ReadRequest(Stream stream, byte[] bytes, CancellationToken token)
    {
        int offset = 0;
        while (offset < bytes.Length)
        {
            int count = await stream.ReadAsync(bytes.AsMemory(offset), token);
            if (count == 0) break;
            int end = Array.IndexOf(bytes, (byte)10, offset, count);
            if (end >= 0) return JsonSerializer.Deserialize<string[]>(bytes.AsSpan(0, end)) ?? [];
            offset += count;
        }
        return [];
    }
}
