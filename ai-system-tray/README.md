# AI Tray

A portable Windows desktop widget that tracks Claude, Codex and Gemini usage.

![Compact widget showing three quota rings](widget-preview.png)

[Build the app](#build-and-check), then run `portable/AITray.exe` from a writable folder on 64-bit Windows. The executable bundles .NET and runs independently of myDash. Keep the providers' signed-in Windows CLIs on PATH. Move settings.json with the executable to keep your preferences. After all providers finish each refresh, AITray replaces usage.json beside the executable with the latest readings. Used and Left are percentages. A failed provider has a null Reading, an Error and the last successful timestamp if available this session. Command records the usage command. RawOutputFile names the adjacent UTF-8 file (usage-Claude.txt, usage-Codex.txt or usage-Gemini.txt) containing the usage response, replaced each refresh. AITray formats JSON with jq -M . from PATH and falls back to .NET indentation if jq is unavailable or fails. Plain text stays unchanged. For Codex, Request is the rate-limit JSON-RPC request and the text file contains its matching response line. Missing output is null. Settings, stderr and separate model or effort calls are excluded. Keep these files private because raw responses may include account details. The bundled runtime may extract native libraries to Windows temporary storage.

* Drag the widget to move it. Double-click for all readings or right-click to hide the widget, refresh or open Settings. Hover over any circle to see model, effort, usage and reset times.
* The single tray icon shows the first provider. Click for details or right-click to show or hide the widget, refresh, open Settings or exit. Click-through disables dragging, hover and clicks on the widget. Use the tray menu to turn it off.
* Settings offers Compact, Standard and Expanded modes. Enter a size from 16 to 256 px and press Enter or leave the field to save. Invalid input restores the last size. Choose horizontal or vertical layout, a dark or transparent background, and optional always-on-top.
* The outer ring shows five-hour quota and the inner ring shows weekly quota. Pick % Used or % Remaining in Settings. Dashes indicate missing readings. As in myDash, a weekly-only Codex response is shown as no five-hour limit.
* In Settings, drag icons horizontally to reorder them or click an icon to choose a PNG, JPEG or BMP. A resized copy is saved in settings.json. Drop outside the list or press Escape to cancel. Ring colors apply to all providers. Reset defaults restores the original position, layout, colors, icons and order.
* Refresh runs automatically after five minutes or just after an earlier reset. On failure, previous readings are marked stale. Times are local. Model and effort describe CLI configuration, which can differ from a specific conversation.

## Data sources

| Provider | Quota | Model and effort |
| --- | --- | --- |
| Claude | `claude --print /usage` | `claude --print /model --output-format json` and .claude/settings.json |
| Codex | `codex app-server` over stdio, `initialize`, `initialized`, `account/rateLimits/read` | `config/read` and `model/list` |
| Gemini | `agy --print /usage --output-format json` (Gemini Models) | .gemini/antigravity-cli/settings.json and `agy --print /effort` |

Each command has a 30-second timeout. CLI formats can change. The logos and quota conventions follow myDash.

## DLBD reporting

After all providers finish, AITray sends each fresh reading separately to C:\Program Files\DLBD\daemon.exe set-ai-usage. Each UTF-8 JSON array contains one provider, model, effort, observation time, both usage percentages and both reset times in Unix seconds. Raw CLI output stays local. Unavailable percentages, reset times and effort are JSON null. Measured zero remains zero. Failed readings and readings without a model or any measured percentage are skipped. A rejected report or unavailable daemon does not prevent other reports or local snapshots.

Run the console probe with --dlbd-only to test against a simulated daemon without writing to the live journal.

## Build and check

Use PowerShell 7 and the .NET 8 SDK on Windows. Run `.\build.ps1` to publish to portable, stop AITray in your Windows session, replace only AITray.exe in C:\Apps\AI-System-Tray and restart it there. A failed publish leaves the running copy alone.

To publish without deploying, run the following command.

```powershell
dotnet publish -c Release -o portable
```

The smoke test uses sample data, exercises ordering and settings persistence in the debug output directory, and saves previews under obj. It overwrites the debug copy's settings.

```powershell
dotnet build -p:StartupObject=Probe -p:OutputType=Exe
& ./bin/Debug/net8.0-windows/win-x64/AITray.exe
```

For a settings check without opening the widget or writing preferences, build the probe as above and run the following command.

```powershell
& ./bin/Debug/net8.0-windows/win-x64/AITray.exe --settings-only
```
