# Windows daemon v1 — on-demand process manager

**Design #410 · Initial implementation #412 · 21 December 2026**

The DLBD Windows service starts automatically at boot once configured and waits for work. When a request arrives, the daemon looks up the configured job, starts a process if needed, tracks it and returns its status. It can reuse a running process, publish results to shared storage and terminate the process when its work is finished. With no jobs configured, only the daemon runs.

This follows the process-management model Derek described using ClearCase’s `albd_server` as the reference. The design is local to the configured Windows service account. No ClearCase installation or protocol compatibility is required.

## 1. What runs and when

| Event | Daemon behavior |
| --- | --- |
| Windows boot or manual service start | Start one background instance, recover prior state, load configuration and wait. |
| First request for a job | Validate the request, reserve a run, launch the configured executable and record its process identity. |
| Another request while it runs | Return the existing run for a reusable job or report busy for exclusive work. |
| A result is ready | Publish it only if the job declares a shared output. Update run status separately. |
| One-shot process exits | Record exit time, exit code and publication outcome. Release process resources. |
| A reusable process becomes idle | Stop it after its configured idle interval, if any. |
| An authorized stop arrives | Verify ownership, request a graceful stop and confirm exit. Force termination requires explicit job policy. |
| No work remains | Keep the daemon available. No workload process needs to stay resident. |

### Example lifecycle

Two clients request the same reusable capability. The daemon reserves run R1 for the first request. The second sees R1 starting and waits for its status. When the child is ready, both clients see the same run and PID. Each holds a time-limited lease while using it. After the final lease expires, the idle timer begins. A new request before that deadline cancels the timer. Otherwise the daemon stops R1 and records its exit. The next request creates R2, even if Windows happens to reuse the old PID.

A one-shot job needs no leases. It runs to completion, optionally publishes a result and exits. A client closing its window does not cancel that work.

## 2. Boundary between the daemon and configuration

**The daemon owns** request validation, process creation and termination, concurrency, leases, process tracking, recovery, status and generic shared-data publication.

**The configuration owns** the available jobs and their commands. A job definition will supply a stable ID, trusted executable, arguments, working directory, activation rules, process lifetime, readiness and stop behavior, timeouts and optional output destination. A job may declare a scheduled trigger if needed. No schedule is built into the daemon.

**The workload owns** its business logic and the meaning of its output. For example, AI quota collection could later be configured as an optional job or plugin. That workload would understand providers and quota data. The daemon would only manage the process and publish its result. Disabling it leaves every unrelated job available.

### Configuration decisions deferred

The exact commands, job list, file name, syntax, storage formats, schedules and client integrations will be defined later. The host uses C#/.NET 8, Windows Job Objects, a current-user named pipe and local SQLite. The initial JSON catalog is a testable configuration format. No production jobs are bundled. Changes to the job catalog must not require a daemon rebuild.

- An empty catalog is valid. Missing or invalid startup configuration leaves status available with a diagnostic and launches nothing.
- Load a complete validated revision at a time. Reject duplicate IDs and invalid policies. On failed reload, report the error and keep the previous valid revision. Pin active runs to the revision that started them.
- Removing a job prevents new starts. Keep tracking existing runs until they finish or an authorized stop completes. Editing a command must never silently restart a process.

## 3. Requests and process tracking

Accept requests through a local endpoint restricted to the service account. Clients identify work by configured job ID and receive a run ID. They may inspect status, request work, renew or release a lease, or request an allowed stop. These are capabilities, not a finalized command syntax. Callers cannot submit arbitrary executable paths, shell strings, output paths or PIDs to terminate.

Keep a live process table backed by a durable local journal. The journal is independent of optional shared output storage.

| Record | Purpose |
| --- | --- |
| Job ID and configuration revision | Identify the policy governing the run. |
| Request ID and run ID | Distinguish a retried request from a new invocation. |
| PID, Windows creation time, executable identity and user | Distinguish the original child from an unrelated process using the same PID. |
| Live process handle and owned process group | Observe exit and target only verified children. Reopen and verify handles after recovery. |
| State, timestamps, leases and deadlines | Explain whether work is starting, running, stopping, finished, failed or uncertain. |
| Exit code, result reference and publication state | Distinguish execution success from storage success. |

A live handle stays in memory. Persist identity evidence, never a numeric handle for later reuse. If a launcher exits after spawning a child, track the actual managed child through verified process-group membership or a trusted handoff. A launcher PID alone cannot establish ownership of another process.

### Inspection and recovery leases (#7238)

The host is the sole journal writer. The read-only daemon-inspect command opens local SQLite directly, including while the host is offline. Reports label recorded state and show run ID, PID, last verification time, lease count, blocking reason and recovery guidance. History filters by job. Omit arguments, raw output and credentials from both views.

After verifying a surviving reusable process, allow existing clients a bounded reconnect interval (default 30 seconds per job). Each client renews its prior lease with a fresh request ID. Unrenewed leases expire, even across repeated host restarts. Begin idle shutdown only once no leases remain. Never grant a lease on an uncertain run.

### Launch and stop guarantees

1. Serialize conflicting transitions per job. Flush the request ID, run ID, job ID, revision and launch intent before spawning. If the journal is unavailable, refuse the launch.
2. Create the child under supervision. Record its verified identity before allowing work to proceed where the platform permits. Mark it ready only when the configured readiness condition succeeds. A PID by itself establishes neither readiness nor health.
3. Watch process exit and configured deadlines. When stopping, prevent new leases, recheck ownership against the live handle and try the configured graceful path first. After timeout, force termination only for a verified owned process or group with explicit permission. Otherwise report the unresolved stop.
4. Record the outcome before acknowledging completion. A replacement cannot start while the previous run may still be active. Never terminate a process based solely on a saved PID, image name or listening port.

### Recovery and duplicate requests

Return the recorded outcome for a repeated request ID. Reject reuse of that ID for different work. Retain unfinished entries until resolved. The proposed retention for completed requests is at least 24 hours.

After a daemon restart, reconcile the journal before accepting conflicting work. Reattach to a surviving process only after verifying its identity and ownership. If a PID has been reused, leave its new owner alone. If a launch or stop may have happened but cannot be confirmed, mark the run uncertain and block conflicting actions even with a fresh request ID. Require verified completion evidence or operator reconciliation. Never replay an uncertain action automatically. Other jobs remain available.

On orderly daemon shutdown, stop accepting work, leave managed processes running and retain their recorded identities for recovery. Leave independently running applications alone.

## 4. Shared data on demand

Shared output is optional for each job. Jobs with no output declaration require no shared storage. The local process journal remains available even if shared storage is offline.

1. A configured producer returns a result associated with its run ID. The daemon validates the run, destination and declared size or format limits. Workloads do not choose arbitrary destination paths at request time.
2. Serialize publication per destination through one authorized writer. Acquire exclusive ownership before accepting writes, including after daemon recovery. Reject results from superseded runs. A replacement writer must wait for ownership and read the last committed generation before advancing it.
3. For file storage, write a temporary file beside the destination, flush it and replace the destination atomically. Readers see a complete previous or new version. Never reset an existing generation counter if its value cannot be established.
4. If publication fails, retain the last valid data and report the storage failure separately from the child’s exit code. Retry publication within policy without rerunning the command. Other destinations and process operations continue.

Do not log secrets, full arguments or raw workload output. Restrict configuration, journals and shared files to their intended local users. Keep credentials out of Windows environment variables.

## 5. Compatibility constraints for future jobs

No existing app changes are part of this draft. If a configured job later controls myDash self-restart, preserve the existing single executor. Reserve the operation, verify both listeners belong to the dashboard, schedule the hidden helper, finish the browser response before exit and wait for listener release before replacement. Confirm replacement ownership. A concurrent request must not start another helper.

If a future producer performs its own shared writes, it must obey the same exclusive ownership and generation rules. A surviving old writer cannot overwrite a newer result. There must be only one publication path per destination.

## 6. Acceptance checks

Use disposable fixture processes and isolated storage. These are proposed tests, not live results.

| Test | Required observation |
| --- | --- |
| Start twice with an empty catalog | One daemon, no workload children and no shared output writes. |
| Load a fixture job, then change its definition | It runs without a daemon rebuild. Active work keeps its original revision. Invalid reloads launch no new definitions. |
| Race two requests for a reusable job | One launch, one run ID and one PID. Releasing one lease keeps the child alive. Expiry of the last lease starts idle shutdown. |
| Complete a one-shot job | Its exit and optional result are recorded. No worker remains resident. |
| Stop a child that ignores graceful shutdown | Force is used only when explicitly permitted and ownership is verified. |
| Substitute a reused PID or foreign listener | No unrelated process is adopted or stopped. |
| Crash during a delayed launch, then retry with the same and a new ID | At most one launch. Conflicting work stays blocked until reconciled. Failed journal writes produce zero launches. |
| Restart the daemon with a verified surviving child | Reattach without spawning a duplicate. Unverifiable ownership remains uncertain. |
| Kill only the host while two clients share a child | Offline inspection works. One client renews on the same verified run and PID. The other lease expires. Releasing the survivor allows idle shutdown. |
| Lose the child while the host is down | A new request is blocked. Inspection explains why and how to proceed. |
| Pause a writer mid-save, restart the host and resume the old writer | No overlapping publication, generation rollback or partial data. Other jobs still respond. |
| Deny shared storage or disable an optional producer | Unrelated jobs still start and stop. No failed publication causes the command to run again. |
| Race a future dashboard self-restart with another request | One helper, browser acknowledgment before exit and one verified replacement. A foreign listener blocks restart. |

## 7. Review boundary

This revision replaces the fixed App Control and AI quota architecture proposed earlier in Job #410. It reflects #daemon message 7202 and retains the failure-recovery safeguards. Review is for the process manager and its responsibilities. The actual job definitions and commands are a later configuration task.

Message #7241 authorized implementation with #7238 incorporated. See README.md for implemented scope and limitations. Live service registration, launcher changes, client migration and portable builds remain outside this work.

Message #7320 approves background-only DLBD in place of the sign-in host. Windows manages the service account credentials. The operator selects the account and Automatic startup in Services. No interactive desktop helper is included. Manual console mode remains available for isolated tests.
