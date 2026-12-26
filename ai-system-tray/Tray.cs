using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Threading;
using Forms = System.Windows.Forms;

// Keep each write beside its destination for an atomic move. Another Windows
// session can be writing to the same portable folder at the same time.
sealed class StagedFile(string destination) : IDisposable
{
    public string Temporary { get; } = $"{destination}.{Guid.NewGuid():N}.tmp";
    public void Commit() => File.Move(Temporary, destination, overwrite: true);
    public void Dispose() => File.Delete(Temporary);
}

record Options
{
    static readonly string[] Defaults = ["Claude","Codex","Gemini"];
    public string[] Order {get;init;} = [.. Defaults];
    public string Session {get;init;} = "#38BDF8";
    public string Weekly {get;init;} = "#818CF8";
    public static bool ValidSize(int size)=>size is >=16 and <=256;
    public int Size {get;init;} = 64;
    public string Mode {get;init;} = "Compact";
    public bool Vertical {get;init;}
    public bool Transparent {get;init;}
    public bool Light {get;init;}
    public bool ShowUsed {get;init;}
    public Dictionary<string,string> Icons {get;init;} = new();
    public bool Pinned {get;init;}
    public bool PassThrough {get;init;}
    public bool Hidden {get;init;}
    public double? X {get;init;}
    public double? Y {get;init;}
    static readonly string FileName = Path.Combine(AppContext.BaseDirectory,"settings.json");
    internal bool IsValid() =>
        Icons != null && ValidSize(Size) && Mode is ("Compact" or "Standard" or "Expanded") &&
        Order != null && Order.Length == Defaults.Length && Defaults.All(id => Order.Contains(id, StringComparer.Ordinal)) &&
        new[]{Session,Weekly}.All(c => c != null && Regex.IsMatch(c,@"\A#[a-fA-F0-9]{6}\z"));

    public static Options Load()
    {
        try {
            var value = JsonSerializer.Deserialize<Options>(File.ReadAllText(FileName))!;
            if (value?.IsValid() == true) return value;
        } catch { }
        return new();
    }
    public void Save()
    {
        using var staged = new StagedFile(FileName);
        File.WriteAllText(staged.Temporary, JsonSerializer.Serialize(this, new JsonSerializerOptions { WriteIndented = true }));
        staged.Commit();
    }
}

class Agent(string id)
{
    public string Id => id;
    public UsageCapture Usage = new();
    public Reading? Data;
    public string? Error;
    public DateTimeOffset Last;
    public string Effort => string.IsNullOrWhiteSpace(Data?.Effort) ? "N/A" :
        char.ToUpperInvariant(Data.Effort[0])+Data.Effort[1..];
    public string EffortLabel => Effort=="N/A" ? "default" : Effort+" effort";
    public string Caption => Data == null ? Error ?? "Checking…" : $"{Data.Model}  ·  {EffortLabel}";
}

class Tray
{
    public Options Settings = Options.Load();
    public readonly Dictionary<string,Agent> Agents = new Options().Order.ToDictionary(id=>id,id=>new Agent(id));
    public bool Busy {get; private set;}
    public DateTimeOffset Next {get; private set;} = DateTimeOffset.Now;
    readonly CancellationTokenSource stop = new();
    readonly Forms.NotifyIcon icon = new();
    internal readonly Widget Widget;
    readonly Forms.ContextMenuStrip menu = new();
    readonly DispatcherTimer timer = new(){Interval=TimeSpan.FromSeconds(2)};
    readonly UsagePanel panel;
    internal Style ButtonStyle => (Style)panel.Resources[typeof(System.Windows.Controls.Button)];

    [STAThread]
    static void Main()
    {
        using var mutex = new Mutex(true,@"Local\AITray-DL-v1",out var first);
        if (!first) return;
        var app = new Application { ShutdownMode=ShutdownMode.OnExplicitShutdown };
        app.Startup += (_,_) => {
            var tray = new Tray();
            app.Exit += (_,_) => tray.Dispose();
        };
        app.Run();
    }

    readonly bool preview;
    public Tray(bool preview=false)
    {
        this.preview=preview;
        panel = new(this);
        Widget = new(this);
        menu.Items.Add("Hide widget",null,(_,_)=>Apply(Settings with {Hidden=!Settings.Hidden}));
        menu.Items.Add("Refresh",null,(_,_)=>Refresh());
        menu.Items.Add("Settings",null,(_,_)=>panel.Open(true));
        menu.Items.Add(new Forms.ToolStripSeparator());
        menu.Items.Add("Exit",null,(_,_)=>Application.Current.Shutdown());
        icon.ContextMenuStrip=menu;
        icon.MouseClick += (_,e)=>{ if(e.Button==Forms.MouseButtons.Left) panel.Open(false); };
        timer.Tick += (_,_)=>{ if(DateTimeOffset.Now>=Next) Refresh(); };
        if(preview) return;
        timer.Start();
        Refresh();
    }

    public void Dispose()
    {
        timer.Stop();
        stop.Cancel();
        icon.Visible=false; icon.Icon?.Dispose(); icon.Dispose();
        menu.Dispose();
    }

    public void Open(bool settings)=>panel.Open(settings);
    public void Apply(Options next)
    {
        try { next.Save(); }
        catch { MessageBox.Show("Move AITray.exe to a writable folder to save settings.","AI Tray"); return; }
        Settings=next;
        Render();
    }
    public void Render()
    {
        var agent=Agents[Settings.Order[0]];
        var previous=icon.Icon;
        icon.Icon=Rings.Icon(Rings.Draw(agent.Id,agent.Data,Settings,true));
        previous?.Dispose();
        icon.Text="AI Tray · Click for usage · Right-click for settings";
        icon.Visible=!preview;
        menu.Items[0].Text=Settings.Hidden?"Show widget":"Hide widget";
        menu.Items[1].Enabled=!Busy;
        Widget.Render();
        panel.Render();
    }

    internal static async Task SaveUsageAsync(IEnumerable<Agent> agents)
    {
        var providers = new Dictionary<string,object>();
        foreach (var a in agents) {
            var file = $"usage-{a.Id}.txt";
            var output = a.Usage.RawOutput is string raw ? await Providers.FormatUsageAsync(raw) : null;
            bool saved = await WriteSnapshotFileAsync(file, output);
            providers[a.Id] = new {
                LastSuccess = a.Data == null ? (DateTimeOffset?)null : a.Last,
                a.Error,
                a.Usage.Command,
                a.Usage.Request,
                RawOutputFile = saved && output != null ? file : null,
                Reading = a.Error == null ? a.Data : null
            };
        }
        var snapshot = new { UpdatedAt = DateTimeOffset.Now, Providers = providers };
        var json = JsonSerializer.Serialize(snapshot, new JsonSerializerOptions { WriteIndented = true });
        await WriteSnapshotFileAsync("usage.json", json);
    }

    static async Task<bool> WriteSnapshotFileAsync(string name, string? content)
    {
        var path = Path.Combine(AppContext.BaseDirectory, name);
        try {
            if (content == null) {
                File.Delete(path);
            } else {
                using var staged = new StagedFile(path);
                await File.WriteAllTextAsync(staged.Temporary, content);
                staged.Commit();
            }
            return true;
        } catch (Exception e) when (e is IOException or UnauthorizedAccessException) {
            System.Diagnostics.Trace.TraceWarning("Cannot update {0}: {1}", name, e.Message);
            return false;
        }
    }

    public async void Refresh()
    {
        if(Busy || stop.IsCancellationRequested) return;
        Busy=true;
        Next=DateTimeOffset.Now.AddMinutes(5);
        Render();
        await Task.WhenAll(Agents.Values.Select(async agent=>{
            try {
                agent.Usage = new();
                agent.Data=await Task.Run(()=>Providers.Read(agent.Id,stop.Token,agent.Usage));
                agent.Last=DateTimeOffset.Now;
                agent.Error=null;
            } catch(Exception e) {
                agent.Error=e switch {
                    FileNotFoundException => "CLI missing from PATH",
                    OperationCanceledException => "Timed out",
                    InvalidDataException => "Quota unavailable",
                    _ => "Check CLI sign-in"
                };
            }
            if(!stop.IsCancellationRequested) Render();
        }));
        if(stop.IsCancellationRequested) return;
        await Task.WhenAll(SaveUsageAsync(Agents.Values), Dlbd.ReportAsync(Agents.Values, stop.Token));
        if(stop.IsCancellationRequested) return;
        Busy=false;
        var now=DateTimeOffset.Now;
        Next=now.AddMinutes(5);
        foreach(var agent in Agents.Values)
            foreach(var q in new[]{agent.Data?.Week,agent.Data?.Session})
                if(q?.Reset is DateTimeOffset reset && reset>now && reset<Next) Next=reset.AddSeconds(1);
        Render();
    }
}
