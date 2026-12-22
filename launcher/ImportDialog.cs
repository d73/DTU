namespace DTU;

internal static class TeamImport
{
    internal static string Destination(Startup startup, string name)
    {
        var hash = System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(name));
        return Path.Combine(Team.Profiles(startup.Config), $"{name} [team-{Convert.ToHexString(hash)[..20].ToLowerInvariant()}]");
    }

    public static Team[] Missing(Startup startup, Team[] local)
    {
        var names = local.Select(t => t.Name).ToHashSet(StringComparer.OrdinalIgnoreCase);
        var source = Path.GetFullPath(@"..\..\TermGrid\config", startup.Grid);
        return Team.Find(source, importSource: true).Where(team => names.Add(team.Name) &&
            !Path.Exists(Destination(startup, team.Name))).ToArray();
    }

    public static void Copy(Startup startup, Team team)
    {
        var source = new DirectoryInfo(Path.GetDirectoryName(team.Path)!);
        var teams = Team.Profiles(startup.Config);
        var destination = Destination(startup, team.Name);
        if (Path.Exists(destination)) throw new IOException("A folder or file with this name already exists.");
        Directory.CreateDirectory(teams);
        if (File.GetAttributes(teams).HasFlag(FileAttributes.ReparsePoint))
            throw new IOException("The DTU teams folder is a link.");

        // Publish only complete profiles. Directory.Move also rejects a concurrent import.
        var staging = Path.Combine(startup.Config, $".import-{Guid.NewGuid():N}");
        try
        {
            var grid = Path.Combine(staging, "TermGrid");
            CopyFolder(source, grid);
            if (!File.Exists(Path.Combine(grid, "start.jsonc")) ||
                !File.Exists(Path.Combine(grid, "config.jsonc")))
                throw new IOException("The profile is incomplete.");
            Directory.Move(staging, destination);
        }
        finally
        {
            if (Directory.Exists(staging)) Directory.Delete(staging, recursive: true);
        }
    }

    private static void CopyFolder(DirectoryInfo source, string destination)
    {
        if (source.Attributes.HasFlag(FileAttributes.ReparsePoint))
            throw new IOException($"Cannot import linked folder {source.Name}.");
        Directory.CreateDirectory(destination);
        foreach (var item in source.EnumerateFileSystemInfos())
        {
            var path = Path.Combine(destination, item.Name);
            if (item is DirectoryInfo directory) CopyFolder(directory, path);
            else if (item.Attributes.HasFlag(FileAttributes.ReparsePoint))
                throw new IOException($"Cannot import linked file {item.Name}.");
            else File.Copy(item.FullName, path);
        }
    }
}

internal sealed class ImportDialog : Form
{
    private readonly CheckedListBox choices = new() {
        CheckOnClick = true, HorizontalScrollbar = true, IntegralHeight = false,
        AccessibleName = "Standalone profiles missing from DTU", DisplayMember = nameof(Team.Name)
    };
    internal Team[] Selected => choices.CheckedItems.Cast<Team>().ToArray();

    public ImportDialog(Team[] missing)
    {
        Text = "Copy profiles to DTU";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = ShowInTaskbar = false;
        StartPosition = FormStartPosition.CenterParent;
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96, 96);
        ClientSize = new Size(480, 350);
        var heading = new Label { Text = "These standalone TermGrid profiles are missing from DTU." };
        heading.SetBounds(20, 18, 440, 24);
        choices.SetBounds(20, 48, 440, 194);
        foreach (var team in missing) choices.Items.Add(team, false);
        var note = new Label { Text = "Choose profiles to copy. Originals stay in TermGrid.\r\nYou can skip this step and choose again next time." };
        note.SetBounds(20, 252, 440, 42);
        var skip = new Button { Text = "Skip", DialogResult = DialogResult.Cancel };
        skip.SetBounds(206, 300, 96, 32);
        var copy = new Button { Text = "Copy selected", Enabled = false, DialogResult = DialogResult.OK };
        copy.SetBounds(312, 300, 148, 32);
        choices.ItemCheck += (_, e) => {
            var count = choices.CheckedItems.Count + (e.NewValue == CheckState.Checked ? 1 : -1);
            copy.Enabled = count > 0;
            copy.Text = count == 0 ? "Copy selected" : $"Copy selected ({count})";
        };
        Controls.AddRange([choices, heading, note, skip, copy]);
        CancelButton = skip;
    }

    public static Team[] Offer(Startup startup, Form owner)
    {
        var local = Team.Find(startup.Config);
        try
        {
            var missing = TeamImport.Missing(startup, local);
            if (missing.Length == 0) return local;
            using var dialog = new ImportDialog(missing);
            if (dialog.ShowDialog(owner) != DialogResult.OK) return local;
            var failures = new List<string>();
            var copied = new List<string>();
            foreach (var team in dialog.Selected)
            {
                try { TeamImport.Copy(startup, team); copied.Add(team.Name); }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    failures.Add($"{team.Name} — {ex.Message}");
                }
            }
            if (copied.Count > 0)
            {
                try { startup.ImportProfiles(copied.ToArray()).GetAwaiter().GetResult(); }
                catch (Exception ex)
                {
                    MessageBox.Show(owner, ex.Message, "Profiles copied but settings import failed",
                        MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            }
            if (failures.Count > 0)
                MessageBox.Show(owner, string.Join(Environment.NewLine, failures), "Profiles not copied",
                    MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return Team.Find(startup.Config);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            MessageBox.Show(owner, ex.Message, "Cannot check standalone profiles",
                MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return local;
        }
    }
}
