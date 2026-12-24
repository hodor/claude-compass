"""The ground of the review routes under clients and texts that are not whole: a
stream of requests cut anywhere, the words that end a connection, heads two
readers could read differently, posts that panic, stall or lose their project,
nearly JSON texts, and what a person sees while a project's folder is slow.

The service runs as a process of the `fault-injection` build, whose routes the
docstring of `test_service_ground.py` describes.

Adversarial themes: a request found only when it arrives in one piece; a
connection closed before its answer or left open after it; a request hidden in
another; a fault that keeps a place on the write lane, a handle or a lock; a
refusal that a page never recovers from.
"""

import http.client
import json
import os
import random
import re
import select
import shutil
import socket
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from review_surfaces import web  # noqa: E402
from tests import servicebin  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402
from tests.test_review_machine_faults import (  # noqa: E402
    block,  # noqa: F401  (fixture)
    fault_build,  # noqa: F401  (fixture)
    make_request,
    open_events,
    request_path,
    start_faulty,  # noqa: F401  (fixture)
)
from tests.test_review_serve import post_call, token_for  # noqa: E402
from tests.test_review_serve_projects import (  # noqa: E402
    WINDOWS_ONLY,
    proves,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)
from tests.test_service_ground import (  # noqa: E402
    FOR_ONE_PROJECT,
    MB,
    NAMED_TEXTS,
    NO_WINDOW,
    ODD_NUMBERS,
    PART,
    Lane,
    ask,
    draw_text,
    find_refusal_fault,
    find_write_fault,
    open_part,
    part_path,
    read_records,
    receive,
    send,
    write_as_python,
    write_tmp,
)
from tests.test_service_watch_post import count_resources  # noqa: E402

MAX_HEAD = 16 * 1024
NODE = shutil.which("node")


# -- a stream of requests -----------------------------------------------------

def make_head(port, method, path, *lines, version="HTTP/1.1"):
    """The head of a request from the port's own page."""
    own = [f"Host: 127.0.0.1:{port}"] + ([f"Origin: http://127.0.0.1:{port}"] if method == "POST" else [])
    return ("\r\n".join([f"{method} {path} {version}", *own, *lines]) + "\r\n\r\n").encode("latin-1")


def read_answers(sock, count, seconds=15):
    """`([(status, body)], closed)`: up to `count` answers that arrive on `sock`
    one after another, and whether the service closed the connection."""
    held, answers, deadline = b"", [], time.monotonic() + seconds
    while len(answers) < count:
        end = held.find(b"\r\n\r\n")
        if end >= 0:
            head = held[:end].decode("latin-1").lower()
            size = next((int(line.split(":")[1]) for line in head.split("\r\n") if line.startswith("content-length:")), 0)
            if len(held) >= end + 4 + size:
                answers.append((int(head.split(" ")[1]), held[end + 4:end + 4 + size]))
                held = held[end + 4 + size:]
                continue
        sock.settimeout(max(0.01, deadline - time.monotonic()))
        try:
            chunk = sock.recv(65536)
        except TimeoutError:
            return answers, False
        except ConnectionError:
            return answers, True
        if not chunk:
            return answers, True
        held += chunk
    return answers, is_closed(sock)


def is_closed(sock, seconds=0.3):
    """Whether the service has closed `sock`, given `seconds` to do so."""
    if not select.select([sock], [], [], seconds)[0]:
        return False
    try:
        return sock.recv(1) == b""
    except ConnectionError:
        return True


def test_a_stream_of_requests_is_answered_the_same_wherever_it_is_cut(world, start_faulty):  # noqa: F811
    """Adversarial where: the end of a head, or of a body, is found only when it
    arrives in one read; what follows a body is taken for part of it or lost
    while a lane makes the answer; or answers come out of their order."""
    project = world.project()
    start_faulty(project)
    port = project.port
    data = write_tmp(project, "fault-file.bin", bytes(range(256)))
    post = make_head(port, "POST", project.bar("/fault-write"), "Content-Length: 21")
    stream = b"".join([
        make_head(port, "GET", "/nope"),
        post + b"one\nGET / HTTP/1.1\r\n\r",
        make_head(port, "GET", part_path(project, "fault-file.bin")),
        post + b"two\n\r\n\r\n" + b"x" * 13,
        make_head(port, "GET", "/ping", "Content-Length: 3") + b"abc",
        make_head(port, "GET", "/ping"),
    ])
    ping = b'{"service": "compass-review"}'

    def find_fault(pieces):
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for piece in pieces:
                sock.sendall(piece)
                if len(pieces) > 1:
                    time.sleep(0.001)
            answers, closed = read_answers(sock, 6)
        found = [(status, None if status == 404 else body) for status, body in answers]
        wanted = [(404, None), (200, b'{"size": 21}'), (200, data), (200, b'{"size": 21}'), (200, ping), (200, ping)]
        return None if (found, closed) == (wanted, False) else f"{[s for s, _ in answers]}, closed: {closed}"

    cuts = {"whole": [stream], "each byte alone": [bytes([byte]) for byte in stream]}
    cuts.update({f"cut at {at}": [stream[:at], stream[at:]] for at in range(1, len(stream))})
    faults = []
    for name, pieces in cuts.items():
        fault = find_fault(pieces)
        if fault:
            faults.append(f"{name}: {fault}")
        if len(faults) == 3:  # each can take the whole wait for an answer
            break
    assert not faults, "\n".join(faults)


def test_a_connection_ends_after_its_answer_when_the_client_asks_and_only_then(world, start_faulty):  # noqa: F811
    """Adversarial where: the connection closes before a lane has answered, so
    the client reads nothing; `close` beside other options is not seen; an
    option that starts like it is taken for it; or a client of HTTP/1.0 waits for
    an end that does not come."""
    project = world.project()
    start_faulty(project)
    port = project.port
    write_tmp(project, "fault-file.bin", b"x" * 300_000)
    rows = [
        # the version, the lines, whether the connection ends
        ("HTTP/1.1", [], False),
        ("HTTP/1.1", ["Connection: close"], True),
        ("HTTP/1.1", ["cOnnection:\tCLOSE "], True),
        ("HTTP/1.1", ["Connection: keep-alive, close"], True),
        ("HTTP/1.1", ["Connection: close, keep-alive"], True),
        ("HTTP/1.1", ["Connection: x ,\tclose\t, y"], True),
        ("HTTP/1.1", ["Connection: close", "Connection: keep-alive"], True),
        ("HTTP/1.1", ["Connection: closed, xclose, clo se"], False),
        ("HTTP/1.0", [], True),
        ("HTTP/1.0", ["Connection: Keep-Alive"], False),
        ("HTTP/1.0", ["Connection: keep-alive, close"], True),
    ]
    routes = [
        ("the loop", 200, "GET", "/ping", b""),
        ("a refusal", 404, "GET", "/nope", b""),
        ("the read lane", 200, "GET", part_path(project, "fault-file.bin"), b""),
        ("the write lane", 200, "POST", project.bar("/fault-write"), b"named"),
    ]
    faults = []
    for version, lines, ends in rows:
        for name, status, method, path, body in routes:
            sent = [*lines, *([f"Content-Length: {len(body)}"] if body else [])]
            with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
                sock.sendall(make_head(port, method, path, *sent, version=version) + body)
                answers, closed = read_answers(sock, 1)
            if ([given for given, _ in answers], closed) != ([status], ends):
                faults.append(f"{version} {lines} on {name}: {answers and answers[0][0]}, closed: {closed}")
    assert not faults, "\n".join(faults)


def test_a_head_that_two_readers_could_read_differently_is_refused_whole(world, start_faulty):  # noqa: F811
    """Adversarial where: a folded, repeated or odd line hides a length or a
    second request, and what follows the refused head is answered as a request
    of its own. Each head but the last rows' is refused, once, and its
    connection ends."""
    project = world.project()
    start_faulty(project)
    port = project.port
    own = f"Host: 127.0.0.1:{port}"
    base = f"GET /ping HTTP/1.1\r\n{own}\r\n"
    smuggled = make_head(port, "GET", "/ping")

    def fill(size):
        start = base + "X-Fill: "
        return start + "a" * (size - len(start) - 4) + "\r\n\r\n"

    rows = [
        ("a folded host", 400, f"GET /ping HTTP/1.1\r\nHost:\r\n 127.0.0.1:{port}\r\n\r\n"),
        ("a folded length", 400, base + "Content-Length:\r\n\t0\r\n\r\n"),
        ("a folded line with a colon", 400, base + "X: a\r\n Content-Length: 5\r\n\r\n"),
        ("a space before the colon", 400, base + "Content-Length : 5\r\n\r\n"),
        ("a line with no colon", 400, base + "Content-Length\r\n\r\n"),
        ("a line with no name", 400, base + ": 5\r\n\r\n"),
        ("two lengths", 400, base + "Content-Length: 0\r\ncontent-length: 5\r\n\r\n"),
        ("two lengths in one line", 400, base + "Content-Length: 0, 0\r\n\r\n"),
        ("a signed length", 400, base + "Content-Length: +0\r\n\r\n"),
        ("a length in hex", 400, base + "Content-Length: 0x0\r\n\r\n"),
        ("no digits", 400, base + "Content-Length: \r\n\r\n"),
        ("chunks", 501, base + "Transfer-Encoding: chunked\r\nContent-Length: 0\r\n\r\n"),
        ("chunks named oddly", 501, base + "transfer-encoding:\tx\r\n\r\n"),
        ("a bare line feed", 400, base + "X: a\nContent-Length: 5\r\n\r\n"),
        ("a bare return", 400, base + "X: a\rContent-Length: 5\r\n\r\n"),
        ("a NUL", 400, base + "X: a\0b\r\n\r\n"),
        ("a byte that is not UTF-8", 400, base + "X: \xff\r\n\r\n"),
        ("an empty first line", 400, "\r\n" + base + "\r\n"),
        ("two spaces", 400, f"GET  /ping HTTP/1.1\r\n{own}\r\n\r\n"),
        ("no version", 400, f"GET /ping\r\n{own}\r\n\r\n"),
        ("another version", 400, f"GET /ping HTTP/2.0\r\n{own}\r\n\r\n"),
        ("one byte over the limit of a head", 431, fill(MAX_HEAD + 1)),
        ("a head at the limit", 200, fill(MAX_HEAD)),
        ("one length written twice", 200, base + "Content-Length: 0\r\nContent-Length: 0\r\n\r\n"),
    ]
    faults = []
    for name, status, head in rows:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(head.encode("latin-1") + smuggled)
            sock.shutdown(socket.SHUT_WR)
            answers, closed = read_answers(sock, 3)
        wanted = [200, 200] if status == 200 else [status]
        if ([given for given, _ in answers], closed) != (wanted, True):
            faults.append(f"{name}: {[given for given, _ in answers]}, not {wanted}, closed: {closed}")
    assert not faults, "\n".join(faults)


def test_every_address_is_closed_to_a_foreign_host_and_a_foreign_origin(world, start_faulty):  # noqa: F811
    """Adversarial where: one route is matched before the check of the Host or
    of the Origin, or a name is taken by its start, so that a page of another
    program or of another project reaches it. No row may open a page or reach a
    route."""
    project, other = world.project(), world.project()
    start_faulty(project)
    world.attach(other)
    port, main = project.port, world.read_record()["port"]
    own = f"127.0.0.1:{port}"
    hosts = {"another name": f"evil.example:{port}", "another project": f"127.0.0.1:{other.port}", "no port": "127.0.0.1",
             "a longer port": own + "0", "a dot after the name": f"localhost.:{port}", "a user": f"x@{own}",
             "two in one line": f"{own}, {own}", "empty": "", "every address": f"0.0.0.0:{port}",
             "the same address in IPv6": f"[::1]:{port}"}
    origins = {"another name": f"http://evil.example:{port}", "another project": f"http://127.0.0.1:{other.port}",
               "the main port": f"http://127.0.0.1:{main}", "another scheme": f"https://{own}", "no scheme": own,
               "a path after it": f"http://{own}/", "two in one line": f"http://{own} http://{own}", "none": None,
               "a page in a sandbox": "null"}
    gets = ["/ping", "/nope", "/static/a.js", project.bar(), project.page(), project.live(), project.page("/events"),
            project.page("/files/a.png"), project.bar("/fault-part?file=a"), project.page("/fault-held")]
    posts = ["/stop", "/command", "/arrive", "/state", project.page("/message"), project.bar("/verdict"),
             project.bar("/fault-write"), project.bar("/fault-write-large")]
    rows = [(f"host: {name}", method, path, {"hosts": [host]}) for name, host in hosts.items()
            for method, paths in (("GET", gets), ("POST", posts)) for path in paths]
    rows += [(f"origin: {name}", "POST", path, {"origin": origin}) for name, origin in origins.items() for path in posts]
    faults = []
    for name, method, path, options in rows:
        fault = find_refusal_fault(ask(port, method, path, seconds=5, **options), 403)
        if fault:
            faults.append(f"{name}, {method} {path[:40]}: {fault}")
    for name, host in hosts.items():
        host = host.replace(str(port), str(main))
        for method, path in (("GET", "/ping"), ("GET", "/nope"), ("POST", "/attach"), ("POST", "/handover")):
            status = ask(main, method, path, hosts=[host], seconds=5).status
            if status != 403:
                faults.append(f"the main port, host: {name}, {method} {path}: {status}")
    assert not faults, f"{len(faults)} faults:\n" + "\n".join(faults[:12])
    assert Lane(project).started() == []


# -- JSON ---------------------------------------------------------------------

BITS = ['"', "\\", "\\u", "\\ud800", "\\udc00", "\\u12", "\\x", "{", "}", "[", "]", ",", ":", "-", "+", ".", "e", "E", "0",
        "00", "1", "NaN", "Infinity", "-Infinity", "nul", "null", "true", " ", "\t", "\r", "\v", "\f", "\u00a0", "\ufeff",
        "\0", "\x1f", "\x7f", "\u2028", "'", "//", "0x1", "1_0", "\u0661", "e+", "e-5", ".5", "\U0001f600"]


def break_text(rng, text):
    """`text` with one to three of its places cut, filled or replaced."""
    for _ in range(rng.randint(1, 3)):
        at, bit = rng.randint(0, len(text)), rng.choice(BITS)
        text = rng.choice([text[:at] + text[at + 1:], text[:at] + bit + text[at:], text[:at] + bit + text[at + 1:],
                           text[:at]])
    return text


def draw_odd_number(rng):
    whole = rng.choice(["0", "-0", str(rng.randint(0, 10 ** 30)), "9" * rng.choice([16, 17, 308, 309, 310])])
    digits = "".join(rng.choice("0123456789") for _ in range(rng.randint(1, 40)))
    end = rng.choice(["", "e", "E+", f"e{rng.randint(-340, 340)}", f"E-{rng.randint(0, 20)}", f"e+0{rng.randint(0, 30)}"])
    return rng.choice(["", "-"]) + whole + rng.choice(["", ".", ".0", f".{digits}"]) + end


def run_parity(binary, folder, texts):
    """The four forms `parity json` prints for each of `texts`."""
    source = folder / "texts.jsonl"
    source.write_bytes("".join(text + "\n" for text in texts).encode("utf-8"))
    done = subprocess.run([*servicebin.build_command(binary), "parity", "json", str(source)],
                          capture_output=True, timeout=120, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr[:600]
    records = [form for _, form in read_records(done.stdout)]
    assert len(records) == 4 * len(texts)
    return [records[at:at + 4] for at in range(0, len(records), 4)]


def respell_floats(form):
    """`form` with each number that has a point spelled as `repr` spells it."""
    spell = lambda found: repr(float(found.group(0))).encode("ascii")  # noqa: E731
    return form and re.sub(rb"-?\d+\.\d+(?:e[+-]\d+)?", spell, form)


def test_a_float_halfway_between_two_shortest_spellings_is_written_with_the_even_digit(fault_build, tmp_path):  # noqa: F811
    """Adversarial where: two spellings of one length read back as the same
    float and are as near to it, and the service writes the upper one where
    Python's `repr` writes the one that ends in an even digit, so a record that
    both services write is not the same bytes."""
    texts = ["1310290096667983.25", "-914047557519374.25", "639115436276573.25", "70497925612752.625",
             "1310290096667983.75", "4503599627370497.5", "0.5", "1735689600.25"]
    wanted = {text: json.dumps(json.loads(text)) for text in texts}
    written = {text: forms[1].decode("ascii") for text, forms in zip(texts, run_parity(fault_build, tmp_path, texts))}
    assert written == wanted


def test_a_text_that_is_nearly_json_is_read_or_refused_as_python_does(fault_build, tmp_path):  # noqa: F811
    """Adversarial where: the reader takes what Python refuses, as a number with
    a leading zero or no digit after its point, a control character in a string,
    a space of another alphabet or an escape cut short; or refuses what it takes,
    as a number of 4,300 digits. Two spellings of one float count as the same."""
    rng = random.Random(31415)
    long = [sign + "1" * count + end for sign in ("", "-") for count in (4300, 4301) for end in ("", ".0", "e0")]
    texts = ["", " ", "\ufeff1", *long, *(draw_odd_number(rng) for _ in range(4000)),
             *(break_text(rng, draw_text(rng)) for _ in range(8000)),
             *(break_text(rng, text) for text in [*NAMED_TEXTS.values(), *ODD_NUMBERS] for _ in range(20))]
    texts = [text for text in texts if "\n" not in text]
    records = run_parity(fault_build, tmp_path, texts)
    wrong, taken = [], 0
    for text, written in zip(texts, records):
        try:
            wanted = list(write_as_python(text).values())
            taken += 1
        except ValueError:
            wanted = [None] * 4
        if [*map(respell_floats, written)] != [*map(respell_floats, wanted)]:
            wrong.append(f"{text[:200]!r}\n  python  {wanted}\n  service {written}"[:900])
    assert 1000 < taken < len(texts) - 1000, f"{taken} of {len(texts)} texts are JSON, so one side was not tested"
    assert not wrong, f"{len(wrong)} of {len(texts)} texts differ:\n" + "\n".join(wrong[:5])


# -- the write lane -----------------------------------------------------------

def fault_bar(project, rid, tail):
    """The address of `tail` of the bar of the review `rid`."""
    return f"/r/{rid}/{token_for(project.secret, rid)}{tail}"


def test_a_panic_in_a_post_is_answered_and_gives_its_place_back(world, start_faulty):  # noqa: F811
    """Adversarial where: a post that panics leaves its connection with no
    answer, keeps its place in the project's share, or leaves the project table's
    lock unusable. More posts panic than the share holds."""
    project, other = world.project(), world.project()
    start_faulty(project)
    faults = []
    for rid in ("fault-panic-handler", "fault-panic-locked"):
        for _ in range(FOR_ONE_PROJECT + 2):
            answer = ask(project.port, "POST", fault_bar(project, rid, "/fault-write"), body=b"never")
            faults.append(find_refusal_fault(answer, 500) if answer.status != 500 else None)
    assert not any(faults), faults
    lane = Lane(project)
    assert lane.started() == []
    names = [f"p{number}" for number in range(FOR_ONE_PROJECT)]
    lane.close(*names)
    socks = [lane.post(name) for name in names]
    assert lane.wait_for(*names), f"places were not given back, started: {lane.started()}"
    lane.open_all()
    assert not any(find_write_fault(receive(sock), 2) for sock in socks)
    world.attach(other)
    assert open_events(world, other, seconds=10) == 200


def test_posts_on_dead_folders_leave_the_share_of_the_process(world, start_faulty, block):  # noqa: F811
    """Adversarial where: posts whose reads never return keep their places, so
    the projects whose folders are dead use up the lane of every other project.
    Four projects stall eight posts each, which is the share of the process."""
    dead = [world.project() for _ in range(4)]
    alive = world.project()
    start_faulty(alive)
    held, socks = [], []
    for project in dead:
        world.attach(project)
        lane = Lane(project)
        names = [f"p{number}" for number in range(FOR_ONE_PROJECT)]
        lane.close(*names)
        socks += [lane.post(name) for name in names]
        assert lane.wait_for(*names), lane.started()
        held.append(block(project.vault / "tmp" / "fault-read", b"x"))
    for project in dead:
        Lane(project).open_all()
    answers = [receive(sock) for sock in socks]
    assert {answer.status for answer in answers} == {503}, [answer.status for answer in answers]
    beside = ask(alive.port, "POST", alive.bar("/fault-write"), body=b"alive", seconds=10)
    assert find_write_fault(beside, 5) is None, beside
    for blocked in held:
        blocked.release()
    for project in dead:
        assert wait_until(lambda project=project: open_events(world, project, seconds=10) == 200, 15), "it stayed marked"


def test_a_project_stopped_in_the_middle_of_its_requests_answers_each(world, start_faulty):  # noqa: F811
    """Adversarial where: the project is stopped while one post runs, others wait
    for a place and two are half sent, and one of them gets no answer, runs after
    the stop or keeps its connection open; or the project attached again at the
    same port takes over what the first one left."""
    project, other = world.project(), world.project()
    process = start_faulty(project)
    world.attach(other)
    lane, port = Lane(project), project.port
    names = [f"p{number}" for number in range(FOR_ONE_PROJECT + 2)]
    lane.close(*names)
    socks = [lane.post(name) for name in names]
    running = names[:FOR_ONE_PROJECT]
    assert lane.wait_for(*running), lane.started()
    half_body = send(port, "POST", project.bar("/fault-write"), length=100, body=b"half\n")
    half_head = socket.create_connection(("127.0.0.1", port), timeout=10)
    half_head.sendall(b"GET /pi")
    assert proves(port, project.secret)
    assert world.stop(project) == 200
    for name, sock in (("a waiting post", socks[-1]), ("another", socks[-2]), ("half a body", half_body),
                       ("half a head", half_head)):
        answer = receive(sock)
        assert answer.status == 503, f"{name}: {answer}"
    world.attach(project)
    if project.port == port:
        again = ask(port, "POST", project.bar("/fault-write"), body=b"again")
        assert find_write_fault(again, 5) is None, again
    lane.open_all()
    answers = [receive(sock) for sock in socks[:FOR_ONE_PROJECT]]
    assert not [fault for answer in answers if (fault := find_write_fault(answer, 2))], answers
    assert not {"half", *names[FOR_ONE_PROJECT:]} & set(lane.started()), "a refused post ran"
    for held in (project, other):
        assert post_call(held.port, held.secret, "stop", {})[0] == 200
    assert wait_until(lambda: process.poll() is not None, 10), "the process stayed with no project"


def test_the_stop_of_the_last_project_waits_for_its_post(world, start_faulty):  # noqa: F811
    """Adversarial where: the process ends with its last project while a post of
    it is being saved, so the page that sent it gets no answer and the save is
    cut off."""
    project = world.project()
    process = start_faulty(project)
    lane = Lane(project)
    lane.close("saving")
    sock = lane.post("saving")
    assert lane.wait_for("saving"), "the post did not start"
    assert world.stop(project) == 200
    time.sleep(1.5)
    assert process.poll() is None, "the process ended with a post at work"
    lane.open("saving")
    answer = receive(sock)
    assert find_write_fault(answer, len(b"saving")) is None, answer
    assert wait_until(lambda: process.poll() is not None, 10), "the process stayed with no project"


def test_requests_that_fail_leave_no_handle_and_no_memory(world, start_faulty):  # noqa: F811
    """Adversarial where: a refused, panicked or abandoned request keeps its
    socket, its thread, its body or an open file."""
    project = world.project()
    process = start_faulty(project)
    port = project.port
    write_tmp(project, "fault-file.bin", b"x" * 2_000_000)

    def fail():
        for _ in range(8):
            ask(port, "POST", project.bar("/fault-write"), length=2_000_000)
            ask(port, "POST", fault_bar(project, "fault-panic-handler", "/fault-write"), body=b"n" * 500_000)
            ask(port, "GET", fault_bar(project, "fault-panic-handler", "/fault-part?file=fault-file.bin"))
            ask(port, "GET", part_path(project, "missing"))
            ask(port, "GET", part_path(project, "fault-file.bin", 1_999_999, 5))
            ask(port, "GET", part_path(project, "fault-file.bin", 1_000_000, 1_500_000))
            send(port, "POST", project.bar("/fault-write"), length=1_000_000, body=b"n" * 900_000).close()
            send(port, "GET", part_path(project, "fault-file.bin")).close()
            with socket.create_connection(("127.0.0.1", port)) as sock:
                sock.sendall(b"GET /pi")

    def settle():
        found = []

        def is_still():
            found.append(count_resources(process.pid))
            time.sleep(0.3)
            return len(found) > 3 and len({(handles, threads) for handles, threads, _ in found[-3:]}) == 1

        wait_until(is_still, 15)
        return found[-1]

    for _ in range(3):
        fail()
    before = settle()
    for _ in range(12):
        fail()
    after = settle()
    assert proves(port, project.secret)
    assert after[0] <= before[0] + 8 and after[1] <= before[1] + 2, f"(handles, threads, KB) {before} became {after}"
    assert after[2] <= before[2] + 2048, f"(handles, threads, KB) {before} became {after}"


# -- a folder that is slow ----------------------------------------------------

@WINDOWS_ONLY
def test_a_page_asked_for_while_its_folder_is_slow_is_shown_in_the_end(world, start_faulty, block):  # noqa: F811
    """Adversarial where: a disk that wakes in 3 s makes the service answer a
    person's navigation with JSON that nothing loads again, so the browser keeps
    showing `{"error": "not reachable"}` though the folder answers. The page's own
    answer, or one that loads the address again by itself, both pass."""
    project = world.project()
    start_faulty(project)
    blocked = block(project.vault / "tmp" / "fault-page.html", b"<p>the page</p>")
    sock = send(project.port, "GET", part_path(project, "fault-page.html"), seconds=20, headers=[
        ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Dest", "document"), ("Accept", "text/html")])
    select.select([sock], [], [], 3)
    blocked.release()
    answer = receive(sock)
    loads_again = "refresh" in answer.headers or (
        answer.headers.get("content-type", "").startswith("text/html") and b"refresh" in answer.body.lower())
    assert answer.body == b"<p>the page</p>" or loads_again, (answer.status, answer.headers, answer.body)


def test_a_file_half_sent_arrives_whole_though_its_folder_was_slow_for_a_moment(world, start_faulty, block):  # noqa: F811
    """Adversarial where: another read of the project takes over 1 s, the file
    that a page is being sent is cut off in its middle, and the browser keeps a
    picture that is half drawn, which nothing loads again. The client has taken
    the start of the file and goes on slowly while the read lasts."""
    project = world.project()
    start_faulty(project)
    data = write_tmp(project, "fault-file.bin", os.urandom(20 * MB))
    connection, reply = open_part(project, "fault-file.bin")
    taken = reply.read(MB)
    blocked = block(request_path(project, project.rid), make_request(project, project.rid))
    asked = send(project.port, "GET", project.page("/events"))
    time.sleep(0.2)
    began = time.monotonic()
    try:
        while time.monotonic() - began < 2:
            taken += reply.read(PART)
            time.sleep(0.05)
        blocked.release()
        taken += reply.read()
    except (ConnectionError, http.client.IncompleteRead) as error:
        taken += getattr(error, "partial", b"")
    finally:
        asked.close()
        connection.close()
    assert len(taken) == len(data) and taken == data, f"{len(taken)} of {len(data)} bytes arrived"


RELAY_HARNESS = PAGE_IN_BAR + r"""
(async () => {
  const timers = [];
  const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: { finished: false },
    fetch: () => new Promise(() => {}), barTimers: timers });
  await settle();
  const first = page.sources[0];
  first.readyState = Number(process.env.READY_STATE);
  first.onerror({ type: "error" });
  await settle();
  for (let round = 0; round < 5; round++) {
    timers.splice(0).forEach((timer) => timer());
    await settle();
  }
  console.log(JSON.stringify({ opened: page.sources.length, first: first.closed }));
})();
"""


@pytest.mark.skipif(NODE is None, reason="node is needed to run the relay script")
@pytest.mark.parametrize("ready_state, opens_again", [(2, True), (0, False)], ids=["refused", "dropped"])
def test_the_bar_opens_the_stream_of_a_page_again_once_the_service_refused_it(ready_state, opens_again):
    """Adversarial where: the service answers 503 for the stream of a page whose
    folder is slow or whose project is being released, a browser ends an
    `EventSource` for good at any status but 200 (`readyState` 2), and the bar
    waits for it to connect again, so the page is told nothing more until it is
    loaded anew. A connection that dropped (`readyState` 0) is opened again by the
    browser, and a second stream beside it would be one too many."""
    import reviewserve

    harness = RELAY_HARNESS.replace("EventSource, fetch: options.fetch, ...barClock,",
                                    "EventSource, fetch: options.fetch, clearTimeout() {}, "
                                    "setTimeout(work) { options.barTimers.push(work); return options.barTimers.length; },")
    assert "options.barTimers" in harness, "the bar's context was not given a clock"
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT, READY_STATE=str(ready_state))
    done = subprocess.run([NODE, "-e", harness], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env,
                          creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr[-1500:]
    opened = json.loads(done.stdout)["opened"]
    assert (opened > 1) == opens_again, f"{opened} streams were opened for the page"
