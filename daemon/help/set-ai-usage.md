# daemon set-ai-usage

Submit a batch of provider quotas as UTF-8 JSON on stdin.

```text
daemon set-ai-usage
```

## Input format

Send a nonempty UTF-8 JSON array on stdin, then close the stream. The serialized pipe request including escaping and framing must fit in 64 KiB. Each object needs exactly these eight case-sensitive keys, once each.

| Key | JSON value |
| --- | --- |
| time | Integer UTC Unix seconds, 0–253402300799 |
| AI | Unique provider string ignoring case, 1–128 characters, valid as a Windows filename with no surrounding whitespace or trailing dot |
| CurrentModel | Nonblank string |
| CurrentEffort | Nonblank string or null |
| 5hUsed, WeeklyUsed | Each a number from 0 to 100 or null. At least one must be measured. Preserve zero. |
| 5hResets, WeeklyResets | Each an integer in the same range and units as time, or null |

## Output format

Stdout contains one JSON object. Exit 0 returns `{"ok":true}`. Each provider’s object is exported as `AI.json` under `C:\temp\ai-usage-data` for the default root or `ai-usage-data` under a custom root.

Exit 1 returns `{"ok":false,"code":"CODE","error":"MESSAGE"}`. For `invalid_field`, expect two additional keys, the zero-based integer `index` and string `field`. An `export_error` means the journal already contains the batch. Check file access before retrying. Exceptions can also produce a stderr diagnostic.

## Example

Replace the example values with current observations.

```powershell
'[{"time":1700000000,"AI":"example","CurrentModel":"demo","CurrentEffort":null,"5hUsed":0,"5hResets":null,"WeeklyUsed":70,"WeeklyResets":1700400000}]' | daemon set-ai-usage
```

Run under the host account. For a custom root, place `--root DIRECTORY` before `set-ai-usage`. Use an absolute path.
