"""A headless browser and a scratch project for end-to-end tests of the web
review flow.

`find_chrome` names the Chrome or Edge executable `shotlib` would use, or None.
`HeadlessBrowser` starts that browser with `--headless=new` (it never draws a
window), a profile folder of its own and a DevTools port it picks itself, and
drives one tab over the DevTools Protocol (`cdplib`): it evaluates script in the
page and in the review bar's page frame, presses the mouse and types keys as a
person does.

`GardenProject` is an invented garden-planner record with its card list, in a
git repository under the temporary folder. It builds the review page with
`compass deck build`, starts the note service on a free port of its own with a
scratch `COMPASS_HOME`, `HOME` and private denylist, and runs every `compass`
command as a separate process with `COMPASS_NO_LAUNCH` set, so nothing opens a
window and nothing touches a service the machine already runs.
"""

import base64
import copy
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))

import cdplib  # noqa: E402
import shotlib  # noqa: E402
import tmplib  # noqa: E402

COMPASS = CLI / "compass"
RESERVED_PORTS = frozenset(range(8760, 8800))
START_SECONDS = 20
COMMAND_SECONDS = 120

RECORD_REL = ".compass/specs/SPEC-001-garden.md"
PAGE_REL = ".compass/specs/SPEC-001-garden.html"
TITLE = "Should the garden planner place tall plants on the north side?"

RECORD_V1 = """# Garden planner layout

## Question
Should the garden planner place tall plants on the north side of each bed?

## Findings
Tall plants on the north side shaded 2 of 12 beds in the morning. [guess: the beds face south]
Tall plants on the south side shaded 9 of 12 beds.

## Ideas
Add a sun map that shows the shade of each bed by hour.

## Sources
The planting log of the spring season.
"""

FINDING_V1 = "Tall plants on the north side shaded 2 of 12 beds in the morning."
FINDING_V2 = "Tall plants on the north side shaded 1 of 12 beds in the morning."
RECORD_V2 = RECORD_V1.replace(FINDING_V1, FINDING_V2)

COMPOST_RECORD_REL = ".compass/specs/SPEC-002-compost.md"
COMPOST_PAGE_REL = ".compass/specs/SPEC-002-compost.html"
COMPOST_FINDING_V1 = "A covered compost bin reached 60 degrees in 9 days."
COMPOST_FINDING_V2 = "A covered compost bin reached 60 degrees in 7 days."
COMPOST_V1 = """# Compost bin placement

## Question
Should the garden planner place the compost bin beside the north beds?

## Findings
A covered compost bin reached 60 degrees in 9 days.
An open compost bin reached 60 degrees in 16 days.

## Sources
The compost log of the spring season.
"""
COMPOST_V2 = COMPOST_V1.replace(COMPOST_FINDING_V1, COMPOST_FINDING_V2)


def find_chrome():
    """The Chrome or Edge executable `shotlib` starts, or None."""
    try:
        return shotlib.find_executable()
    except shotlib.ShotError:
        return None


def free_port():
    """A port on 127.0.0.1 that is free now and lies outside the range the
    machine's own review services use."""
    for _ in range(500):
        port = random.randint(20000, 50000)
        if port in RESERVED_PORTS:
            continue
        sock = socket.socket()
        try:
            if sys.platform == "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
        except OSError:
            continue
        finally:
            sock.close()
        return port
    raise RuntimeError("no free port")


def picture(pid, label):
    """A small SVG picture of four shapes with its accessible label."""
    return (f'<svg id="{pid}" role="img" aria-label="{label}" viewBox="0 0 40 20"><title>{label}</title>'
            '<rect x="1" y="1" width="12" height="12"/><rect x="26" y="1" width="12" height="12"/>'
            '<line x1="13" y1="7" x2="26" y2="7"/><circle cx="20" cy="16" r="2"/></svg>')


def garden_cards(finding=FINDING_V1):
    """The card list of the garden-planner page; `finding` is the sentence the
    finding card leads with."""
    return {"record": RECORD_REL, "title": "Garden planner layout", "cards": [
        {"id": "c-overview", "part": "overview",
         "headline": "You decide where the garden planner places tall plants.",
         "picture": picture("pic-overview", "Two beds with tall and short plants"),
         "text": ["This study compares two places for tall plants in each bed.",
                  "Should the garden planner place tall plants on the north side of each bed?",
                  finding + " [guess: the beds face south]"],
         "lines": "3,4,7", "sources": []},
        {"id": "c-question", "part": "question",
         "headline": "The study asks whether tall plants go on the north side of each bed.",
         "picture": picture("pic-question", "A bed with a compass arrow"),
         "text": ["Should the garden planner place tall plants on the north side of each bed?"],
         "choices": ["Yes", "No"], "recommended": "Yes",
         "lines": "3-4", "sources": []},
        {"id": "c-finding", "part": "finding", "headline": finding,
         "picture": picture("pic-finding", "North side beds get more sun than south side beds"),
         "text": [{"label": "What was done.", "text": "We counted the shaded beds for both sides."},
                  {"label": "What was found.", "text": finding + " The south side shaded 9 of 12 beds."},
                  {"label": "Why it matters to this project.", "text": "Short plants need the morning sun."}],
         "lines": "6-8", "sources": []},
        {"id": "c-idea", "part": "idea",
         "headline": "A sun map could show the shade of each bed by hour.",
         "picture": picture("pic-idea", "A grid of beds with sun marks"),
         "text": ["Add a sun map that shows the shade of each bed by hour."],
         "lines": "10-11", "sources": []},
        {"id": "c-sources", "part": "sources",
         "headline": "The planting log of the spring season holds the counts.",
         "picture": picture("pic-sources", "A page of planting counts"),
         "text": ["The log lists one line per bed."], "lines": "13-14", "sources": []},
    ]}


def compost_cards(finding=COMPOST_FINDING_V1):
    """The card list of the compost page, the second document of a
    two-document review."""
    return {"record": COMPOST_RECORD_REL, "title": "Compost bin placement", "cards": [
        {"id": "k-overview", "part": "overview",
         "headline": "You decide where the garden planner places the compost bin.",
         "picture": picture("pic-k-overview", "A compost bin beside two beds"),
         "text": ["Should the garden planner place the compost bin beside the north beds?"],
         "lines": "3-4", "sources": []},
        {"id": "k-finding", "part": "finding", "headline": finding,
         "picture": picture("pic-k-finding", "A covered bin heats faster than an open bin"),
         "text": [{"label": "What was done.", "text": "We timed a covered and an open compost bin."},
                  {"label": "What was found.", "text": finding + " The open bin took 16 days."},
                  {"label": "Why it matters to this project.", "text": "Warm compost feeds the beds sooner."}],
         "lines": "6-8", "sources": []},
        {"id": "k-sources", "part": "sources",
         "headline": "The compost log of the spring season holds the timings.",
         "picture": picture("pic-k-sources", "A page of compost timings"),
         "text": ["The log lists one line per bin."], "lines": "10-11", "sources": []},
    ]}


class CommandFailed(AssertionError):
    pass


class DefectShown(AssertionError):
    """A fault of the review round trip, observed. A test that keeps a known
    fault raises it as soon as the faulty state shows, naming what the page
    showed and what the review files held, and is marked
    `xfail(raises=DefectShown, strict=True)`; the lines after it assert what
    the review should do."""


class GardenProject:
    """A scratch project holding the garden-planner record and page, its own
    note service and its own Compass home."""

    def __init__(self):
        self.base = Path(tempfile.mkdtemp(prefix="compass-e2e-")).resolve()
        self.root = self.base / "project"
        self.vault = self.root / ".compass"
        self.home = self.base / "home"
        self.launches = self.base / "launches.txt"
        self.port = None
        self.secret = None
        self.stopped = False
        self.env = self._environment()
        (self.vault / "specs").mkdir(parents=True)
        (self.vault / "meta").mkdir()
        (self.vault / "tmp").mkdir()
        self.home.mkdir()
        (self.base / "gitconfig").write_text("", encoding="utf-8")
        (self.root / ".gitignore").write_text(".compass/tmp/\n", encoding="utf-8")
        (self.vault / "meta" / "plugin.yaml").write_text("review_editor: web\n", encoding="utf-8")
        self.write_record(RECORD_V1)
        self.write_record(COMPOST_V1, COMPOST_RECORD_REL)
        self.git("init", "-q")
        self.git("config", "user.name", "Tester")
        self.git("config", "user.email", "tester@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "garden planner record")

    def _environment(self):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_SESSION_ID",)}
        home = str(self.base / "home")
        env.update({
            "COMPASS_HOME": str(self.base / "home" / ".compass"),
            "COMPASS_PRIVATE_DENYLIST": str(self.base / "home" / "denylist.txt"),
            "COMPASS_NO_LAUNCH": str(self.launches),
            "HOME": home, "USERPROFILE": home,
            "CLAUDE_PROJECT_DIR": str(self.root),
            "GIT_CEILING_DIRECTORIES": str(self.base),
            "GIT_CONFIG_GLOBAL": str(self.base / "gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        return env

    # ----- files and git

    def write_record(self, text, rel=RECORD_REL):
        (self.root / rel).write_text(text, encoding="utf-8", newline="\n")

    def write_cards(self, cards, name="cards.json"):
        path = self.vault / "tmp" / name
        path.write_text(json.dumps(cards, indent=1), encoding="utf-8")
        return path

    def git(self, *args):
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True,
                              encoding="utf-8", env=self.env)
        if done.returncode != 0:
            raise CommandFailed(f"git {' '.join(args)}: {done.stderr}")
        return done.stdout.strip()

    def commit_all(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    # ----- compass

    def compass(self, *args, check=True, timeout=COMMAND_SECONDS):
        done = subprocess.run([sys.executable, str(COMPASS), *args], cwd=self.root, capture_output=True,
                              text=True, encoding="utf-8", env=self.env, timeout=timeout)
        if check and done.returncode != 0:
            raise CommandFailed(f"compass {' '.join(args)} exited {done.returncode}\n"
                                f"stdout: {done.stdout}\nstderr: {done.stderr}")
        return done

    def start_wait(self, review_id):
        """`compass review --wait <id>` as a running process."""
        return subprocess.Popen([sys.executable, str(COMPASS), "review", "--wait", review_id],
                                cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", env=self.env)

    def build_page(self, cards, since=None):
        args = ["deck", "build", str(self.write_cards(cards))]
        if since:
            args += ["--since", since]
        return self.compass(*args)

    def serve(self):
        """Start the note service on a scratch port; returns its address."""
        self.port = free_port()
        out = self.compass("review", "--serve", "--detach", "--port", str(self.port)).stdout
        info = json.loads((self.vault / "tmp" / "review" / "serve.json").read_text(encoding="utf-8"))
        if info["port"] in RESERVED_PORTS:
            raise CommandFailed(f"the service took a reserved port: {out}")
        self.port, self.secret = info["port"], info["secret"]
        return f"http://127.0.0.1:{self.port}"

    def restart_service(self, port=None):
        """Stop the note service this project started and start it again, on
        the port it held or on `port`; the secret in `serve.json` carries over.
        Returns the new address."""
        held = self.port
        self.compass("review", "--serve", "--stop", timeout=30)
        self.stopped = False
        self.port = held if port is None else port
        out = self.compass("review", "--serve", "--detach", "--port", str(self.port)).stdout
        info = json.loads((self.vault / "tmp" / "review" / "serve.json").read_text(encoding="utf-8"))
        if info["port"] in RESERVED_PORTS:
            raise CommandFailed(f"the service took a reserved port: {out}")
        self.port, self.secret = info["port"], info["secret"]
        return f"http://127.0.0.1:{self.port}"

    def request_review(self, files=(RECORD_REL, PAGE_REL)):
        """`compass review <file>... --no-wait`; returns the review id."""
        out = self.compass("review", *files, "--title", TITLE, "--no-wait").stdout
        first = out.splitlines()[0]
        if not first.startswith("requested "):
            raise CommandFailed(out)
        return first.split()[1]

    def bar_url(self, review_id):
        """The review bar address the service announces for `review_id`."""
        out = self.compass("review", "--serve", "--port", str(self.port)).stdout
        for line in out.splitlines():
            if line.startswith(review_id + " "):
                return line.rsplit(": ", 1)[1]
        raise CommandFailed(f"the service names no bar for {review_id}: {out}")

    def stop_service(self):
        """End the note service this project started; a second call does
        nothing."""
        if self.port is not None and not self.stopped:
            self.stopped = True
            self.compass("review", "--serve", "--stop", check=False, timeout=30)

    def launched(self):
        """The launches `COMPASS_NO_LAUNCH` recorded, one line each."""
        if not self.launches.exists():
            return []
        return self.launches.read_text(encoding="utf-8").splitlines()

    def remove(self):
        tmplib.remove_tree(self.base)


class HeadlessBrowser:
    """One headless Chrome or Edge with one tab driven over DevTools."""

    def __init__(self, executable, folder):
        self.profile = Path(folder) / "browser-profile"
        self.profile.mkdir(parents=True, exist_ok=True)
        command = [str(executable), "--headless=new", "--disable-gpu", "--no-first-run",
                   "--no-default-browser-check", "--window-size=1400,900", "--remote-debugging-port=0",
                   # The sandboxed page frame stays in the tab's process, so one DevTools
                   # connection reaches its document.
                   "--disable-features=IsolateSandboxedIframes",
                   f"--user-data-dir={self.profile}", "about:blank"]
        options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        self.process = subprocess.Popen(command, **options)
        self.link = None
        try:
            self._connect()
        except BaseException:
            self.close()
            raise

    def _connect(self):
        deadline = time.monotonic() + START_SECONDS
        self.port = None
        while self.port is None or shotlib.read_version(self.port) is None:
            if self.process.poll() is not None:
                raise RuntimeError("the headless browser exited before it listened")
            if time.monotonic() > deadline:
                raise RuntimeError("the headless browser did not listen in time")
            time.sleep(0.1)
            self.port = shotlib.read_port_file(self.profile)
        pages = [t for t in cdplib.fetch_json(self.port, "/json/list") if t.get("type") == "page"]
        tab = pages[0] if pages else cdplib.fetch_json(self.port, "/json/new?about:blank", "PUT")
        self.link = cdplib.Socket(tab["webSocketDebuggerUrl"])
        self.link.call("Emulation.setDeviceMetricsOverride", {
            "width": 1400, "height": 900, "deviceScaleFactor": 1, "mobile": False})
        self.link.call("Page.enable")
        self.link.call("Runtime.enable")

    def close(self):
        if self.link is not None:
            self.link.close()
            self.link = None
        if self.process.poll() is None:
            shotlib.terminate(self.process.pid, force=True)
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()

    # ----- script

    def eval(self, expression, frame=False):
        """The JSON value of `expression`, run in the top page, or with `frame`
        in the shown document's page frame (`F` is that frame's window)."""
        if frame:
            answer = self.eval_in_frame(expression)
        else:
            answer = self.link.call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                                         "awaitPromise": True})
        if "exceptionDetails" in answer:
            raise RuntimeError(f"script failed: {answer['exceptionDetails']}")
        return answer.get("result", {}).get("value")

    def eval_in_frame(self, expression):
        """The DevTools answer to `expression` run inside the shown page frame.
        The frame's origin is its own, so the bar's script cannot reach its
        document; DevTools names the document and runs the function there."""
        held = self.link.call("Runtime.evaluate", {"expression": SHOWN_FRAME})["result"]
        if "objectId" not in held:
            return {"result": {}}
        node = self.link.call("DOM.describeNode", {"objectId": held["objectId"], "pierce": True})["node"]
        if "contentDocument" not in node:
            return {"result": {}}
        inside = self.link.call("DOM.resolveNode",
                                {"backendNodeId": node["contentDocument"]["backendNodeId"]})["object"]
        return self.link.call("Runtime.callFunctionOn", {
            "objectId": inside["objectId"], "returnByValue": True, "awaitPromise": True,
            "functionDeclaration": "function(){var D=this;var F=D.defaultView;if(!F)return null;"
                                   "return (" + expression + ");}"})

    def wait(self, expression, seconds=15, frame=False, what=None):
        """The first truthy value of `expression` within `seconds`."""
        deadline = time.monotonic() + seconds
        last = None
        while time.monotonic() < deadline:
            try:
                last = self.eval(expression, frame)
            except RuntimeError as error:
                last = str(error)
            else:
                if last not in (None, False, 0, "", []):
                    return last
            time.sleep(0.15)
        raise AssertionError(f"timed out waiting for {what or expression}; last value {last!r}")

    def open(self, url):
        self.link.call("Page.navigate", {"url": url})
        self.wait("document.readyState === 'complete'", what="page load")

    def focus(self):
        """Bring this tab to the front of the browser."""
        self.link.call("Page.bringToFront")

    def frame_offset(self):
        """The page frame's top left corner in the top page's coordinates."""
        box = self.eval("(function(){var f=document.querySelector('[role=tabpanel]:not([hidden]) .stage iframe');"
                        "var r=f.getBoundingClientRect();return {x:r.left,y:r.top};})()")
        return box["x"], box["y"]

    # ----- input

    def mouse(self, kind, x, y, buttons=0):
        self.link.call("Input.dispatchMouseEvent", {
            "type": kind, "x": x, "y": y, "button": "left" if kind != "mouseMoved" or buttons else "none",
            "buttons": buttons, "clickCount": 1 if kind != "mouseMoved" else 0})

    def click(self, x, y):
        self.mouse("mouseMoved", x, y)
        self.mouse("mousePressed", x, y, 1)
        self.mouse("mouseReleased", x, y)

    def drag(self, x1, y1, x2, y2, steps=8):
        self.mouse("mouseMoved", x1, y1)
        self.mouse("mousePressed", x1, y1, 1)
        for i in range(1, steps + 1):
            self.mouse("mouseMoved", x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps, 1)
        self.mouse("mouseReleased", x2, y2)

    def type_text(self, text):
        self.link.call("Input.insertText", {"text": text})

    def screenshot(self, path):
        shot = self.link.call("Page.captureScreenshot", {"format": "png"})
        Path(path).write_bytes(base64.b64decode(shot["data"]))


class BrowserTab(HeadlessBrowser):
    """A second tab of a running `HeadlessBrowser`, driven over its own
    DevTools connection. It shares the browser process and profile; closing it
    closes the tab and leaves the browser running."""

    def __init__(self, parent):
        self.profile = parent.profile
        self.process = parent.process
        self.port = parent.port
        target = cdplib.fetch_json(parent.port, "/json/new?about:blank", "PUT")
        self.link = cdplib.Socket(target["webSocketDebuggerUrl"])
        self.link.call("Emulation.setDeviceMetricsOverride", {
            "width": 1400, "height": 900, "deviceScaleFactor": 1, "mobile": False})
        self.link.call("Page.enable")
        self.link.call("Runtime.enable")
        self.link.call("Page.bringToFront")

    def close(self):
        if self.link is not None:
            try:
                self.link.call("Page.close")
            except Exception:  # noqa: BLE001
                pass
            self.link.close()
            self.link = None


def open_tab(browser):
    """A second tab of `browser`."""
    return BrowserTab(browser)


SHOWN_FRAME = "document.querySelector('[role=tabpanel]:not([hidden]) .stage iframe')"


class ReviewSession:
    """One review of the garden-planner page, driven from both sides: the
    human's side through the headless browser on the review bar, Compass's side
    through the `compass review` command line."""

    def __init__(self, project, browser, compost=False):
        """`compost` adds the compost record and page as the review's second
        document."""
        self.project = project
        self.browser = browser
        project.build_page(garden_cards())
        files = [RECORD_REL, PAGE_REL]
        if compost:
            project.build_page(compost_cards())
            files += [COMPOST_RECORD_REL, COMPOST_PAGE_REL]
        project.commit_all("garden planner pages")
        project.serve()
        self.review_id = project.request_review(files)
        self.request = json.loads((project.vault / "tmp" / "review" / f"{self.review_id}.request.json")
                                  .read_text(encoding="utf-8"))
        self.url = project.bar_url(self.review_id)
        self.waiter = None

    def use_tab(self, browser):
        """The same review driven through another tab, `browser` (a
        `BrowserTab`): the human-side helpers act on that tab, and the files
        and commands are shared."""
        other = copy.copy(self)
        other.browser = browser
        other.waiter = None
        return other

    # ----- the human's side

    def open_bar(self):
        self.browser.open(self.url)
        self.wait_layer()

    def wait_layer(self, seconds=20):
        self.browser.wait("!!(D && D.querySelector('.cn-mode') && F.CompassNotes)", seconds=seconds, frame=True,
                          what="the note layer in the page frame")

    def frame_eval(self, expression):
        return self.browser.eval(expression, frame=True)

    def frame_wait(self, expression, seconds=15, what=None):
        return self.browser.wait(expression, seconds=seconds, frame=True, what=what)

    def to_screen(self, rect):
        x, y = self.browser.frame_offset()
        return rect[0] + x, rect[1] + y, rect[2], rect[3]

    def rect_of(self, selector):
        rect = self.frame_eval("(function(){var e=D.querySelector(%s);if(!e)return null;"
                               "e.scrollIntoView({block:'center'});var r=e.getBoundingClientRect();"
                               "return [r.left,r.top,r.width,r.height];})()" % json.dumps(selector))
        if rect is None:
            raise AssertionError(f"the page shows no {selector}")
        return self.to_screen(rect)

    def press_frame_button(self, text):
        """Click the shown button of the page frame whose text is `text`."""
        rect = self.frame_eval(
            "(function(){var e=Array.from(D.querySelectorAll('button')).find(function(x){"
            "return x.textContent.trim()===%s && x.offsetParent!==null;});if(!e)return null;"
            "var r=e.getBoundingClientRect();return [r.left,r.top,r.width,r.height,e.disabled];})()"
            % json.dumps(text))
        if rect is None:
            raise AssertionError(f"the page shows no button {text!r}")
        if rect[4]:
            raise AssertionError(f"the button {text!r} is off")
        x, y, w, h = self.to_screen(rect)
        self.browser.click(x + w / 2, y + h / 2)

    def press_bar_button(self, action):
        rect = self.browser.eval(
            "(function(){var e=document.querySelector('[role=tabpanel]:not([hidden]) [data-action=%s]')"
            "||document.querySelector('[data-action=%s]');if(!e)return null;var r=e.getBoundingClientRect();"
            "return [r.left,r.top,r.width,r.height,e.disabled];})()" % (action, action))
        if rect is None:
            raise AssertionError(f"the bar shows no {action} button")
        if rect[4]:
            raise AssertionError(f"the bar's {action} button is off")
        self.browser.click(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)

    def go_to_card(self, card_id):
        """Bring the slide holding the card into view through the page's own
        navigation."""
        found = self.frame_eval("(function(){var c=D.querySelector('[data-card-id='+JSON.stringify(%s)+']');var s=c&&c.closest('section.slide');"
                                "if(!s)return false;F.deckGoTo(s.getAttribute('data-slide-id'));return true;})()"
                                % json.dumps(card_id))
        if not found:
            raise AssertionError(f"the page holds no card {card_id}")
        time.sleep(0.4)

    def draw_note(self, picture_id, text):
        """Draw a note over a card's picture and type `text` in it, saving
        nothing: the words stay in the note's field."""
        before = self.frame_eval("D.querySelectorAll('.cn-field').length")
        self.press_frame_button("Note")
        x, y, w, h = self.rect_of("#" + picture_id)
        self.browser.drag(x + w * 0.2, y + h * 0.2, x + w * 0.6, y + h * 0.6)
        self.frame_wait("D.querySelectorAll('.cn-field').length > %d" % before, what="a new note")
        self.frame_wait("D.activeElement && D.activeElement.classList.contains('cn-field')",
                        what="the new note's field focused")
        self.browser.type_text(text)
        time.sleep(0.3)

    def type_in_note(self, note_text_part, text):
        """Open the note whose thread holds `note_text_part` and type `text` in
        its field, saving nothing."""
        rect = self.frame_eval(
            "(function(){var t=Array.from(D.querySelectorAll('.cn-thread')).find(function(x){"
            "return x.textContent.indexOf(%s)>=0;});if(!t)return null;var f=t.querySelector('.cn-field');"
            "if(t.hidden||!f.offsetParent)return 'closed';f.scrollIntoView({block:'center'});"
            "var r=f.getBoundingClientRect();return [r.left,r.top,r.width,r.height];})()"
            % json.dumps(note_text_part))
        if rect in (None, "closed"):
            raise AssertionError(f"no open note holds {note_text_part!r}: {rect}")
        x, y, w, h = self.to_screen(rect)
        self.browser.click(x + w / 2, y + h / 2)
        self.browser.type_text(text)
        time.sleep(0.3)

    def send(self):
        self.press_frame_button("Send to Compass")

    def page_hint(self):
        return self.frame_eval("(function(){var h=D.querySelector('.cn-hint');return h&&!h.hidden?h.textContent:'';})()")

    # ----- Compass's side

    def start_wait(self):
        self.waiter = self.project.start_wait(self.review_id)
        return self.waiter

    def wait_output(self, seconds=30):
        try:
            out, err = self.waiter.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            self.waiter.kill()
            out, err = self.waiter.communicate()
            raise AssertionError(f"compass review --wait printed nothing in {seconds} s; page hint: "
                                 f"{self.page_hint()!r}; files: {self.review_files()}")
        finally:
            self.waiter = None
        return out + err

    def review_files(self):
        return sorted(p.name for p in (self.project.vault / "tmp" / "review").iterdir())

    def list_send_files(self):
        """The names of the review's send files, by number."""
        return [name for name in self.review_files() if ".send." in name and not name.endswith(".taken")]

    def list_taken_markers(self):
        """The names of the review's taken markers of sends."""
        return [name for name in self.review_files() if ".send." in name and name.endswith(".taken")]

    def compass_round(self, replies, tour, finding=FINDING_V2, record=RECORD_V2, during=None,
                      rebuild_after_done=False, compost=False):
        """Compass answers a send the way the web-review skill says: working,
        a reply per note, the record revised and committed, the page rebuilt
        from the saved card list against the reviewed commit, the tour stored,
        everything committed, then done. `during` runs after the replies,
        while Compass still works. `rebuild_after_done` stores the tour and
        reports done first and rebuilds the page after. `compost` revises the
        compost record and page as well."""
        rid = self.review_id
        self.project.compass("review", "--progress", rid, "working", "Answering your notes")
        for note, text in replies:
            self.project.compass("review", "--reply", rid, note, text)
        if during is not None:
            during()
        steps = self.project.vault / "tmp" / "tour.json"
        steps.write_text(json.dumps(tour), encoding="utf-8")

        def rebuild():
            self.project.write_record(record)
            if compost:
                self.project.write_record(COMPOST_V2, COMPOST_RECORD_REL)
            self.project.commit_all("revise the garden planner records")
            self.rebuild_page(PAGE_REL, garden_cards(finding))
            if compost:
                self.rebuild_page(COMPOST_PAGE_REL, compost_cards(COMPOST_FINDING_V2))
            self.project.commit_all("revise the garden planner pages")

        if not rebuild_after_done:
            rebuild()
        self.project.compass("review", "--tour", rid, str(steps))
        self.project.compass("review", "--progress", rid, "done", "Ready for your review")
        if rebuild_after_done:
            rebuild()

    def rebuild_page(self, page_rel, fresh):
        """Rebuild a page from its saved card list, its cards replaced by the
        cards of `fresh`, against the reviewed commit."""
        cards = json.loads(self.project.compass("deck", "cards", page_rel).stdout)
        cards["cards"] = fresh["cards"]
        self.project.build_page(cards, since=self.request["commit"])

    def show_tab(self, order, seconds=15):
        """Click the bar's tab number `order`, counted from 0 in the bar, until
        the bar shows it. The state line shares the tabs' row, so a change of
        its words can move a tab from under the pointer: each click reads the
        tab's box again."""
        deadline = time.monotonic() + seconds
        while True:
            rect = self.browser.eval("(function(){var t=document.querySelectorAll('[role=tab]')[%d];"
                                     "if(!t)return null;var r=t.getBoundingClientRect();"
                                     "return [r.left,r.top,r.width,r.height];})()" % order)
            if rect is None:
                raise AssertionError(f"the bar has no tab {order}")
            self.browser.click(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
            try:
                self.wait_tab(order, seconds=1)
                return
            except AssertionError:
                if time.monotonic() >= deadline:
                    raise

    def wait_tab(self, order, seconds=15):
        """Wait until the bar shows tab number `order` and its page's layer."""
        self.browser.wait("(function(){var t=document.querySelectorAll('[role=tab]')[%d];"
                          "return !!t&&!document.getElementById(t.getAttribute('aria-controls')).hidden;})()"
                          % order, seconds=seconds, what=f"tab {order} shown")
        self.wait_layer()

    def type_in_bar(self, text):
        """Type `text` in the shown document's "What should change" box."""
        rect = self.browser.eval("(function(){var t=document.querySelector("
                                 "'[role=tabpanel]:not([hidden]) .controls textarea');"
                                 "var r=t.getBoundingClientRect();return [r.left,r.top,r.width,r.height];})()")
        self.browser.click(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
        self.browser.type_text(text)

    def notes_file(self, index=1):
        path = self.project.vault / "tmp" / "review" / f"{self.review_id}.notes.{index}.json"
        return json.loads(path.read_text(encoding="utf-8"))
