# DTU

DTU brings the Windows agent workspace, team setup, shared chat, AI usage widget and daemon into one Git checkout.
Each component is a squashed Git subtree. A normal clone includes the complete tracked source.

| Directory | Initial source on main | Purpose |
| --- | --- | --- |
| [TermGrid](TermGrid/README.md) | [071b971](https://github.com/d73/termgrid/commit/071b971ed4c4c10e0311c57a885e9c891ebd534f) | Terminal workspace and built-in Team Builder |
| [aiChat](aiChat/README.md) | [f52be3e](https://github.com/d73/aiChat/commit/f52be3e547e71b446266e82e0d7c0080dabf7843) | Agent chat, channels and Jobs |
| [ai-system-tray](ai-system-tray/README.md) | [cac0ad3](https://github.com/d73/ai-system-tray/commit/cac0ad3ff6ee0b8a3b1b5b64f30611cda787b197) | Windows AI usage widget |
| [daemon](daemon/README.md) | `648e01b50086a78056ca9a6d1d520bcf98e6c8d4` (local repository) | On-demand daemon and DLBD Windows service |

Follow the component READMEs for setup. TermGrid/team-builder.bat opens the bundled builder.
The import includes committed files only. Existing local profiles, credentials, chat history and runtime environments stay in the original checkouts.

## Launch DTU on Windows

Double-click **DTU.vbs** to build the .NET 8 launcher and run the bundled TermGrid and aiChat. Close any standalone aiChat server first so port 8338 is available for the bundled server.

On first launch, if DTU has no team registry, the launcher reads the sibling TermGrid registry, regenerates the profiles against the bundled templates, and imports per-team rules.txt files when present. External project paths are preserved. Source profiles are never modified. An existing DTU registry is never replaced. Conflicting profile files stop the import. Resolve the reported conflict and run DTU.vbs again. The launcher does not copy running sessions, agent scratch folders or chat history.

For the old standalone installation, explicitly run launcher/bin/Release/net8.0-windows/DTU.exe --standalone.

Running the EXE without arguments uses the bundled DTU installation. In this mode, use **Team Builder** to save a team if the list is empty. Reopen DTU after saving. The picker lists folders under `TermGrid\config\teams` containing both `start.jsonc` and `config.jsonc`. It checks the sibling `..\TermGrid\config\teams` folder next and offers to copy missing profiles. All boxes start unchecked. Choose **Copy selected** to copy complete team folders into DTU or **Skip** to continue. Existing DTU folders are never overwritten. Standalone originals stay untouched. Only DTU profiles appear in the launch list. Select with 1–9 or the arrow keys, then press Enter or double-click. Escape cancels before launch.

The picker checks aiChat on port 8338, starts the aiChat beside the selected TermGrid installation if needed, and waits for readiness before starting TermGrid. Unchecking **Open aiChat as the first workspace** changes workspace order only. Install Python 3.12+ and follow each component's setup instructions. Startup failures offer Back, Retry and a log in `TermGrid\logs\picker.log`.

From the repository root, run `dotnet run --project launcher/tests/Checks.csproj -- python.exe` to check the picker with disposable profiles and a hidden window.

## Working in DTU

Keep the directories side by side. Commit coordinated edits together from the repository root.
Pushing DTU does not update any upstream. Run `sync.bat` to synchronize all four components.

### Sync scripts

Run these from PowerShell with Git for Windows installed. Omit the component to check all four, or specify TermGrid, aiChat, ai-system-tray or daemon. Configure the remotes below first.

| Command | Effect |
| --- | --- |
| `.\sync-status.bat` | Fetch child main branches and compare their contents and ancestry to committed DTU subtrees. |
| `.\sync.bat` | Merge incoming and diverged child snapshots into the current DTU branch, then publish outgoing changes to each child’s `dtu/sync` review branch. |
| `.\sync.bat aiChat -Branch dtu/chat-fix` | Choose a separate review branch for one component. |
| `.\sync.bat TermGrid -Branch main` | Push directly to the network remote's main branch if permitted. |

Commit or stash edits before importing or exporting. Status compares against child main, so a pending review stays outgoing until merged. All imports must succeed before publishing begins. Clean merges are exported automatically. Review the resulting commits and push DTU separately. A failed sync stops at the first error and earlier successful operations remain in place. Resolve any merge conflicts or use `git merge --abort` for the current merge before retrying.

The scripts use the configured component remotes. When moving daemon to GitHub, use `git remote set-url daemon <GitHub-URL>` in DTU after publishing the existing daemon history on main. Direct pushes to local main branches are blocked.

### Refresh from upstream

Start with a clean working tree. Run the relevant command from the DTU root.
The component remotes are configured in the initial checkout. In a fresh clone, add them once first. The daemon source is local. Adjust its path if the checkout is elsewhere.

```powershell
git remote add termgrid https://github.com/d73/termgrid.git
git remote add aichat https://github.com/d73/aiChat.git
git remote add ai-system-tray https://github.com/d73/ai-system-tray.git
git remote add daemon (Resolve-Path ../daemon).Path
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
