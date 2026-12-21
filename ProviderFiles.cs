using System.Security.AccessControl;
using System.Security.Principal;
using System.Text.Json;
using System.Text.RegularExpressions;

static class ProviderFiles
{
    public static readonly string DefaultRoot = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Daemon");

    public static string Folder(string root) =>
        Path.TrimEndingDirectorySeparator(Path.GetFullPath(root)).Equals(DefaultRoot, StringComparison.OrdinalIgnoreCase)
            ? @"C:\temp\ai-usage-data"
            : Path.Combine(root, "ai-usage-data");

    public static bool ValidName(string name) =>
        name.Length is > 0 and <= 128 && name == name.Trim() && !name.EndsWith('.') &&
        name.IndexOfAny(Path.GetInvalidFileNameChars()) < 0 &&
        !Regex.IsMatch(name.Split('.')[0].TrimEnd(), @"\A(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])\z",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    static void EnsureFolder(string path)
    {
        var dir = new DirectoryInfo(path);
        var parent = Directory.CreateDirectory(dir.Parent!.FullName);
        if (parent.Attributes.HasFlag(FileAttributes.ReparsePoint)) throw new IOException("Unexpected parent link");
        using var identity = WindowsIdentity.GetCurrent();
        var user = identity.User!;
        if (!dir.Exists)
        {
            // C:\temp may be shared. Restrict the reports to the service account and administrators.
            var acl = new DirectorySecurity();
            acl.SetSecurityDescriptorSddlForm($"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{user.Value})");
            dir.Create(acl);
            dir.Refresh();
        }
        if (dir.Attributes.HasFlag(FileAttributes.ReparsePoint)) throw new IOException("Unexpected folder link");
        var owner = dir.GetAccessControl().GetOwner(typeof(SecurityIdentifier)) as SecurityIdentifier;
        if (owner != user && owner?.IsWellKnown(WellKnownSidType.BuiltinAdministratorsSid) != true)
            throw new UnauthorizedAccessException();
    }

    public static void Publish(string folder, JsonElement batch)
    {
        EnsureFolder(folder);
        foreach (var record in batch.EnumerateArray())
        {
            var destination = Path.Combine(folder, record.GetProperty("AI").GetString() + ".json");
            var temporary = Path.Combine(folder, $"{Guid.NewGuid():N}.tmp");
            var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            try
            {
                using (stream)
                {
                    JsonSerializer.Serialize(stream, record);
                    stream.Flush(true);
                }
                File.Move(temporary, destination, overwrite: true);
            }
            finally { File.Delete(temporary); }
        }
    }
}
