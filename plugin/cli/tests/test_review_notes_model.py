"""Random walks over the notes of one document that several open pages write.

A walk opens one to three pages of a document, one of them at times a page of an older
version that gives no name, and takes random steps: notes, messages, deletions, moves,
drafts, replies and proposals of Compass, sends, saves that are lost, come twice or come
late, page loads and restarts of the service. Every note carries a tracer field `uid`,
and every message, draft and proposed card begins with it, so after each step the file
and the pages can be judged without the matching rules of the service: a word belongs to
the note whose `uid` it begins with, and that note is in the file once.

`ModelPage` does what the note layer and the script of the served page do (`notes.js`,
`HOST_SCRIPT`). `DirectHost` runs the message handler and the event stream of the service
without a socket; `HttpHost` is the service itself.
"""
import copy
import json
import os
import random
import sys
import tempfile
import threading
import types
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_review_serve import PAGE_INDEX, EventStream, ServeProject  # noqa: E402

START = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)
STEPS = ("mark", "note", "note", "say", "say", "say", "delete_message", "delete_note", "move", "resolve", "draft", "draft",
         "reply", "reply", "propose", "accept", "send", "hear", "hear", "hear", "arrive", "reload", "restart", "save")


class Broken(AssertionError):
    pass


def owner_of(text):
    return text.split(":")[0]


def key_of(message):
    return message["author"], message["at"]


def humans(messages):
    return [key_of(m) for m in messages if m["author"] == "human"]


class DirectHost:
    """The service's own handler and event stream over one notes file, with no socket."""

    def __init__(self, folder):
        self.request_path = Path(folder) / "r1.request.json"
        self.request_path.write_text(json.dumps({"id": "r1", "files": [{"file": "a.html"}]}), encoding="utf-8")
        self.index = 0
        self.restart()

    def restart(self):
        self.service = types.SimpleNamespace(lock=threading.RLock(), pages={}, views={})
        self.service.keep_view = lambda *a: reviewserve.Service.keep_view(self.service, *a)

    def body(self):
        path = reviewlib.notes_path(self.request_path, self.index)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"notes": []}

    def load(self, rng):
        body, view = self.body(), f"{rng.getrandbits(64):016x}"
        reviewserve.Service.add_page(self.service, "r1", self.index, reviewserve.Page(body, "x", {}),
                                     reviewserve.Page(body, "x", {}, view))
        return view, body

    def post(self, message):
        view = reviewserve.view_of(message.get("view"))
        page = reviewserve.Service.page(self.service, "r1", self.index, view)
        handler = types.SimpleNamespace()
        try:
            reviewserve.Handler.save_message(handler, page, json.loads(json.dumps(message)), self.request_path, self.index, view)
        except (reviewserve.Refusal, reviewlib.NotesError):
            return 409
        return 200

    def listen(self, view):
        page = reviewserve.Service.page(self.service, "r1", self.index, view)
        return reviewserve.Stream(page, view=view).next_messages(page, copy.deepcopy(self.body()))


class HttpHost:
    """A real service of `test`, a `ServeProject`."""

    def __init__(self, test):
        self.test, self.index = test, PAGE_INDEX
        self.request_path = test.request_path(test.rid)
        self.service = test.serve(own=True)

    def restart(self):
        self.service.stop()
        self.service = self.test.serve(own=True)

    def body(self):
        path = reviewlib.notes_path(self.request_path, self.index)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"notes": []}

    def load(self, _):
        state = self.test.page_state(self.test.get_page(self.service)[2])
        return state["view"], state["saved"]

    def post(self, message):
        return self.test.post(self.service, message)[0]

    def listen(self, view):
        tail = f"/events?view={view}" if view else "/events"
        stream = EventStream(self.service.port, self.test.path(tail=tail))
        told = []
        try:
            stream.wait_for(lambda m: told.append(m) or m.get("type") == "move-proposal", 0.12)
        finally:
            stream.close()
        return told


class ModelPage:
    """One open page: the notes it shows, what it posts and what it takes from the host."""

    def __init__(self, walk, older=False):
        self.walk, self.older = walk, older
        self.view, saved = walk.host.load(walk.rng)
        self.notes = [copy.deepcopy(n) for n in saved["notes"]]
        self.loaded = [n["id"] for n in self.notes]
        self.rev = self.saved_rev = 0
        self.saved_at, self.heard, self.posted = {}, {}, []
        self.anchors = {n["id"]: n["anchor"]["card_id"] for n in self.notes}
        self.dismissed = set()
        # The copies of each note that may be the one stored, the last known one first, each with its rev.
        self.copies = {n["id"]: [(None, copy.deepcopy(n))] for n in self.notes}

    def find(self, note_id):
        return next((n for n in self.notes if n["id"] == note_id), None)

    def live(self):
        return [n for n in self.notes if not n["deleted"]]

    def message(self, message):
        """`message` as the page's script sends it."""
        if self.older:
            return message
        message = {**message, "view": self.view}
        if message["type"] == "notes":
            return {**message, "loaded": self.loaded, "changed": self.name_changes(message)}
        names = message["notes"] if message["type"] == "send" else [message["note"]]
        return {**message, "loaded": self.loaded, "of": [n for n in self.posted if n["id"] in names]}

    def name_changes(self, message):
        changed = {}
        for note in message["notes"]:
            held = self.copies.setdefault(note["id"], [None])
            if held[0]:
                changed[note["id"]] = [k for k in note if k not in ("id", "messages", "removed", "proposal")
                                       and any(one.get(k) != note[k] for _, one in held)]
            held.append((message["rev"], copy.deepcopy(note)))
        return changed

    def confirm(self, rev):
        self.saved_rev = max(self.saved_rev, rev)
        for note_id, held in self.copies.items():
            at = [one and one[0] for one in held]
            if rev in at:
                self.copies[note_id] = held[at.index(rev):]

    def commit(self, fate="reaches"):
        """Post every note. The save `reaches` the service, is `lost`, comes `twice`,
        is `unheard` (stored, its answer lost) or comes `late`."""
        self.rev += 1
        for note in self.notes:
            self.saved_at.setdefault(note["id"], self.rev)
        self.posted = copy.deepcopy(self.notes)
        message = self.message({"type": "notes", "rev": self.rev, "notes": self.posted})
        if fate == "late":
            self.walk.late.append((self, message))
        for _ in range({"lost": 0, "late": 0, "twice": 2}.get(fate, 1)):
            status = self.walk.deliver(self, message)
            if status == 200 and fate != "unheard":
                self.confirm(message["rev"])

    def is_saved(self):
        return self.saved_rev >= self.rev

    def is_anothers(self, note, entry):
        if self.older or note["id"] in self.loaded:
            return False
        words = humans(entry["messages"]) + humans(entry.get("removed", []))
        own = humans(note["messages"]) + humans(note.get("removed", []))
        return not set(own) & set(words) and bool(own or not self.copies.get(note["id"], [None])[0])

    def receive(self, message):
        if message["type"] == "replies":
            for entry in message["notes"]:
                self.heard[entry["id"]] = entry
                note = self.find(entry["id"])
                if note is None or self.is_anothers(note, entry):
                    continue
                held = {key_of(m) for m in note["messages"] + note.get("removed", [])}
                fresh = [copy.deepcopy(m) for m in entry["messages"] if key_of(m) not in held]
                note["messages"] = sorted(note["messages"] + fresh, key=lambda m: m["at"])
                if entry.get("proposal"):
                    self.offer(note, entry["proposal"]["card_id"])
        elif message["type"] == "move-proposal":
            note, entry = self.find(message["note"]), self.heard.get(message["note"])
            if note and not (entry and self.is_anothers(note, entry)):
                self.offer(note, message["card_id"])

    def offer(self, note, card):
        if not note["deleted"] and (note["id"], card) not in self.dismissed:
            note["proposal"] = {"card_id": card, "at": None}


class Walk:
    """One random walk, and what must be in the file after each step of it."""

    def __init__(self, host, seed, pages=None, older=None, steps=STEPS, bare=True, at_once=False):
        """With `bare` False Compass writes to no mark without words, no page shows such
        a mark of its own to be judged at the end, and beside an older page, which knows a note by its card,
        its quote and its first message, each mark has a quote and no message is deleted:
        an older page can leave a second copy of a mark that has no words. With `at_once` each note
        has its words from its first save."""
        self.host, self.rng, self.steps = host, random.Random(seed), steps
        self.bare, self.at_once = bare, at_once
        self.count, self.log, self.late = 0, [], []
        # The words the service took, those whose deletion it took, and their time.
        self.stored, self.gone, self.text_at = set(), set(), {}
        self.cards, self.drafts = {}, {}
        self.pages = [ModelPage(self) for _ in range(pages or self.rng.randint(1, 3))]
        if self.rng.random() < 0.3 if older is None else older:
            self.pages[-1] = ModelPage(self, older=True)
            self.pages[-1].view = ""
            host.restart()

    def next(self):
        self.count += 1
        return self.count

    def stamp(self):
        return (START + timedelta(milliseconds=self.next())).isoformat(timespec="microseconds")

    # -- what the service is told ------------------------------------------

    def deliver(self, page, message):
        status = self.host.post(message)
        if status == 200 and message["type"] == "notes":
            for note in message["notes"]:
                self.take_note(page, note)
        elif status == 200:
            # A copy that came along is stored only when the file holds no save of its note.
            self.stored |= {m["text"] for n in message.get("of", []) for m in n["messages"]} & set(self.texts())
            for note in message.get("of", []):
                self.cards.setdefault(note["uid"], note["anchor"]["card_id"])
        return status

    def take_note(self, page, note):
        self.stored |= {m["text"] for m in note["messages"] if m["author"] == "human"}
        self.gone |= {self.text_at[entry["at"]] for entry in note.get("removed", [])}
        card = note["anchor"]["card_id"]
        if page.anchors.get(note["id"]) != card:
            page.anchors[note["id"]] = self.cards[note["uid"]] = card

    # -- the steps -----------------------------------------------------------

    def step(self):
        name, page = self.rng.choice(self.steps), self.rng.choice(self.pages)
        self.log.append(f"{name} p{self.pages.index(page)}")
        getattr(self, name)(page)
        self.check(self.log[-1])

    def fate(self):
        fate = self.rng.choice(("reaches",) * 6 + ("lost", "lost", "twice", "unheard", "late"))
        self.log[-1] += f" {fate}"
        return fate

    def pick(self, page):
        note = self.rng.choice(page.live() or [None])
        self.log[-1] += f" {note and (note['id'], note['uid'])}"
        return note

    def draw(self, page):
        uid, plain = f"u{self.next()}", not self.bare and any(p.older for p in self.pages)
        ids = [int(n["id"][1:]) for n in page.notes]
        note = {"id": f"n{max(ids, default=0) + 1}", "kind": "note", "uid": uid, "resolved": False, "deleted": False,
                "messages": [], "anchor": {"card_id": "c1", "quote": self.rng.choice((uid if plain else "", uid)),
                                           "share": {"x": self.next(), "y": 0, "w": 1, "h": 1}}}
        page.notes.append(note)
        self.log[-1] += f" {note['id'], uid}"
        return note

    def write(self, page, note):
        text = f"{note['uid']}:{self.next()}"
        at = self.stamp()
        self.text_at[at] = text
        note["messages"] = note["messages"] + [{"author": "human", "at": at, "text": text}]
        self.post_draft(page, note, "")

    def post_draft(self, page, note, text):
        """A page posts one only for a note it has posted, an older page only once its
        notes are saved: before that the service cannot tell which note it means."""
        if note["id"] not in {*page.loaded, *page.saved_at} or (page.older and not page.is_saved()):
            return
        if self.deliver(page, page.message({"type": "draft", "note": note["id"], "text": text})) == 200:
            self.drafts[note["uid"]] = text

    def mark(self, page):
        """A mark with no words yet. The service tells such a mark of an older page
        by its place alone, so an older page gives each of its notes words at once."""
        if page.older:
            return self.note(page)
        self.draw(page)
        page.commit(self.fate())

    def note(self, page):
        note = self.draw(page)
        if not (page.older or self.at_once):
            page.commit(self.fate())
        self.write(page, note)
        page.commit(self.fate())

    def say(self, page):
        note = self.pick(page)
        if note:
            self.write(page, note)
            page.commit(self.fate())

    def delete_message(self, page):
        if not self.bare and any(p.older for p in self.pages):
            return
        note = self.pick(page)
        said = [m for m in note["messages"] if m["author"] == "human"] if note else []
        if len(said) > page.older:
            message = self.rng.choice(said)
            note["messages"] = [m for m in note["messages"] if m is not message]
            note["removed"] = [*note.get("removed", []), {k: message[k] for k in ("author", "at")}]
            page.commit(self.fate())

    def delete_note(self, page):
        note = self.pick(page)
        if note and self.rng.random() < 0.5:
            note["deleted"] = True
            self.post_draft(page, note, "")
            page.commit(self.fate())

    def move(self, page):
        note = self.pick(page)
        if note:
            note["anchor"] = {**note["anchor"], "card_id": f"c{self.next()}"}
            page.commit(self.fate())

    def resolve(self, page):
        note = self.pick(page)
        if note:
            note["resolved"] = not note["resolved"]
            page.commit(self.fate())

    def draft(self, page):
        note = self.pick(page)
        if note:
            self.post_draft(page, note, f"{note['uid']}:draft{self.next()}")

    def stored_note(self):
        note = self.rng.choice([n for n in self.host.body()["notes"] if not n["deleted"]
                                and (self.bare or humans(n["messages"]))] or [None])
        self.log[-1] += f" file {note and (note['id'], note['uid'])}"
        return note

    def reply(self, _):
        note = self.stored_note()
        if note:
            reviewlib.reply(self.host.request_path, note["id"], f"{note['uid']}:reply{self.next()}")

    def propose(self, _):
        note = self.stored_note()
        if note:
            with mock.patch.object(reviewlib, "_append_message", lambda *_: None):
                reviewlib.propose_move(self.host.request_path, note["id"], f"{note['uid']}:card{self.next()}")

    def accept(self, page):
        offered = [n for n in page.live() if n.get("proposal")]
        if offered and (page.is_saved() or not page.older):
            note = self.rng.choice(offered)
            card = note.pop("proposal")["card_id"]
            note["anchor"] = {**note["anchor"], "card_id": card}
            page.dismissed.add((note["id"], card))
            if self.deliver(page, page.message({"type": "move-accepted", "note": note["id"], "card_id": card})) == 200:
                self.cards[note["uid"]] = page.anchors[note["id"]] = card
            page.commit(self.fate())

    def send(self, page):
        notes = [n for n in page.live() if n["messages"]]
        if not notes:
            return
        message = {"type": "send", "n": 1, "at": self.stamp(), "notes": [n["id"] for n in notes]}
        if self.deliver(page, page.message(message)) != 200:
            page.commit()
            if self.deliver(page, page.message(message)) != 200:
                raise Broken("a send of saved notes is refused")
        missing = {m["text"] for n in notes for m in n["messages"] if m["author"] == "human"} - self.gone - set(self.texts())
        if missing and not page.older:
            raise Broken(f"a send was taken while no file holds {missing}")

    def hear(self, page):
        if not page.older or page.is_saved():
            for message in self.host.listen(page.view):
                page.receive(message)

    def arrive(self, _):
        if self.late:
            page, message = self.late.pop(self.rng.randrange(len(self.late)))
            if self.deliver(page, message) == 200:
                page.confirm(message["rev"])

    def reload(self, page):
        """The page saves and is loaded again; its saves still on the way may come later."""
        if not page.older:
            page.commit()
            self.pages[self.pages.index(page)] = ModelPage(self)

    def restart(self, _):
        self.host.restart()

    def save(self, page):
        page.commit(self.fate())

    # -- the judge ------------------------------------------------------------

    def texts(self):
        return [m["text"] for n in self.host.body()["notes"] for m in n["messages"]]

    def check(self, step):
        body = self.host.body()

        def say(what):
            raise Broken(f"after {step!r}: {what}")

        for uid, times in Counter(n["uid"] for n in body["notes"]).items():
            if times > 1:
                say(f"the note {uid} is in the file {times} times")
        for note in body["notes"]:
            for message in note["messages"]:
                if owner_of(message["text"]) != note["uid"]:
                    say(f"the words {message['text']} are in the note {note['uid']}")
        texts = Counter(m["text"] for n in body["notes"] for m in n["messages"])
        for text in self.stored - self.gone:
            if texts[text] != 1:
                say(f"the words {text} are in the file {texts[text]} times")
        for text in self.gone:
            if texts[text]:
                say(f"the deleted words {text} are back")
        ids = {n["id"]: n["uid"] for n in body["notes"]}
        held = {ids.get(note_id): text for note_id, text in body.get("drafts", {}).items()}
        for uid in {*held, *self.drafts}:
            if held.get(uid, "") != self.drafts.get(uid, ""):
                say(f"the draft of {uid} is {held.get(uid)!r}, typed was {self.drafts.get(uid)!r}")
        for number, page in enumerate(self.pages):
            for note in page.notes:
                strange = [m["text"] for m in note["messages"] if owner_of(m["text"]) != note["uid"]]
                if note.get("proposal") and owner_of(note["proposal"]["card_id"]) != note["uid"]:
                    strange.append(note["proposal"]["card_id"])
                if strange:
                    say(f"page {number} shows {strange} in its note {note['id']} ({note['uid']})")

    def check_places(self):
        for note in self.host.body()["notes"]:
            want = self.cards[note["uid"]]
            if note["anchor"]["card_id"] != want:
                raise Broken(f"the note {note['uid']} is on {note['anchor']['card_id']}, was put on {want}")

    def settle(self):
        """Every page saves and hears once more, and then shows what the file holds."""
        for page in self.pages:
            page.commit()
        for page in self.pages:
            self.log.append(f"settle p{self.pages.index(page)}")
            page.commit()
            self.hear(page)
            self.check("settle")
        body = {n["uid"]: n for n in self.host.body()["notes"]}
        for number, page in enumerate(self.pages):
            for note in page.notes:
                if page.older or not (self.bare or humans(note["messages"])):
                    continue
                want = {m["text"] for m in body[note["uid"]]["messages"]} - self.gone
                shown = {m["text"] for m in note["messages"]} - self.gone
                if want != shown:
                    raise Broken(f"page {number} shows {shown} in {note['uid']}, the file holds {want}")

    def run(self, steps):
        try:
            for _ in range(steps):
                self.step()
            self.settle()
        except Broken as broken:
            raise AssertionError(f"{broken}; the walk was: {' | '.join(self.log)}") from None


class NotesOfOpenPages(unittest.TestCase):
    def walk(self, seeds, length, **options):
        with tempfile.TemporaryDirectory() as folder:
            for seed in seeds:
                with self.subTest(seed=seed):
                    (Path(folder) / str(seed)).mkdir()
                    Walk(DirectHost(Path(folder) / str(seed)), seed, **options).run(length)

    def test_every_word_stays_in_its_own_note_whatever_the_pages_and_the_service_do(self):
        """Adversarial where: a save that comes twice, late or after a restart, or a
        second page that numbers its notes alike, moves, doubles or drops a word, a
        draft or an answer."""
        self.walk(range(1, 31), 30, older=False)

    def test_every_word_stays_in_its_own_note_beside_a_page_of_an_older_version(self):
        """Adversarial where: a save that says nothing of the page it comes from is taken for
        one of a named page, or its notes for those of another page."""
        self.walk(range(31, 51), 30, older=True, bare=False)

    def test_the_words_of_a_page_the_file_no_longer_names_stay_in_its_own_notes(self):
        """Adversarial where: more pages were loaded than the file and the service
        remember, and a page still open is taken for one that never saved."""
        with mock.patch.object(reviewlib, "PAGES_KEPT", 2), mock.patch.object(reviewserve, "VIEWS_HELD", 2):
            self.walk(range(101, 121), 30, pages=3, older=False, bare=False, at_once=True,
                      steps=tuple(s for s in STEPS if s not in ("mark", "delete_message")))


class NotesOfAServedPage(ServeProject):
    def test_every_word_stays_in_its_own_note_through_the_service_itself(self):
        """Adversarial where: the page's state, its address or its event stream name
        another page load than its messages do."""
        for seed in range(1, 3):
            with self.subTest(seed=seed):
                reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX).write_text('{"notes": []}', encoding="utf-8")
                host = HttpHost(self)
                Walk(host, seed, bare=False).run(20)
                host.service.stop()


if __name__ == "__main__":
    unittest.main()
