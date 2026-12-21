# daemon stop

Request shutdown of a specific run.

```text
daemon stop JOB REQUEST RUN_ID
```

## Input format

Pass separate positional arguments. No stdin.

- JOB is the exact, case-sensitive running job name.
- REQUEST is a fresh identifier for this operation. A GUID with hyphens works. Reuse it only for an identical retry.
- RUN_ID is the 32-digit hexadecimal run identifier from `start` or `status`. A PID cannot identify a run.

Each argument accepts 1–80 ASCII letters, digits, dots, underscores or hyphens.

## Output format

Exit 0 writes `ok stopping` to stdout. This acknowledges the shutdown request. Check history for the actual exit.

Host rejections exit 1 with `error REASON` on stdout, such as `error unavailable` or `error invalid operation or lease`. A conflicting retry can return `error request ID conflict`. If the client cannot reach the host, it exits 1 and writes `Daemon unavailable: EXCEPTION_TYPE` to stderr.

## Example

Stopping affects the entire run, including other lease holders.

```powershell
$runId = Read-Host 'Run ID from start or status'
daemon stop worker ([guid]::NewGuid().ToString()) $runId
daemon inspect --history worker
```

Run under the host account. For a custom root, place `--root DIRECTORY` before `stop`. Use an absolute path.
