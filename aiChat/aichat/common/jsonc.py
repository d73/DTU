"""Read the sibling TermGrid configuration without importing its application."""

import json
import re

_JSONC = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/|,(?=\s*[}\]])', re.DOTALL)


def read_jsonc(path):
    def strip(match):
        return match[0] if match[0].startswith('"') else " "

    source = path.read_text(encoding="utf-8-sig")
    # The second pass also handles a trailing comma followed by a comment.
    return json.loads(_JSONC.sub(strip, _JSONC.sub(strip, source)))
