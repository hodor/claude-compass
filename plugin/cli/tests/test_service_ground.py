"""The ground the review routes of the service stand on: the order in which a
request is refused, the limits of a body, the read lane and the write lane, a
file sent in parts, a held connection and its check, and JSON written as Python
writes it.

The service runs as a process and is reached over HTTP. Every test runs the
build with the `fault-injection` feature, as `test_review_machine_faults.py`
does. A build without the feature answers the addresses below as unknown.

The contract of the command line:

`compass-review-service parity json <file>` reads `<file>`, UTF-8 with one JSON
text on each line, ended by a line feed. For each text it prints four records,
in this order:

    indent   `json.dumps(value, indent=2, ensure_ascii=False)`
    line     `json.dumps(value)`
    sorted   `json.dumps(value, sort_keys=True)`
    strict   the `line` form, of the value the reader of request bodies reads

A record is the line `<name> <n>`, then the n bytes of the text in UTF-8, then a
line feed. A form that cannot be written, and a text the strict reader does not
take, is the one line `<name> refused`. The command exits 0.

The contract of the test build. Its routes are rows of the route table, so they
pass the checks, the limits and the lanes that every other route passes. Below,
`<bar>` is `/r/<id>/<review token>`, `<page>` is `/r/<id>/<position>/<review
token>`, and `<tmp>` is the `tmp` folder of the project's vault.

`POST <bar>/fault-write`, write lane, body limit 1 MB
`POST <bar>/fault-write-large`, write lane, body limit 4 MB
    The first line of the body is the post's name, letters and digits. Once the
    post has its place on the lane it
    1. adds the line `<name>` to `<tmp>/fault-started`;
    2. waits while the file `<tmp>/fault-gates/<name>` exists, by the wait that a
       route uses for a lock file, looking again at least every 50 ms;
    3. reads `<tmp>/fault-read` as a route reads a file of the project; no such
       file is no fault;
    4. answers 200 `{"size": <bytes of the body>}`, and asks for a check of the
       held connections of its project.

`GET <bar>/fault-part?file=<name>[&first=<a>&count=<n>]`
    200 with `<tmp>/<name>` as a file part: `count` bytes from byte `first`, or
    the whole file. The read of each part of a file whose name starts with
    `fault-slow` takes 400 ms more.

`GET <page>/fault-held[?again=<ms>]`
    Holds the connection as an event stream of the page. Each run of its `check`
    sends `data: check` and a blank line, and names a next look `<ms>` later when
    `again` is given. Once `<tmp>/fault-end` exists, a check sends `data: end` and
    a blank line, and the connection ends.

Adversarial themes: a check made out of its order, so that an answer tells a
stranger which addresses exist; a body read before it is refused; a wait for a
lock taken for a folder that does not answer; a lane with no bound; a file read
on the loop thread or held whole in memory; a page told of every write, or of
none; a JSON writer that is right for the plain values alone.
"""

import collections
import hashlib
import http.client
import json
import os
import random
import select
import socket
import statistics
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests import servicebin  # noqa: E402
from tests.test_review_machine_faults import (  # noqa: E402
    block,  # noqa: F401  (fixture)
    fault_build,  # noqa: F401  (fixture)
    is_named_unreachable,
    open_events,
    start_faulty,  # noqa: F401  (fixture)
)
from tests.test_review_serve import ask_challenge, build_call, post_call, token_for  # noqa: E402
from tests.test_review_serve_projects import (  # noqa: E402
    WINDOWS_ONLY,
    proves,
    renames_within,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)
from tests.test_service_watch_post import count_resources  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MB = 1024 * 1024
WRITE_LIMIT = 1 * MB
LARGE_LIMIT = 4 * MB
STOP_LIMIT = 4096
ATTACH_LIMIT = 64 * 1024
PART = 256 * 1024
# Over the limit of every route.
HUGE = 64 * MB
FOR_ONE_PROJECT = 8
FOR_THE_PROCESS = 32
# Threads that are not of the lane and may run while they are counted.
SPARE_THREADS = 3
# The longest a request may take while a write of the same project waits.
READ_BAR = 0.2
OWN = object()

Answer = collections.namedtuple("Answer", "status reason headers body")


# -- requests -----------------------------------------------------------------

def send(port, method, path, *, hosts=None, origin=OWN, length=OWN, body=b"", headers=(), seconds=10):
    """Sends one request and returns its socket. `length` is what the request
    declares, None for no `Content-Length`; `body` is what is sent of it."""
    own = f"127.0.0.1:{port}"
    lines = [f"{method} {path} HTTP/1.1", *(f"Host: {host}" for host in ([own] if hosts is None else hosts))]
    if origin is OWN:
        origin = f"http://{own}" if method == "POST" else None
    if origin is not None:
        lines.append(f"Origin: {origin}")
    if length is OWN:
        length = len(body) if method == "POST" else None
    if length is not None:
        lines.append(f"Content-Length: {length}")
    lines += [f"{name}: {value}" for name, value in headers]
    sock = socket.create_connection(("127.0.0.1", port), timeout=seconds)
    try:
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body)
    except (ConnectionError, TimeoutError):
        pass  # refused before the body was sent whole; the answer is on the socket
    return sock


def receive(sock):
    """The answer that arrives on `sock`, which is closed; its status is None
    when none arrived."""
    with sock:
        reply = http.client.HTTPResponse(sock)
        try:
            reply.begin()
            body = reply.read()
        except TimeoutError:
            return Answer(None, "no answer in time", {}, b"")
        except (ConnectionError, http.client.HTTPException) as error:
            return Answer(None, f"no whole answer: {error!r}", {}, b"")
        return Answer(reply.status, reply.reason, {k.lower(): v for k, v in reply.getheaders()}, body)


def ask(port, method, path, **options):
    return receive(send(port, method, path, **options))


def find_refusal_fault(answer, status):
    """What is wrong with `answer` as a refusal with `status`, or None."""
    if answer.status != status:
        return f"{answer.status} ({answer.reason}), not {status}"
    try:
        said = json.loads(answer.body)
    except ValueError:
        return f"{status} with a body that is no JSON: {answer.body[:80]!r}"
    if not (isinstance(said, dict) and isinstance(said.get("error"), str) and said["error"].strip()):
        return f"{status} without its words: {said!r}"
    wanted = {"content-type": "application/json", "cache-control": "no-store", "referrer-policy": "no-referrer",
              "x-content-type-options": "nosniff"}
    for name, value in wanted.items():
        if not answer.headers.get(name, "").startswith(value):
            return f"{status} with {name}: {answer.headers.get(name)}"
    if answer.reason == "Internal Server Error":
        return f"{status} with the reason of a 500"
    return None


# -- the hooks of the test build ----------------------------------------------

class Lane:
    """The posts of `fault-write` in one project."""

    def __init__(self, project):
        self.project = project
        self.tmp = project.vault / "tmp"
        self.gates = self.tmp / "fault-gates"
        self.gates.mkdir(exist_ok=True)

    def close(self, *names):
        for name in names:
            (self.gates / name).write_bytes(b"")

    def open(self, name):
        (self.gates / name).unlink()

    def open_all(self):
        for gate in list(self.gates.iterdir()):
            gate.unlink()

    def started(self):
        path = self.tmp / "fault-started"
        text = path.read_text(encoding="ascii") if path.is_file() else ""
        return [name for name in text.split("\n") if name]

    def wait_for(self, *names, seconds=15):
        """Whether the posts that have started become `names`, in any order."""
        return wait_until(lambda: sorted(self.started()) == sorted(names), seconds)

    def post(self, name, seconds=40):
        """Sends the post `name`, whose gate is closed, and returns its socket
        once the loop has taken the request: two pings sent after it have been
        answered."""
        port, secret = self.project.port, self.project.secret
        sock = send(port, "POST", self.project.bar("/fault-write"), body=name.encode("ascii"), seconds=seconds)
        assert proves(port, secret) and proves(port, secret), "the project's port stopped answering"
        if select.select([sock], [], [], 0)[0]:
            raise AssertionError(f"the post {name} did not wait at its gate: {receive(sock)}")
        return sock


def find_write_fault(answer, size):
    if answer.status != 200:
        return f"{answer.status} ({answer.reason}) {answer.body[:120]!r}"
    said = json.loads(answer.body)
    return None if said == {"size": size} else f"200 {said!r}, not the size {size}"


def fill(name, size):
    """A body of `size` bytes whose first line is `name`."""
    start = name.encode("ascii") + b"\n"
    return start + b"x" * (size - len(start))


# -- JSON ---------------------------------------------------------------------

CHARACTERS = ["a", "Z", "0", " ", "<", "&", "/", '"', "\\", "\b", "\f", "\n", "\r", "\t", "\0", "\x01", "\x1f", "\x7f",
              "\x80", "\u00e9", "\u2028", "\u2029", "\u4e00", "\u4e2d", "\ufffd", "\uffff", "\U0001f600",
              "\U0010ffff", "\ud800", "\udbff", "\udc00", "\udfff"]
KEYS = ["", "a", "b", "A", "a\0", "a!", "\0", "\0\x01", "\u00e9", "\u4e00", "\uffff", "\U0001f600", "\ud800", "\udfff",
        "10", "9"]
LITERALS = ["null", "true", "false"]
ODD_NUMBERS = ["0", "-0", "-0.0", "0.0", "1.0", "0.1", "1e5", "1E+05", "1e15", "1e16", "1e22", "1e23", "123456789012345680.0",
               "0.0001", "0.00001", "1e-7", "5e-324", "2.2250738585072014e-308", "1.7976931348623157e308", "1e400",
               "-1e400", "1e-400", "0.1000000000000000055511151231257827", "9007199254740993", "9007199254740993.0",
               "18446744073709551616", "-9223372036854775809", "1" + "0" * 60, "-" + "9" * 45, "NaN", "Infinity",
               "-Infinity"]
# Each text shows a way to write a value that a drawn one seldom does.
NAMED_TEXTS = {
    "members keep the order they are read in": '{"b": 1, "a": 2, "c": {"z": 1, "y": 2}}',
    "a member read twice keeps its first place and its last value": '{"a": 1, "b": 2, "a": 3}',
    "keys sort by code point": '{"\\ud83d\\ude00": 1, "\\uffff": 2, "\\ud800": 3, "a": 4, "\\u0000": 5, "B": 6, '
                               '"\\u0000\\u0001": 7, "": 8, "\\u4e00": 9}',
    "nested objects are sorted too": '{"b": [{"d": 1, "c": 2}], "a": {"f": 1, "e": 2}}',
    "empty containers": '{"a": [], "b": {}, "c": [[], {}, [[]]]}',
    "a surrogate pair is one character": '"\\ud83d\\ude00"',
    "a pair in the wrong order is two surrogates": '"\\ude00\\ud83d"',
    "a high surrogate before another escape": '"\\ud83d\\u0041"',
    "a lone surrogate in a key": '{"\\udc00": 1}',
    "NUL before a character a held surrogate is marked by": '"\\u0000\\u4e00\\u0000\\u0000"',
    "a character outside ASCII as it is": '"\u00e9 \u4e2d \U0001f600 \u2028"',
    "DEL": '"\\u007f"',
    "a constant deep inside": '[1, {"a": [NaN]}]',
    "a number too large for a float": '[1e400, -1e400]',
    "white space": ' { "a" :\t[ 1 , 2 ] } ',
    "twenty deep": "[" * 20 + '{"a": 1}' + "]" * 20,
}


def draw_string(rng, text):
    out = []
    for char in text:
        code = ord(char)
        plain = code >= 0x20 and char not in '"\\' and not 0xD800 <= code < 0xE000
        if plain and rng.random() < 0.6:
            out.append(char)
        elif code > 0xFFFF:
            code -= 0x10000
            out.append(f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04X}")
        else:
            out.append(f"\\u{code:04x}")
    return '"' + "".join(out) + '"'


def draw_number(rng):
    kind = rng.randrange(4)
    if kind == 0:
        return rng.choice(ODD_NUMBERS)
    if kind == 1:
        return str(rng.randint(-10 ** rng.randint(1, 50), 10 ** rng.randint(1, 50)))
    if kind == 2:
        return repr(round(rng.uniform(-1000, 1000), rng.randint(0, 6)))
    value = struct.unpack("<d", rng.getrandbits(64).to_bytes(8, "little"))[0]
    return repr(value) if value - value == 0 else "0.5"


def draw_text(rng, depth=0):
    """One JSON text; a key can come twice in an object."""
    kind = rng.randrange(6 if depth < 4 else 4)
    if kind == 0:
        return rng.choice(LITERALS)
    if kind == 1:
        return draw_number(rng)
    if kind < 4:
        return draw_string(rng, "".join(rng.choice(CHARACTERS) for _ in range(rng.randint(0, 6))))
    count = rng.randint(0, 5)
    space = rng.choice(["", " "])
    if kind == 4:
        return "[" + ("," + space).join(draw_text(rng, depth + 1) for _ in range(count)) + "]"
    members = (draw_string(rng, rng.choice(KEYS)) + ":" + space + draw_text(rng, depth + 1) for _ in range(count))
    return "{" + ("," + space).join(members) + "}"


def refuse_constant(name):
    raise ValueError(name)


def write_as_python(text):
    """`{form: bytes}` of what `parity json` prints for `text`, None for a form
    that is refused."""
    value = json.loads(text)
    forms = {"indent": json.dumps(value, indent=2, ensure_ascii=False), "line": json.dumps(value),
             "sorted": json.dumps(value, sort_keys=True)}
    try:
        forms["strict"] = json.dumps(json.loads(text, parse_constant=refuse_constant))
    except ValueError:
        forms["strict"] = None
    out = {}
    for name, form in forms.items():
        try:
            out[name] = None if form is None else form.encode("utf-8")
        except UnicodeEncodeError:
            out[name] = None
    return out


def read_records(output):
    """The `(name, bytes or None)` records of `parity json`."""
    records, at = [], 0
    while at < len(output):
        end = output.index(b"\n", at)
        name, size = output[at:end].decode("ascii").split(" ")
        at = end + 1
        if size == "refused":
            records.append((name, None))
            continue
        records.append((name, output[at:at + int(size)]))
        at += int(size)
        assert output[at:at + 1] == b"\n", f"the record {name} is not {size} bytes long"
        at += 1
    return records


def test_parity_json_writes_every_value_as_python_does(fault_build, tmp_path):  # noqa: F811
    """Adversarial where: members lose their order, a repeated one moves to the
    end, keys sort by UTF-16 units or by the form a surrogate is held in, a whole
    number passes through a float, a float is printed as Rust prints it, DEL or
    a character outside ASCII is escaped in the wrong form, or a lone surrogate
    is written instead of refused."""
    rng = random.Random(2718)
    texts = [*NAMED_TEXTS.values(), *ODD_NUMBERS, *(draw_text(rng) for _ in range(500))]
    source = tmp_path / "valores é.jsonl"
    source.write_bytes("".join(text + "\n" for text in texts).encode("utf-8"))
    done = subprocess.run([*servicebin.build_command(fault_build), "parity", "json", str(source)],
                          capture_output=True, timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 0, f"exit {done.returncode}: {done.stderr.decode('utf-8', 'replace')[:600]}"
    records = read_records(done.stdout)
    wanted = [(text, name, form) for text in texts for name, form in write_as_python(text).items()]
    assert [name for name, _ in records] == [name for _, name, _ in wanted]
    wrong = [f"{name} of {text[:200]!r}\n  python  {form!r}\n  service {written!r}"
             for (text, name, form), (_, written) in zip(wanted, records) if form != written]
    assert not wrong, f"{len(wrong)} of {len(wanted)} forms differ:\n" + "\n".join(line[:900] for line in wrong[:5])


# -- the order of the checks --------------------------------------------------

def test_a_request_is_refused_by_the_first_check_it_fails(world, start_faulty):  # noqa: F811
    """Adversarial where: a later check answers for an earlier one, so that a
    foreign page or a holder of no token learns which addresses exist or how
    large a body may be; or a refusal has no words for the bar to show. Each
    row fails its check and at least one after it, except those that show where
    a check ends. A declared body is never sent."""
    project = world.project()
    start_faulty(project)
    port, secret, rid = project.port, project.secret, project.rid
    write = project.bar("/fault-write")
    wrong = "0" * 64
    foreign = f"evil.example:{port}"
    long_name, longest = "n" * 81, "n" * 80
    # The proof that `/ping` gives anyone is the token of this name.
    signed = "ping\0compass-review"

    def named(name, spelled=None):
        return f"/r/{spelled or name}/{token_for(secret, name)}/nope"

    rows = [
        # name, status, method, path, options
        ("a foreign host, an unknown address", 403, "GET", "/nope", {"hosts": [foreign]}),
        ("two host lines, an unknown address", 403, "GET", "/nope", {"hosts": [f"127.0.0.1:{port}"] * 2}),
        ("no host, an unknown address", 403, "GET", "/nope", {"hosts": []}),
        ("a foreign host, a right token", 403, "GET", project.bar("/nope"), {"hosts": [foreign]}),
        ("a post with no origin, an unknown address", 403, "POST", "/nope", {"origin": None}),
        ("a post from a foreign origin, a body too large", 403, "POST", write,
         {"origin": "http://evil.example", "length": HUGE}),
        ("a post from a page of no origin, no length", 403, "POST", write, {"origin": "null", "length": None}),
        ("an unknown address", 404, "POST", "/nope", {}),
        ("a wrong token, a body too large", 403, "POST", project.bar("/fault-write", wrong), {"length": HUGE}),
        ("a wrong token, no length", 403, "POST", project.bar("/fault-write", wrong), {"length": None}),
        ("a wrong token, an unknown tail", 403, "GET", project.bar("/nope", wrong), {}),
        ("a wrong token, an unknown tail of a page", 403, "GET", project.page("/nope", wrong), {}),
        ("a review with no token", 403, "GET", f"/r/{rid}", {}),
        ("a page with no token", 403, "GET", f"/r/{rid}/1", {}),
        ("a name of 81 characters with its token", 403, "GET", named(long_name), {}),
        ("a name of 80 characters with its token", 404, "GET", named(longest), {}),
        ("a name that a ping signs", 403, "GET", named(signed, "ping%00compass-review"), {}),
        ("a name with a dot and its token", 403, "GET", named("a.b"), {}),
        ("a name written in escapes", 404, "GET", named(rid, f"%{ord(rid[0]):02x}{rid[1:]}"), {}),
        ("a right token, an unknown tail, a body too large", 404, "POST", project.bar("/nope"), {"length": HUGE}),
        ("a right token, an unknown tail, no length", 404, "POST", project.bar("/nope"), {"length": None}),
        ("a right token, an unknown tail of a page", 404, "GET", project.page("/nope"), {}),
        ("no length", 411, "POST", write, {"length": None}),
        ("a body too large", 413, "POST", write, {"length": HUGE}),
        ("two lengths", 400, "GET", "/ping", {"headers": [("Content-Length", "1"), ("Content-Length", "2")]}),
        ("a nonce too short", 400, "GET", "/ping?nonce=short", {}),
        ("a wrong method", 405, "POST", "/ping", {}),
        ("a stop with no proof", 403, "POST", "/stop", {"body": b"{}"}),
        ("a page of a review that is not there", 404, "GET",
         f"/r/nobody/1/{token_for(secret, 'nobody')}/events", {}),
    ]
    faults = []
    for name, status, method, path, options in rows:
        fault = find_refusal_fault(ask(port, method, path, seconds=5, **options), status)
        if fault:
            faults.append(f"{name}: {fault}")
    assert not faults, "\n".join(faults)
    assert proves(port, secret), "the project stopped answering"


# -- the limits of a body -----------------------------------------------------

def test_a_body_is_taken_up_to_the_limit_of_its_route(world, start_faulty):  # noqa: F811
    """Adversarial where: one limit serves every route, the limit is off by one,
    a body over it is waited for or kept before it is refused, a length of many
    digits wraps, or a client that sends its whole body meets a reset instead of
    the answer."""
    project = world.project()
    start_faulty(project)
    port = project.port
    faults = []
    for tail, limit in (("/fault-write", WRITE_LIMIT), ("/fault-write-large", LARGE_LIMIT)):
        path = project.bar(tail)
        whole = find_write_fault(ask(port, "POST", path, body=fill("whole", limit), seconds=30), limit)
        rows = [("at the limit", whole)]
        for name, length, status in (("one over", limit + 1, 413), ("no number of bytes", "9" * 40, 400)):
            rows.append((f"{name}, the body not sent",
                         find_refusal_fault(ask(port, "POST", path, length=length, seconds=5), status)))
        rows.append(("one over, the body sent",
                     find_refusal_fault(ask(port, "POST", path, body=fill("over", limit + 1), seconds=30), 413)))
        faults += [f"{tail} {name}: {fault}" for name, fault in rows if fault]
    assert not faults, "\n".join(faults)
    assert Lane(project).started() == ["whole", "whole"], "a refused post reached its route"
    assert find_write_fault(ask(port, "POST", project.bar("/fault-write"), body=b"after"), 5) is None


def test_a_proved_call_over_its_limit_is_refused_as_one_with_no_proof(world, start_faulty):  # noqa: F811
    """Adversarial where: a caller with no proof learns from a 413 that a call
    exists, its body is waited for, or a call just at its limit is refused."""
    project = world.project()
    start_faulty(project)
    record = world.read_record()

    def call(port, secret, name, body, declared=None):
        data, headers = build_call(port, secret, name, body, ask_challenge(port))
        return ask(port, "POST", f"/{name}", headers=list(headers.items()),
                   **({"body": data} if declared is None else {"length": declared})).status

    attach = json.dumps({"vault": str(project.vault)}).encode("utf-8")
    main, mine = (record["port"], record["secret"], "attach"), (project.port, project.secret, "stop")
    found = {
        "attach at its limit": call(*main, attach.ljust(ATTACH_LIMIT)),
        "attach one over": call(*main, attach.ljust(ATTACH_LIMIT + 1)),
        "attach far over, not sent": call(*main, attach, HUGE),
        "stop one over": call(*mine, b"{}".ljust(STOP_LIMIT + 1)),
        "stop far over, not sent": call(*mine, b"{}", HUGE),
    }
    assert proves(project.port, project.secret), "a refused stop released the project"
    found["stop at its limit"] = call(*mine, b"{}".ljust(STOP_LIMIT))
    assert found == {"attach at its limit": 200, "attach one over": 403, "attach far over, not sent": 403,
                     "stop one over": 403, "stop far over, not sent": 403, "stop at its limit": 200}


# -- the lanes ----------------------------------------------------------------

def test_a_write_that_waits_for_a_lock_holds_up_no_read(world, start_faulty):  # noqa: F811
    """Adversarial where: a write runs on the read lane, so a page waits as long
    as the lock is held, or the wait counts as a read of a folder that does not
    answer and the project is called not reachable after 1 s."""
    project = world.project()
    start_faulty(project)
    lane = Lane(project)
    lane.close("held")
    sock = lane.post("held")
    assert lane.wait_for("held"), "the post did not start"
    statuses, seconds, began = set(), [], time.monotonic()
    while time.monotonic() - began < 5:
        asked = time.monotonic()
        statuses.add(open_events(world, project, seconds=10))
        seconds.append(time.monotonic() - asked)
        time.sleep(0.05)
    lane.open("held")
    answer = receive(sock)
    assert statuses == {200}, f"reads beside a waiting write were answered {statuses}"
    # The middle one: one slow read of many is the computer's, a held lane slows them all.
    assert statistics.median(seconds) < READ_BAR, sorted(seconds)
    assert find_write_fault(answer, len(b"held")) is None, answer
    assert not is_named_unreachable(world, project)


def test_a_read_inside_a_write_that_does_not_answer_marks_its_project_alone(world, start_faulty, block):  # noqa: F811
    """Adversarial where: only the read lane is timed, so a post on a dead folder
    is held for ever, its answer lacks the words the bar shows, the project
    stays marked once its folder answers, or another project pays for it."""
    project, other = world.project(), world.project()
    start_faulty(project)
    world.attach(other)
    lane = Lane(project)
    blocked = block(lane.tmp / "fault-read", b"x")
    answer = ask(project.port, "POST", project.bar("/fault-write"), body=b"stuck", seconds=15)
    assert lane.started() == ["stuck"], f"the post did not start: {answer}"
    fault = find_refusal_fault(answer, 503)
    assert fault is None, fault
    assert "not reachable" in json.loads(answer.body)["error"]
    assert open_events(world, project, seconds=10) == 503, "a read of the project was taken meanwhile"
    beside = ask(other.port, "POST", other.bar("/fault-write"), body=b"other")
    assert find_write_fault(beside, 5) is None, beside
    blocked.release()
    assert wait_until(lambda: open_events(world, project, seconds=10) == 200, 15), "the project stayed marked"
    again = ask(project.port, "POST", project.bar("/fault-write"), body=b"again")
    assert find_write_fault(again, 5) is None, again


def test_posts_over_the_projects_share_wait_their_turn(world, start_faulty):  # noqa: F811
    """Adversarial where: each post gets a thread at once, or one that only
    waits; a place that is freed goes to a later post; posts over the share are
    refused; or a full project keeps the posts of another waiting."""
    project, other = world.project(), world.project()
    process = start_faulty(project)
    world.attach(other)
    lane, beside = Lane(project), Lane(other)
    names = [f"p{number:02d}" for number in range(40)]
    lane.close(*names)
    beside.close("other")
    time.sleep(0.5)
    before = count_resources(process.pid)[1]
    socks = [lane.post(name) for name in names]
    first = names[:FOR_ONE_PROJECT]
    assert lane.wait_for(*first), f"started: {lane.started()}"
    time.sleep(0.5)
    assert sorted(lane.started()) == first
    threads = count_resources(process.pid)[1]
    assert threads <= before + FOR_ONE_PROJECT + SPARE_THREADS, f"{threads} threads, {before} before the posts"
    held = beside.post("other")
    assert beside.wait_for("other"), "a full project held up the post of another"
    beside.open("other")
    assert find_write_fault(receive(held), 5) is None
    # Whichever post ends, the one that arrived first of those that wait takes its place.
    for step, name in enumerate(["p07", "p03", "p00"]):
        lane.open(name)
        wanted = names[:FOR_ONE_PROJECT + step + 1]
        assert lane.wait_for(*wanted), f"after {name} ended, started: {lane.started()}"
    lane.open_all()
    faults = [f"{name}: {fault}" for name, sock in zip(names, socks) if (fault := find_write_fault(receive(sock), 3))]
    assert not faults, "\n".join(faults)
    assert sorted(lane.started()) == names


def test_posts_over_the_share_of_the_process_wait_their_turn(world, start_faulty):  # noqa: F811
    """Adversarial where: the share of each project is the only bound, so the
    threads grow with the number of projects."""
    projects = [world.project() for _ in range(5)]
    process = start_faulty(projects[0])
    for project in projects[1:]:
        world.attach(project)
    lanes = [Lane(project) for project in projects]
    names = [f"p{number}" for number in range(FOR_ONE_PROJECT)]
    for lane in lanes:
        lane.close(*names)
    time.sleep(0.5)
    before = count_resources(process.pid)[1]
    socks = [lane.post(name) for lane in lanes for name in names]

    def count():
        return [len(lane.started()) for lane in lanes]

    full = [FOR_ONE_PROJECT] * 4 + [0]
    assert wait_until(lambda: count() == full, 15), f"started in each project: {count()}"
    time.sleep(0.5)
    assert count() == full
    threads = count_resources(process.pid)[1]
    assert threads <= before + FOR_THE_PROCESS + SPARE_THREADS, f"{threads} threads, {before} before the posts"
    lanes[1].open("p4")
    assert wait_until(lambda: lanes[4].started() == ["p0"], 15), f"started in each project: {count()}"
    for lane in lanes:
        lane.open_all()
    faults = [fault for sock in socks if (fault := find_write_fault(receive(sock), 2))]
    assert not faults, "\n".join(faults)


def test_a_handover_waits_for_a_post_on_the_lane(world, start_faulty):  # noqa: F811
    """Adversarial where: the process ends for its successor while a post is
    being saved, and the page that sent it gets no answer."""
    project = world.project()
    process = start_faulty(project)
    lane = Lane(project)
    lane.close("saving")
    sock = lane.post("saving")
    assert lane.wait_for("saving"), "the post did not start"
    record = world.read_record()
    assert post_call(record["port"], record["secret"], "handover", {})[0] == 200
    time.sleep(0.5)
    assert process.poll() is None, "the process ended with a post at work"
    lane.open("saving")
    answer = receive(sock)
    assert find_write_fault(answer, len(b"saving")) is None, answer
    assert wait_until(lambda: process.poll() is not None, 10), "the process stayed after its handover"


# -- a file sent in parts -----------------------------------------------------

def write_tmp(project, name, data):
    (project.vault / "tmp" / name).write_bytes(data)
    return data


def part_path(project, name, first=None, count=None):
    piece = "" if first is None else f"&first={first}&count={count}"
    return project.bar(f"/fault-part?file={name}{piece}")


def read_peak_memory(pid):
    """The most memory, in KB, that the process `pid` has held at any moment:
    its private bytes on Windows, its resident ones elsewhere."""
    if sys.platform != "win32":
        with open(f"/proc/{pid}/status", encoding="utf-8") as status:
            return next(int(line.split()[1]) for line in status if line.startswith("VmHWM:"))
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("peak_ws", "ws", "peak_paged", "paged", "peak_nonpaged", "nonpaged",
                                                 "pagefile", "peak_pagefile")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    # PROCESS_QUERY_LIMITED_INFORMATION
    process = wintypes.HANDLE(kernel.OpenProcess(0x1000, False, pid))
    assert process.value, f"cannot open process {pid}"
    counters = Counters(cb=ctypes.sizeof(Counters))
    try:
        assert kernel.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb), ctypes.get_last_error()
    finally:
        kernel.CloseHandle(process)
    return counters.peak_pagefile // 1024


def open_part(project, name, seconds=30):
    """The answer that sends the file `name`, its head read and its body not."""
    connection = http.client.HTTPConnection("127.0.0.1", project.port, timeout=seconds)
    connection.request("GET", part_path(project, name))
    return connection, connection.getresponse()


def test_a_file_part_sends_the_bytes_it_names(world, start_faulty):  # noqa: F811
    """Adversarial where: the last part is dropped or sent whole, a first byte
    inside a part is taken from its start, a part of exactly 256 KB asks for one
    more, or an empty file never ends."""
    project = world.project()
    start_faulty(project)
    data = write_tmp(project, "fault-file.bin", os.urandom(2 * PART + 1))
    write_tmp(project, "fault-empty.bin", b"")
    rows = [("the whole file", None, None), ("one part", 0, PART), ("one byte less", 0, PART - 1),
            ("across two parts", PART - 1, 3), ("the second part", PART, PART), ("the last byte", 2 * PART, 1),
            ("all but the first", 1, 2 * PART), ("no byte", 5, 0)]
    faults = []
    for name, first, count in rows:
        answer = ask(project.port, "GET", part_path(project, "fault-file.bin", first, count))
        wanted = data if first is None else data[first:first + count]
        if answer.status != 200 or answer.body != wanted:
            faults.append(f"{name}: {answer.status} ({answer.reason}), {len(answer.body)} of {len(wanted)} bytes")
    empty = ask(project.port, "GET", part_path(project, "fault-empty.bin"))
    if (empty.status, empty.body) != (200, b""):
        faults.append(f"an empty file: {empty}")
    assert not faults, "\n".join(faults)


def test_a_file_of_50_mb_arrives_whole_in_the_memory_of_a_part(world, start_faulty):  # noqa: F811
    """Adversarial where: the file is read whole, or the next part is read while
    the client has not taken the last, so a slow client fills the memory. The
    peak is the process's own record: the system can take a whole file from it in
    one send, which holds the memory too briefly to be seen from outside."""
    project = world.project()
    process = start_faulty(project)
    write_tmp(project, "fault-warm.bin", os.urandom(3 * PART))
    data = write_tmp(project, "fault-big.bin", os.urandom(50 * MB))
    assert ask(project.port, "GET", part_path(project, "fault-warm.bin")).status == 200
    before = read_peak_memory(process.pid)
    connection, reply = open_part(project, "fault-big.bin")
    assert reply.status == 200, reply.status
    digest, taken = hashlib.sha256(), 0
    while chunk := reply.read(MB):
        if taken == 0:
            time.sleep(1)  # what is made ahead of the client is made now
        digest.update(chunk)
        taken += len(chunk)
    connection.close()
    assert taken == 50 * MB and digest.digest() == hashlib.sha256(data).digest(), f"{taken} bytes arrived"
    grown = read_peak_memory(process.pid) - before
    assert grown <= 2048, f"the process grew by {grown} KB"


def test_a_slow_file_holds_up_no_other_request(world, start_faulty):  # noqa: F811
    """Adversarial where: the loop reads the file itself, so every project waits
    for a slow disk, or a file being sent keeps the read lane until its last
    part."""
    project, other = world.project(), world.project()
    start_faulty(project)
    world.attach(other)
    data = write_tmp(project, "fault-slow.bin", os.urandom(10 * PART))
    got = []
    reader = threading.Thread(target=lambda: got.append(
        ask(project.port, "GET", part_path(project, "fault-slow.bin"), seconds=60)), daemon=True)
    began = time.monotonic()
    reader.start()
    time.sleep(0.5)
    status = open_events(world, project, seconds=30)
    assert status == 200 and not got, f"a page of the same project: {status}, the file sent: {bool(got)}"
    seconds = []
    while not got and time.monotonic() - began < 60:
        asked = time.monotonic()
        assert proves(other.port, other.secret)
        seconds.append(time.monotonic() - asked)
        time.sleep(0.02)
    reader.join(60)
    assert got and got[0].status == 200 and got[0].body == data, got and got[0][:2]
    assert time.monotonic() - began > 2, "the parts were not slowed, so nothing was tested"
    assert statistics.median(seconds) < READ_BAR, sorted(seconds)


@WINDOWS_ONLY
def test_a_file_that_is_no_longer_sent_is_no_longer_open(world, start_faulty):  # noqa: F811
    """Adversarial where: the open file outlives the client that left or the
    project that was stopped, and the project's folder cannot be moved."""
    left, stopped = world.project(), world.project()
    start_faulty(left)
    world.attach(stopped)
    for project in (left, stopped):
        write_tmp(project, "fault-big.bin", os.urandom(20 * MB))
    connection, reply = open_part(left, "fault-big.bin")
    assert reply.status == 200 and len(reply.read(MB)) == MB
    reply.close()
    connection.close()
    assert renames_within(left.folder, 10), "the client left and the file stayed open"
    connection, reply = open_part(stopped, "fault-big.bin")
    assert reply.status == 200 and len(reply.read(MB)) == MB
    assert world.stop(stopped) == 200
    assert renames_within(stopped.folder, 10), "the project was stopped and the file stayed open"
    reply.close()
    connection.close()


# -- a held connection --------------------------------------------------------

def hold_checked(world, project, query=""):  # noqa: F811
    held = world.hold(project.port, project.page("/fault-held" + query))
    assert held.read_until(b"\r\n\r\n", 10), "the connection was not opened"
    assert b" 200 " in held.received.split(b"\r\n")[0], held.received[:200]
    return held


def count_checks(held):
    return held.received.count(b"data: check\n")


def pump(held, seconds):
    held.read_until(b"\0never\0", seconds)
    return count_checks(held)


def wait_for_checks(held, count, seconds=10):
    """Whether `held` was sent `count` checks or more."""
    return wait_until(lambda: pump(held, 0.05) >= count, seconds)


def settle(held, quiet=0.7):
    """The number of checks once none came for `quiet` seconds."""
    seen, deadline = pump(held, quiet), time.monotonic() + 20
    while (now := pump(held, quiet)) != seen:
        assert time.monotonic() < deadline, "the checks do not end"
        seen = now
    return seen


def test_a_held_connection_is_checked_for_each_kind_of_news(world, start_faulty):  # noqa: F811
    """Adversarial where: a change of a review file or the end of a write wakes
    no page; a lock or a draft beside a review file wakes every one; the time a
    check names is dropped; or a check that ends its connection leaves it
    open."""
    project = world.project()
    start_faulty(project)
    review = reviewlib.review_dir(project.vault)
    held = hold_checked(world, project)
    seen = settle(held)
    for name in (f"{project.rid}.notes.1.json.lock", f"{project.rid}.notes.1.json.4321.0a1b2c3d.tmp"):
        (review / name).write_bytes(b"x")
        time.sleep(0.1)
        (review / name).unlink()
    assert settle(held) == seen, "a lock or a draft woke the page"
    (review / f"{project.rid}.notes.0.json").write_text("{}", encoding="utf-8")
    assert wait_for_checks(held, seen + 1), "a changed review file did not wake the page"
    seen = settle(held)
    answer = ask(project.port, "POST", project.bar("/fault-write"), body=b"news")
    assert find_write_fault(answer, 4) is None, answer
    assert wait_for_checks(held, seen + 1), "the end of a write did not wake the page"
    timed = hold_checked(world, project, "?again=100")
    assert wait_for_checks(timed, 6), f"{count_checks(timed)} checks with a look named every 100 ms"
    (project.vault / "tmp" / "fault-end").write_bytes(b"")
    assert timed.ends(10) and timed.received.endswith(b"data: end\n\n"), timed.received[-80:]
    assert not held.closed_by_service, "a check that names no time ran with no news"
    (review / f"{project.rid}.notes.0.json").write_text("{ }", encoding="utf-8")
    assert held.ends(10) and held.received.endswith(b"data: end\n\n"), held.received[-80:]


def test_writes_to_a_page_folder_are_told_together_and_without_end_of_waiting(world, start_faulty):  # noqa: F811
    """Adversarial where: each write of a page's pictures is a check of its own,
    or a folder that never rests tells its page nothing. The checks of writes
    that go on for 2 s are counted; a busy computer can part the writes, so the
    best of three rounds counts."""
    project = world.project()
    start_faulty(project)
    folder = project.vault / "specs"
    held = hold_checked(world, project)
    rounds = []
    for _ in range(3):
        seen = settle(held)
        written = []

        def write():
            until = time.monotonic() + 2
            while time.monotonic() < until:
                (folder / f"picture-{len(written) % 10}.png").write_bytes(b"x" * (len(written) % 7 + 1))
                written.append(None)
                time.sleep(0.004)

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        while writer.is_alive():
            pump(held, 0.02)
        during = count_checks(held) - seen
        assert during >= 1, "nothing was told while the writes went on"
        rounds.append((settle(held) - seen, len(written)))
        if len(written) >= 60 and rounds[-1][0] <= 12:
            return
    raise AssertionError(f"(checks, writes) of each round: {rounds}")
