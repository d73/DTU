# daemon status

Show catalog state and active runs.

```text
daemon status
```

## Input format

No arguments or stdin. Select the same root and account as the running host.

## Output format

Exit 0 writes one stdout line, `CONFIG | REPORT / REPORT / ...`. With no active runs the line ends after the pipe and a space. CONFIG is `loaded` or `invalid or missing; retained REVISION`. REVISION is the previous catalog’s SHA-256 hex digest or `none` if no catalog was loaded.

Each REPORT has this field order on one line.

```text
JOB | run RUN_ID | PID PID_NUMBER | STATE | last verified VERIFIED | leases COUNT | deadline DEADLINE | exit CODE | output PUBLICATION | DETAIL
```

RUN_ID is a 32-digit hexadecimal identifier. PID_NUMBER, COUNT and CODE are decimal integers. VERIFIED and DEADLINE use ISO 8601 timestamps with offsets. Missing verification reads `never`. Missing deadline or exit code reads `-`. PUBLICATION is `none`, `pending`, `published` or `failed`. DETAIL is free text, such as `unblocked`.

If the client cannot reach the host, it exits 1 and writes `Daemon unavailable: EXCEPTION_TYPE` to stderr.

## Example

```powershell
daemon status
```

Run under the host account. For a custom root, place `--root DIRECTORY` before `status`. Use an absolute path.
