# daemon inspect

Read recorded job snapshots or transitions offline.

```text
daemon inspect [--history JOB]
```

## Input format

No stdin. Omit arguments for saved snapshots or pass `--history JOB` with one exact job name. The command reads the selected root’s `journal.db` offline.

## Output format

Exit 0 writes `Recorded state only (offline snapshot). No live PID checks.` to stdout, then one REPORT per saved run. History prints `TIMESTAMP | REPORT` in event order with UTC ISO 8601 timestamps. No matches produce only the header. Journal errors exit 1 with `Daemon unavailable: EXCEPTION_TYPE` on stderr.

Each REPORT has this field order on one line.

```text
JOB | run RUN_ID | PID PID_NUMBER | STATE | last verified VERIFIED | leases COUNT | deadline DEADLINE | exit CODE | output PUBLICATION | DETAIL
```

RUN_ID is a 32-digit hexadecimal identifier. PID_NUMBER, COUNT and CODE are decimal integers. VERIFIED and DEADLINE use ISO 8601 timestamps with offsets. Missing verification reads `never`. Missing deadline or exit code reads `-`. PUBLICATION is `none`, `pending`, `published` or `failed`. DETAIL is free text, such as `unblocked`.

## Example

A recorded PID can be stale. Use `daemon status` to check active runs.

```powershell
daemon inspect
daemon inspect --history worker
```

For a custom root, place `--root DIRECTORY` before `inspect`. Use an absolute path.
