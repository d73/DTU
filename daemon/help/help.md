# daemon help

List commands or read a usage guide.

```text
daemon help [COMMAND]
```

## Input format

COMMAND is an optional lowercase name from the index. Supply one name without a file extension. No stdin or running host is required.

## Output format

Exit 0 writes plain text to stdout. Without COMMAND, expect a usage line, one indented name and summary per command, then a hint. With COMMAND, expect the complete Markdown guide. Invalid topics or extra arguments exit 2. An unreadable guide exits 1. Both failures write a diagnostic to stderr.

## Example

Use PowerShell 7 with `daemon.exe` on PATH.

```powershell
daemon help inspect
```
