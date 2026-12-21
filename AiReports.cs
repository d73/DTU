using Microsoft.Data.Sqlite;
using System.Text.Json;

static class AiReports
{
    public const string Command = "set-ai-usage";
    public const string PipeSuffix = "-reports";
    public const string Success = "{\"ok\":true}";
    public static string Error(string code, string error) => JsonSerializer.Serialize(new { ok = false, code, error });
    static readonly string[] Fields = ["time", "AI", "CurrentModel", "CurrentEffort", "5hUsed", "5hResets", "WeeklyUsed", "WeeklyResets"];

    public static string Handle(Journal journal, string[] request)
    {
        if (request is not [Command, string json])
            return Error("invalid_request", "Expected a set-ai-usage command and one JSON array.");

        try
        {
            using var doc = JsonDocument.Parse(json);
            var batch = doc.RootElement;
            if (batch.ValueKind != JsonValueKind.Array || batch.GetArrayLength() == 0)
                return Error("invalid_batch", "Send a nonempty JSON array with one object per queried AI provider.");

            var providers = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            int index = 0;
            foreach (var item in batch.EnumerateArray())
            {
                string Invalid(string field, string reason) => JsonSerializer.Serialize(new {
                    ok = false, code = "invalid_field", index, field,
                    error = $"Provider record {index + 1}: {field} {reason}. No records were saved."
                });
                if (item.ValueKind != JsonValueKind.Object)
                    return Error("invalid_record", $"Provider record {index + 1} must be a JSON object containing all eight fields.");
                var seen = new HashSet<string>();
                foreach (var property in item.EnumerateObject())
                {
                    if (!Fields.Contains(property.Name)) return Invalid(property.Name, "is not a supported field");
                    if (!seen.Add(property.Name)) return Invalid(property.Name, "appears more than once");
                }
                bool measured = false;
                foreach (var field in Fields)
                {
                    if (!item.TryGetProperty(field, out var value)) return Invalid(field, "is required but missing");
                    if (value.ValueKind == JsonValueKind.Null &&
                        field is "CurrentEffort" or "5hUsed" or "5hResets" or "WeeklyUsed" or "WeeklyResets")
                        continue;
                    switch (field)
                    {
                        case "time" or "5hResets" or "WeeklyResets":
                            if (value.ValueKind != JsonValueKind.Number || !value.TryGetInt64(out var seconds)
                                || seconds is < 0 or > 253402300799)
                                return Invalid(field, "must be an integer UTC Unix timestamp in seconds between 1970 and year 9999");
                            break;
                        case "5hUsed" or "WeeklyUsed":
                            if (value.ValueKind != JsonValueKind.Number || !value.TryGetDouble(out var percent)
                                || percent is < 0 or > 100)
                                return Invalid(field, "must be a numeric percentage from 0 through 100");
                            measured = true;
                            break;
                        default:
                            if (value.ValueKind != JsonValueKind.String || string.IsNullOrWhiteSpace(value.GetString()))
                                return Invalid(field, "must be a nonempty string");
                            if (field == "AI" && !ProviderFiles.ValidName(value.GetString()!))
                                return Invalid(field, "must be a safe Windows filename without surrounding spaces");
                            if (field == "AI" && !providers.Add(value.GetString()!))
                                return Invalid(field, "duplicates an earlier provider in this batch");
                            break;
                    }
                }
                if (!measured)
                    return Invalid("5hUsed", "and WeeklyUsed cannot both be null. Supply at least one measured percentage");
                index++;
            }
            journal.AppendReport(json);
            try { ProviderFiles.Publish(journal.ReportFolder, batch); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.Security.SecurityException)
            {
                return Error("export_error", "The report was saved in the journal but JSON export failed. Check the output folder permissions and file locks before retrying.");
            }
            return Success;
        }
        catch (Exception ex) when (ex is JsonException or InvalidOperationException)
        {
            return Error("invalid_json", "The report contains malformed JSON or invalid Unicode. Send a UTF-8 JSON array of provider objects.");
        }
        catch (SqliteException)
        {
            return Error("storage_error", "DLBD could not commit the quota report to journal.db. Check disk space, write permissions and database locks.");
        }
    }
}
