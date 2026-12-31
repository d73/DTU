"""Check standalone copies of DTU assets, or refresh them from TermGrid."""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# design/theme-packs.css differs because only TermGrid embeds packs in .suite-settings.
# Each app owns its index.html, startup.html, style.css and favicons.
STATIC = (
    "design/Geist-Variable.woff2", "design/GeistMono-Variable.woff2", "design/OFL.txt",
    "design/Theme-Editor.html",
    "design/sound-packs.js", "design/theme-packs.js", "design/shared.css", "restart-banner.js", "restart-banner.css",
)


def shared_files():
    for name in STATIC:
        yield ROOT / "TermGrid/static" / name, ROOT / "aiChat/static" / name
    yield ROOT / "TermGrid/backend/api/theme_packs.py", ROOT / "aiChat/aichat/server/web_routes/theme_packs.py"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="replace shared aiChat copies")
    args = parser.parse_args()
    stale = False
    for source, target in shared_files():
        if not target.exists() or source.read_bytes() != target.read_bytes():
            print(target.relative_to(ROOT))
            if args.refresh:
                target.write_bytes(source.read_bytes())
            else:
                stale = True
    return int(stale)


if __name__ == "__main__":
    raise SystemExit(main())
