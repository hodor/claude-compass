"""Icon size strips: every Compass icon at one size per picture, light and dark.

Each strip draws the icons of `plugin/cli/icons/meanings.yaml` with
`iconlib.inline` in list order, two rows of 13, without words, and a key
strip shows them at 32 px with their words. `--zoom` scales the whole page so
the screenshot holds as many device pixels as a screen at that scaling draws
(1.25 for a Windows screen at 125 percent). Screenshots come from the shared
headless browser of `compassapi.shot`.

Run:
    COMPASS_NO_LAUNCH=1 python bench/icon-size/build_size_strips.py \
        --out <folder> --sizes 10,12,14,16,18,24,32 --zoom 1.25
"""

import argparse
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin" / "cli"))
sys.path.insert(0, str(ROOT / ".claude" / "cli" / "compassapi"))
sys.path.insert(0, str(ROOT / ".claude" / "cli"))

import iconlib  # noqa: E402
import tmplib  # noqa: E402
from compassapi import shot  # noqa: E402

THEMES = (("light", "#ffffff", "#1f2430"), ("dark", "#1e1e1e", "#dadada"))
PER_ROW = 13


def icon_meanings():
    """Meanings that have an icon, in list order."""
    return [m for m in iconlib.load() if m.get("icon")]


def strip_html(meanings, size, zoom, words):
    """One page: a light and a dark panel, each icon at `size` px."""
    cell = max(size + 14, 30) if not words else 104
    panels = []
    for name, bg, fg in THEMES:
        cells = []
        for m in meanings:
            label = (f'<span class="w">{html.escape(m["word"])}</span>'
                     if words else "")
            cells.append(f'<div class="c">{iconlib.inline(m["id"], size)}'
                         f'{label}</div>')
        panels.append(
            f'<section style="background:{bg};color:{fg}">'
            f'<div class="t">{name}, {size} px</div>'
            f'<div class="g">{"".join(cells)}</div></section>')
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
html {{ zoom: {zoom}; }}
body {{ margin: 0; background: #1e1e1e; font: 12px "Segoe UI", sans-serif; }}
section {{ padding: 10px 12px 12px; }}
.t {{ font-size: 11px; opacity: .6; margin-bottom: 8px; }}
.g {{ display: grid; grid-template-columns: repeat({PER_ROW}, {cell}px);
      row-gap: 10px; }}
.c {{ display: flex; flex-direction: column; align-items: center; gap: 4px; }}
.c svg {{ display: block; }}
.w {{ font-size: 11px; text-align: center; line-height: 1.15; }}
</style></head><body>{"".join(panels)}</body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--sizes", default="10,12,14,16,18,24,32")
    parser.add_argument("--zoom", type=float, default=1.0)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    meanings = icon_meanings()
    jobs = [(f"size-{int(s):02d}", int(s), False)
            for s in args.sizes.split(",")]
    jobs.append(("key", 32, True))
    with tmplib.scratch_folder("icon-size-") as folder:
        work = Path(folder)
        for name, size, words in jobs:
            page = work / f"{name}.html"
            page.write_text(strip_html(meanings, size, args.zoom, words),
                            encoding="utf-8")
            cell = 104 if words else max(size + 14, 30)
            width = int((PER_ROW * cell + 24) * args.zoom) + 2
            print(shot.take(page, out / f"{name}.png", width=width,
                            height=40, full_page=True).path)


if __name__ == "__main__":
    main()
