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

Double-click **DTU.vbs** to build the .NET 8 launcher and run the bundled TermGrid and aiChat. Close any standalone aiChat server first so port 8338 is available for the bundled server.

On first launch, if DTU has no team registry, the launcher reads the sibling TermGrid registry, regenerates the profiles against the bundled templates, and imports per-team rules.txt files when present. External project paths are preserved. Source profiles are never modified. An existing DTU registry is never replaced. Conflicting profile files stop the import. Resolve the reported conflict and run DTU.vbs again. The launcher does not copy running sessions, agent scratch folders or chat history.

Profile imports include saved TermGrid preferences and the active workspace and maximized panes for matching layout revisions. DTU also checks previously imported teams once for missing settings. Existing DTU layout sessions take precedence.

The first settings import merges the Team Builder model catalog, copies missing CSS themes for both apps and imports shared aiChat preferences such as fonts, colors, sounds and toolbar order. Standalone values take precedence for those shared preferences. DTU backs up an existing aiChat settings file as `aiChat/config/settings.json.pre-dtu-import` before changing it. Later launches preserve DTU edits. Channels, work folders, credentials and browser storage stay local. You may need to select a custom theme again in the new browser profile.

For the old standalone installation, explicitly run launcher/bin/Release/net8.0-windows/DTU.exe --standalone.

Running the EXE without arguments uses the bundled DTU installation. In this mode, use **Team Builder** to save a team if the list is empty. Reopen DTU after saving. The picker lists folders under `TermGrid\config\teams` containing both `start.jsonc` and `config.jsonc`. It checks the sibling `..\TermGrid\config\teams` folder next and offers to copy missing profiles. All boxes start unchecked. Choose **Copy selected** to copy complete team folders into DTU or **Skip** to continue. Existing DTU folders are never overwritten. Standalone originals stay untouched. Only DTU profiles appear in the launch list. Select with 1–9 or the arrow keys, then press Enter or double-click. Escape cancels before launch.

The picker checks aiChat on port 8338, starts the aiChat beside the selected TermGrid installation if needed, and waits for readiness before starting TermGrid. Unchecking **Open aiChat as the first workspace** changes workspace order only. Install Python 3.12+ and follow each component's setup instructions. Startup failures offer Back, Retry and a log in `TermGrid\logs\picker.log`.

From the repository root, run `dotnet run --project launcher/tests/Checks.csproj -- python.exe` to check the picker with disposable profiles and a hidden window.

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
