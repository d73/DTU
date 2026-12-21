# daemon renew

Extend an existing reusable job lease.

```text
daemon renew JOB REQUEST LEASE
```

## Input format

Pass separate positional arguments. No stdin.

- JOB is the exact, case-sensitive running job name.
- REQUEST is a fresh identifier for this operation. A GUID with hyphens works. Reuse it only for an identical retry.
- LEASE is the original REQUEST from the reusable `start`, copied exactly. Use a separate REQUEST for this operation.

Each argument accepts 1–80 ASCII letters, digits, dots, underscores or hyphens.

## Output format

Exit 0 writes one space-separated stdout line, `ok RUN_ID PID`. RUN_ID is a 32-digit hexadecimal string and PID is a decimal process ID. The reply omits the new expiration time. Keep using the original lease ID.

Host rejections exit 1 with `error REASON` on stdout, such as `error unavailable` or `error invalid operation or lease`. A conflicting retry can return `error request ID conflict`. If the client cannot reach the host, it exits 1 and writes `Daemon unavailable: EXCEPTION_TYPE` to stderr.

## Example

Set `$lease` to the original start request ID. Renew before expiry.

```powershell
daemon renew worker ([guid]::NewGuid().ToString()) $lease
```

Run under the host account. For a custom root, place `--root DIRECTORY` before `renew`. Use an absolute path.
