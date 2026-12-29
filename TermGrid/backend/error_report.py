"""Report early failures even when the browser window could not be opened."""
import ctypes
import os
import re
import sys
from textwrap import wrap

MAX_ERROR_LINE = 119

# Coordinates and explicit path fields delimit paths even when they contain spaces.
_ROOT = r"(?:[A-Za-z]:[\\/]|\\\\|/)"
_ABSOLUTE_PATH = re.compile(
    rf"""(?<!\S)(?:"{_ROOT}[^"]+"|'{_ROOT}[^']+'|"""
    # A spaced path needs a separator or extension in its last word. Otherwise
    # a later clock such as "at 10:30:00" looks like file coordinates.
    rf"{_ROOT}(?:[^\s:]+|[^:]*[\\/.][^\s:\\/.]+):\d+:\d+:?|"
    rf"(?<=Layout: ){_ROOT}.+|(?<=Working directory: ){_ROOT}.+|"
    rf"{_ROOT}\S+)"
)


def _wrap_text(text, indent):
    return wrap(text, width=MAX_ERROR_LINE, initial_indent=indent, subsequent_indent="\t",
                break_on_hyphens=False, drop_whitespace=False, expand_tabs=False, replace_whitespace=False)


def _wrap_detail(line, indent):
    # Only a complete absolute path may exceed the margin. Wrap prose normally.
    start = 0
    for path in _ABSOLUTE_PATH.finditer(line):
        if path.start() > start:
            yield from _wrap_text(line[start:path.start()], indent)
            indent = "\t"
        yield indent + path.group()
        indent = "\t"
        start = path.end()

    if not start:
        # For relative locations, keep filename:line:column on the same line.
        location = re.match(r"^(.+?[\\/])([^\\/]+:\d+:\d+:)(?=\s|$)", line)
        if location and len(indent) + location.end() > MAX_ERROR_LINE:
            yield from _wrap_text(location[1], indent)
            indent = "\t"
            start = location.start(2)
    yield from _wrap_text(line[start:], indent)


def format_error(headline, *details):
    """Format an error for display, keeping every detail and continuation indented."""
    lines = []
    for part in (headline, *details):
        for line in str(part).splitlines():
            line = line.lstrip("\t")
            if not line:
                continue
            indent = "\t" if lines else ""
            if len(indent + line) <= MAX_ERROR_LINE:
                lines.append(indent + line)
            else:
                lines.extend(_wrap_detail(line, indent))
    return "\n".join(lines)


def report(message):
    message = str(message)
    if sys.stderr:
        print(message, file=sys.stderr, flush=True)
    if os.name == "nt" and os.environ.get("TERMGRID_INTERACTIVE") == "1":
        ctypes.windll.user32.MessageBoxW(None, message, "TermGrid error", 0x10)
