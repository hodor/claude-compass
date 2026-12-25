"""How many threads files take whose disk hangs in their middle.

The service runs as a process of the `fault-injection` build, and a named pipe
stands for a file whose next bytes never come, as the docstring of
`test_service_ground_slow_post.py` describes.

Adversarial themes: a thread for each of many stuck files; a file that waits for
a thread and is cut off for it; a project whose disk hangs and leaves no thread
to the others.
"""

import os
import select
import sys
import time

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
from tests.test_service_ground import MB, PART, open_part, part_path, send, write_tmp  # noqa: E402
from tests.test_service_ground_slow_post import ask_stuck  # noqa: E402
from tests.test_service_watch_post import count_resources  # noqa: E402

FILES = 40
# The most parts of one project that are read at once, and a few threads that
# come and go.
SHARE = 16 + 4


@WINDOWS_ONLY
def test_files_past_the_bound_on_threads_wait_and_then_go_on(world, start_faulty):  # noqa: F811
    """Adversarial where: each stuck file of a page with many takes a thread; a
    file that waits for one is ended at once, or does not go on when one is free;
    or another project has to wait too."""
    project, other = world.project(), world.project()
    process = start_faulty(project)
    world.attach(other)
    assert open_events(world, other, seconds=10) == 200
    data = write_tmp(project, "fault-file.bin", os.urandom(4 * MB))
    write_tmp(other, "fault-file.bin", data)
    time.sleep(0.5)
    threads = count_resources(process.pid)[1]
    pairs = ask_stuck(project, FILES)
    connection, reply = open_part(project, "fault-file.bin")
    try:
        time.sleep(1)
        most = count_resources(process.pid)[1]
        assert most <= threads + SHARE, f"{most - threads} threads for {FILES} stuck files"
        beside, whole = open_part(other, "fault-file.bin")
        assert whole.read() == data, "a file of another project waited"
        beside.close()
        assert not select.select([sock for _, sock in pairs], [], [], 3)[0], "a file was ended before its time"
        for stuck, _ in pairs:
            stuck.release()
        assert reply.read() == data, "the file that waited did not arrive whole"
    finally:
        connection.close()
        for stuck, sock in pairs:
            sock.close()
    assert wait_until(lambda: count_resources(process.pid)[1] <= threads + 2, 15), "threads were left behind"


@WINDOWS_ONLY
def test_a_stop_ends_the_files_that_wait_for_a_thread(world, start_faulty):  # noqa: F811
    """Adversarial where: a file that waits for a thread keeps its connection, or
    its file open, once its project is stopped; or the stuck reads of before the
    stop take the threads of the project once it is back."""
    project, other = world.project(), world.project()
    start_faulty(project)
    world.attach(other)
    data = write_tmp(project, "fault-file.bin", os.urandom(4 * MB))
    pairs = ask_stuck(project, 20)
    connection, reply = open_part(project, "fault-file.bin")
    began = time.monotonic()
    assert world.stop(project) == 200
    for _, sock in pairs:
        with sock:
            assert sock.recv(10) == b"", "a file of a stopped project is still being sent"
    assert time.monotonic() - began < 3, "the stop waited for the files"
    connection.close()
    world.attach(project)
    connection, reply = open_part(project, "fault-file.bin")
    assert reply.read() == data, "the project that is back has no thread for a file"
    connection.close()
    for stuck, _ in pairs:
        stuck.release()
    assert open_events(world, other, seconds=10) == 200


@WINDOWS_ONLY
def test_the_files_of_clients_that_left_are_let_go_while_others_are_stuck(world, start_faulty):  # noqa: F811
    """Adversarial where: a client that closed its page while its file waited for
    a thread is not seen to have left, so its connection and its file stay open
    for as long as the disk hangs."""
    project = world.project()
    process = start_faulty(project)
    write_tmp(project, "fault-file.bin", os.urandom(MB))
    pairs = ask_stuck(project, 16)
    time.sleep(0.5)
    handles = count_resources(process.pid)[0]
    socks = [send(project.port, "GET", part_path(project, "fault-file.bin")) for _ in range(50)]
    try:
        for sock in socks:
            taken = 0
            while taken < PART:
                taken += len(sock.recv(65536))
        assert count_resources(process.pid)[0] >= handles + 50, "the files do not wait"
        for sock in socks:
            sock.close()
        assert wait_until(lambda: count_resources(process.pid)[0] <= handles + 5, 4), "files of clients that left stay"
    finally:
        for stuck, sock in pairs:
            stuck.release()
            sock.close()
