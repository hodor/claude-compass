"""Scratch projects for the cost bench: review folders with the history a used
project holds, every request, note, send and answer written through
`reviewlib`'s own writers.

    python make_projects.py [--rebuild]

One project holds 1,000 waiting reviews and 20 hold 50 waiting and 150 ended
reviews each, under `D:\\compass\\review-machine\\projects`. A build of the
same shape that is already there is kept.

A waiting review is a record and its page with no answer; some carry a note or
a draft, and one in ten lists two records with their pages and has one of them
answered. An ended review went the whole way: seen, noted, sent, replied to,
its page's questions answered, approved and finished. The markers a waiter
leaves (`.taken`) stand beside each send and answer it would have handed on.
"""

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import measure

SHAPE = {"projects": 20, "waiting": 50, "ended": 150, "largest_waiting": 1000}
LINKS_PER_PAGE_FILE = 1000
PARTLY_ANSWERED_EVERY = 10
COMMIT = "0" * 40
CARD = "c-finding"


def read_page_source():
    """`(record bytes, page bytes)` of a record and the review page
    `compass deck build` makes from it."""
    import review_browser
    project = review_browser.GardenProject()
    try:
        project.build_page(review_browser.garden_cards())
        return ((project.root / review_browser.RECORD_REL).read_bytes(),
                (project.root / review_browser.PAGE_REL).read_bytes())
    finally:
        project.remove()


class Project:
    """One scratch project being written. `source` is what `read_page_source`
    returns."""

    def __init__(self, folder, name, source, number=0):
        import reviewlib
        self.reviewlib = reviewlib
        self.name = name
        self.folder = Path(folder)
        self.vault = self.folder / ".compass"
        self.record, self.page = source
        self.session = f"00000000-0000-4000-8000-{number:012d}"
        self.documents = 0
        self.master = None
        for part in ("specs", "meta", "tmp", "archive"):
            (self.vault / part).mkdir(parents=True, exist_ok=True)
        (self.vault / "meta" / "plugin.yaml").write_text("review_editor: web\n", encoding="utf-8")
        done = "".join(f"- [x] TASK-{n:03d}: Plant bed {n} of the garden plan\n" for n in range(1, 41))
        (self.vault / "archive" / "done.md").write_text(f"# Done\n\n## Garden plan\n{done}", encoding="utf-8")

    def add_document(self):
        """`[(record path, None), (page path, why)]` of a new record and its
        page. Page files share their bytes through hard links."""
        stem = self.vault / "specs" / f"bed-{self.documents + 1:05d}"
        record, page = stem.with_suffix(".md"), stem.with_suffix(".html")
        record.write_bytes(self.record)
        if self.documents % LINKS_PER_PAGE_FILE == 0:
            self.master = self.vault / "specs" / f"layout-{self.documents:05d}.html"
            self.master.write_bytes(self.page)
        os.link(self.master, page)
        self.documents += 1
        return [(record, None), (page, "the layout choice")]

    def write_request(self, documents):
        """A review of `documents`, seen by the page's surface and owned by the
        project's session; `(request, request path)`."""
        lib = self.reviewlib
        request, path = lib.write_request(
            self.vault, "web", self.vault, documents[0][0], documents=documents, commit=COMMIT,
            title=f"Where does bed {self.documents} of {self.name} go?", session=self.session, project=self.name,
            revisable=True, carried=[(None, [], [])] * len(documents))
        lib.seen_path(path).write_bytes(b"")
        lib.set_owner(path, self.session)
        return request, path

    def write_note(self, path, note_id, text):
        note = {"id": note_id, "kind": "note", "anchor": {"card_id": CARD, "card": "Shade by bed", "quote": ""},
                "resolved": False, "deleted": False,
                "messages": [{"author": "human", "at": datetime.now(timezone.utc).isoformat(), "text": text}]}
        self.reviewlib.save_page_notes(path, 1, [note], {}, {})

    def mark_taken(self, answer_path):
        self.reviewlib.marker_of(answer_path).write_bytes(b"")

    def add_waiting(self, number):
        """A review that waits on the human; its id."""
        lib = self.reviewlib
        partly = number % PARTLY_ANSWERED_EVERY == PARTLY_ANSWERED_EVERY - 1
        documents = self.add_document()
        if partly:
            documents += self.add_document()
        request, path = self.write_request(documents)
        if number % 3 == 1:
            self.write_note(path, "n1", "Would the beans shade the bed beside them?")
        if number % 4 == 2:
            lib.save_draft(path, 1, "d1", "Move the tall plants")
        if partly:
            lib.answer_document(path, request, 1, "approved")
            self.mark_taken(path.with_name(path.name.replace(".request.json", ".verdict.0.json")))
        return request["id"]

    def add_ended(self, number):
        """A review that is over: noted, sent, replied to, answered and
        finished."""
        lib = self.reviewlib
        request, path = self.write_request(self.add_document())
        notes = ["n1", "n2"][:1 + number % 2]
        for note_id in notes:
            self.write_note(path, note_id, "Put the tall plants where they shade the fewest beds.")
        send = lib.write_send(path, 1, notes)
        self.mark_taken(path.with_name(path.name.replace(".request.json", f".send.{send['n']}.json")))
        for note_id in notes:
            lib.reply(path, note_id, "The tall plants are on the north side now.")
        lib.set_progress(path, "done", "Ready for your review")
        for answer_id, field in lib.page_fields(self.page.decode("utf-8")).items():
            lib.save_answer(path, 1, answer_id, field["choices"][0], "On the north side.", field["about"])
        lib.answer_document(path, request, 1, "approved")
        self.mark_taken(lib.verdict_path(path))
        lib.finish(path)

    def build(self, waiting, ended):
        """Write `ended` ended reviews and then `waiting` waiting ones; the
        project's manifest entry."""
        begin = time.perf_counter()
        with self.reviewlib.resolved_once():
            for number in range(ended):
                self.add_ended(number)
            ids = [self.add_waiting(number) for number in range(waiting)]
        print(f"  built {self.name}: {waiting} waiting, {ended} ended, {time.perf_counter() - begin:.0f} s",
              flush=True)
        return {"name": self.name, "path": str(self.folder), "waiting": ids, "ended": ended}


def remove_scratch(folder):
    """Remove `folder`, which lies inside the bench's scratch folder."""
    import tmplib
    if not measure.is_in_scratch(folder):
        raise ValueError(f"{folder} is not inside {measure.SCRATCH}")
    if Path(folder).exists() and not tmplib.remove_tree(folder):
        raise OSError(f"{folder} could not be removed: a process of an earlier run may hold it")


def build(root, rebuild=False, shape=SHAPE):
    """The manifest entries `{"name", "path", "waiting", "ended"}` of the
    projects under `root`, the one with the most waiting reviews first."""
    root = Path(root)
    manifest = root / "manifest.json"
    if not rebuild and manifest.is_file():
        try:
            held = json.loads(manifest.read_text(encoding="utf-8"))
        except ValueError:
            held = {}
        if held.get("shape") == shape:
            return held["projects"]
    remove_scratch(root)
    source = read_page_source()
    projects = [Project(root / "allotment", "allotment", source).build(shape["largest_waiting"], 0)]
    for number in range(1, shape["projects"] + 1):
        name = f"garden-{number:02d}"
        projects.append(Project(root / name, name, source, number).build(shape["waiting"], shape["ended"]))
    manifest.write_text(json.dumps({"shape": shape, "projects": projects}), encoding="utf-8")
    return projects


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the scratch projects of the cost bench.")
    parser.add_argument("--rebuild", action="store_true", help="build the projects again")
    args = parser.parse_args()
    measure.use_scratch()
    build(measure.SCRATCH / "projects", rebuild=args.rebuild)
