using System;
using System.IO;
using System.Windows;
using System.Windows.Media.Imaging;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
class Probe {
 [STAThread]
 static void Main(string[] args){
 if(args is ["set-ai-usage"]) {
    using var request = System.Text.Json.JsonDocument.Parse(Console.OpenStandardInput());
    var batch = request.RootElement;
    if(batch.GetArrayLength() != 1) throw new Exception("Expected one provider");
    var row = batch[0];
    var used = row.GetProperty("5hUsed");
    var reset = row.GetProperty("5hResets");
    var effort = row.GetProperty("CurrentEffort").GetString();
    bool valid = row.GetProperty("AI").GetString() switch {
        "Claude" => used.GetDouble() == 0 && reset.ValueKind == System.Text.Json.JsonValueKind.Null && effort == null,
        "Codex" => used.ValueKind == System.Text.Json.JsonValueKind.Null &&
            reset.ValueKind == System.Text.Json.JsonValueKind.Null && effort == "default",
        "Gemini" => used.GetDouble() == 12.5 && reset.GetInt64() == 1700000100 && effort == "high",
        _ => false
    };
    bool ok = valid && row.GetProperty("WeeklyUsed").GetDouble() == 50 &&
        row.GetProperty("CurrentModel").GetString() == "test-λ" &&
        row.GetProperty("time").GetInt64() == 1700000000 &&

        row.GetProperty("WeeklyResets").GetInt64() == 1700000200;
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new {ok}));
    return;
 }
 if(args is ["--dlbd-only"]) {
    var now = DateTimeOffset.FromUnixTimeSeconds(1700000000);
    var reading = new Reading("test-λ","high",new Quota(12.5,now.AddSeconds(100)),new Quota(50,now.AddSeconds(200)));
    Agent[] agents = [
        new Agent("Rejected") { Last=now, Data=reading },
        new Agent("Claude") { Last=now, Data=reading with { Session=new Quota(0,null), Effort="" } },
        new Agent("Codex") { Last=now, Data=reading with { Session=null, Effort="default" } },
        new Agent("Gemini") { Last=now, Data=reading },
        new Agent("Gemini") { Last=now, Data=reading, Error="Timed out" }
    ];
    var count = Dlbd.ReportAsync(agents, default, Environment.ProcessPath!).GetAwaiter().GetResult();
    if(count != 3) throw new Exception("DLBD rejection, acceptance or stale record handling");
    return;
 }
 if(Array.IndexOf(args,"--usage-only") >= 0) {
    const string raw = "\u001b[32mraw sample\r\nsecond line\n";
    var sample = new Agent("Claude") {
        Usage = new() { Command = "claude --print /usage", RawOutput = raw },
        Last = DateTimeOffset.Now,
        Data = new Reading("sample","high",new Quota(25,null),null)
    };
    Agent[] providers = [sample, new Agent("Codex") { Error="Timed out" }, new Agent("Gemini") { Error="Quota unavailable" }];
    providers[1].Usage.RawOutput = """{"nested":{"percent":25}}""";
    var path = Path.Combine(AppContext.BaseDirectory,"usage.json");
    Tray.SaveUsageAsync(providers).GetAwaiter().GetResult();
    var data = System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(path))!["Providers"]!;
    if(data.AsObject().Count != 3 || data["Claude"]!["Reading"]!["Session"]!["Left"]!.GetValue<double>() != 75)
        throw new Exception("Usage snapshot");
    var file = Path.Combine(AppContext.BaseDirectory,"usage-Claude.txt");
    if(data["Claude"]!["RawOutputFile"]?.ToString() != Path.GetFileName(file) ||
       data["Claude"]!["Command"]?.ToString() != sample.Usage.Command ||
       File.ReadAllText(file) != raw || File.ReadAllText(path).Contains("raw sample"))
        throw new Exception("Raw usage file");
    var formatted = File.ReadAllText(Path.Combine(AppContext.BaseDirectory,"usage-Codex.txt"));
    if(!formatted.Contains('\n') || formatted.Contains('\u001b') ||
       System.Text.Json.Nodes.JsonNode.Parse(formatted)!["nested"]!["percent"]!.GetValue<int>() != 25)
        throw new Exception("Formatted JSON usage");
    using (File.Open(file, FileMode.Open, FileAccess.Read, FileShare.Read)) {
        sample.Usage.RawOutput = "replacement";
        Tray.SaveUsageAsync(providers).GetAwaiter().GetResult();
        var locked = System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(path))!["Providers"]!["Claude"]!;
        if (locked["RawOutputFile"] != null || File.ReadAllText(file) != raw || Directory.GetFiles(AppContext.BaseDirectory, "usage-Claude.txt*.tmp").Length != 0)
            throw new Exception("Failed replacement exposed stale or temporary usage data");
    }
    // A different session may have staged its snapshot but not moved it yet.
    var otherStage = file + ".tmp";
    using (var writer = new StreamWriter(File.Open(otherStage, FileMode.CreateNew, FileAccess.Write)))
        writer.Write("other session");
    try {
        Tray.SaveUsageAsync(providers).GetAwaiter().GetResult();
        if (!File.Exists(otherStage) || File.ReadAllText(otherStage) != "other session" ||
            File.ReadAllText(file) != "replacement")
            throw new Exception("Snapshot write interfered with another writer");
    } finally { File.Delete(otherStage); }
    sample.Usage = new();
    sample.Error = "Timed out";
    Tray.SaveUsageAsync(providers).GetAwaiter().GetResult();
    var failed = System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(path))!["Providers"]!["Claude"]!;
    if(File.Exists(file) || failed["RawOutputFile"] != null || failed["Reading"] != null || failed["Error"]?.ToString() != sample.Error || failed["LastSuccess"] == null)
        throw new Exception("Stale usage");
    return;
 }
 if(new Options {Weekly="#123ABC\n"}.IsValid() ||
    new Options {Order=["Claude","Claude","Gemini"]}.IsValid() ||
    !new Options().IsValid()) throw new Exception("Settings validation");
 var first=new Options();
 first.Order[0]="Changed";
 if (!new Options().IsValid() || first.IsValid()) throw new Exception("Default order isolation");
 if(args is ["--settings-only"]) { Console.WriteLine("PASS"); return; }
 var app=new Application();
 var t=new Tray(true);
 var p=new UsagePanel(t) {Opacity=0, ShowActivated=false};
 t.Widget.Opacity=0;
 t.Settings=new Options();
 var week=new Quota(67.1,DateTimeOffset.Now.AddDays(3));
 t.Agents["Claude"].Data=new("Haiku 5.5","",new(0,null),week);
 t.Agents["Codex"].Data=new("GPT-6.3-Astra","medium",null,new(11,DateTimeOffset.Now.AddDays(4)),true);
 t.Agents["Gemini"].Data=new("Gemini 4 Hydrogen","Medium",new(2.94,DateTimeOffset.Now.AddHours(2)),week);
 void Snap(string file){
 p.Render(); p.Show(); p.UpdateLayout();
 var root=(Border)p.Content; root.Measure(new Size((int)p.Width,1000));
 root.Arrange(new Rect(0,0,(int)p.Width,root.DesiredSize.Height));
 p.UpdateLayout();
 var b=new RenderTargetBitmap((int)p.Width,(int)root.ActualHeight+1,96,96,PixelFormats.Pbgra32);
 b.Render(root);
 var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(b));
 using var output=File.Create("obj/"+file+".png"); png.Save(output);
 }
 bool logosOnly=args is ["--logos-only"];
 if(logosOnly) {
    t.Widget.Opacity=0;
    foreach(var id in t.Settings.Order) {
        var image=Rings.Draw(id,null,t.Settings,true);
        using var icon=Rings.Icon(image);
        var pixels=new byte[64*64*4];
        image.CopyPixels(pixels,64*4,0);
        int ink=0, clear=0;
        for(int y=17;y<47;y++) for(int x=17;x<47;x++) {
            if((x-32)*(x-32)+(y-32)*(y-32)>225) continue;
            int i=(y*64+x)*4, alpha=pixels[i+3];
            if(alpha==0) clear++;
            if(alpha>200) {
                ink++;
                if(id=="Codex" && (pixels[i]!=alpha || pixels[i+1]!=alpha || pixels[i+2]!=alpha))
                    throw new Exception("OpenAI logo must be white");
            }
        }
        if(ink<80 || clear<40) throw new Exception(id+" logo missing or opaque background");
    }
 }
 foreach(var mode in new[]{"Compact","Standard","Expanded"}) {
    t.Settings=t.Settings with {Mode=mode};
    t.Widget.Render();
    t.Widget.UpdateLayout();
    var frame=(Border)t.Widget.Content;
    var shot=new RenderTargetBitmap((int)Math.Ceiling(frame.ActualWidth),(int)Math.Ceiling(frame.ActualHeight),96,96,PixelFormats.Pbgra32);
    shot.Render(frame);
    var encoder=new PngBitmapEncoder(); encoder.Frames.Add(BitmapFrame.Create(shot));
    using var output=File.Create("obj/"+mode+".png"); encoder.Save(output);
 }
 t.Settings=new Options();
 if(logosOnly) { t.Widget.Close(); t.Dispose(); Console.WriteLine("PASS"); return; }
 if(t.Agents["Claude"].EffortLabel!="default" || t.Agents["Codex"].EffortLabel!="Medium effort") throw new Exception();
 var custom=new Options {Icons=new() {["Claude"]=Convert.ToBase64String(File.ReadAllBytes("Logos/Gemini.png"))}};
 custom.Save();
 byte[] Pixels(string id,Options options) {
    var bytes=new byte[64*64*4];
    Rings.Draw(id,t.Agents["Claude"].Data,options).CopyPixels(bytes,256,0);
    return bytes;
 }
 if(!Pixels("Claude",Options.Load()).AsSpan().SequenceEqual(Pixels("Gemini",new()))) throw new Exception("Custom icon");
 if(Pixels("Claude",new()).AsSpan().SequenceEqual(Pixels("Claude",new Options {ShowUsed=true}))) throw new Exception("Ring direction");
 Snap("view");
 foreach(Border card in p.Rows.Children) if(card.ToolTip!=null) throw new Exception();
 p.Edit.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
 Snap("edit");
 var sizeBox=(Border)((DockPanel)p.PixelSize.Parent).Parent;
 var compact=(RadioButton)p.LayoutChoices.Children[0];
 var surface=(Border)compact.Template.FindName("Surface",compact);
 if(Math.Abs(sizeBox.ActualWidth-surface.ActualWidth)>0.01) throw new Exception("Icon size width");
 if(p.Edit.Visibility!=Visibility.Collapsed) throw new Exception("Settings must only show X in the header");
 foreach(var (group,i) in new[]{(p.LayoutChoices,2),(p.Direction,1),(p.LayoutChoices,1),(p.Direction,0),(p.LayoutChoices,0),(p.QuotaMode,0),(p.Backdrop,1),(p.Pass,0),(p.Pin,0)}) {
    var choice=(RadioButton)group.Children[i];
    choice.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
    p.Render();
    if(choice.IsChecked!=true) throw new Exception("Layout selection");
 }
 if(!Options.Load().ShowUsed || !Options.Load().Light || !Options.Load().Pinned) throw new Exception("Widget settings");
 foreach(var input in new[]{"93","999","abc",""}) {
    p.PixelSize.Text=input;
    p.CommitSize();
    if(Options.Load().Size!=93 || p.PixelSize.Text!="93") throw new Exception("Size");
 }
 void Move(int from,int to,string expected){
    p.Render(); p.UpdateLayout();
    Point Center(int i)=>new Point((i+.5)*p.Rows.ActualWidth/3,15);
    p.BeginMove(from,Center(from));
    p.PreviewMove(Center(to));
    p.Render();
    p.EndMove(Center(to));
    if(string.Join(",",Options.Load().Order)!=expected) throw new Exception(expected);
 }
 Move(0,2,"Codex,Gemini,Claude");
 Move(2,0,"Claude,Codex,Gemini");
 Move(1,-1,"Claude,Codex,Gemini");
 Move(0,1,"Codex,Claude,Gemini");
 var saved=Options.Load() with {Weekly="#ABCDEF",X=123,Y=456,Vertical=true,PassThrough=true,Size=80};
 t.Apply(saved);
 if((Options.Load().X!=123 || Options.Load().Y!=456 || !Options.Load().Vertical || !Options.Load().PassThrough || Options.Load().Size!=80)) throw new Exception();
 t.Apply(saved with {Hidden=true});
 if(t.Widget.IsVisible) throw new Exception();
 t.Apply(saved with {PassThrough=false});
 if(!t.Widget.IsVisible) throw new Exception();
 if(Options.Load().Order[0]!="Codex" || Options.Load().Weekly!="#ABCDEF") throw new Exception();
 new Options().Save();
 t.Dispose();
 Console.WriteLine("PASS");
 }
}
