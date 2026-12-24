"""The asset folder: the scripts, styles and words that the review service shows,
written once from the Python sources, committed, installed, placed in the Compass
home and read by the running service.

The contract:

`review_surfaces.web.write_assets(folder, stamp=None)` replaces the content of
`folder`, made when absent, by the files below and no other. It raises, names the
reason and leaves the folder as it was when the review state list is not sound,
or when Node is missing or cannot give the widget names.

    page.js        the state list, note layer, widgets and character, joined by a
                   line feed and made safe for a script element
    reading.js     the state list and the character, likewise
    redirect.js, host.js, read-only.js
                   the three scripts of `reviewserve`, made safe likewise
    base.js        the script of `reviewfiles`
    <16 hex>.css, <16 hex>.js
                   what `web.bar_html(..., asset=...)` keeps for a bar in any
                   state, named by the first 16 hex digits of the SHA-256
    words.json     the words, labels, hints, limits, frame rights, slide controls,
                   widget type names and file types, each string as the Python
                   constant holds it
    assets.json    `{"digest", "stamp"}`

`digest` is the hex SHA-256 over every other file, sorted by name: for each the
line `<name> <size>`, a line feed, and its bytes. `stamp` is `{"commit", "time",
"edited"}` in the form `manifest.json` gives a binary's: that of the sources, or
the one passed as `stamp`. The bytes of every file but the stamp depend on the
sources alone.

`plugin/service/assets/` is the committed folder. `compass self-update
--install-service <plugin root> <dest>` makes `<dest>/assets/` the same as the
plugin's `service/assets/`.

`reviewmachine.SERVICE_ASSETS` is the install's folder, `../service/assets` from
the module. A start (`reviewmachine.start`), while it holds
`review-service.lock`, places it at `<COMPASS_HOME>/service/assets/<digest>/` and
replaces `<COMPASS_HOME>/service/assets.json`, which holds the bytes of the
current folder's `assets.json`. It does so when that file is absent or cannot be
read, or when the install's stamp is later: a later time, or later edits of the
same commit, `""` being before every edit. The service that runs stays.

The test build (the `fault-injection` feature) has one more route,
`GET /r/<id>/<review token>/fault-asset?file=<name>`: 200 with the bytes of the
file `<name>` of the current asset folder, read as every route reads one, and a
JSON refusal when no folder is placed.

Adversarial themes: a script that changes in the sources and not in the
committed folder; a folder that names the machine it was written on; a style
that stays under its old name; a list of widget names that is empty because Node
is missing; an older install that takes the place of a newer one; a service that
shows the scripts it started with.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewfiles  # noqa: E402
import reviewmachine  # noqa: E402
import reviewserve  # noqa: E402
from commands import self_update  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests import servicebin, test_reviewmachine  # noqa: E402
from tests.test_review_machine_faults import fault_build, start_faulty  # noqa: E402, F401  (fixtures)
from tests.test_review_serve import http_request  # noqa: E402
from tests.test_review_serve_projects import template, wait_until, world  # noqa: E402, F401  (fixtures)
from tests.test_reviewmachine_binary import invent_builds, write_build  # noqa: E402
from tests.test_service_build import TARGETS  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PLUGIN = servicebin.REPO / "plugin"
ASSETS = servicebin.SERVICE / "assets"
FILES = {"page.js", "reading.js", "redirect.js", "host.js", "read-only.js", "base.js", "words.json", "assets.json"}
BAR_FILE = re.compile(r"[0-9a-f]{16}\.(?:css|js)")
STAMP = {"commit": "a" * 40, "time": 1_800_000_000, "edited": ""}
WRITE = ("import json, sys; from pathlib import Path; from review_surfaces import web; "
         "web.write_assets(Path(sys.argv[1]), **json.loads(sys.argv[2]))")


def read_folder(folder):
    """`{name: bytes}` of the files of `folder`, at any depth."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in Path(folder).rglob("*") if path.is_file()}


def compute_digest(files):
    digest = hashlib.sha256()
    for name in sorted(set(files) - {"assets.json"}):
        digest.update(f"{name} {len(files[name])}\n".encode("utf-8"))
        digest.update(files[name])
    return digest.hexdigest()


def find_stamp_fault(files):
    """What is wrong with the `assets.json` of the folder that holds `files`."""
    held = json.loads(files["assets.json"])
    if set(held) != {"digest", "stamp"} or held["digest"] != compute_digest(files):
        return f"not the digest of the files: {held}"
    stamp = held["stamp"]
    if not (set(stamp) == {"commit", "time", "edited"} and re.fullmatch("[0-9a-f]{40}", stamp["commit"])
            and type(stamp["time"]) is int and (stamp["edited"] == "" or type(stamp["edited"]) is int)):
        return f"no whole stamp: {stamp}"
    return None


def drop_stamp(files):
    return {**files, "assets.json": json.loads(files["assets.json"])["digest"]}


def list_differences(one, other):
    return sorted(name for name in set(one) | set(other) if one.get(name) != other.get(name))


# -- the writer ---------------------------------------------------------------

class Sources:
    """A copy of the sources that `write_assets` reads, in a folder that is in
    no repository."""

    def __init__(self, base):
        self.base = base
        self.plugin = base / "plugin"
        self.held = None
        shutil.copytree(PLUGIN / "cli", self.plugin / "cli", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        shutil.copytree(PLUGIN / "obsidian" / "compass-review", self.plugin / "obsidian" / "compass-review")

    def write(self, folder, stamp=STAMP, plugin=None, **env):
        """Runs `write_assets` as a process of its own."""
        options = {} if stamp is None else {"stamp": stamp}
        return subprocess.run([sys.executable, "-c", WRITE, str(folder), json.dumps(options)],
                              cwd=str((plugin or self.plugin) / "cli"), capture_output=True, encoding="utf-8",
                              errors="replace", timeout=60, creationflags=NO_WINDOW,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", **env})

    def written(self):
        """The files that the sources give as they are, written once."""
        if self.held is None:
            folder = self.base / "written"
            done = self.write(folder)
            assert done.returncode == 0, f"write_assets failed: {done.stderr[-1500:]}"
            self.held = read_folder(folder)
        return self.held

    def write_changed(self, folder, name, change, **env):
        """`write` while the source file `name` holds `change(its text)`."""
        path = self.plugin / name
        held = path.read_bytes()
        changed = change(held.decode("utf-8")).encode("utf-8")
        assert changed != held, f"the change of {name} changes nothing"
        path.write_bytes(changed)
        try:
            return self.write(folder, **env)
        finally:
            path.write_bytes(held)


@pytest.fixture(scope="module", name="sources")
def copy_sources(tmp_path_factory):
    return Sources(tmp_path_factory.mktemp("fontes é"))


def read_committed():
    if not (ASSETS / "assets.json").is_file():
        pytest.fail(f"{ASSETS} holds no asset folder", pytrace=False)
    return read_folder(ASSETS)


def test_the_committed_folder_is_what_the_sources_give_now(sources, tmp_path):
    """Adversarial where: a script or a word changed and the folder was not
    written again, a file of an earlier write is still committed, or a file
    holds a path or a time of the machine it was written on, which the copy of
    the sources in another folder shows."""
    committed, written = read_committed(), sources.written()
    differs = list_differences(drop_stamp(committed), drop_stamp(written))
    assert not differs, f"write plugin/service/assets again with web.write_assets; it differs in {differs}"
    done = sources.write(tmp_path / "here", stamp=None, plugin=PLUGIN)
    assert done.returncode == 0, done.stderr[-1500:]
    here = read_folder(tmp_path / "here")
    assert drop_stamp(here) == drop_stamp(committed)
    for name, files in (("committed", committed), ("written with no stamp given", here)):
        fault = find_stamp_fault(files)
        assert fault is None, f"{name}: {fault}"
    assert json.loads(written["assets.json"])["stamp"] == STAMP


def test_the_folder_holds_what_the_python_service_puts_in_its_pages(sources):
    """Adversarial where: the scripts are joined in another order or left with a
    closing script tag, a bar asks for a style or a script that has no file, or
    a word is written in the folder by hand and differs from the constant."""
    written = sources.written()
    assert {name for name in written if not BAR_FILE.fullmatch(name)} == FILES

    def join(*paths):
        return reviewserve.script_safe("\n".join(path.read_text(encoding="utf-8") for path in paths))

    layer = (reviewserve.MACHINE_FILE, reviewserve.LAYER_FILE, reviewserve.WIDGETS_FILE, reviewserve.CHARACTER_FILE)
    wanted = {"page.js": join(*layer), "reading.js": join(reviewserve.MACHINE_FILE, reviewserve.CHARACTER_FILE),
              "redirect.js": reviewserve.script_safe(reviewserve.REDIRECT_SCRIPT),
              "host.js": reviewserve.script_safe(reviewserve.HOST_SCRIPT),
              "read-only.js": reviewserve.script_safe(reviewserve.READ_ONLY_SCRIPT), "base.js": reviewfiles.BASE_SCRIPT}
    wanted = {name: text.encode("utf-8") for name, text in wanted.items()}

    def keep(extension, text):
        data = text.encode("utf-8")
        name = f"{hashlib.sha256(data).hexdigest()[:16]}.{extension}"
        wanted[name] = data
        return f"/static/{name}"

    documents = [{"title": "a", "page": None, "verdict": None, "rel": "specs/a.md"}]
    for state in ({}, {"working": True}, {"finished": True}, {"finished": True, "following": {"url": None}},
                  {"read_only": True}, {"read_only": True, "finished": True}):
        web.bar_html("Approve?", documents, asset=keep, **state)
    given = {name: data for name, data in written.items() if name not in ("words.json", "assets.json")}
    assert not list_differences(given, wanted)

    held = set()

    def gather(value):
        if isinstance(value, dict):
            for key, member in value.items():
                gather(key)
                gather(member)
        elif isinstance(value, list):
            for member in value:
                gather(member)
        else:
            held.add(value)

    gather(json.loads(written["words.json"]))
    types = web.registry_types()
    assert types, "Node gave no widget names to compare with"
    words = {*web.STATE_WORDS.values(), *web.VERDICT_WORDS.values(), *types, *reviewfiles.TYPES,
             *reviewfiles.TYPES.values(), web.UNTITLED_QUESTION, web.UNTITLED_READING, web.CLOSE_LABEL, web.CLOSE_HINT,
             web.NEXT_LINK_WORDS, web.WAITING_HEAD, web.WAITING_MORE, web.WAITING_WORDS, web.WAITING_LINK,
             web.WAITING_SHOWN, web.APPROVE_LABEL, web.CHANGES_LABEL, web.ANSWER_HINT, web.EDIT_LABEL, web.FINISH_LABEL,
             web.FINISH_HINT, web.OPEN_GO_WORDS, web.PAGE_SANDBOX, web.PAGE_ALLOW, web.DECK_NAV}
    assert not words - held, f"words.json lacks {sorted(map(repr, words - held))}"


def test_no_file_names_the_machine_it_was_written_on(sources):
    """Adversarial where: an error text, a default path or a source map puts the
    checkout, the home folder or the user's name in a public file."""
    folders = [servicebin.REPO, Path.home(), sources.base, Path(sys.prefix)]
    spelled = set()
    for folder in folders:
        for text in (str(folder), folder.as_posix()):
            # A JSON file escapes the separators, and letters outside ASCII in one of its forms.
            spelled |= {text.lower(), json.dumps(text)[1:-1].lower(), json.dumps(text, ensure_ascii=False)[1:-1].lower()}
    found = []
    for where, files in (("committed", read_committed()), ("written", sources.written())):
        for name, data in files.items():
            text = data.decode("utf-8").lower()
            found += [f"{where} {name}: {path}" for path in spelled if path in text]
            found += [f"{where} {name}: {path}" for path in re.findall(r"[a-z]:[\\/]+users[\\/]+\w+|/home/\w+|/users/\w+/",
                                                                       text)]
    assert not found, found


def append(text):
    return lambda held: held + text


def swap(old, new):
    return lambda held: held.replace(old, new, 1)


# name: (source file, change, files that change, files that do not)
CHANGES = {
    "the note layer": ("obsidian/compass-review/notes.js", append("\n// </script> <!-- é\n"), {"page.js"},
                       {"reading.js", "words.json"}),
    "the widgets": ("obsidian/compass-review/widgets/index.js", append("\n// one more line\n"), {"page.js"},
                    {"reading.js", "words.json"}),
    "the character": ("obsidian/compass-review/character.js", append("\n// one more line\n"),
                      {"page.js", "reading.js"}, {"host.js"}),
    "a word of the state line": ("cli/review_surfaces/web.py", swap('"open": "Ready for you"', '"open": "Ready, and for you"'),
                                 {"words.json"}, {"page.js"}),
    "the host script": ("cli/reviewserve.py", swap("var draftRev = 0;", "var draftRev = 1;"), {"host.js"}, {"page.js"}),
    "a file type": ("cli/reviewfiles.py", swap('"font/woff2"', '"font/woff3"'), {"words.json"}, {"base.js"}),
    "the style of the bar": ("cli/review_surfaces/web.py", swap("color-scheme: dark;", "color-scheme: light;"), set(),
                             {"page.js"}),
}


def test_a_change_of_one_source_changes_the_folder(sources):
    """Adversarial where: a source is left out of the folder, so the comparison
    with the committed one stays green after it changed; the digest misses a
    file; or a style keeps its old file beside the new one."""
    folder, written = sources.base / "changed", sources.written()
    faults = []
    for name, (source, change, changed, unchanged) in CHANGES.items():
        done = sources.write_changed(folder, source, change)
        if done.returncode:
            faults.append(f"{name}: {done.stderr[-600:]}")
            continue
        files = read_folder(folder)
        differs = set(list_differences(files, written))
        if not differs - {"assets.json"} or not changed <= differs or unchanged & differs:
            faults.append(f"{name}: differs in {sorted(differs)}")
        if json.loads(files["assets.json"])["digest"] == json.loads(written["assets.json"])["digest"]:
            faults.append(f"{name}: the digest stayed")
        if (fault := find_stamp_fault(files)):
            faults.append(f"{name}: {fault}")
        bars = [[file for file in held if BAR_FILE.fullmatch(file)] for held in (files, written)]
        if len(bars[0]) != len(bars[1]):
            faults.append(f"{name}: an earlier write left its files: {sorted(bars[0])}")
        unsafe = [file for file, data in files.items()
                  if file.endswith(".js") and re.search(rb"</script|<!--", data, re.IGNORECASE)]
        if unsafe:
            faults.append(f"{name}: a script element would end inside {unsafe}")
    assert not faults, "\n".join(faults)


def test_a_folder_that_cannot_be_written_whole_stays_as_it_was(sources, tmp_path):
    """Adversarial where: an unsound state list is written and every page meets
    it later, the widget names are left empty where Node does not give them, or
    the folder is emptied before the fault is found."""
    assert sources.written(), "the sources give no folder as they are"
    folder = tmp_path / "assets"
    folder.mkdir()
    for name in ("page.js", "0123456789abcdef.css", "assets.json"):
        (folder / name).write_text(f"earlier {name}", encoding="utf-8")
    empty = tmp_path / "no-programs"
    empty.mkdir()
    before = read_folder(tmp_path)
    layer = "obsidian/compass-review"
    runs = {
        "a state list that names an unknown state": ("nowhere", lambda: sources.write_changed(
            folder, f"{layer}/machine.js", swap('"initial": "requested"', '"initial": "nowhere"'))),
        "a state list that is no JSON": ("machine.js", lambda: sources.write_changed(
            folder, f"{layer}/machine.js", swap('"initial": "requested"', '"initial": '))),
        "no Node": ("node", lambda: sources.write(folder, PATH=str(empty))),
        "widgets that Node cannot run": ("node|widget", lambda: sources.write_changed(
            folder, f"{layer}/widgets/index.js", append("\n}}}\n"))),
    }
    faults = []
    for name, (reason, run) in runs.items():
        done = run()
        if done.returncode == 0:
            faults.append(f"{name}: a folder was written")
        elif not re.search(reason, done.stderr, re.IGNORECASE):
            faults.append(f"{name}: the reason is not said: {done.stderr[-300:]}")
        if read_folder(tmp_path) != before:
            faults.append(f"{name}: changed {list_differences(read_folder(tmp_path), before)}")
            break
    assert not faults, "\n".join(faults)


# -- the install and the Compass home -----------------------------------------

def make_assets(folder, mark, stamp=None):
    """An invented asset folder at `folder`, replacing what is there; its
    files. No two marks give one digest or one style name."""
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    style = f"/* {mark} */".encode("utf-8")
    files = {"page.js": (f"// {mark} é\n" * 20_000).encode("utf-8"),
             "words.json": json.dumps({"mark": mark}).encode("utf-8"),
             f"{hashlib.sha256(style).hexdigest()[:16]}.css": style}
    files["assets.json"] = json.dumps({"digest": compute_digest(files), "stamp": stamp or STAMP}).encode("utf-8")
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return files


def test_an_install_holds_the_asset_folder_of_the_plugin(tmp_path, monkeypatch):
    """Adversarial where: the install copies the binaries alone, so a project
    has no scripts to place, or an update leaves the styles of the version
    before."""
    plugin = tmp_path / "plugin casa é"
    write_build(plugin / "service" / "bin", invent_builds(), present=TARGETS)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    for mark in ("first", "second"):
        files = make_assets(plugin / "service" / "assets", mark)
        assert self_update.run(["--install-service", str(plugin), ".claude/service"]) == 0
        installed = read_folder(project / ".claude" / "service" / "assets")
        installed.pop(".compass-shipped", None)
        assert not list_differences(installed, files), mark


@pytest.fixture(name="machine")
def make_machine(tmp_path_factory, monkeypatch):
    """A scratch Compass home whose sends use the machine's service."""
    machine = test_reviewmachine.World(tmp_path_factory.mktemp("machine"), monkeypatch)
    yield machine
    machine.close()


def stamp_of(time_step=0, commit="a", edited=""):
    return {"commit": commit * 40, "time": STAMP["time"] + time_step, "edited": edited}


def test_a_start_places_a_later_folder_and_never_an_earlier_one(machine, monkeypatch):
    """Adversarial where: two installs replace each other's folder in turn, the
    stamps are compared by the wrong field, an unreadable `assets.json` stays for
    ever, the folder is placed only with a new binary, or outside the start
    lock."""
    assert reviewmachine.SERVICE_ASSETS.resolve() == ASSETS.resolve()
    installed = machine.base / "install" / "service" / "assets"
    monkeypatch.setattr(reviewmachine, "SERVICE_ASSETS", installed)
    vault = machine.project("horta")
    service = machine.home / "service"
    pointer = service / "assets.json"
    rows = [
        # mark, stamp, whether it is placed
        ("the first", stamp_of(), True),
        ("a later time", stamp_of(10), True),
        ("an earlier time with later edits", stamp_of(9, edited=STAMP["time"] + 999), False),
        ("the same stamp", stamp_of(10), False),
        ("another commit of the same time", stamp_of(10, commit="b", edited=5), False),
        ("edits of the same commit", stamp_of(10, edited=STAMP["time"] + 20), True),
        ("earlier edits of the same commit", stamp_of(10, edited=STAMP["time"] + 19), False),
        ("the same commit with no edit", stamp_of(10), False),
        ("another commit of a later time", stamp_of(11, commit="b"), True),
    ]
    pids, faults, current = set(), [], None

    def start(mark, stamp):
        files = make_assets(installed, mark, stamp)
        assert machine.start(vault) is not None, mark
        pids.add(machine.record()["pid"])
        return files

    def is_current(files):
        if not pointer.is_file() or pointer.read_bytes() != files["assets.json"]:
            return False
        return read_folder(service / "assets" / json.loads(files["assets.json"])["digest"]) == files

    for mark, stamp, is_placed in rows:
        files = start(mark, stamp)
        current = files if is_placed else current
        if not is_current(current):
            faults.append(f"{mark}: {pointer.read_bytes() if pointer.is_file() else 'no assets.json'}")
            current = files
    assert not faults, "\n".join(faults)

    pointer.write_bytes(b'{"digest": "')
    files = start("after an unreadable file", stamp_of())
    assert is_current(files), "an unreadable assets.json was kept"

    with reviewserve.hold_file_lock(machine.home / reviewmachine.LOCK_NAME, 10):
        later = make_assets(installed, "behind the lock", stamp_of(20))
        starting = threading.Thread(target=machine.start, args=(vault,), daemon=True)
        starting.start()
        time.sleep(1)
        kept = is_current(files)
    starting.join(60)
    assert kept, "the folder was placed while another client held the start lock"
    assert is_current(later)
    assert len(pids) == 1 and machine.record()["pid"] in pids, f"the service was replaced: {pids}"


def test_a_running_service_shows_the_folder_placed_last(world, start_faulty, tmp_path):  # noqa: F811
    """Adversarial where: the service keeps the files or the folder it started
    with, takes a new `assets.json` only when its time is later than the last,
    or fails for good when it started before any folder was placed."""
    project = world.project()
    process = start_faulty(project)
    service = world.home / "service"

    def place(mark, age=None):
        files = make_assets(tmp_path / mark, mark)
        shutil.copytree(tmp_path / mark, service / "assets" / json.loads(files["assets.json"])["digest"])
        staged = service / "assets.json.new"
        staged.write_bytes(files["assets.json"])
        if age is not None:
            os.utime(staged, (time.time() - age, time.time() - age))
        reviewmachine.retry_while_refused(lambda: os.replace(staged, service / "assets.json"))
        return files

    def ask(name):
        status, _, body = http_request(project.port, "GET", project.bar(f"/fault-asset?file={name}"))
        return status, body

    status, body = ask("page.js")
    assert status != 200 and json.loads(body or b"{}").get("error"), f"with no folder placed: {status} {body[:200]!r}"
    for mark, age in (("first", None), ("second", None), ("with an older time", 3600)):
        files = place(mark, age)
        for name in ("page.js", "words.json"):
            status, body = ask(name)
            assert (status, body) == (200, files[name]), f"{mark}, {name}: {status}, {body[:80]!r}"
        # What no `assets.json` names can be removed at any time.
        for folder in (service / "assets").iterdir():
            if folder.name != json.loads(files["assets.json"])["digest"]:
                shutil.rmtree(folder)
    assert process.poll() is None and world.read_record()["pid"] == process.pid
    assert wait_until(project.answers, 5)
