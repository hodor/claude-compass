"""The bound on the threads that parts of files take: who waits, for how long, and
whether every place comes back; and the bytes of a file whose size is near the
buffer that a read starts with, or changes while it is sent.

The service runs as a process of the `fault-injection` build, and a named pipe
stands for a file whose next bytes never come, as the docstring of
`test_service_ground_slow_post.py` describes.

Adversarial themes: a sound file that waits for ever behind stuck ones; a place
that is lost with each read that is cut, left or freed; a file open for a client
that is gone; a byte lost or repeated where the first buffer ends.
"""

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_machine_faults import (  # noqa: E402
    fault_build,  # noqa: F401  (fixture)
    open_events,
    start_faulty,  # noqa: F401  (fixture)
)
from tests.test_review_serve_projects import (  # noqa: E402
    WINDOWS_ONLY,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)
from tests.test_service_ground import MB, PART, ask, open_part, part_path, send, write_tmp  # noqa: E402
from tests.test_service_ground_slow_post import ask_stuck  # noqa: E402
from tests.test_service_watch_post import count_resources  # noqa: E402

# The parts read at once of one project, and of all of them.
SHARE = 16
PROJECTS = 3
FIRST = 4096
# After a file's own 10 s, what it may take more on a busy computer.
PATIENCE = 25


def read_whole(project, name, seconds):
    """What arrives of the file `name`, and how it ended: "whole", "cut" or
    "waits"."""
    connection, reply = open_part(project, name, seconds=seconds)
    taken = b""
    try:
        while chunk := reply.read1(MB):
            taken += chunk
        return taken, "whole" if reply.length in (0, None) else "cut"
    except TimeoutError:
        return taken, "waits"
    except OSError:
        return taken, "cut"
    finally:
        connection.close()


def free(pairs):
    for stuck, sock in pairs:
        stuck.release()
        sock.close()


@WINDOWS_ONLY
@pytest.mark.parametrize("whose", ["its own project", "three other projects"])
def test_a_sound_file_behind_stuck_ones_is_not_waited_for_without_end(world, start_faulty, whose):  # noqa: F811
    """Adversarial where: reads that are stuck keep their places after their
    clients were told, so a file whose disk is sound waits for a place that never
    comes, with its connection open and no word to the person."""
    project = world.project()
    start_faulty(project)
    hung = [project] if whose == "its own project" else [world.project() for _ in range(PROJECTS)]
    for one in hung:
        if one is not project:
            world.attach(one)
    data = write_tmp(project, "fault-file.bin", os.urandom(4 * MB))
    pairs = [pair for one in hung for pair in ask_stuck(one, SHARE)]
    try:
        taken, end = read_whole(project, "fault-file.bin", PATIENCE)
        assert end != "waits", f"{len(taken)} of {len(data)} bytes arrived in {PATIENCE} s, and then no word"
    finally:
        free(pairs)


@WINDOWS_ONLY
def test_every_place_comes_back_after_a_thousand_stuck_reads(world, start_faulty):  # noqa: F811
    """Adversarial where: a read that is cut for its limit, whose client left, or
    whose project was stopped is not counted off once it ends, so files wait for
    places that no one holds."""
    project, other = world.project(), world.project()
    process = start_faulty(project)
    world.attach(other)
    data = write_tmp(project, "fault-file.bin", os.urandom(MB))
    assert read_whole(project, "fault-file.bin", 10) == (data, "whole")
    time.sleep(0.5)
    handles, threads, _ = count_resources(process.pid)
    for turn in range(50):
        pairs = ask_stuck(project, SHARE + 4)
        if turn == 0:
            time.sleep(11)  # past the limit of a read
        elif turn == 1:
            assert world.stop(project) == 200
        elif turn % 3 == 0:
            for _, sock in pairs:
                sock.close()
        free(pairs)
        if turn == 1:
            world.attach(project)
    assert wait_until(lambda: count_resources(process.pid)[1] <= threads + 1, 15), "threads were left behind"
    assert wait_until(lambda: count_resources(process.pid)[0] <= handles + 12, 15), "handles were left behind"
    pairs = ask_stuck(project, SHARE - 1)
    try:
        assert read_whole(project, "fault-file.bin", 10) == (data, "whole"), "a place was lost"
        pairs += ask_stuck(project, 1)
        assert read_whole(project, "fault-file.bin", 2)[1] == "waits", "a place was counted off twice"
    finally:
        free(pairs)
    assert open_events(world, other, seconds=10) == 200


@WINDOWS_ONLY
def test_the_projects_together_take_no_more_threads_than_the_process_has_places(world, start_faulty):  # noqa: F811
    """Adversarial where: each project keeps to its share, and five on one hung
    disk still take a thread for each of their files."""
    projects = [world.project() for _ in range(5)]
    process = start_faulty(projects[0])
    for project in projects[1:]:
        world.attach(project)
    time.sleep(0.5)
    threads = count_resources(process.pid)[1]
    pairs = [pair for project in projects for pair in ask_stuck(project, SHARE)]
    try:
        time.sleep(1)
        taken = count_resources(process.pid)[1] - threads
        # The workers of the projects may still be there.
        assert taken <= PROJECTS * SHARE + len(projects) + 1, f"{taken} threads for {len(pairs)} stuck files"
    finally:
        free(pairs)


@WINDOWS_ONLY
def test_sound_files_share_the_last_place_in_turn(world, start_faulty):  # noqa: F811
    """Adversarial where: one large file keeps the only place that is free until
    it has arrived, so a small one asked for after it waits for all of it."""
    project = world.project()
    start_faulty(project)
    large = write_tmp(project, "fault-large.bin", os.urandom(200 * MB))
    small = write_tmp(project, "fault-small.bin", os.urandom(2 * PART))
    pairs = ask_stuck(project, SHARE - 1)
    connection, reply = open_part(project, "fault-large.bin")
    try:
        taken = reply.read(MB)
        assert read_whole(project, "fault-small.bin", 5) == (small, "whole")
        taken += reply.read()
        assert taken == large
    finally:
        connection.close()
        free(pairs)


@WINDOWS_ONLY
def test_clients_that_leave_while_their_part_waits_leave_no_file_open(world, start_faulty):  # noqa: F811
    """Adversarial where: the part of a client that left stays in the line, its
    file open, or its read is taken for another connection."""
    project = world.project()
    process = start_faulty(project)
    data = write_tmp(project, "fault-file.bin", os.urandom(MB))
    assert read_whole(project, "fault-file.bin", 10) == (data, "whole")
    time.sleep(0.5)
    handles = count_resources(process.pid)[0]
    pairs = ask_stuck(project, SHARE)
    for _ in range(100):
        sock = send(project.port, "GET", part_path(project, "fault-file.bin"))
        assert sock.recv(PART)
        sock.close()
    stays, reply = open_part(project, "fault-file.bin")
    time.sleep(1)
    free(pairs)
    assert reply.read() == data
    stays.close()
    assert wait_until(lambda: count_resources(process.pid)[0] <= handles + 12, 15), "files were left open"
    (project.vault / "tmp" / "fault-file.bin").replace(project.vault / "tmp" / "fault-moved.bin")


def test_files_near_the_size_of_the_first_buffer_arrive_whole(world, start_faulty):  # noqa: F811
    """Adversarial where: the bytes after the first buffer are lost, sent twice or
    asked for when there are none, in a whole file, in the last part of one, or in
    a piece that a player asks for."""
    project = world.project()
    start_faulty(project)
    sizes = [0, 1, FIRST - 1, FIRST, FIRST + 1]
    faults = []
    for size in sizes + [PART - 1, PART] + [PART + extra for extra in sizes[1:]]:
        data = write_tmp(project, "fault-file.bin", os.urandom(size))
        pieces = [(None, None)] + [(first, size - first) for first in (1, FIRST - 1, FIRST, FIRST + 1) if first < size]
        for first, count in pieces:
            answer = ask(project.port, "GET", part_path(project, "fault-file.bin", first, count))
            if (answer.status, answer.body) != (200, data[first or 0:]):
                faults.append(f"{size} bytes from {first}: {answer.status}, {len(answer.body)} bytes")
    assert not faults, "\n".join(faults)


@pytest.mark.parametrize("change", ["grows", "shrinks", "is emptied"])
def test_a_file_that_changes_its_size_while_it_is_sent_keeps_to_its_head(world, start_faulty, change):  # noqa: F811
    """Adversarial where: a file that grew sends more than its head names, so the
    next answer on the connection is read from its rest; or one that shrank is
    filled up, or keeps the client waiting."""
    project = world.project()
    start_faulty(project)
    size = 40 * MB
    data = write_tmp(project, "fault-file.bin", os.urandom(size))
    connection, reply = open_part(project, "fault-file.bin", seconds=15)
    taken = reply.read(PART)
    with open(project.vault / "tmp" / "fault-file.bin", "r+b") as file:
        if change == "grows":
            file.seek(0, os.SEEK_END)
            file.write(os.urandom(MB))
        else:
            file.truncate(size - PART // 2 + 100 if change == "shrinks" else 0)
    try:
        while chunk := reply.read1(MB):
            taken += chunk
        if change == "grows":
            assert taken == data
            connection.request("GET", part_path(project, "fault-file.bin", 0, 5))
            assert connection.getresponse().read() == data[:5], "the connection holds what is left of the file"
        else:
            assert len(taken) < size and data.startswith(taken), f"{len(taken)} bytes of a file that shrank"
    finally:
        connection.close()
