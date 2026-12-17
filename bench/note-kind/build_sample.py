"""Draw a sample of notes from the collected notes and write the page the human labels them on.

Each source is a JSON list of {"id", "text", ...} records. The sample and the
page are written under a `.compass/tmp/note-kind` folder only, which is
gitignored, so the human's note text never reaches a tracked file.

  python build_sample.py SOURCE.json [SOURCE.json ...] [--out DIR]
"""

import argparse
import html
import json
import random
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / ".compass" / "tmp" / "note-kind"
SAMPLE_SIZE = 30
SEED = 569
SCRATCH_PARTS = (".compass", "tmp", "note-kind")
CHOICES = ("needs research", "idea", "instruction", "correction")

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Label {count} notes</title>
<style>
body {{ font-family: sans-serif; max-width: 52rem; margin: 1.5rem auto; padding: 0 1rem; }}
fieldset {{ margin: 0 0 .75rem; padding: .5rem .75rem; }}
legend {{ font-size: .8rem; color: #555; }}
p {{ margin: 0 0 .4rem; white-space: pre-wrap; }}
label {{ margin-right: 1rem; }}
#status {{ margin-left: 1rem; }}
</style>
</head>
<body>
<h1>Label {count} notes</h1>
<p>Pick one choice per note. The button saves your labels as a file; nothing leaves this page.</p>
{notes}
<button id="save" type="button">Save labels</button><span id="status"></span>
<script>
document.getElementById("save").addEventListener("click", function () {{
  var labels = {{}};
  var sets = document.querySelectorAll("fieldset[data-id]");
  var open = 0;
  sets.forEach(function (set) {{
    var picked = set.querySelector("input:checked");
    if (picked) {{ labels[set.dataset.id] = picked.value; }} else {{ open += 1; }}
  }});
  document.getElementById("status").textContent = open ? open + " notes still open" : "saved";
  if (open) {{ return; }}
  var link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(labels, null, 2)], {{type: "application/json"}}));
  link.download = "labels.json";
  link.click();
}});
</script>
</body>
</html>
"""

NOTE = """<fieldset data-id="{id}">
<legend>{position} of {count}</legend>
<p>{text}</p>
{choices}
</fieldset>"""

CHOICE = '<label><input type="radio" name="{id}" value="{choice}"> {choice}</label>'


def check_out_dir(out_dir):
    """The resolved output folder, refused unless it sits under .compass/tmp/note-kind."""
    resolved = Path(out_dir).resolve()
    parts = resolved.parts
    width = len(SCRATCH_PARTS)
    inside = any(
        parts[i : i + width] == SCRATCH_PARTS for i in range(len(parts) - width + 1)
    )
    if not inside:
        raise ValueError(
            f"output folder {out_dir} is not under {'/'.join(SCRATCH_PARTS)}; "
            "note text is written only to that gitignored folder"
        )
    return resolved


def read_pool(source_paths):
    """Notes of every source in order, the first of a repeated id or text kept."""
    pool, ids, texts = [], set(), set()
    for path in source_paths:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, list):
            raise ValueError(f"{path} is not a JSON list of notes")
        for note in data:
            if not isinstance(note, dict) or not isinstance(note.get("id"), str):
                raise ValueError(f"{path} holds a record without a string id")
            if not isinstance(note.get("text"), str):
                raise ValueError(f"{path}: note {note['id']} has no text")
            if note["id"] in ids or note["text"] in texts:
                continue
            ids.add(note["id"])
            texts.add(note["text"])
            pool.append(note)
    return pool


def render_page(notes):
    """The page HTML: every note's escaped text with the four choices."""
    blocks = []
    for position, note in enumerate(notes, start=1):
        note_id = html.escape(note["id"])
        choices = "\n".join(CHOICE.format(id=note_id, choice=c) for c in CHOICES)
        blocks.append(
            NOTE.format(
                id=note_id,
                position=position,
                count=len(notes),
                text=html.escape(note["text"]),
                choices=choices,
            )
        )
    return PAGE.format(count=len(notes), notes="\n".join(blocks))


def build_sample(source_paths, out_dir):
    """Draw SAMPLE_SIZE notes and write out_dir/sample.json and out_dir/page.html.

    Returns the chosen notes. The draw is seeded, so the same sources give the
    same sample. Refuses an output folder outside .compass/tmp/note-kind, a pool
    smaller than the sample and a note that cannot be encoded, all before
    writing anything.
    """
    out = check_out_dir(out_dir)
    pool = read_pool(source_paths)
    if len(pool) < SAMPLE_SIZE:
        raise ValueError(
            f"{len(pool)} notes in the sources, {SAMPLE_SIZE} are needed"
        )
    chosen = random.Random(SEED).sample(pool, SAMPLE_SIZE)
    try:
        sample_bytes = json.dumps(chosen, indent=2).encode("utf-8")
        page_bytes = render_page(chosen).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("a note holds text that cannot be written as UTF-8") from None
    out.mkdir(parents=True, exist_ok=True)
    (out / "sample.json").write_bytes(sample_bytes)
    (out / "page.html").write_bytes(page_bytes)
    return chosen


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", help="JSON lists of notes")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    chosen = build_sample(args.sources, args.out)
    print(f"{len(chosen)} notes; open {Path(args.out).resolve() / 'page.html'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, OSError) as error:
        sys.exit(f"error: {error}")
