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

## Working in DTU

Keep the directories side by side. Commit coordinated edits together from the repository root.
Pushing DTU does not update any upstream. Synchronization is manual.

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
