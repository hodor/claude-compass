"""One case run against the two review services: the Python one of
`reviewserve.py` and the Rust one of `plugin/service/`.

How to add a case. Import the fixtures, build a project folder that holds
`.compass`, and open it:

    from tests.servicepair import compare, open_side, rust_service  # noqa: F401

    def test_the_bar_escapes_a_title(open_side, tmp_path):
        side = open_side(build_project(tmp_path / "project"))

        def case(side):
            return side.ask("GET", side.bar(RID))

        seen = compare(side, case)
        assert seen.status == 200 and b"&lt;b&gt;" in seen.body

The test runs twice, as `[python]` and as `[rust]`. `open_side` copies the
folder, so each service has a copy of its own with the same bytes, the same
times of change and the same secret, and the two make equal tokens, channel keys
and ETags. The folder that was built is never served.

`case(side)` asks one service and returns what it saw: an `Answer`, or a dict, a
list or a tuple of answers and other values, such as `side.review_files()` after
a post. `compare` runs it on `side` and, for the Rust service, on the Python one
as well, and fails with each place where the two differ. It returns what `side`
gave, and the test asserts on that the thing the case is about: two services can
be equal because both refuse. A test that needs no comparison calls `side.ask`
and asserts, and `[rust]` alone then says what the Rust service lacks.

The two copies start equal and each is changed by its own requests, so a case
does all its steps, and its changes of files through `side.put`, inside `case`.
Times that a file holds are written into the folder before it is opened.

How to state a difference that is accepted. Every comparison leaves out what
`ACCEPTED` names. One more, for one case, is passed with its reason:

    LATER = Accepted("each service stamps a note with its own clock", blank_times)
    compare(side, case, accepted=[LATER])

`blank_times(value)` is called with each `Answer` and each other value inside
what the case returned, for both services, and returns the value to compare.
`drop_headers("etag")` makes one that leaves headers out.

`open_side(folder, own_process=True)` runs the Python service as a process of its
own too, so that `side.pid` can be measured. The Rust service is one process for
the whole run, started when the first `[rust]` case opens a project; it shows the
committed asset folder `plugin/service/assets/`.
"""

import collections
import http.client
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from tests import servicebin  # noqa: E402
from tests.test_review_serve import (  # noqa: E402
    COMPASS,
    free_start_port,
    kill_pid,
    post_call,
    stop_service,
    token_for,
)
from tests.test_review_serve_projects import World, proves, wait_until  # noqa: E402

SIDES = ("python", "rust")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ASSETS = servicebin.SERVICE / "assets"
# The time of change `Side.put` gives a file, in nanoseconds: one that no whole second or microsecond rounds to.
WRITTEN_AT = 1_790_000_000_123_456_700
START_SECONDS = 20
OWN = object()

# `headers` maps each lowercase name to its value; the values of a repeated header are joined by ", ".
Answer = collections.namedtuple("Answer", "status headers body")
# `why` is the reason a difference is accepted; `change` is called with each value compared.
Accepted = collections.namedtuple("Accepted", "why change")


# -- one service --------------------------------------------------------------

class Side:
    """One copy of the project and the service that serves it. `name` is one of
    SIDES. `twin` is the Python side of a Rust one, started at its first use,
    and None for a Python side."""

    def __init__(self, name, folder, secret, pid, find_twin=None):
        self.name = name
        self.folder = folder
        self.vault = folder / ".compass"
        self.secret = secret
        self.pid = pid
        self._find_twin = find_twin

    @property
    def twin(self):
        return self._find_twin and self._find_twin()

    @property
    def port(self):
        return reviewserve.read_info(self.vault)["port"]

    def token(self, rid):
        return token_for(self.secret, rid)

    def bar(self, rid, tail="", token=None):
        return f"/r/{rid}/{self.token(rid) if token is None else token}{tail}"

    def page(self, rid, index, tail="", token=None):
        return f"/r/{rid}/{index}/{self.token(rid) if token is None else token}{tail}"

    def ask(self, method, path, body=None, headers=(), host=OWN, origin=OWN):
        """The `Answer` to one request. `body` is bytes or a value sent as JSON.
        `host` and `origin` are the service's own, the origin on a POST only;
        None leaves the header out."""
        port = self.port
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            host = f"127.0.0.1:{port}" if host is OWN else host
            if origin is OWN:
                origin = f"http://127.0.0.1:{port}" if method == "POST" else None
            sent = {"Host": host, "Origin": origin}
            data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode("utf-8")
            if method == "POST":
                sent.update({"Content-Type": "application/json", "Content-Length": str(len(data))})
            for name, value in {**sent, **dict(headers)}.items():
                if value is not None:
                    connection.putheader(name, value)
            connection.endheaders()
            try:
                connection.send(data)
            except ConnectionError:
                pass  # refused by its length before the body was read; the answer is on the socket
            reply = connection.getresponse()
            held = {}
            for name, value in reply.getheaders():
                held.setdefault(name.lower(), []).append(value)
            return Answer(reply.status, {name: ", ".join(values) for name, values in held.items()}, reply.read())
        finally:
            connection.close()

    def call(self, name, body):
        """The `Answer` to a `POST /<name>` that proves the project's secret."""
        return Answer(*post_call(self.port, self.secret, name, body))

    def put(self, relative, data, at=WRITTEN_AT):
        """Writes the file `relative` of the project with the time of change `at`,
        so its ETag is the same on both sides; its path."""
        path = self.folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        os.utime(path, ns=(at, at))
        return path

    def review_files(self):
        """`{name: bytes}` of the review folder, without the files of the service
        itself."""
        return {path.name: path.read_bytes() for path in reviewlib.review_dir(self.vault).iterdir()
                if path.is_file() and not path.name.startswith("serve")}


def write_secret(folder, secret):
    """Puts `secret` in the `serve.json` of the project, where a service that
    starts to serve it takes it from; no process and no port of a service."""
    vault = folder / ".compass"
    reviewserve.write_info(vault, {"port": free_start_port(1), "pid": 0, "secret": secret})


def open_python(folder, secret, own_process):
    """`(Side, function that ends its service)`."""
    write_secret(folder, secret)
    vault = folder / ".compass"
    port = free_start_port(1)
    if not own_process:
        service = reviewserve.Service(vault, port=port, idle_seconds=None)
        service.start()
        return Side("python", folder, secret, os.getpid()), lambda: stop_service(service)
    # The service prints its address once it holds the port. Its `serve.json` is not looked at before: Windows
    # refuses to replace a file that another process has open, and the start would fail.
    said = folder.with_name(folder.name + ".out")
    with open(said, "wb") as out:
        process = subprocess.Popen(
            [sys.executable, str(COMPASS), "review", "--serve", "--port", str(port)], cwd=folder,
            env={**os.environ, "CLAUDE_PROJECT_DIR": str(folder)}, stdin=subprocess.DEVNULL, stdout=out,
            stderr=subprocess.STDOUT, creationflags=NO_WINDOW)

    def end():
        kill_pid(process.pid)
        process.wait(10)

    def has_started():
        return process.poll() is not None or said.read_bytes().startswith(b"http://")

    if not (wait_until(has_started, START_SECONDS) and process.poll() is None
            and wait_until(lambda: proves(reviewserve.read_info(vault)["port"], secret), START_SECONDS)):
        end()
        raise AssertionError(f"the Python service did not serve {folder} (exit {process.returncode}): "
                             f"{said.read_text(encoding='utf-8', errors='replace')[-800:]}")
    return Side("python", folder, secret, reviewserve.read_info(vault)["pid"]), end


class RustService:
    """The one Rust service of the run, on a Compass home of its own."""

    def __init__(self, base):
        self.world = World(base, None)
        self.pid = None

    def place_assets(self):
        """Puts the committed asset folder where a running service looks for it."""
        record = ASSETS / "assets.json"
        if record.is_file():
            service = self.world.home / "service"
            shutil.copytree(ASSETS, service / "assets" / json.loads(record.read_bytes())["digest"], dirs_exist_ok=True)
            shutil.copy2(record, service / "assets.json")

    def open(self, folder, secret, find_twin):
        write_secret(folder, secret)
        project = SimpleNamespace(vault=folder / ".compass", folder=folder)
        if self.pid is None or not reviewpost.is_alive(self.pid):
            self.place_assets()
            scratch = {"COMPASS_HOME": str(self.world.home), reviewserve.PORT_VARIABLE: str(self.world.first_port)}
            with mock.patch.dict(os.environ, scratch):
                self.world.start(project)
            self.pid = self.world.read_record()["pid"]
        else:
            self.world.attach(project)
        held = reviewserve.read_info(project.vault)
        assert held["secret"] == secret, "the Rust service took another secret than the one of serve.json"
        return Side("rust", folder, secret, self.pid, find_twin)


@pytest.fixture(scope="session")
def rust_service(tmp_path_factory):
    service = RustService(tmp_path_factory.mktemp("rust-service"))
    yield service
    service.world.close()


@pytest.fixture(params=SIDES)
def open_side(request, tmp_path_factory):
    """`open_side(folder, own_process=False)`: the `Side` of this run for a copy
    of the project at `folder`."""
    ends = []

    def open_one(folder, own_process=False):
        base = tmp_path_factory.mktemp("sides")
        secret = secrets.token_urlsafe(32)
        copies = {name: base / name / Path(folder).name for name in SIDES}
        held = []

        def find_python():
            if not held:
                side, end = open_python(copies["python"], secret, own_process)
                ends.append(end)
                held.append(side)
            return held[0]

        shutil.copytree(folder, copies["python"], symlinks=True)
        if request.param == "python":
            return find_python()
        shutil.copytree(folder, copies["rust"], symlinks=True)
        return request.getfixturevalue("rust_service").open(copies["rust"], secret, find_python)

    yield open_one
    for end in ends:
        end()


# -- the comparison -----------------------------------------------------------

def drop_headers(*names):
    """The change that leaves the headers `names` out of each `Answer`."""
    def change(value):
        if not isinstance(value, Answer):
            return value
        return value._replace(headers={name: held for name, held in value.headers.items() if name not in names})

    return change


ACCEPTED = [
    Accepted("Python answers in HTTP/1.0, names itself and the time and closes; Rust answers in HTTP/1.1 and keeps "
             "the connection", drop_headers("server", "date", "connection", "keep-alive")),
]


def change_values(value, accepted):
    """`value` with every accepted change made to each `Answer` and each other
    value inside it."""
    if isinstance(value, dict):
        return {name: change_values(held, accepted) for name, held in value.items()}
    if isinstance(value, (list, tuple)) and not isinstance(value, Answer):
        return [change_values(held, accepted) for held in value]
    for one in accepted:
        value = one.change(value)
    return value


def find_differences(python, rust, where="it"):
    """One line for each place where the two values differ."""
    if type(python) is not type(rust):
        return [f"{where}: Python {python!r:.300}, Rust {rust!r:.300}"]
    if isinstance(python, Answer):
        return [line for name in Answer._fields
                for line in find_differences(getattr(python, name), getattr(rust, name), f"{where}.{name}")]
    if isinstance(python, dict):
        lines = [f"{where}[{name!r}]: only {side} has it: {held[name]!r:.200}"
                 for side, held, other in (("Python", python, rust), ("Rust", rust, python))
                 for name in held if name not in other]
        return lines + [line for name in python if name in rust
                        for line in find_differences(python[name], rust[name], f"{where}[{name!r}]")]
    if isinstance(python, list):
        lines = [] if len(python) == len(rust) else [f"{where}: Python has {len(python)}, Rust {len(rust)}"]
        return lines + [line for at, pair in enumerate(zip(python, rust))
                        for line in find_differences(*pair, f"{where}[{at}]")]
    if python == rust:
        return []
    if not isinstance(python, (bytes, str)):
        return [f"{where}: Python {python!r}, Rust {rust!r}"]
    at = next((i for i, (a, b) in enumerate(zip(python, rust)) if a != b), min(len(python), len(rust)))
    start = max(0, at - 40)
    return [f"{where} differs from {at} on, Python has {len(python)}, Rust {len(rust)}:\n"
            f"    Python {python[start:at + 80]!r}\n    Rust   {rust[start:at + 80]!r}"]


def compare(side, case, accepted=()):
    """What `case(side)` returned. For a Rust side the case runs on its Python
    twin too, and each difference that is not accepted fails the test."""
    seen = case(side)
    twin = side.twin
    if twin is not None:
        changes = [*ACCEPTED, *accepted]
        lines = find_differences(change_values(case(twin), changes), change_values(seen, changes))
        assert not lines, f"{len(lines)} differences:\n" + "\n".join(lines[:12])
    return seen
