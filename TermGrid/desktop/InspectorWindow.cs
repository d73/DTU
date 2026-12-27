using Microsoft.Web.WebView2.Core;
using System.Text.Json;

namespace TermGrid;

internal sealed partial class WorkspaceHost
{
    internal Form? InspectorWindow => inspectorWindow;
    Form? inspectorWindow;
    CoreWebView2Controller? inspectorController;
    View? pickOwner;
    string inspectorQuery = "";
    bool openingInspector;

    static void NotifyInspector(CoreWebView2 web, string inspector, string query = "", bool over = false) =>
        web.PostWebMessageAsJson(JsonSerializer.Serialize(new { inspector, query, over }));

    void InspectorAction(View owner, JsonElement message)
    {
        var query = message.GetProperty("query").GetString() ?? "";
        switch (message.GetProperty("command").GetString())
        {
            case "dock" when owner == Active:
                inspectorWindow?.Close();
                break;
            case "tear" when inspectorWindow == null && !openingInspector:
                _ = OpenInspector(query, Cursor.Position);
                break;
            case "show" when inspectorController != null:
                inspectorQuery = query;
                NotifyInspector(inspectorController.CoreWebView2, "show", query);
                inspectorWindow?.Activate();
                break;
            case "started" when inspectorController != null:
                pickOwner = owner;
                NotifyInspector(inspectorController.CoreWebView2, "started");
                break;
            case "stop" when inspectorController != null && pickOwner == owner:
                pickOwner = null;
                NotifyInspector(inspectorController.CoreWebView2, "stop");
                break;
        }
    }

    async Task OpenInspector(string query, Point point)
    {
        openingInspector = true;
        var area = Screen.FromPoint(point).WorkingArea;
        var window = new Form {
            Text = "Inspector", Icon = main.Icon, StartPosition = FormStartPosition.Manual,
            Size = new Size(Math.Min(1100, area.Width), Math.Min(850, area.Height))
        };
        window.Location = new Point(Math.Clamp(point.X - 80, area.Left, area.Right - window.Width),
            Math.Clamp(point.Y - 46, area.Top, area.Bottom - window.Height));
        try
        {
            var controller = await environment.CreateCoreWebView2ControllerAsync(window.Handle);
            if (closing) { controller.Close(); window.Dispose(); return; }
            inspectorWindow = window;
            inspectorController = controller;
            inspectorQuery = query;
            var web = controller.CoreWebView2;
            var page = new Uri(new Uri(url), "/static/inspector-window.html").AbsoluteUri;
            web.NavigationStarting += (_, e) => e.Cancel = e.Uri != page;
            web.WebMessageReceived += (_, e) => {
                if (closing || e.Source != page || inspectorWindow != window || Active == null) return;
                using var doc = JsonDocument.Parse(e.WebMessageAsJson);
                var data = doc.RootElement;
                if (data.ValueKind != JsonValueKind.Object || !data.TryGetProperty("command", out var cmd)) return;
                switch (cmd.ToString())
                {
                    case "ready": NotifyInspector(web, "show", inspectorQuery); break;
                    case "pick":
                        if (pickOwner != null && !views.ContainsValue(pickOwner)) pickOwner = null;
                        NotifyInspector((pickOwner ?? Active).Web, "pick");
                        break;
                    case "selection": inspectorQuery = data.GetProperty("query").ToString(); break;
                    case "close": main.BeginInvoke(() => window.Close()); break;
                    case "drag":
                    case "cancel":
                    case "drop":
                        var p = main.PointToClient(Cursor.Position);
                        Active.Web.PostWebMessageAsJson(JsonSerializer.Serialize(new {
                            inspector = "preview", phase = cmd.ToString(), x = p.X, y = p.Y
                        }));
                        break;
                }
            };
            window.FormClosed += (_, _) => {
                inspectorWindow = null;
                inspectorController = null;
                controller.Close();
                if (closing) return;
                if (pickOwner != null && views.ContainsValue(pickOwner)) NotifyInspector(pickOwner.Web, "dock", inspectorQuery);
                pickOwner = null;
                Publish();
                if (Active != null) NotifyInspector(Active.Web, "dock", inspectorQuery);
                if (!hidden) main.Activate();
            };
            window.Resize += (_, _) => controller.Bounds = window.ClientRectangle;
            window.Move += (_, _) => controller.NotifyParentWindowPositionChanged();
            controller.Bounds = window.ClientRectangle;
            web.Navigate(page);
            if (!hidden) window.Show();
            Publish();
        }
        catch (Exception ex)
        {
            window.Dispose();
            inspectorController?.Close();
            inspectorWindow = null;
            inspectorController = null;
            Active?.Web.PostWebMessageAsJson(JsonSerializer.Serialize(new { error = ex.Message }));
        }
        finally { openingInspector = false; }
    }
}
