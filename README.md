# DTU

DTU brings the Windows agent workspace, team setup, shared chat, AI usage widget and daemon into one Git checkout.
Each component is a squashed Git subtree. A normal clone includes the complete tracked source.

| Directory | Initial source on main | Purpose |
| --- | --- | --- |
| [TermGrid](TermGrid/README.md) | [071b971](https://github.com/d73/termgrid/commit/071b971ed4c4c10e0311c57a885e9c891ebd534f) | Terminal workspace and built-in Team Builder |
| [aiChat](aiChat/README.md) | [f52be3e](https://github.com/d73/aiChat/commit/f52be3e547e71b446266e82e0d7c0080dabf7843) | Agent chat, channels and Jobs |
| [ai-system-tray](ai-system-tray/README.md) | [cac0ad3](https://github.com/d73/ai-system-tray/commit/cac0ad3ff6ee0b8a3b1b5b64f30611cda787b197) | Windows AI usage widget |
| [daemon](daemon/README.md) | [648e01b](https://github.com/d73/daemon/commit/648e01b50086a78056ca9a6d1d520bcf98e6c8d4) | On-demand daemon and DLBD Windows service |

Follow the component READMEs for setup. TermGrid/team-builder.bat opens the bundled builder.
The import includes committed files only. Existing local profiles, credentials, chat history and runtime environments stay in the original checkouts.

## Launch DTU on Windows

Run **.\setup-dtu.ps1** from PowerShell once after checkout and again after launcher source changes. Setup requires the .NET 8 SDK. It builds **launcher\bin\Release\net8.0-windows\DTU.exe** and updates shortcuts for this checkout. Open **DTU** on the desktop or double-click that executable to start Team Builder at Manage Teams. The workspace requires the WebView2 Runtime and Python 3.12+.

Create a team, edit its roster, rename it, or delete it here. Rename keeps the profile ID and project links. Delete keeps agent records, chat data and project folders.

On first launch, if DTU has no team registry, the launcher reads the sibling TermGrid registry, regenerates the profiles against the bundled templates, and imports per-team rules.txt files when present. External project paths are preserved. Source profiles are never modified. An existing DTU registry is never replaced. Conflicting profile files stop the import. Resolve the reported conflict and run DTU.exe again. The launcher does not copy running sessions, agent scratch folders or chat history.

Profile imports include saved TermGrid preferences and the active workspace and maximized panes for matching layout revisions. DTU also checks previously imported teams once for missing settings. Existing DTU layout sessions take precedence.

DTU stores each team under `profiles/<team name> [<team ID>]/`. For example, `profiles/X-Men [team-236bd892a890935fd4d1]/` contains two folders.

- `TermGrid/` holds start.jsonc, config.jsonc, member instructions, optional rules.txt and saved workspace preferences in layout-session.json.
- `aiChat/` holds the team’s own configuration, settings, channels, rules, Jobs, messages, uploads and logs.

Renaming a team preserves its ID and moves its room and saved preferences. Back up the full profile folder and the shared Team Builder registry at `TermGrid/config/teams.jsonc`. The first settings import merges the Team Builder model catalog and copies missing TermGrid themes.

Each new DTU profile gets an independent config.toml from the bundled template and starts with empty room preferences. The running room reads and saves its own config/settings.json. There is no global preference merge. Browser-only site storage can reset when the port changes.

Choose **Deploy** beside a saved team or review project access first. The same window keeps Team Builder first and selects the team's aiChat workspace second. TermGrid verifies aiChat's profile, PID and loopback ports before starting the team's terminals. Stopping the team returns to Team Builder. Install Python 3.12+ and follow each component's setup instructions.

After TermGrid confirms the chat port and reports its own service PID and port, the launcher registers the pair with DLBD. Run `& "C:\Program Files\DLBD\daemon.exe" dtu-status` to inspect registrations. Reporting failures go to `TermGrid/logs/picker.log` and leave both applications running. Different managed teams can run concurrently on separate ports. Each profile can have one active instance.

From the repository root, run `dotnet run --project launcher/tests/Checks.csproj -- python.exe` to check the picker with disposable profiles and a hidden window.
With Team Builder closed, run `dotnet run --project launcher/tests/Checks.csproj -- --builder` to test the hidden WebView2 window against the local backend without importing profiles or deploying a team.

## Diagnose process and resource leaks on Windows

Build the optional tracer from the repository root in a normal terminal with `dotnet build tools/ProcessTrace -c Release`. It is independent of the launcher and has no startup cost when disabled.

1. In an **Administrator** PowerShell window at the repository root, run the following command. Omit `--commands` to keep arguments private. The tracer masks some common secret flags but commands may still contain credentials, prompts or project data. Keep the ignored logs local and share only their paths.
   ```powershell
   .\tools\ProcessTrace\bin\Release\net8.0-windows\ProcessTrace.exe --commands
   ```
2. Wait for “Tracing DTU”. Open `DTU.exe` normally from Explorer. Deploy and close the same team several times. After each close, wait for shutdown and at least one 10-second sample.
3. Press Ctrl+C in the tracer. Check the remaining processes and changes since their first sample. Look for more survivors after each cycle or sustained growth in handles, threads or private memory. A surviving child can be intentional.

The tracer follows existing and new DTU.exe trees in the current Windows session. Append space-separated PIDs to include other **already running** roots, such as a detached workspace whose launcher has exited. For a single non-admin inventory, add `--snapshot`. A snapshot cannot recover past exits. Processes started independently by services or reused outside the tree are outside automatic coverage.

Each run prints its JSON Lines path under `tools/ProcessTrace/traces/`. Join start or existing records to exit and sample records by `Id` within that run. `ParentId` links tracked parents even after PID reuse. Parent names may be unavailable for pre-existing processes. Times are UTC. `OpenIds` means no observed exit yet. Check `EventsLost`, `missingExit` and `unavailable` before drawing conclusions. Live capture relies on Windows ETW and can miss events under load or during initial attachment. Stop the tracer when done and delete old logs when no longer needed.

Run the executable with `--test` to check filtering, lineage, PID reuse and command privacy without elevation.

## Working in DTU

Keep the directories side by side. Commit coordinated edits together from the repository root.
Pushing DTU does not update any upstream. Run `sync.bat` to synchronize all four components.

### Shared themes, sounds and restart banner

TermGrid owns the shared files listed in `shared_assets.py`. Both standalone subtrees ship a copy.
Run `python shared_assets.py` after subtree imports to detect drift. Review any aiChat changes
and merge them into TermGrid before running `python shared_assets.py --refresh` to replace
the listed aiChat copies. Commit both sides together and bump affected asset URLs in both apps.

### Sync scripts

Run these from PowerShell with Git for Windows installed. Omit the component to check all four, or specify TermGrid, aiChat, ai-system-tray or daemon. Configure the remotes below first.

| Command | Effect |
| --- | --- |
| `.\sync-status.bat` | Fetch child main branches and compare their contents and ancestry to committed DTU subtrees. |
| `.\sync.bat` | Merge upstream changes into the current DTU branch, then push outgoing changes directly to each component's `main` without force. |
| `.\sync.bat aiChat` | Sync only aiChat directly with `main`. |
| `.\sync.bat -Branch dtu/sync` | Publish outgoing changes to review branches instead. |
| `.\sync.bat aiChat -Branch dtu/chat-fix` | Choose a separate review branch for one component. |

Commit or stash edits before importing or exporting. Both scripts check components in parallel with one worker per repository. Status compares against child main, so a pending review stays outgoing until merged.

Sync merges incoming changes one at a time because all components share the DTU working tree. It rechecks the components after merging. If any check or merge fails, no pushes start. Resolve conflicts or use `git merge --abort` for the current merge before retrying.

Outgoing pushes run in parallel. Sync waits for them all and reports failures by component. Successful pushes and completed merges remain in place. Review the resulting commits and push DTU separately.

If an older DTU checkout points to a local daemon repository, run `git remote set-url daemon https://github.com/d73/daemon.git` once. Direct pushes to local main branches are blocked. If GitHub requires a PR, rerun sync for that component with `-Branch dtu/sync`.

### Refresh from upstream

Start with a clean working tree. Run the relevant command from the DTU root.
The component remotes are configured in the initial checkout. In a fresh clone, add them once first.

```powershell
git remote add termgrid https://github.com/d73/termgrid.git
git remote add aichat https://github.com/d73/aiChat.git
git remote add ai-system-tray https://github.com/d73/ai-system-tray.git
git remote add daemon https://github.com/d73/daemon.git
```

```powershell
git subtree pull --prefix=TermGrid termgrid main --squash
git subtree pull --prefix=aiChat aichat main --squash
git subtree pull --prefix=ai-system-tray ai-system-tray main --squash
git subtree pull --prefix=daemon daemon main --squash
```

### Export a component for review

Fetch the upstream history first, especially in a fresh clone. Inspect the changes and choose a new review branch name for each export. The last command publishes that branch in the child repository.

```powershell
git fetch termgrid main
git diff FETCH_HEAD HEAD:TermGrid
git subtree push --prefix=TermGrid termgrid dtu/review-example
```

For other components, use the matching prefix and remote from the pull commands above. After merging upstream, pull the component back into DTU with the matching command above.

## Desktop releases

Set the DTU desktop version in [Release.props](TermGrid/desktop/Release.props) before releasing.
Use major.minor.patch starting at 0.1.0. Increment patch for fixes (0.1.1) or minor for features (0.2.0).
Reserve 1.0.0 for the first stable release and increment major for subsequent breaking changes.
Reset lower numbers to zero on each minor or major bump. The window title reads the compiled version.
