static class CommandHelp
{
    private static readonly Dictionary<string, string> Commands = new()
    {
        ["help"] = "List commands or read a usage guide.",
        ["inspect"] = "Read recorded job snapshots or transitions offline.",
        ["serve"] = "Run a foreground host for one data root.",
        ["service"] = "Run the DLBD Windows service entry point.",
        ["status"] = "Show catalog state and active runs.",
        ["reload"] = "Validate and reload jobs.json.",
        ["start"] = "Start a job or acquire a reusable run.",
        ["renew"] = "Extend an existing reusable job lease.",
        ["release"] = "Give up one reusable job lease.",
        ["stop"] = "Request shutdown of a specific run.",
        [AiReports.Command] = "Submit a batch of provider quotas as UTF-8 JSON on stdin.",
    };

    public static int Show(List<string> options)
    {
        if (options.Count == 1)
        {
            Console.WriteLine("Usage: daemon [--root DIRECTORY] COMMAND [arguments]");
            foreach (var (command, summary) in Commands)
                Console.WriteLine($"  {command,-15} {summary}");
            Console.WriteLine("Run daemon help COMMAND for examples.");
            return 0;
        }
        if (options.Count != 2 || !Commands.ContainsKey(options[1]))
        {
            Console.Error.WriteLine("Expected daemon help [COMMAND]. Run daemon help for the command list.");
            return 2;
        }
        var path = Path.Combine(AppContext.BaseDirectory, "help", options[1] + ".md");
        try
        {
            Console.Write(File.ReadAllText(path));
            return 0;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine($"Cannot read help file {path}");
            return 1;
        }
    }
}
