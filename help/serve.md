# daemon serve

Run a foreground host for one data root.

```text
daemon serve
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

The foreground host has no normal stdout reply. It holds `owner.lock` and serves local pipe requests until interrupted. Use `daemon status` from another terminal to check readiness. A caught startup or runtime exception exits 1 with `Daemon unavailable: EXCEPTION_TYPE` on stderr.

## Example

Use a private writable root separate from the Windows service. Only one host can own a root.

```powershell
daemon --root "C:\Data\DemoDaemon" serve
```

For a custom root, place `--root DIRECTORY` before `serve`. Use an absolute path.
