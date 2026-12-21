using System.ServiceProcess;

sealed class DlbdService : ServiceBase
{
    readonly string root;
    readonly string pipe;
    CancellationTokenSource? stopping;
    Task? worker;

    public DlbdService(string root, string pipe)
    {
        ServiceName = "DLBD";
        CanShutdown = true;
        AutoLog = false;
        this.root = root;
        this.pipe = pipe;
    }

    protected override void OnStart(string[] args) => StartHost();

    internal void StartHost()
    {
        var source = new CancellationTokenSource();
        // RunAsync opens the journal, recovers runs and binds the pipe before its first wait.
        var task = DaemonHost.RunAsync(root, pipe, source.Token);
        if (task.IsCompleted)
        {
            source.Dispose();
            task.GetAwaiter().GetResult();
            throw new InvalidOperationException("DLBD exited during startup");
        }
        stopping = source;
        worker = task;
        // Never leave a dead host advertised as running to the service controller.
        _ = task.ContinueWith(_ => Environment.Exit(1), CancellationToken.None,
            TaskContinuationOptions.OnlyOnFaulted, TaskScheduler.Default);
    }

    protected override void OnShutdown() => OnStop();

    protected override void OnStop() => StopHost();

    internal void StopHost()
    {
        if (stopping is null) return;
        stopping.Cancel();
        worker!.WaitAsync(TimeSpan.FromSeconds(15)).GetAwaiter().GetResult();
        stopping.Dispose();
        stopping = null;
    }
}
