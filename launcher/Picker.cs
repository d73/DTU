using System.Diagnostics;
using System.Runtime.InteropServices;

namespace DTU;

internal sealed class Picker : Form
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int RegisterWindowMessage(string name);
    private readonly int splashMessage = RegisterWindowMessage("TermGrid.Startup.SplashDisplayed.v1");
    private readonly Startup startup;
    private readonly ListView list = new() { View = View.Details, HeaderStyle = ColumnHeaderStyle.None,
        FullRowSelect = true, MultiSelect = false, HideSelection = false, AccessibleName = "Team profiles" };
    private readonly TextBox target = new() { ReadOnly = true, Multiline = true, TabStop = false };
    private readonly CheckBox chat = new() { Text = "Open aiChat as the first workspace", Checked = true };
    private readonly Button launch = new() { Text = "Launch" };
    private readonly TextBox status = new() { ReadOnly = true, Multiline = true, ScrollBars = ScrollBars.Vertical };
    private readonly Button back = new() { Text = "Back" };
    private readonly Button retry = new() { Text = "Retry" };
    private readonly Button log = new() { Text = "View log" };
    private readonly Panel picker = new() { Dock = DockStyle.Fill };
    private readonly Panel feedback = new() { Dock = DockStyle.Fill, Visible = false };
    private readonly TaskCompletionSource displayed = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private bool busy;

    [STAThread]
    private static void Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        var root = Path.GetFullPath(@"..\..\..\..", AppContext.BaseDirectory);
        try
        {
            var startup = new Startup(root);

            if (args is [] or ["--import-profiles"])
            {
                Application.Run(new Picker(startup, workspaceImport: args.Length != 0));
                return;
            }
            if (args is ["--deploy", var name])
            {
                var team = Team.Find(startup.Config).SingleOrDefault(t => t.Name == name)
                    ?? throw new InvalidOperationException("Team profile unavailable. Refresh Team Builder.");
                Application.Run(new Picker(startup, team));
                return;
            }
            Application.Run(new Picker(startup));
        }
        catch (Exception ex) { MessageBox.Show(ex.Message, "DTU startup", MessageBoxButtons.OK, MessageBoxIcon.Error); }
    }

    private readonly bool? workspaceImport;

    public Picker(Startup startup, Team? deploy = null, bool? workspaceImport = null)
    {
        this.startup = startup;
        this.workspaceImport = workspaceImport;
        Text = "Launch DTU";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = false;
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96, 96);
        ClientSize = new Size(620, 388);
        Controls.AddRange([picker, feedback]);

        var builder = new Button { Text = "Team Builder" };
        var cancel = new Button { Text = "Cancel" };
        static void Place(Panel parent, Control control, int x, int y, int width, int height = 32)
        {
            control.SetBounds(x, y, width, height);
            parent.Controls.Add(control);
        }
        Place(picker, new Label { Text = "Select a Team Builder profile" }, 20, 16, 580, 24);
        Place(picker, list, 20, 42, 580, 160);
        list.Columns.Add("", 32);
        list.Columns.Add("Team", 205);
        list.Columns.Add("Configuration", 315);
        Place(picker, target, 20, 212, 580, 54);
        Place(picker, chat, 20, 270, 580);
        Place(picker, new Label { Text = "1–9 or ↑/↓ to select     Enter to launch     Esc to cancel" }, 20, 305, 580, 24);
        Place(picker, builder, 20, 336, 125);
        Place(picker, cancel, 380, 336, 102);
        Place(picker, launch, 494, 336, 106);
        Place(feedback, status, 20, 20, 580, 300);
        Place(feedback, back, 20, 336, 100);
        Place(feedback, log, 380, 336, 102);
        Place(feedback, retry, 494, 336, 106);
        list.SelectedIndexChanged += (_, _) => {
            launch.Enabled = Selected != null;
            if (Selected is Team team) target.Text = team.Path;
        };
        list.ItemActivate += (_, _) => launch.PerformClick();
        launch.Click += async (_, _) => { if (Selected is Team team) await Start(team); };
        builder.Click += async (_, _) => await Start(null);
        retry.Click += async (_, _) => await Start(pending);
        cancel.Click += (_, _) => Close();
        back.Click += (_, _) => { feedback.Hide(); picker.Show(); AcceptButton = launch; list.Focus(); };
        log.Click += (_, _) => Process.Start(new ProcessStartInfo("notepad.exe") { ArgumentList = { startup.Log } });
        FormClosing += (_, e) => e.Cancel = busy;
        launch.Enabled = false;
        AcceptButton = launch;
        if (deploy != null || workspaceImport.HasValue)
        {
            chat.Checked = Environment.GetEnvironmentVariable("DTU_CHAT_FIRST") != "0";
            picker.Hide();
            feedback.Show();
            status.Text = $"Starting {deploy?.Name ?? "DTU"}�";
            foreach (Control control in feedback.Controls) control.Visible = control == status;
            Shown += async (_, _) => await Start(deploy);
            return;
        }
        Shown += (_, _) => {
            var teams = ImportDialog.Offer(startup, this);
            string last = "";
            try { last = File.ReadAllText(startup.History).Trim(); } catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
            foreach (var team in teams)
            {
                var key = list.Items.Count < 9 ? (list.Items.Count + 1).ToString() : "";
                list.Items.Add(new ListViewItem(new[] { key, team.Name, team.Relative }) { Tag = team });
            }
            if (teams.Length == 0)
            {
                launch.Enabled = false;
                target.Text = "No saved teams. Save a team in Team Builder, then reopen DTU.";
                builder.Focus();
            }
            else SelectRow(Math.Max(0, Array.FindIndex(teams, t => t.Relative.Equals(last, StringComparison.OrdinalIgnoreCase))));
        };
    }

    private Team? Selected => list.SelectedItems.Count == 1 ? list.SelectedItems[0].Tag as Team : null;
    private void SelectRow(int index)
    {
        if (index >= list.Items.Count) return;
        list.Focus();
        var item = list.Items[index];
        item.Selected = item.Focused = true;
        item.EnsureVisible();
    }

    protected override bool ProcessCmdKey(ref Message msg, Keys key)
    {
        if (key == Keys.Escape) { if (!busy) Close(); return true; }
        if (picker.Visible && (key is >= Keys.D1 and <= Keys.D9 or >= Keys.NumPad1 and <= Keys.NumPad9))
        {
            SelectRow(key - (key >= Keys.NumPad1 ? Keys.NumPad1 : Keys.D1));
            return true;
        }
        return base.ProcessCmdKey(ref msg, key);
    }

    protected override void WndProc(ref Message m)
    {
        if (busy && splashMessage != 0 && m.Msg == splashMessage && m.WParam == 0 && m.LParam == 0)
            displayed.TrySetResult();
        base.WndProc(ref m);
    }

    private Team? pending;
    private async Task Start(Team? team)
    {
        if (busy) return;
        busy = true;
        pending = team;
        picker.Hide();
        feedback.Show();
        AcceptButton = null;
        foreach (Control control in feedback.Controls) control.Visible = control == status;
        status.Text = $"Starting {team?.Name ?? "Team Builder"}…\r\n";
        try
        {
            Refresh();
            void Report(string text) => status.AppendText(text + Environment.NewLine);
            if (workspaceImport is bool import)
                await startup.OpenWorkspace(import, Report);
            else
                await startup.Launch(team, chat.Checked, Handle, Report);
            if (team != null)
            {
                TryWrite(() => File.WriteAllText(startup.History, team.Relative));
                await Task.WhenAny(displayed.Task, Task.Delay(TimeSpan.FromSeconds(45)));
            }
            busy = false;
            Close();
        }
        catch (Exception ex)
        {
            busy = false;
            status.AppendText(ex.Message);
            foreach (Control control in feedback.Controls) control.Show();
            if (workspaceImport.HasValue || (list.Items.Count == 0 && pending != null)) back.Hide();
            log.Enabled = TryWrite(() => File.AppendAllText(startup.Log, $"{DateTime.Now:u}\r\n{status.Text}\r\n"));
            AcceptButton = retry;
            retry.Focus();
        }
    }

    private bool TryWrite(Action write)
    {
        try { Directory.CreateDirectory(startup.Logs); write(); return true; }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { return false; }
    }
}
