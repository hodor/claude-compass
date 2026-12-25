"""The first look of the Rust service at a project with many reviews opens its
request files on several threads.

Adversarial theme: one thread opens every file, so a file that hangs holds up the
reading of all the others, and the first bar of a large project takes seconds."""

import pytest

from tests.test_review_machine_faults import block, request_path  # noqa: F401
from tests.test_review_machine_faults_post import count_threads_and_handles
from tests.test_review_serve import token_for
from tests.test_review_serve_projects import WINDOWS_ONLY, template, wait_until, world  # noqa: F401
from tests.test_service_events import build_project
from tests.test_service_ground import receive, send
from tests.test_service_ground_slow import copy_assets
from tests.servicevaults import Reviews

# More than the files that the one reading opens by itself.
MANY = 60
STATUS_PENDING = 0x103


def is_being_opened(blocked):
    """Whether a program waits for the open of the blocked file: its lock is
    asked back."""
    return (blocked.overlapped.internal or 0) != STATUS_PENDING


def rest(world):  # noqa: F811
    """Waits until the service has no more threads than an idle one, for a while."""
    pid = world.read_record()["pid"]
    counts = [count_threads_and_handles(pid)[0]]

    def is_idle():
        counts.append(count_threads_and_handles(pid)[0])
        return len(counts) > 10 and set(counts[-10:]) == {min(counts)}

    assert wait_until(is_idle, 10), counts


@WINDOWS_ONLY
@pytest.mark.parametrize("by_bar", [False, True], ids=["attach", "bar"])
def test_a_request_file_that_hangs_holds_up_the_first_look_at_no_other(world, block, by_bar):  # noqa: F811
    world.start(world.project())
    copy_assets(world.home)
    project = world.project(bare=True)
    build_project(project.folder, MANY)
    if by_bar:
        world.attach(project)
        rest(world)
    held = []
    for number in (10, 30, 50):
        path = request_path(project, Reviews.name(number))
        held.append(block(path, path.read_bytes()))
    rid = Reviews.name(1)
    try:
        assert not any(is_being_opened(file) for file in held)
        if not by_bar:
            world.attach(project)
        asked = send(project.port, "GET", f"/r/{rid}/{token_for(project.secret, rid)}", seconds=30)
        assert wait_until(lambda: all(is_being_opened(file) for file in held), 5), "one file is opened after the other"
    finally:
        for file in held:
            file.release()
    drawn = receive(asked)
    assert drawn.status == 200 and f'data-count="{MANY - 1}"'.encode() in drawn.body, drawn.body[:300]
