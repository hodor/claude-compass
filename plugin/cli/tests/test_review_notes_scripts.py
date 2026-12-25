"""Random walks with the scripts a person's tab runs: the note layer (`notes.js`), the script
of a served page (`HOST_SCRIPT`) and that of the review bar (`RELAY_SCRIPT`), under Node, on
the service's own message handler.

The walk is that of `test_review_notes_model.py`, with a tracer field on every note. A post
is stored, refused, lost on the way, stored with its answer lost, or held for some steps; the
service goes away and comes back; a page's file changes, so the bar loads a new copy of the page
when nothing waits and, some steps later, puts it in the page's place or keeps the page. After each step no word may be in two notes or in another one, and a note that
the page calls Saved has its words in the file. The cursor that a page hands to its new copy
comes to the same note or to none. At the end, once the bar made its posts again,
every word that was written is in the file, on every page that shows its note, and, unless the
service went away in between, each note is where it was last put.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests import test_review_notes_model as model  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402

NODE = shutil.which("node")
PLUGIN = Path(__file__).resolve().parents[2]
STEPS = ("note", "note", "mark", "say", "say", "say", "draft", "draft", "delete_message", "delete_note", "move", "move", "resolve",
         "reply", "reply", "propose", "accept", "send", "hear", "hear", "hear", "tick", "tick", "tick", "release", "leave", "back",
         "back", "restart", "change_file", "change_file", "reload")

DRIVER = PAGE_IN_BAR + r"""
const fs = require("fs"), path = require("path"), Module = require("module");
function loadLayers(plugin) {
  const file = path.join(plugin, "obsidian", "tests", "test_notes.js");
  const source = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
  const end = source.indexOf("\n// ---- drawing marks ----");
  if (end < 0) throw new Error("test_notes.js no longer holds the page this file draws on");
  const compiled = new Module(file, module);
  compiled.filename = file;
  compiled.paths = Module._nodeModulePaths(path.dirname(file));
  compiled._compile(source.slice(0, end).replace('require("node:test")', "{ describe() {}, it() {} }") +
    "\nmodule.exports = { kit, startLayer, cardAreas };", file);
  return compiled.exports;
}
const kinds = JSON.parse(fs.readFileSync(process.env.KINDS, "utf8")).map((k) => ({ ...k, ...loadLayers(k.plugin), asks: k.relay.includes("compassWritten") }));
const pages = new Map(), asked = new Map();
let asks = 0;
const say = (m) => process.stdout.write(JSON.stringify(m) + "\n");
const { cardAreas, kit } = kinds[0];
const AREA = cardAreas();
const spots = [["c1", AREA.first], ["c1", AREA.far], ["c2", AREA.inPicOnly], ["c2", AREA.c2text], ["c3", AREA.c3text]];
const threads = (p) => kit.descendants(p.layer.doc.body).filter((e) => e.getAttribute("role") === "comment");
const thread = (p, id) => threads(p).find((e) => e.getAttribute("data-note-id") === id);
const inside = (p, id, test) => kit.descendants(thread(p, id)).filter(test);
const hasClass = (e, name) => e.classList && e.classList.contains(name);
function press(p, id, name) {
  const button = inside(p, id, (e) => e.localName === "button" && kit.visibleText(e).trim() === name)[0];
  if (button) button.click();
  return !!button;
}
const field = (p, id) => inside(p, id, (e) => e.localName === "textarea")[0];
const ops = {
  open(a) {
    const kind = kinds[a.kind];
    const p = { asked: 0, held: null, written: null };
    p.bar = pageInBar({ host: kind.host, relay: kind.relay, state: a.state, fetch: (url, init) => new Promise((resolve, reject) => {
      asks += 1; p.asked += 1;
      asked.set(asks, { p, resolve, reject });
      say({ ask: asks, page: a.page, message: init.body ? JSON.parse(init.body) : { type: "ping" } });
    }) });
    // The bar notes what the page wrote so far when the page asks for its new copy.
    p.bar.barWindow.addEventListener("message", (event) => {
      if (event.data.type === "compass-reload") p.written = kind.asks ? p.bar.barWindow.compassWritten(p.bar.frame) : 0;
    });
    p.layer = kind.startLayer({ options: { saved: a.state.saved, sends: a.state.sends || 0, host: { post: (m) => p.bar.layer.post(m) } } });
    p.bar.layer.listen((m) => p.layer.layer.receive(m));
    pages.set(a.page, p);
  },
  draw(a, p) { const [card, area] = spots[a.spot]; return p.layer.layer.draw({ cardId: card, area }); },
  say(a, p) { p.layer.layer.say(a.id, a.text); },
  drop(a, p) { return press(p, a.id, "Delete note"); },
  unsay(a, p) { const all = inside(p, a.id, (e) => hasClass(e, "cn-msg-delete")); if (all.length) all[a.at % all.length].click(); },
  move(a, p) { const [, area] = spots[a.spot]; p.layer.layer.placeMark(a.id, area); },
  resolve(a, p) { return press(p, a.id, "Resolve") || press(p, a.id, "Reopen"); },
  type(a, p) { kit.type(field(p, a.id), a.text); },
  accept(a, p) { return press(p, a.id, "Accept move"); },
  send(a, p) { const b = kit.descendants(p.layer.doc.body).find((e) => e.localName === "button" && /^Send to Compass/.test(kit.accName(e))); if (b && !b.disabled) b.click(); },
  tell(a, p) { const s = p.bar.sources.at(-1); if (s && !s.closed) for (const m of a.messages) s.onmessage({ data: JSON.stringify(m) }); },
  away(a, p) { const s = p.bar.sources.at(-1); if (s && !s.closed) s.onerror(); },
  back(a, p) { const s = p.bar.sources.at(-1); if (s && !s.closed) s.onopen(); },
  tick(a, p) { for (const t of p.bar.barTimers.splice(0)) t.fn(); },
  release(a, p) { const h = p.held; p.held = null; if (h) { p.asked += 1; h(a.reply); } },
  leave(a, p) { p.bar.leave(); },
  async swap(a, p) {
    const written = p.written;
    p.written = null;
    // A bar of an older version puts the new copy in the page's place without asking.
    if (!p.bar.barWindow.compassLeave) return "goes";
    return new Promise((done) => p.bar.barWindow.compassLeave(p.bar.frame, written, () => done("goes"), () => done("stays")));
  },
  // The field of a note that has the cursor, as the page hands it to its new copy, and the note of
  // the new copy that gets the cursor.
  hold(a, p) {
    if (!thread(p, a.id) || !p.layer.layer.heldField) return null;
    field(p, a.id).focus();
    return p.layer.layer.heldField();
  },
  give(a, p) {
    p.layer.layer.receive({ type: "field-go", field: a.field, focus: true });
    const at = p.layer.doc.activeElement;
    return threads(p).filter((e) => kit.descendants(e).includes(at)).map((e) => e.getAttribute("data-note-id"))[0] || null;
  },
  look() {},
};
function answer(entry, reply) {
  entry.p.asked -= 1;
  if (reply.hold) { entry.p.held = (later) => answer(entry, later); return; }
  if (reply.status === 0) entry.reject(new TypeError("Failed to fetch"));
  else entry.resolve({ status: reply.status, ok: reply.status === 200,
    json: () => (reply.cut ? Promise.reject(new SyntaxError("cut off")) : Promise.resolve(reply.body)) });
}
async function quiet(p) {
  do { await settle(); while (p.asked > 0) await new Promise((r) => setTimeout(r, 0)); await settle(); } while (p.asked > 0);
}
function look(p) {
  const notes = {};
  for (const e of threads(p)) {
    const id = e.getAttribute("data-note-id");
    notes[id] = { words: inside(p, id, (x) => x.className === "cn-text").map((x) => x.textContent), typed: field(p, id).value,
      save: e.getAttribute("data-save"), offer: inside(p, id, (x) => hasClass(x, "cn-proposal") && !x.hidden).length > 0 };
  }
  return { notes, box: p.bar.box(), waits: p.bar.barTimers.length, held: !!p.held,
    asks: p.written !== null };
}
require("readline").createInterface({ input: process.stdin }).on("line", async (line) => {
  const a = JSON.parse(line);
  if (a.ask) { const entry = asked.get(a.ask); asked.delete(a.ask); answer(entry, a); return; }
  let out = null;
  try {
    if (a.op !== "open" && a.now) pages.get(a.page).layer.clock.set(a.now);
    out = await ops[a.op](a, pages.get(a.page));
    const p = pages.get(a.page);
    await quiet(p);
    say({ done: true, out: out === undefined ? null : out, look: look(p) });
    if (a.op === "leave") pages.delete(a.page);
  } catch (e) { say({ done: true, error: String(e.stack) }); }
});
"""


def read_script(path, name):
    """The script `name` of the source file `path`, as a page or a bar of that version runs it."""
    return re.search(rf'^{name} = r"""(.*?)^"""', path.read_text(encoding="utf-8"), re.S | re.M).group(1)


def kind_of(plugin):
    cli = Path(plugin) / "cli"
    return {"plugin": str(plugin), "host": read_script(cli / "reviewserve.py", "HOST_SCRIPT"),
            "relay": read_script(cli / "review_surfaces" / "web.py", "RELAY_SCRIPT")}


class Tabs:
    """The Node process that runs the scripts of every open tab."""

    def __init__(self, folder, kinds=()):
        ours = {"plugin": str(PLUGIN), "host": reviewserve.HOST_SCRIPT, "relay": web.RELAY_SCRIPT}
        described = Path(folder) / "kinds.json"
        described.write_text(json.dumps([ours, *kinds]), encoding="utf-8")
        script = Path(folder) / "driver.js"
        script.write_text(DRIVER, encoding="utf-8")
        self.node = subprocess.Popen([NODE, str(script)], env=dict(os.environ, KINDS=str(described)), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True, encoding="utf-8")

    def write(self, message):
        self.node.stdin.write(json.dumps(message) + "\n")
        self.node.stdin.flush()

    def run(self, take, **step):
        """Do one step in a tab; `take(message)` answers each post its bar makes."""
        self.write(step)
        while True:
            line = self.node.stdout.readline()
            if not line:
                raise RuntimeError("the tabs ended")
            told = json.loads(line)
            if "ask" in told:
                self.write({"ask": told["ask"], **take(told["message"])})
            elif told.get("error"):
                raise RuntimeError(told["error"])
            else:
                return told["out"], told["look"]

    def close(self):
        self.node.stdin.close()
        try:
            self.node.wait(5)
        except subprocess.TimeoutExpired:
            # A walk that ended while a post waited for its answer leaves the process waiting too.
            self.node.kill()
            self.node.wait(20)
        self.node.stdout.close()


def place_of(note):
    """The place of a note as the person set it."""
    return json.dumps({k: v for k, v in note["anchor"].items() if k not in ("slide_id", "spot") and v}, sort_keys=True)


class Tab:
    """One open page of the walk."""

    count = 0

    def __init__(self, walk, kind=0):
        Tab.count += 1
        self.key, self.walk, self.kind = Tab.count, walk, kind
        self.view, saved = walk.host.load(walk.rng)
        self.uids = {n["id"]: n["uid"] for n in saved["notes"]}
        self.told = {n["id"]: {"place": place_of(n), "resolved": n["resolved"]} for n in saved["notes"]}
        # `copy` is the new copy of the page that has loaded and is not shown yet.
        self.typed, self.waiting, self.stale, self.copy = {}, None, False, None
        # The half typed texts the page was loaded with and those typed on it.
        self.had = {*(saved.get("drafts") or {}).values(), saved.get("draft") or ""}
        # The half typed texts that the file held for a note since then.
        self.had_stored = set(self.had)
        state = {"saved": {k: saved.get(k) for k in ("notes", "drafts", "draft", "draft_note", "status")}, "page": "b" * 64}
        if kind == 0:
            state["view"] = self.view
        else:
            self.view = ""
        self.do("open", state=state, kind=kind)

    def do(self, op, **step):
        self.walk.count += 1
        if op == "type":
            self.had.add(step["text"])
        now = int(model.START.timestamp() * 1000) + 500 * 86400000 + self.walk.count * 100000
        out, self.look = self.walk.tabs.run(self.take, op=op, page=self.key, now=now, **step)
        return out

    def live(self):
        return sorted(self.look["notes"])

    def is_quiet(self):
        """Whether nothing this tab wrote waits to be stored, as the person sees it."""
        return (not self.look["waits"] and not self.look["held"] and self.look["box"] is None
                and all(n["save"] == "saved" for n in self.look["notes"].values()))

    def take(self, message):
        """Answer one post of the bar as `walk.fate` says."""
        for note in [*message.get("of", []), *(message["notes"] if message["type"] == "notes" else [])]:
            if note["id"] not in self.uids:
                self.uids[note["id"]] = f"u{self.walk.next()}"
            note["uid"] = self.uids[note["id"]]
            for said in note["messages"]:
                self.walk.text_at[(said["author"], said["at"])] = said["text"]
        if message["type"] == "ping":
            return {"status": 0 if self.walk.down else 200, "body": {}}
        fate = self.walk.fate(message)
        if fate == "refused":
            return {"status": self.walk.rng.choice((409, 503)), "body": {"error": "refused"}}
        if fate == "lost":
            return {"status": 0}
        if fate in ("held", "answer held"):
            self.waiting = (message, self.store(message) if fate == "answer held" else None)
            return {"hold": True}
        reply = self.store(message)
        return {"status": 0} if fate == "answer lost" else {**reply, "cut": True} if fate == "answer cut" else reply

    def release(self):
        if self.look["held"]:
            message, reply = self.waiting
            self.waiting = None
            reply = {"status": 0} if self.walk.down else reply or self.store(message)
            self.do("release", reply=reply)

    def store(self, message):
        walk = self.walk
        status = walk.host.post(walk.on_the_way(message))
        if status == 200 and message["type"] == "notes":
            for note in message["notes"]:
                walk.stored |= {m["text"] for m in note["messages"] if m["author"] == "human"}
                walk.gone |= {walk.text_at[(e["author"], e["at"])] for e in note.get("removed", [])}
                now, before = {"place": place_of(note), "resolved": note["resolved"]}, self.told.get(note["id"], {})
                self.told[note["id"]] = now
                walk.put.setdefault(note["uid"], {}).update({k: v for k, v in now.items() if before.get(k) != v})
        elif status == 200 and message["type"] == "draft":
            walk.take_draft(self, message)
            body = walk.host.body()
            held = body.get("drafts", {}).get({n["uid"]: n["id"] for n in body["notes"]}.get(self.uids[message["note"]]))
            if held is not None:
                self.had_stored.add(held)
        elif status == 200 and message["type"] == "send":
            missing = {m["text"] for n in message.get("of", []) for m in n["messages"] if m["author"] == "human"} - walk.gone
            if missing - set(walk.texts()):
                raise model.Broken(f"a send was taken while no file holds {missing}")
        return {"status": status, "body": {"type": "saved", "rev": message.get("rev")} if status == 200 else {"error": "refused"}}


class ScriptWalk(model.Walk):
    def __init__(self, host, seed, tabs, pages=None, older=0, steps=STEPS, spoil=False, forgets=True):
        self.host, self.tabs, self.steps, self.spoil = host, tabs, steps, spoil
        self.rng = model.random.Random(seed)
        self.count, self.log, self.down, self.calm = 0, ["start"], False, False
        self.stored, self.gone, self.said, self.text_at = set(), set(), set(), {}
        self.forgets, self.forgot = forgets, False
        self.drafts_by = {}
        # What became of the cursor at each load of a page.
        self.cursors = Counter()
        self.put, self.drafts, self.bare, self.at_once = {}, {}, True, False
        self.pages = [Tab(self) for _ in range(pages or self.rng.randint(1, 3))]
        if older:
            self.pages.append(Tab(self, kind=1))
            host.restart()

    def take_draft(self, page, message):
        """The draft a note has after `message`. One with no text clears what the page itself wrote,
        and of the texts of other pages only one the message lists; a page that lists none clears any."""
        uid, text = page.uids[message["note"]], message["text"]
        never_had = set(message.get("clears", ())) - page.had
        if never_had:
            raise model.Broken(f"the page lists {never_had}, which it was not loaded with and nobody typed on it")
        by_another = self.drafts_by.get(uid) not in (None, page)
        if not text and "clears" in message and by_another and self.drafts.get(uid) not in message["clears"]:
            return
        self.drafts[uid], self.drafts_by[uid] = text, page if text else None

    # -- the way to the service ---------------------------------------------------

    def fate(self, message):
        if self.down:
            return "lost"
        if self.calm:
            return "stored"
        fate = self.rng.choice(("stored",) * 9 + ("refused", "refused", "lost", "answer lost", "answer cut", "held", "answer held"))
        self.log[-1] += f" [{message['type']}{message.get('rev', '')} {fate}]"
        return fate

    def on_the_way(self, message):
        """`message` as it arrives: with `spoil`, some saves of notes name wrong changes."""
        if not self.spoil or message["type"] != "notes" or self.rng.random() < 0.5:
            return message
        ids = [n["id"] for n in self.host.body()["notes"]] + ["n1", "n2", "x"]
        wrong = self.rng.choice((None, 5, [], {}, {i: [] for i in ids}, {i: ["anchor", "resolved", "messages", "id", {}] for i in ids},
                                 {i: "anchor" for i in ids}, {self.rng.choice(ids): ["deleted", "uid"]}))
        message = {k: v for k, v in message.items() if k != "changed"}
        return message if wrong is None else {**message, "changed": wrong}

    # -- the steps ------------------------------------------------------------------

    def step(self):
        super().step()
        self.swap_pages(lambda page: self.rng.random() < 0.4)

    def swap_pages(self, decides):
        """Load a new copy for each page that asks for one, and where `decides(page)` let the bar
        put it in the page's place."""
        for page in list(self.pages):
            if page.look["asks"] and not page.copy and not self.down:
                page.copy = Tab(self, page.kind)
            if page.copy and decides(page):
                went = page.do("swap")
                self.log.append(f"p{self.pages.index(page)} {went}")
                if went == "goes":
                    self.load_again(page)
                else:
                    page.copy.do("leave")
                    page.copy = None

    def load_again(self, page):
        """The page is loaded again: nothing that was written on it may be only there."""
        texts, body = set(self.texts()), self.host.body()
        ids = {n["uid"]: n["id"] for n in body["notes"] if not n.get("deleted")}
        for note_id, note in page.look["notes"].items():
            lost = set(note["words"]) - texts - self.gone
            if lost:
                raise model.Broken(f"after {self.log[-1]!r}: {lost} are on no page and in no file")
            uid = page.uids[note_id]
            typed = page.typed.get(note_id)
            if typed and uid in ids and self.last_typist.get(uid) is page and body.get("drafts", {}).get(ids.get(uid)) != typed:
                raise model.Broken(f"after {self.log[-1]!r}: the half typed {typed!r} is on no page and in no file")
        cursor = self.rng.choice(page.live() or [None])
        held = page.do("hold", id=cursor)
        page.do("leave")
        fresh = self.pages[self.pages.index(page)] = page.copy or Tab(self, page.kind)
        if held:
            # A closed note does not take the cursor, which stays where it was.
            given, uid = fresh.do("give", field=held), page.uids[held["note"]["id"]]
            self.cursors["kept" if given else "gone"] += 1
            # Nothing tells two empty marks at one place apart.
            shown = fresh.look["notes"].get(given) or {}
            alike = given and not (held["text"] or held["note"]["words"] or shown["typed"] or shown["words"])
            if alike and fresh.uids[given] != uid:
                self.cursors["in another empty mark at the same place"] += 1
            elif given and fresh.uids[given] != uid:
                raise model.Broken(f"after {self.log[-1]!r}: the cursor went from {uid} with {held} to {fresh.uids[given]}")
            if given and held["text"] and shown["typed"] != held["text"]:
                self.cursors["other text"] += 1
            if not given and any(fresh.uids[i] == uid for i in fresh.look["notes"]):
                self.cursors["gone though the note is there"] += 1

    last_typist = None

    def choose(self, page):
        note_id = self.rng.choice(page.live() or [None])
        self.log[-1] += f" {note_id and (note_id, page.uids.get(note_id))}"
        return note_id

    def mark(self, page):
        note_id = page.do("draw", spot=self.rng.randrange(5))
        self.log[-1] += f" {note_id}"
        # A post the bar still holds back has not named the note.
        page.uids.setdefault(note_id, f"u{self.next()}")
        return note_id

    def write(self, page, note_id):
        text = f"{page.uids[note_id]}:{self.next()}"
        self.said.add(text)
        page.typed[note_id] = ""
        # What is said in a note clears its one draft, whichever page it was typed on.
        self.last_typist = {**(self.last_typist or {}), page.uids[note_id]: page}
        page.do("say", id=note_id, text=text)

    def note(self, page):
        self.write(page, self.mark(page))

    def say(self, page):
        note_id = self.choose(page)
        if note_id:
            self.write(page, note_id)

    def draft(self, page):
        note_id = self.choose(page)
        if note_id:
            uid = page.uids[note_id]
            page.typed[note_id] = f"{uid}:draft{self.next()}"
            self.last_typist = {**(self.last_typist or {}), uid: page}
            page.do("type", id=note_id, text=page.typed[note_id])

    def delete_message(self, page):
        note_id = self.choose(page)
        if note_id:
            before = set(page.look["notes"][note_id]["words"])
            page.do("unsay", id=note_id, at=self.rng.randrange(9))
            self.said -= before - set(page.look["notes"][note_id]["words"])

    def delete_note(self, page):
        note_id = self.choose(page)
        if note_id and self.rng.random() < 0.4:
            page.typed[note_id] = ""
            page.do("drop", id=note_id)

    def move(self, page):
        note_id = self.choose(page)
        if note_id:
            page.do("move", id=note_id, spot=self.rng.randrange(5))

    def resolve(self, page):
        note_id = self.choose(page)
        if note_id:
            page.do("resolve", id=note_id)

    def propose(self, _):
        note = self.stored_note()
        if note:
            with mock.patch.object(reviewlib, "_append_message", lambda *_: None):
                reviewlib.propose_move(self.host.request_path, note["id"], self.rng.choice(("c1", "c2", "c3")))

    def accept(self, page):
        offered = [i for i, n in page.look["notes"].items() if n["offer"]]
        if offered:
            page.do("accept", id=self.rng.choice(offered))

    def send(self, page):
        typed = {i: n["typed"] for i, n in page.look["notes"].items() if n["typed"]}
        if self.said & set(typed.values()):
            # Another tab said the draft that this one still shows: a send here says it once more.
            return
        page.do("send")
        for note_id, text in typed.items():
            if not page.look["notes"][note_id]["typed"]:
                # Send says what is half typed.
                self.said.add(text)
                page.typed[note_id] = ""
                self.last_typist = {**(self.last_typist or {}), page.uids[note_id]: page}

    def hear(self, page):
        if not self.down and not page.stale:
            page.do("tell", messages=self.host.listen(page.view))

    def tick(self, page):
        page.do("tick")

    def release(self, page):
        page.release()

    def leave(self, _):
        if not self.down and self.rng.random() < 0.4:
            self.down = True
            for page in self.pages:
                page.do("away")
                if page.copy:
                    page.copy.do("away")

    def back(self, _):
        if self.down:
            self.down = False
            if self.forgets:
                self.forgot = True
                self.host.restart()
            for page in self.rng.sample(self.pages, len(self.pages)):
                page.do("back")
            for page in self.pages:
                if page.copy:
                    page.copy.do("back")

    def restart(self, page):
        self.leave(page)
        self.back(page)

    def change_file(self, page):
        if not self.down and not page.stale:
            page.stale = True
            page.do("tell", messages=[{"type": "page-changed"}])

    def reload(self, page):
        """The person loads a page again that says all is saved."""
        if not self.down and page.is_quiet():
            if page.copy:
                page.copy.do("leave")
                page.copy = None
            self.load_again(page)

    # -- the judge ----------------------------------------------------------------------

    def check(self, step):
        shown = self.pages
        self.pages = [model.types.SimpleNamespace(notes=[
            {"id": i, "uid": p.uids[i], "messages": [{"text": t} for t in n["words"]]} for i, n in p.look["notes"].items()])
            for p in shown]
        try:
            super().check(step)
        finally:
            self.pages = shown
        texts = set(self.texts())
        for number, page in enumerate(self.pages):
            for note_id, note in page.look["notes"].items():
                missing = set(note["words"]) - texts - self.gone
                if note["save"] == "saved" and missing:
                    raise model.Broken(f"after {step!r}: page {number} calls {note_id} Saved and no file holds {missing}")
                if note["save"] == "saved" and note["typed"] and note["typed"] not in page.had_stored:
                    raise model.Broken(f"after {step!r}: page {number} calls {note_id} Saved and {note['typed']!r} was never stored")

    def settle(self, places=True):
        """The service answers again, and the bars make their posts again."""
        self.calm = True
        self.log.append("settle")
        self.back(None)
        for _ in range(8):
            for page in list(self.pages):
                page.release()
                page.do("tick")
            self.swap_pages(lambda page: True)
        self.check("settle")
        texts, body = set(self.texts()), {n["uid"]: n for n in self.host.body()["notes"]}
        lost = self.said - texts - self.gone
        if lost:
            raise model.Broken(f"the words {lost} were written and are in no file")
        for number, page in enumerate(self.pages):
            if not page.is_quiet():
                raise model.Broken(f"page {number} still says {page.look}")
            if page.stale:
                raise model.Broken(f"page {number} has changed and was not loaded again")
            self.hear(page)
            for note_id, note in page.look["notes"].items():
                held = body[page.uids[note_id]]
                want = {m["text"] for m in held["messages"]} - self.gone
                if set(note["words"]) - self.gone != want:
                    raise model.Broken(f"page {number} shows {note['words']} in {held['uid']}, the file holds {want}")
        self.check("settle and hear")
        for uid, note in body.items() if places else ():
            now = {"place": place_of(note), "resolved": note["resolved"]}
            if now != self.put[uid]:
                raise model.Broken(f"the state of {uid} is {now}, was put to {self.put[uid]}")


@unittest.skipUnless(NODE, "node is needed to run the scripts of a tab")
class NotesOfRealTabs(unittest.TestCase):
    def walk(self, seeds, length, **options):
        with tempfile.TemporaryDirectory() as folder:
            tabs = Tabs(folder)
            try:
                for seed in seeds:
                    with self.subTest(seed=seed):
                        (Path(folder) / str(seed)).mkdir()
                        walk = ScriptWalk(model.DirectHost(Path(folder) / str(seed)), seed, tabs, **options)
                        try:
                            for _ in range(length):
                                walk.step()
                            # A service that forgot a page whose save it never answered takes that save over
                            # what another tab changed since.
                            walk.settle(places=not options.get("spoil") and not walk.forgot)
                        except model.Broken as broken:
                            raise AssertionError(f"{broken}; the walk was: {' | '.join(walk.log)}") from None
            finally:
                tabs.close()

    def test_words_of_a_person_are_kept_once_and_in_place_when_posts_fail_and_pages_load_again(self):
        """Adversarial where: a post made again is stored beside or over what came after it, a
        page takes another page's note for its own, or one says Saved of words no file holds."""
        self.walk(range(1000, 1030), 30)

    def test_a_save_that_names_the_wrong_changes_loses_and_doubles_no_words(self):
        """Adversarial where: the service trusts the list of changes with the words, or stops on
        a list of another shape."""
        self.walk(range(2000, 2015), 25, spoil=True)

    def test_a_draft_that_was_said_in_one_tab_is_not_said_again_by_another_that_heard_it(self):
        """Adversarial where: both tabs were loaded with the half typed words, and the second one
        shows them as said and still holds them in its field, which its Send says once more."""
        with tempfile.TemporaryDirectory() as folder:
            tabs = Tabs(folder)
            try:
                walk = ScriptWalk(model.DirectHost(Path(folder)), 1, tabs, pages=1)
                walk.calm = True
                first = walk.pages[0]
                note_id = walk.mark(first)
                first.do("type", id=note_id, text="half typed")
                second = Tab(walk)
                first.do("send")
                second.do("tell", messages=walk.host.listen(second.view))
                self.assertEqual(second.look["notes"][note_id]["words"], ["half typed"])
                second.do("send")
                self.assertEqual(walk.texts(), ["half typed"])
            finally:
                tabs.close()


if __name__ == "__main__":
    unittest.main()
