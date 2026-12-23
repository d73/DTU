using System.Diagnostics;
using Microsoft.Web.WebView2.WinForms;

namespace DTU;

internal sealed class BuilderWindow : Form
{
    private readonly Label status = new() {
        Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
        Font = new Font("Segoe UI", 16), Text = "Opening Team Builder..."
    };
    private readonly Button retry = new() { Text = "Retry", Visible = false, AutoSize = true };
    private readonly Startup startup;
    private readonly bool import;
    private Process? server;
    private WebView2? page;

    internal static void Open(Startup startup, bool import)
    {
        using var activate = new EventWaitHandle(false, EventResetMode.AutoReset,
            @"Local\DTU.ManageTeams.v1", out var first);
        if (!first) { activate.Set(); return; }
        using var form = new BuilderWindow(startup, import);
        using var timer = new System.Windows.Forms.Timer { Interval = 200 };
        timer.Tick += (_, _) => {
            if (!activate.WaitOne(0)) return;
            if (form.WindowState == FormWindowState.Minimized) form.WindowState = FormWindowState.Maximized;
            form.Activate();
        };
        timer.Start();
        Application.Run(form);
    }

    internal BuilderWindow(Startup startup, bool import)
    {
        this.startup = startup;
        this.import = import;
        Text = "DTU • Team Builder";
        WindowState = FormWindowState.Maximized;
        BackColor = Color.FromArgb(23, 26, 32);
        ForeColor = Color.WhiteSmoke;
        retry.ForeColor = SystemColors.ControlText;
        Controls.Add(status);
        Controls.Add(retry);
        retry.BringToFront();
        Resize += (_, _) => retry.Location = new Point((ClientSize.Width - retry.Width) / 2, ClientSize.Height / 2 + 48);
        Shown += async (_, _) => await Start();
        retry.Click += async (_, _) => await Start();
        FormClosed += (_, _) => StopServer();
    }

    private void StopServer()
    {
        if (server == null) return;
        server.StandardInput.Close();
        server.Dispose();
        server = null;
    }

    private async Task Start()
    {
        retry.Hide();
        status.Text = "Preparing Team Builder...";
        try
        {
            page = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor,
                CreationProperties = new CoreWebView2CreationProperties {
                    UserDataFolder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "TermGrid", "WebView2", "TeamBuilder")
                } };
            Controls.Add(page);
            var web = page.EnsureCoreWebView2Async();
            await startup.PrepareBuilder(text => status.Text = text);
            if (IsDisposed) return;
            if (import)
            {
                status.Text = "Checking team profiles...";
                await startup.ImportProfiles();
                if (IsDisposed) return;
            }
            status.Text = "Starting Team Builder...";
            var id = Guid.NewGuid().ToString("N");
            server = startup.StartBuilder(id);
            var ready = new TaskCompletionSource<int>(TaskCreationOptions.RunContinuationsAsynchronously);
            server.OutputDataReceived += (_, e) =>
            {
                if (e.Data == null)
                    ready.TrySetException(new IOException("Team Builder stopped before becoming ready."));
                else if (e.Data.Split(' ') is ["DTU_READY", var launch, var value] &&
                         launch == id && ushort.TryParse(value, out var port) && port > 0)
                    ready.TrySetResult(port);
            };
            server.BeginOutputReadLine();
            server.ErrorDataReceived += (_, e) => { if (e.Data != null) Log(e.Data); };
            server.BeginErrorReadLine();
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(45));
            await Task.WhenAll(web.WaitAsync(timeout.Token), ready.Task.WaitAsync(timeout.Token));
            var home = $"http://127.0.0.1:{await ready.Task}/";
            if (IsDisposed) return;
            status.Text = "Loading Team Builder...";
            var loaded = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            page.NavigationStarting += (_, e) => e.Cancel = e.Uri != home;
            page.CoreWebView2.NewWindowRequested += (_, e) => e.Handled = true;
            page.NavigationCompleted += (_, e) => loaded.TrySetResult(e.IsSuccess && e.HttpStatusCode == 200);
            page.CoreWebView2.WebMessageReceived += (_, e) => {
                if (e.Source == home && e.WebMessageAsJson == "\"exit-team-builder\"")
                    this.BeginInvoke(new Action(this.Close));
            };
            page.CoreWebView2.Navigate(home);
            if (!await loaded.Task.WaitAsync(timeout.Token)) throw new IOException("Team Builder failed to load.");
            if (IsDisposed) return;
            page.BringToFront();
            page.Focus();
        }
        catch (Exception ex)
        {
            if (IsDisposed) return;
            StopServer();
            page?.Dispose();
            Log(ex.ToString());
            status.Text = ex is OperationCanceledException
                ? "Team Builder took too long to start. Try again."
                : "Couldn’t open Team Builder. Check picker.log for details.";
            retry.Show();
            retry.Focus();
        }
    }

    private void Log(string message)
    {
        try
        {
            Directory.CreateDirectory(startup.Logs);
            File.AppendAllText(startup.Log, $"{DateTime.Now:u} {message}{Environment.NewLine}");
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
    }
}
