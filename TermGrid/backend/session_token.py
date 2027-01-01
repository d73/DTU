import re


def read_session_token(page):
    """Read the exact local bootstrap marker, including pre-migration servers."""
    match = re.search(rb'<script id="__SESSION_TOKEN__" type="application/json">"([0-9a-f]{64})"</script>', page)
    if not match:
        match = re.search(rb'window\.__SESSION_TOKEN__="([0-9a-f]{64})"(?=;|$)', page)
    return match[1].decode("ascii") if match else None
