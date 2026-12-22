# Windows on-demand daemon

Initial implementation for Job #412. Targets Windows x64 and requires the .NET 8 SDK to build. Build with `dotnet build`. Run the isolated integration test from PowerShell 7 with `./Test-Recovery.ps1 -Scratch <existing-scratch-folder>`. It creates a unique subdirectory and runs hidden fixture processes. It installs nothing.

## DLBD Windows service

DLBD runs background processes in Session 0. It cannot display a tray icon or window on your desktop. Use the same account for the CLI and service. The default catalog is `%LOCALAPPDATA%\Daemon\jobs.json` under that account. An absent catalog reports as missing until configured and reloaded.

### Updating an installed service

On Windows, `dotnet build daemon.csproj -c Release` deploys the Windows x64 Release files without debug symbols or other platform binaries to `C:\Program Files\DLBD` and restarts DLBD. Run under the service account and approve elevation. Run `"C:\Program Files\DLBD\daemon.exe" set-ai-usage` to report provider quotas. The account, startup mode and per-user journal stay in place. Updates keep the previous build under `C:\Program Files\DLBD-stage-<guid>-previous`. Failed startup or verification triggers rollback.

Use `-p:DeployDLBD=false` for a build without deployment. Debug and service test builds skip deployment.

### First installation

1. Build from a clean, trusted checkout with `dotnet build -c Release -p:DeployDLBD=false`. The target machine needs the x64 .NET 8 runtime. Stop any manual host using the same root first.
2. From elevated 64-bit PowerShell 7 run `./Install-DLBD.ps1 -WhatIf` to preview, then `./Install-DLBD.ps1` to copy the Release output into C:\Program Files\DLBD and register the service disabled. Existing installations are never overwritten.
3. In services.msc open DLBD properties. On Log On select This account, enter the intended Windows account and password, and apply. Keep credentials in Windows Services only. Ensure the account has Log on as a service. Update the service credentials if the password changes.
4. On General choose Automatic and apply. Run `net start DLBD` and `sc.exe query DLBD` in an elevated terminal. From the service account run `& "C:\Program Files\DLBD\daemon.exe" status` in PowerShell. Verify startup after reboot separately.
5. Use `net stop DLBD` for an orderly stop. The host stops accepting work and closes its journal. It leaves running children available for verification on restart. A reboot can end children and require reconciliation. To unregister a stopped service use `sc.exe delete DLBD`. Binaries and per-user state remain on disk.

The service can run programs with the full rights of the selected account, including elevated rights for an administrator. Prefer a standard account. Protect the catalog, journal, executables and their parent directories accordingly. Never point an elevated service at an untrusted writable catalog.

### Service tests

Run `dotnet run --project tests` from the checkout. It exercises the service host in-process with an isolated root and pipe, without registering a service. Live Windows service control, boot, account logon and cross-session CLI access require a separate deployment test.

## Local interface

The build output is in `bin/Debug/net8.0-windows/win-x64`. The default root is %LOCALAPPDATA%\Daemon. Prefix commands with `--root <absolute-local-path>` to select a separate private root. Keep the root writable only by the intended user. Treat the catalog as executable code. Keep secrets out of arguments, IDs and the catalog.

- `daemon help` lists commands. Use `daemon help inspect` or read [the Markdown guides](help/) offline.
- `daemon serve` runs one host per root. A locked file excludes duplicate hosts.
- `daemon status` reports active runs. `daemon reload` validates jobs.json and retains the previous catalog on failure.
- `daemon start JOB REQUEST` returns ok, run ID and PID. For reusable jobs the unique request ID is also the lease ID.
- `daemon renew JOB NEW_REQUEST LEASE` and `daemon release JOB NEW_REQUEST LEASE` operate on one lease.
- `daemon stop JOB NEW_REQUEST RUN_ID` requests a stop of the specified run. Acknowledgment means stopping has started. Check history for exit.
- `daemon-inspect` prints recorded snapshots. `daemon-inspect --history JOB` prints transitions. Both support redirection and work offline. A recorded PID may be stale.

Use fresh GUIDs for operations. Retry the same accepted request with its original ID to retrieve its prior response. A replay does not verify liveness or extend a lease. Job and request IDs accept 1–80 letters, digits, dots, underscores or hyphens.

## Catalog

An empty JSON object enables no jobs. Each property maps a job ID to an object with Exe (absolute executable path) and Args (array of strings). Optional fields are Directory, Reusable (false), LeaseSeconds (60), GraceSeconds (30), IdleSeconds (60), StopSeconds (5), AllowForce (false) and Output (a completion receipt name). Timeouts accept 1–86400 seconds. Use a distinct output name per job. Receipts are flushed and replaced under shared/<name>.json. They contain run ID, job, generation and exit code. The host does not capture workload output.

## Current boundaries

- Manual and Windows service modes are available. No production jobs, desktop helper or scheduled triggers ship here. Direct executables only. Readiness means verified creation and resume. The stop path requests window close, then optionally terminates the verified direct child. Console jobs need an appropriate exit policy.
- Running children survive host exit. Recovery checks job membership, process creation time, executable and Windows user. Interrupted launch or stop, missing identity or unverified descendants can block a job indefinitely. Investigate before intervening. No automated reconciliation or journal pruning is implemented. Do not delete the journal to retry.
- Shared output currently covers completion receipts only. The latest pending or failed receipt per destination is retried on host startup. General producer data, deleted destination recovery and fault testing of publication remain open.
- The integration test exercises crash recovery after a successful launch. It does not establish crash safety at every instruction during suspended creation or stop, or test live integrations. See DAEMON-SPEC.md for the broader acceptance targets.

## Reporting AI quota

Use matching CLI and host builds. Reporting uses a separate local named pipe owned by the Windows account running DLBD. Desktop apps under that account can submit reports without elevation. The reporting pipe rejects process-control commands. If Windows denies the reporting connection, the CLI tries the existing control pipe with the same owner check before sending any data. It never retries a submitted report. The original control pipe retains its existing permissions and may require elevation. Both pipes use the same serialized journal writer.

Run `daemon.exe set-ai-usage` under the host account after querying quotas. Supply a UTF-8 JSON array on standard input and close stdin. Use `daemon.exe --root <directory> set-ai-usage` for a custom host root. PowerShell 7 example:

```powershell
'[{"time":1700000000,"AI":"example","CurrentModel":"demo","CurrentEffort":"high","5hUsed":24.5,"5hResets":1700010000,"WeeklyUsed":70,"WeeklyResets":1700400000}]' | .\daemon.exe set-ai-usage
```

Send exactly these eight fields once per provider. Names are case-sensitive. Provider and model must be nonblank strings. Send a nonblank effort string when known. Use explicit JSON `null` for unavailable `CurrentEffort`, `5hUsed`, `5hResets`, `WeeklyUsed` or `WeeklyResets`. At least one percentage must be measured. Preserve measured zeroes and send reset times independently when known. Provider names must be unique within the batch ignoring case and surrounding whitespace. Times are integer UTC Unix seconds from 1970 through year 9999. Measured percentages accept numbers from 0 to 100 inclusive. The encoded pipe request (including JSON escaping) must fit in 64 KiB.

DLBD validates the entire batch before appending one row to `journal.db` in `ai_usage(seq, batch)`. The host serializes writes. Read one JSON line from stdout. Exit 0 with `{"ok":true}` confirms commit. Exit 1 returns a code and human-readable error, for example:

```json
{"ok":false,"code":"invalid_field","index":0,"field":"5hUsed","error":"Provider record 1: 5hUsed must be a numeric percentage from 0 through 100. No records were saved."}
```

Field errors include a zero-based index. Storage failures use `storage_error`. If the host is unavailable or the reply is lost, the commit status may be unknown. Retrying can append a duplicate.

### Per-provider snapshots

After committing a valid batch, DLBD writes one UTF-8 JSON object per provider in `C:\temp\ai-usage-data`. For example, a record with `"AI":"Codex"` replaces `Codex.json`. Each file contains the most recently accepted object for that provider, including null fields. Providers omitted from the batch keep their existing files. SQLite retains the full history. A custom `--root` keeps the folder under that root for isolation.

Provider names must be safe Windows file stems of at most 128 characters. DLBD rejects paths, reserved device names, surrounding spaces and trailing periods before saving the batch. Each replacement is atomic within its own file. A failure after journal commit returns `export_error`. Some files in a multi-provider batch may already have been replaced. Resubmitting also adds another journal entry.


### DTU registrations

The launcher submits `daemon.exe set-dtu "Team name" <chat-pid> <chat-port> <grid-pid> <grid-port>` on the reporting pipe after verifying both endpoints. Use `daemon.exe dtu-status` to read the JSON array. DLBD records the reported ports and checks both process start times to detect exited or replaced processes. It does not take control of either process. A later report replaces the registration for the same team or process. Entries are kept in memory, pruned on report or query, and cleared by a service restart.
