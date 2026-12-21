"""Plays the web review round in a headless browser and records what the human
sees when a send gets no answer.

Each cause is one scenario on a scratch project with its own note service, its
own Compass home and a browser profile of its own (the harness in
`plugin/cli/tests/review_browser.py`, used read only). The human's side is the headless browser
on the review bar; Compass's side is `compass review` run as separate
processes. After each step the probe records, as JSON,

- the page's words: the status line, the hint, the working band, the Send
  button and the character's look and speech,
- the review bar's line, its Finish review button and its note,
- the review's files, and
- whether a waiting command (`compass review --wait`) runs.

`classify` turns the steps of a scenario into a finding: whether the page
stayed busy while no waiting command ran, whether any word on screen said that
nobody listens, and whether the page claimed done while a send was untaken.

The Obsidian host is driven through the Node stand-ins of
`plugin/obsidian/tests/test_main.js`: the script appends one scenario to a copy
of that file whose test registrations do nothing, and runs it with `node`.

    python bench/review-state/live_round.py --headless [--only CAUSE ...] [--out FILE]

It prints one JSON row per cause on its own line and exits 0 when every
scenario ran, 1 when one raised. It never opens a window: the browser is
headless, `COMPASS_NO_LAUNCH` stays set in every process, and every port, home
folder and profile is a scratch one.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TESTS = REPO / "plugin" / "cli" / "tests"
OBSIDIAN_TESTS = REPO / "plugin" / "obsidian" / "tests"
sys.path.insert(0, str(TESTS))

import review_browser as rb  # noqa: E402

NOTE = "Tall plants also shade the path."
SECOND_NOTE = "Then keep the path one metre wide."
REPLY = "The path stays clear: tall plants sit on the north edge of each bed."
TOUR = [
    {"note": "n1", "card": "c-overview", "text": "The overview keeps the path clear. You asked about the path."},
    {"card": "c-finding", "text": "The finding now counts 1 shaded bed. The second count of the log found it."},
]
LISTENING_WORDS = re.compile(r"not listening|nobody|no one|no agent|not running|isn.t listening|no waiting", re.I)
SILENT_SECONDS = 5
OBSIDIAN_ROW = "OBSIDIAN_ROW "

PAGE_SNAPSHOT = """(function(){
  function shown(e){return !!e && !e.hidden && e.offsetParent !== null;}
  function words(e){return shown(e) ? e.textContent.replace(/\\s+/g, ' ').trim() : '';}
  var send = Array.from(D.querySelectorAll('button')).find(function(x){
    return x.textContent.trim() === 'Send to Compass';});
  var character = D.querySelector('.cn-character');
  return {
    status: words(D.querySelector('.cn-status')),
    hint: words(D.querySelector('.cn-hint')),
    band: words(D.querySelector('.cn-band')),
    send_disabled: send ? send.disabled : null,
    look: character ? character.getAttribute('data-look') : null,
    character_words: words(D.querySelector('.cn-character-message')),
    tour: words(D.querySelector('.cn-tour')).slice(0, 80)
  };})()"""

BAR_SNAPSHOT = """(function(){
  function words(e){return e ? e.textContent.replace(/\\s+/g, ' ').trim() : '';}
  var state = document.querySelector('.review-state');
  var finish = document.querySelector('[data-action=done]');
  return {
    state: state ? state.getAttribute('data-state') : null,
    text: words(state),
    note: words(document.querySelector('.done-note')),
    finish_disabled: finish ? finish.disabled : null,
    band: !!document.querySelector('.review-band')
  };})()"""

SEND_NAME = re.compile(r"\.send\.(\d+)\.json$")
TAKEN_NAME = re.compile(r"\.send\.(\d+)\.taken$")


def says_nobody_listens(snapshot):
    """Whether any word the human can read in `snapshot` says that no agent
    listens."""
    page, bar = snapshot.get("page") or {}, snapshot.get("bar") or {}
    spoken = [page.get("status"), page.get("hint"), page.get("band"), page.get("character_words"),
              bar.get("text"), bar.get("note")]
    return any(LISTENING_WORDS.search(text) for text in spoken if isinstance(text, str))


def shows_busy(snapshot):
    """Whether the page or the bar shows Compass as busy with the send: Send
    turned off, the working look, or the bar's working line."""
    page, bar = snapshot.get("page") or {}, snapshot.get("bar") or {}
    return bool(page.get("send_disabled") or page.get("look") == "working"
                or bar.get("state") in ("working", "preparing"))


def claims_done(snapshot):
    """Whether the page says Compass is done."""
    page = snapshot.get("page") or {}
    return str(page.get("status", "")).startswith("Compass is done") or page.get("look") == "done"


def send_numbers(files):
    """The numbers of the sends among the review file names `files`."""
    return sorted(int(m.group(1)) for m in (SEND_NAME.search(name) for name in files) if m)


def untaken_sends(files):
    """The numbers of the sends in `files` that no waiting command has handed
    on."""
    taken = {int(m.group(1)) for m in (TAKEN_NAME.search(name) for name in files) if m}
    return [n for n in send_numbers(files) if n not in taken]


def unanswered(files, status):
    """Whether the newest send of `files` has no done status written after it
    was taken: `status` is the notes file's stored status."""
    numbers = send_numbers(files)
    if not numbers:
        return False
    after = status.get("after_send") if isinstance(status, dict) else None
    answered = (isinstance(status, dict) and status.get("state") == "done" and isinstance(after, int)
                and not isinstance(after, bool) and after >= numbers[-1])
    return not answered


def classify(steps):
    """What the steps of one scenario show. Only steps taken after the send
    (`t` is not None) count, and the busy, bar and Send findings count only the
    steps at which the newest send is unanswered.

    `busy_without_listener_seconds`: the latest `t` at which the page or the
    bar shows Compass busy while no waiting command runs, leaving out a step
    that records the output of a waiting command that just took the send; `says_nobody_listens`: whether
    any word on screen says that no agent listens; `claims_done_while_untaken`:
    whether the page says done over an untaken send;
    `bar_says_ready_while_page_busy`: whether the bar's line is "ready" while
    the page is busy; `send_open_while_unanswered`: whether Send is on while
    the newest send is unanswered; `symptom`: busy at `SILENT_SECONDS` or later
    with no word that nobody listens, or a claim of done over an untaken
    send."""
    busy_for = 0.0
    said = claimed = bar_ready = send_open = False
    for step in steps:
        if step.get("t") is None:
            continue
        said = said or says_nobody_listens(step)
        pending = unanswered(step.get("files", []), step.get("status"))
        page, bar = step.get("page") or {}, step.get("bar") or {}
        if shows_busy(step) and not step.get("waiter_running") and pending and "output" not in step:
            busy_for = max(busy_for, step["t"])
        if claims_done(step) and untaken_sends(step.get("files", [])):
            claimed = True
        if pending and bar.get("state") == "open" and (page.get("send_disabled") or page.get("look") == "working"):
            bar_ready = True
        if pending and page.get("send_disabled") is False:
            send_open = True
    return {
        "busy_without_listener_seconds": round(busy_for, 1),
        "says_nobody_listens": said,
        "claims_done_while_untaken": claimed,
        "bar_says_ready_while_page_busy": bar_ready,
        "send_open_while_unanswered": send_open,
        "symptom": (busy_for >= SILENT_SECONDS and not said) or claimed,
    }


class Probe:
    """One scenario's scratch project, review session and step record."""

    def __init__(self, browser):
        self.browser = browser
        self.project = rb.GardenProject()
        browser.open("about:blank")
        self.session = rb.ReviewSession(self.project, browser)
        self.steps = []
        self.sent_at = None
        self.extra = {}

    # ----- the human's side

    def press_send(self):
        self.session.send()
        self.mark()

    def mark(self):
        """Start the clock the steps' `t` counts from."""
        self.sent_at = time.monotonic()

    def reload_bar(self):
        self.session.open_bar()

    # ----- recording

    def seconds_since_send(self):
        return None if self.sent_at is None else round(time.monotonic() - self.sent_at, 1)

    def files(self):
        folder = self.project.vault / "tmp" / "review"
        rid = self.session.review_id
        return sorted(p.name.replace(rid, "<id>", 1) for p in folder.iterdir() if p.name.startswith(rid))

    def notes_status(self):
        try:
            return self.session.notes_file().get("status")
        except (OSError, ValueError):
            return None

    def waiter_running(self):
        return self.session.waiter is not None and self.session.waiter.poll() is None

    def snap(self, label, at=None, **extra):
        """Record one step: wait until `at` seconds after the send when given,
        then read the page, the bar, the files and the waiter."""
        if at is not None and self.sent_at is not None:
            time.sleep(max(0.0, self.sent_at + at - time.monotonic()))
        try:
            page = self.session.frame_eval(PAGE_SNAPSHOT)
        except RuntimeError:
            page = None
        try:
            bar = self.browser.eval(BAR_SNAPSHOT)
        except RuntimeError:
            bar = None
        step = {"step": label, "t": self.seconds_since_send(), "page": page, "bar": bar, "files": self.files(),
                "status": self.notes_status(), "waiter_running": self.waiter_running()}
        step.update(extra)
        self.steps.append(step)
        return step

    def close(self):
        if self.session.waiter is not None:
            self.session.waiter.kill()
            self.session.waiter.communicate()
        self.browser.open("about:blank")
        self.project.stop_service()
        port = self.project.port
        others = [line for line in self.project.launched() if not line.startswith(f"http://127.0.0.1:{port}/r/")]
        self.project.remove()
        return others

    def cli_status(self):
        """What `compass review --status` prints in the scratch project."""
        return self.project.compass("review", "--status", check=False).stdout.strip().splitlines()


# ----- shared moves

def first_send(probe, take=False):
    """The human draws a note and types its words without saving them, then
    presses Send. With `take` a waiting command runs first and its printed
    output is kept in the probe's `extra`."""
    session = probe.session
    session.open_bar()
    session.draw_note("pic-overview", NOTE)
    if take:
        session.start_wait()
    probe.press_send()
    if take:
        probe.extra["first_wait_output"] = session.wait_output(30).strip().splitlines()[:3]


def ready_for_second_send(probe):
    """Round one is sent, taken, answered and reported done; the human has
    ended the tour and typed more words in the first note."""
    session = probe.session
    first_send(probe, take=True)
    session.compass_round([("n1", REPLY)], TOUR)
    session.frame_wait("!!(F.CompassNotes && D.body.innerText.indexOf('Compass is done') >= 0 && "
                       "D.body.textContent.indexOf(%s) >= 0)" % json.dumps(REPLY), seconds=20,
                       what="the reply and Compass's done status on the open page")
    if session.frame_eval("(function(){var t=D.querySelector('.cn-tour');return !!t&&!t.hidden;})()"):
        session.press_frame_button("End tour")
    session.go_to_card("c-overview")
    if not session.frame_eval("Array.from(D.querySelectorAll('.cn-thread')).some(function(t){"
                              "return !t.hidden && t.textContent.indexOf('shade the path')>=0;})"):
        session.frame_eval("(function(){var b=D.querySelector('[data-note-id=n1]');if(b)b.click();return true;})()")
    session.type_in_note("shade the path", SECOND_NOTE)
    probe.sent_at = None


# ----- the causes

def no_waiting_command_at_send(probe):
    """The human presses Send while no waiting command runs."""
    session = probe.session
    session.open_bar()
    session.draw_note("pic-overview", NOTE)
    probe.snap("note typed, Send not pressed")
    probe.press_send()
    probe.snap("0.5 s after Send", at=0.5)
    probe.snap("3 s after Send", at=3)
    probe.snap("12 s after Send", at=12)
    session.start_wait()
    out = session.wait_output(15)
    probe.snap("a waiting command started and took the send", output=out.strip().splitlines()[:3])


def send_in_the_gap_between_two_waiting_commands(probe):
    """Round one is answered and its waiting command has ended; the human sends
    again before the next waiting command starts."""
    ready_for_second_send(probe)
    probe.snap("round one answered, no waiting command")
    probe.press_send()
    probe.snap("0.5 s after the second Send", at=0.5)
    probe.snap("8 s after the second Send", at=8)
    probe.session.start_wait()
    out = probe.session.wait_output(15)
    probe.snap("the next waiting command started and took the send", output=out.strip().splitlines()[:3])


def earlier_done_held_while_the_new_send_is_untaken(probe):
    """The previous round's done is still stored when the next send waits
    untaken; Compass then reports done without having taken it."""
    ready_for_second_send(probe)
    probe.snap("round one answered, no waiting command")
    probe.press_send()
    probe.snap("0.5 s after the second Send", at=0.5)
    probe.snap("6 s after the second Send", at=6)
    probe.project.compass("review", "--progress", probe.session.review_id, "done", "Ready for your review")
    probe.snap("2 s after a done written over the untaken send", at=probe.seconds_since_send() + 2)
    probe.snap("14 s after the second Send", at=14)


def reload_with_an_untaken_first_send(probe):
    """The human reloads the page while the first send is untaken."""
    session = probe.session
    session.open_bar()
    session.draw_note("pic-overview", NOTE)
    probe.press_send()
    probe.snap("0.5 s after Send", at=0.5)
    probe.reload_bar()
    probe.snap("the page reloaded")
    probe.snap("8 s after Send", at=8)


def reload_with_an_untaken_second_send(probe):
    """The human reloads the page while the second send is untaken and the
    first round's done is still stored."""
    ready_for_second_send(probe)
    probe.press_send()
    probe.snap("0.5 s after the second Send", at=0.5)
    probe.reload_bar()
    probe.snap("the page reloaded")
    probe.snap("8 s after the second Send", at=8)


def waiting_command_took_the_send_and_nobody_answers(probe):
    """A waiting command prints the send and the agent that ran it is gone."""
    first_send(probe, take=True)
    probe.mark()
    probe.snap("0.5 s after the send was printed", at=0.5)
    probe.snap("8 s after the send was printed", at=8)
    probe.snap("20 s after the send was printed", at=20)


def waiting_command_killed_between_its_print_and_its_marker(probe):
    """A waiting command is killed after it printed a send and before it wrote
    the marker that says it took it: the marker is removed by hand and the
    next waiting command starts."""
    first_send(probe, take=True)
    probe.mark()
    probe.snap("0.5 s after the send was printed", at=0.5)
    folder = probe.project.vault / "tmp" / "review"
    for marker in folder.glob(f"{probe.session.review_id}.send.*.taken"):
        marker.unlink()
    probe.snap("the marker removed, as when a kill lands before it is written", at=2)
    probe.session.start_wait()
    again = probe.session.wait_output(15)
    probe.extra["second_wait_output"] = again.strip().splitlines()[:3]
    probe.extra["same_send_printed_twice"] = (probe.extra["first_wait_output"][:1] == again.strip().splitlines()[:1]
                                              and bool(again.strip()))
    probe.snap("the next waiting command printed the same send again", output=again.strip().splitlines()[:3])


def working_status_left_by_a_gone_agent(probe):
    """Compass reports working and nothing follows."""
    first_send(probe, take=True)
    probe.project.compass("review", "--progress", probe.session.review_id, "working", "Answering your notes")
    probe.mark()
    probe.snap("1 s after working was reported", at=1)
    probe.snap("20 s after working was reported", at=20)
    probe.reload_bar()
    probe.snap("the page reloaded")
    probe.extra["status_keys"] = sorted((probe.notes_status() or {}).keys())


CAUSES = {
    "no_waiting_command_at_send": no_waiting_command_at_send,
    "send_in_the_gap_between_two_waiting_commands": send_in_the_gap_between_two_waiting_commands,
    "earlier_done_held_while_the_new_send_is_untaken": earlier_done_held_while_the_new_send_is_untaken,
    "reload_with_an_untaken_first_send": reload_with_an_untaken_first_send,
    "reload_with_an_untaken_second_send": reload_with_an_untaken_second_send,
    "waiting_command_took_the_send_and_nobody_answers": waiting_command_took_the_send_and_nobody_answers,
    "waiting_command_killed_between_its_print_and_its_marker": waiting_command_killed_between_its_print_and_its_marker,
    "working_status_left_by_a_gone_agent": working_status_left_by_a_gone_agent,
}
OBSIDIAN_CAUSE = "obsidian_failed_send"


def play(browser, name):
    """Run the cause `name`; returns its JSON row."""
    row = {"cause": name, "title": " ".join(CAUSES[name].__doc__.split())}
    try:
        probe = Probe(browser)
    except Exception as error:
        row["error"] = f"{type(error).__name__}: {error}"
        return row
    try:
        CAUSES[name](probe)
        row["cli_status"] = probe.cli_status()
        row["steps"] = probe.steps
        row.update(probe.extra)
        row["finding"] = classify(probe.steps)
    except Exception as error:
        row["steps"] = probe.steps
        row["error"] = f"{type(error).__name__}: {error}"
    try:
        row["unexpected_launches"] = probe.close()
    except Exception as error:
        row.setdefault("error", f"closing the scenario failed: {type(error).__name__}: {error}")
    return row


# ----- the Obsidian host

OBSIDIAN_SCENARIO = r"""
;(async () => {
  const row = { cause: "obsidian_failed_send",
                title: "A send the Obsidian host cannot write", steps: [] };
  const show = (frame) => pageState.posts.map((p) => p.message && p.message.type).filter(Boolean);
  const notesAt = (app) => [...app.store.keys()].filter((k) => /\.send\./.test(k));
  const step = (label, app, frame, before) => row.steps.push({
    step: label,
    toasts: notices.slice(before.notices),
    posted_after: show(frame).slice(before.posts),
    send_files: notesAt(app),
    posted_send_failed: show(frame).slice(before.posts).includes("send-failed"),
  });
  {
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const before = { notices: notices.length, posts: show(frame).length };
    await pgFromFrame(frame, { type: "send", n: 1, at: pgAt(1), notes: ["n-unsaved"] });
    step("a send naming a note the notes file does not hold", app, frame, before);
  }
  {
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const ad = app.vault.adapter;
    const realWrite = ad.write;
    ad.write = async (p, d) => {
      if (/\.send\./.test(p)) throw new Error("the disk refused the write");
      return realWrite.call(ad, p, d);
    };
    const before = { notices: notices.length, posts: show(frame).length };
    await pgFromFrame(frame, { type: "send", n: 1, at: pgAt(2), notes: ["n1"] });
    step("a send whose file the disk refuses", app, frame, before);
  }
  console.log(%(marker)s + JSON.stringify(row));
  process.exit(0);
})().catch((e) => { console.log(%(marker)s + JSON.stringify({ cause: "obsidian_failed_send", error: String(e && e.stack || e) })); process.exit(0); });
"""


def obsidian_source():
    """The text of `test_main.js` with its test registrations switched off,
    its directory pinned and the scenario appended."""
    text = (OBSIDIAN_TESTS / "test_main.js").read_text(encoding="utf-8")
    quiet = ("Object.assign(function () {}, {describe() {}, test() {}, it() {}, before() {}, after() {}, "
             "beforeEach() {}, afterEach() {}})")
    text = text.replace('require("node:test")', quiet)
    text = text.replace("__dirname", json.dumps(str(OBSIDIAN_TESTS)))
    return text + OBSIDIAN_SCENARIO % {"marker": json.dumps(OBSIDIAN_ROW)}


def play_obsidian():
    """Run the Obsidian scenario with `node`; returns its JSON row."""
    node = shutil.which("node")
    if node is None:
        return {"cause": OBSIDIAN_CAUSE, "error": "node is not installed"}
    folder = Path(tempfile.mkdtemp(prefix="compass-obsidian-round-"))
    try:
        script = folder / "scenario.js"
        script.write_text(obsidian_source(), encoding="utf-8")
        done = subprocess.run([node, str(script)], cwd=folder, capture_output=True, text=True, encoding="utf-8",
                              timeout=120)
    except subprocess.TimeoutExpired:
        return {"cause": OBSIDIAN_CAUSE, "error": "node did not finish in 120 s"}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for line in done.stdout.splitlines():
        if line.startswith(OBSIDIAN_ROW):
            try:
                row = json.loads(line[len(OBSIDIAN_ROW):])
            except ValueError:
                return {"cause": OBSIDIAN_CAUSE, "error": f"node printed a row that is not JSON: {line[:200]}"}
            row["host_posts_send_failed"] = any(s.get("posted_send_failed") for s in row.get("steps", []))
            return row
    return {"cause": OBSIDIAN_CAUSE, "error": f"node printed no row: {done.stderr[-400:]}"}


# ----- command line

def main(argv=None):
    parser = argparse.ArgumentParser(description="Reproduce the web review's failed sends in a headless browser.")
    parser.add_argument("--headless", action="store_true", help="required: the run never opens a window")
    parser.add_argument("--only", nargs="+", default=None, metavar="CAUSE",
                        help=f"cause names to run: {', '.join([*CAUSES, OBSIDIAN_CAUSE])}")
    parser.add_argument("--out", default=None, help="also write the rows to this file, one JSON object per line")
    args = parser.parse_args(argv)
    if not args.headless:
        parser.error("--headless is required: the run opens no window")
    wanted = args.only if args.only else [*CAUSES, OBSIDIAN_CAUSE]
    unknown = [name for name in wanted if name not in CAUSES and name != OBSIDIAN_CAUSE]
    if unknown:
        parser.error(f"unknown cause {', '.join(unknown)}")
    needs_browser = any(name in CAUSES for name in wanted)
    chrome = rb.find_chrome() if needs_browser else None
    if needs_browser and chrome is None:
        sys.stderr.write("live_round: no headless Chrome or Edge found (set COMPASS_SHOT_BROWSER)\n")
        return 1
    rows = []
    folder = Path(tempfile.mkdtemp(prefix="compass-live-round-"))
    browser = rb.HeadlessBrowser(chrome, folder) if needs_browser else None
    try:
        for name in wanted:
            row = play_obsidian() if name == OBSIDIAN_CAUSE else play(browser, name)
            rows.append(row)
            print(json.dumps(row, sort_keys=True), flush=True)
    finally:
        if browser is not None:
            browser.close()
        shutil.rmtree(folder, ignore_errors=True)
    if args.out:
        Path(args.out).write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    failed = [r["cause"] for r in rows if "error" in r or r.get("unexpected_launches")]
    if failed:
        sys.stderr.write(f"live_round: these causes raised or launched a window: {', '.join(failed)}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
