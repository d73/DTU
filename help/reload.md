# daemon reload

Validate and reload jobs.json.

```text
daemon reload
```

## Input format

No command arguments or stdin. The host reads `jobs.json` in the data root. Use a UTF-8 JSON object keyed by unique, case-sensitive job names (1–80 ASCII letters, digits, dots, underscores or hyphens). Each value is an object with these case-sensitive keys. Unknown keys invalidate the catalog.

- Required `Exe` is an absolute path to an existing executable. `Args` is an array of strings without NUL characters. Use `[]` for no arguments.
- Optional `Directory` is an existing absolute directory. Optional `Output` uses the job name character and length rules. Both default to null.
- `Reusable` and `AllowForce` are booleans, both false by default.
- Timers are integers from 1 through 86400 seconds. Defaults are `IdleSeconds` 60, `LeaseSeconds` 60, `GraceSeconds` 30 and `StopSeconds` 5.

```json
{"worker":{"Exe":"C:\\Tools\\worker.exe","Args":[],"Reusable":true}}
```

## Output format

Read the single stdout line even on exit 0. Only `loaded` confirms that the new catalog took effect. CONFIG is `loaded` or `invalid or missing; retained REVISION`. REVISION is the previous catalog’s SHA-256 hex digest or `none` if no catalog was loaded. Both replies exit 0 because the host answered.

If the client cannot reach the host, it exits 1 and writes `Daemon unavailable: EXCEPTION_TYPE` to stderr.

## Example

Reloading leaves active jobs running.

```powershell
daemon reload
daemon status
```

Run under the host account. For a custom root, place `--root DIRECTORY` before `reload`. Use an absolute path.
