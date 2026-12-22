"""Card pairs: each studied card, true text, once with its picture and once without.

The build records an assignment that plants no flaw and gives every card its
picture, builds the page with `build_cards.build`, writes a second page with
every picture area removed (`build_cards.judging_page`), and screenshots each
card from both pages with the shared headless browser of `compassapi.shot`.
PNGs are named `<card>-with.png` and `<card>-without.png`.

Run:
    COMPASS_NO_LAUNCH=1 python bench/card-picture/build_pairs.py \
        --work .compass/tmp/card-picture-pairs --out <image folder>
"""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / ".claude" / "cli"))

import build_cards  # noqa: E402
from compassapi import shot  # noqa: E402

PAIRS_PAGE = "card-picture-pairs-without.html"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=800)
    args = parser.parse_args()
    work = Path(args.work).resolve()
    out = Path(args.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)

    source = build_cards.default_source()
    ids = [card["id"] for card in source["cards"]]
    (work / "assignment.json").write_text(json.dumps(
        {"seed": 0, "cards": [{"id": i, "picture": True, "flaw": None}
                              for i in ids]}, indent=2) + "\n",
        encoding="utf-8")
    print(build_cards.build(work, source, 0), end="")

    with_page = work / (Path(source["record"]).stem + ".html")
    without_page = work / PAIRS_PAGE
    without_page.write_bytes(build_cards.judging_page(
        with_page.read_text(encoding="utf-8"), ids).encode("utf-8"))

    for card_id in ids:
        for name, page in (("with", with_page), ("without", without_page)):
            target = page.as_uri() + "#slide-" + card_id
            print(shot.take(target, out / f"{card_id}-{name}.png",
                            width=args.width, height=args.height,
                            wait_ms=500).path)


if __name__ == "__main__":
    main()
