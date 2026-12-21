# daemon start

Start a job or acquire a reusable run.

```text
daemon start JOB REQUEST
```

## Input format

Pass separate positional arguments. No stdin.

- JOB is the exact, case-sensitive catalog name.
- REQUEST is a fresh identifier for this operation. A GUID with hyphens works. Reuse it only for an identical retry.

Each argument accepts 1–80 ASCII letters, digits, dots, underscores or hyphens.

## Output format

Exit 0 writes one space-separated stdout line, `ok RUN_ID PID`. RUN_ID is a 32-digit hexadecimal string and PID is a decimal process ID. For reusable jobs, save REQUEST as the lease ID.

Host rejections exit 1 with `error REASON` on stdout, such as `error unknown job` or `error busy REPORT` (see `daemon help status` for REPORT). A conflicting retry can return `error request ID conflict`. If the client cannot reach the host, it exits 1 and writes `Daemon unavailable: EXCEPTION_TYPE` to stderr.

## Example

Replace `worker` with a catalog name. Save the returned run ID for `stop`.

```powershell
$lease = [guid]::NewGuid().ToString()
daemon start worker $lease
```

Run under the host account. For a custom root, place `--root DIRECTORY` before `start`. Use an absolute path.
