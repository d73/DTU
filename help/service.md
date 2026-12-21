# daemon service

Run the DLBD Windows service entry point.

```text
daemon service
```

## Input format

Windows Service Control Manager starts DLBD with `daemon service`. No command arguments or stdin. The host uses the service account’s data root unless `--root DIRECTORY` precedes `service`. See `daemon help reload` for the `jobs.json` schema.

## Output format

No normal stdout reply. Check the DLBD state through Service Control Manager. The process returns the service exit code when the service ends. Interactive invocation exits 2 silently. A caught exception at the command boundary exits 1 with `Daemon unavailable: EXCEPTION_TYPE` on stderr.

## Example

The example checks service state. Use `daemon serve` to run a foreground host.

```powershell
Get-Service DLBD
```

For a custom root, place `--root DIRECTORY` before `service`. Use an absolute path.
