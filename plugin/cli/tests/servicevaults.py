"""Review folders for the parity tests of the review service.

`build_vault(base, seed)` writes a project with a random review folder:
requests of every surface with their documents, whole and part answers,
revisions, sends, moves, `.closed`, `.seen` and `.taken` markers, notes with
answers, pages with and without answer fields, half-written files, byte order
marks and every form of time stamp. A seed names one folder; its times are
relative to the moment it is built.

`Reviews` writes one fixed review folder, review by review.
"""

import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DOCS = ["specs/a.md", "specs/a.html", "specs/b.md", "specs/b.html", "specs/C.HTML", "plans/d.md",
        "specs/../specs/a.md", "specs\\b.md", "none.html"]
PAGE = ('<fieldset data-answer-id="q1"><input type="radio" value="yes"></fieldset>'
        '<FIELDSET class="x" data-answer-id="q&amp;2"></FIELDSET><fieldset data-answer-id=" "></fieldset>')
# The documents `build_vault` draws from, apart from the ones that name one file a second way.
PLAIN_DOCS = DOCS[:8]
REQUEST_EPOCH = 1_790_000_000


class _Random:
    """One seeded folder's choices."""

    def __init__(self, seed):
        self.rng = random.Random(seed)

    def chance(self, p):
        return self.rng.random() < p

    def put(self, path, body):
        text = body if isinstance(body, str) else json.dumps(body)
        if self.chance(0.03):
            text = text[: len(text) // 2]
        with open(path, "w", encoding="utf-8-sig" if self.chance(0.05) else "utf-8") as out:
            out.write(text)

    def stamp_text(self):
        moment = datetime.now(timezone.utc) - timedelta(hours=self.rng.choice([0, 1, 30, 80]))
        local = moment.astimezone(timezone(timedelta(hours=-3)))
        return self.rng.choice([moment.isoformat(), moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                moment.strftime("%Y%m%dT%H%M%S.5Z"), local.strftime("%Y-%m-%d %H:%M%z"),
                                moment.strftime("%Y-%m-%dT%H:%M:%S"), None, "soon", 12])

    def verdict(self, rid, names, indexes):
        body = {"id": rid if self.chance(0.95) else "other",
                "verdict": self.rng.choice(["approved", "changes"] * 8 + ["no"]),
                "files": [{"file": "f", "read": True, "verdict": "approved"} for _ in names]}
        if indexes is not None:
            body["files"] = [{"file": "f", "read": True, "index": i} for i in indexes]
            if self.chance(0.05):
                body["files"][0]["index"] = self.rng.choice([1.0, True, -1, 9, "0"])
        if self.chance(0.03):
            body["comments"] = None
        at = self.stamp_text()
        if at:
            body["at"] = at
        return body

    def answer(self, path, rid, names, indexes):
        self.put(path, self.verdict(rid, names, indexes))
        if self.chance(0.5):
            old = time.time() - self.rng.choice([10, 200000])
            os.utime(path, (old, old))
        if self.chance(0.6):
            self.put(path[: -len(".json")] + ".taken", "")


def build_vault(base, seed):
    """The `.compass` folder of the random project `seed`, written in the new
    folder `base`."""
    draw = _Random(seed)
    rng, chance, put = draw.rng, draw.chance, draw.put
    base = str(base)
    vault = os.path.join(base, ".compass")
    review = os.path.join(vault, "tmp", "review")
    os.makedirs(review)
    if seed % 3 == 0:
        os.makedirs(os.path.join(base, ".obsidian"))
    for where in (base, vault):
        for name in ("specs/a.html", "specs/b.html", "specs/c.html"):
            path = os.path.join(where, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            put(path, PAGE if chance(0.9) else "<p>none</p>")
    made = []
    for n in range(rng.randint(3, 25)):
        rid = f"202612{rng.randint(20, 22)}T1200{rng.randint(0, 9):02d}-{n:06x}"
        names = rng.sample(PLAIN_DOCS if chance(0.95) else DOCS, rng.randint(1, 3))
        request = {"id": rid if chance(0.97) else 7, "file": names[0],
                   "title": rng.choice([None, "", "  ", "Two\n  lines\x1c ", "T " + str(n), 5])}
        surface = rng.choice(["web"] * 6 + ["obsidian", "vscode", "cursor", None, "nope"])
        if surface:
            request["surface"] = surface
        if len(names) > 1 or chance(0.5):
            request["files"] = [{"file": name} for name in names]
        if chance(0.7):
            request["revisable"] = True
        if chance(0.05):
            request["read_only"] = True
        stem = os.path.join(review, rid)
        put(stem + ".request.json", request)
        made.append(stem + ".request.json")
        count = len(names)
        if chance(0.35):
            draw.answer(stem + ".verdict.json", rid, names, None)
        for k in range(rng.choice([0, 0, 1, 2, 3])):
            draw.answer(f"{stem}.verdict.{k}.json", rid, names, rng.sample(range(count), rng.randint(1, count)))
        if chance(0.15):
            index = rng.randrange(count)
            draw.answer(f"{stem}.revision.{index}.{rng.randint(0, 2)}.json", rid, names, [index])
        if chance(0.15):
            path = f"{stem}.send.{rng.randint(1, 3)}.json"
            put(path, {"n": 1, "index": rng.randrange(count) if chance(0.9) else "x"})
            if chance(0.5):
                put(path[: -len(".json")] + ".taken", "")
        for suffix, p in ((".closed", 0.08), (".seen", 0.4), (f".moved.{rng.randrange(count)}", 0.12)):
            if chance(p):
                put(stem + suffix, "")
        for k in range(count):
            if chance(0.4):
                held = {key: {"choice": rng.choice([None, "", "-", "yes", "Other"]),
                              "text": rng.choice(["", " ", "because"])}
                        for key in ("q1", "q&2") if chance(0.8)}
                put(f"{stem}.notes.{k}.json", {"notes": [], "answers": held})
    for path in made:
        moment = REQUEST_EPOCH + rng.randint(0, 20)
        os.utime(path, (moment, moment))
    return Path(vault)


class Reviews:
    """A review folder written by hand. A review is named by a number: a higher
    one is a newer request, with a later stamp in its id."""

    def __init__(self, project):
        self.vault = Path(project) / ".compass"
        self.review = self.vault / "tmp" / "review"
        (self.vault / "specs").mkdir(parents=True)
        self.review.mkdir(parents=True)

    @staticmethod
    def name(number):
        return f"20261110T09{number:04d}-abc{number:03d}"

    def page(self, name, ids=("q1",), text=None):
        """A document of the vault: a page with a question per id, or `text`
        written as it is."""
        if text is None:
            text = "".join(f'<fieldset data-answer-id="{key}"></fieldset>' for key in ids)
        (self.vault / "specs" / name).write_bytes(text.encode("utf-8"))
        return f"specs/{name}"

    def request(self, number, files, raw=None, sent=None, **fields):
        """A request for `files`; `raw` is the JSON of further members, put in
        the text as it is; `sent` sets the file's modification time."""
        rid = self.name(number)
        body = {"id": rid, "surface": "web", "file": files[0], "files": [{"file": f} for f in files],
                "title": f"Review {number}", **fields}
        text = json.dumps(body)
        if raw is not None:
            text = text[:-1] + ", " + raw + "}"
        path = self.review / f"{rid}.request.json"
        path.write_text(text, encoding="utf-8")
        if sent is not None:
            os.utime(path, (sent, sent))
        return rid

    def put(self, name, body=""):
        path = self.review / name
        path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
        return path

    def answer(self, rid, suffix="verdict", index=None, at=None, taken=True, written=None):
        """`<rid>.<suffix>.json`, an approval; with `index`, of that document
        alone. `taken` writes its marker; `written` sets its modification time."""
        entry = {"file": "f", "read": True}
        if index is not None:
            entry["index"] = index
        body = {"id": rid, "verdict": "approved", "files": [entry]}
        if at is not None:
            body["at"] = at
        path = self.put(f"{rid}.{suffix}.json", body)
        if written is not None:
            os.utime(path, (written, written))
        if taken:
            self.put(f"{rid}.{suffix}.taken")

    def notes(self, rid, answers, index=0):
        self.put(f"{rid}.notes.{index}.json", {"notes": [], "answers": answers})
