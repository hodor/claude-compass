"""Which review service a project uses after its folder was copied or moved,
with real services on both sides: one of an older release, a current Python
service, and the machine's service.

Every service is judged by the review it shows: the bar of the review that a
send made answers 200 at the service the project's `serve.json` names.

Adversarial themes: a copy that uses, ends or takes the address from the service
of its source; two sends or two copies at once that share a service or start
two; an entry of the port record that is missing or names a folder that is gone.
"""

import json
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_review_serve_projects import proves  # noqa: E402
from tests.test_reviewmachine import end, is_rust_service, world  # noqa: E402,F401
from tests.test_reviewmachine_older_service import old_compass, shows_review  # noqa: E402,F401

KINDS = ["older release", "current Python", "machine"]


def send_with(kind, world, old_compass, vault):  # noqa: F811
    """`(review id, serve.json)` of a send of `vault` by a client that uses a
    service of `kind`."""
    options = {"older release": {"script": old_compass}, "current Python": {"switch": None}, "machine": {}}[kind]
    review_id = world.send(vault, **options)
    return review_id, reviewserve.read_info(vault)


def copy_folder(world, source, name):  # noqa: F811
    folder = world.base / name
    shutil.copytree(source.parent, folder)
    world.folders.append(folder)
    return folder / ".compass"


def is_shown(info, review_id):
    """Whether the live service of `info` shows the review. The machine's
    service draws no bar, so its proof stands for it."""
    if is_rust_service(info["pid"]):
        return proves(info["port"], info["secret"])
    return shows_review(info, review_id)


def change_ports(world, change):  # noqa: F811
    path = world.home / reviewserve.PORTS_NAME
    entries = json.loads(path.read_text(encoding="utf-8"))
    change(entries)
    path.write_text(json.dumps(entries, indent=2), encoding="utf-8")


@pytest.mark.parametrize("copys", ["current Python", "machine"])
@pytest.mark.parametrize("sources", KINDS)
def test_a_copy_and_its_source_each_keep_a_service_that_shows_their_reviews(
        world, old_compass, sources, copys):  # noqa: F811
    """Adversarial where: the copy sends to the service of its source, or its
    send or its stop moves or ends that service."""
    source = world.reviewed("source")
    first, held = send_with(sources, world, old_compass, source)
    copy = copy_folder(world, source, "copy")

    review_id, own = send_with(copys, world, old_compass, copy)

    assert is_shown(own, review_id), own
    assert own["port"] != held["port"] and own["secret"] != held["secret"]
    assert reviewserve.read_info(source) == held and is_shown(held, first)

    stopped = world.run(copy, "--serve", "--stop")

    assert stopped.returncode == 0, (stopped.stdout, stopped.stderr)
    assert not proves(own["port"], own["secret"]), "the copy's service serves on"
    assert is_shown(held, first), "the stop of the copy ended the service of its source"


@pytest.mark.parametrize("selected", ["machine", "Python"])
def test_two_copies_and_two_sends_of_each_at_once_get_one_service_each(world, old_compass, monkeypatch,  # noqa: F811
                                                                      selected):
    """Adversarial where: sends at once remove the `serve.json` another one just
    wrote, so a copy gets two services, or two copies share one secret."""
    source = world.reviewed("source")
    first, held = send_with("older release", world, old_compass, source)
    copies = [copy_folder(world, source, name) for name in ("one", "two")]
    if selected == "Python":
        monkeypatch.delenv(reviewmachine.SWITCH)

    with ThreadPoolExecutor(4) as clients:
        used = list(clients.map(reviewmachine.start_selected, copies * 2))
    for vault in copies:
        world.note(vault)

    assert used[:2] == used[2:] == [reviewserve.read_info(vault) for vault in copies], world.month_log()
    assert len({info["port"] for info in (held, *used)}) == len({info["secret"] for info in (held, *used)}) == 3
    assert all(proves(info["port"], info["secret"]) for info in used) and is_shown(held, first)


@pytest.mark.parametrize("sources", KINDS)
@pytest.mark.parametrize("entry", ["gone", "missing"])
def test_a_project_moved_after_its_service_ended_keeps_its_address(world, old_compass, sources, entry):  # noqa: F811
    """Adversarial where: the moved folder is taken for a copy, so it loses the
    port and the secret that the links to its reviews hold."""
    vault = world.reviewed("before")
    first, held = send_with(sources, world, old_compass, vault)
    end(held["pid"])
    folder = world.base / "after"
    vault.parent.rename(folder)
    world.folders.append(folder)
    moved = folder / ".compass"
    if entry == "missing":
        change_ports(world, dict.clear)

    review_id = world.send(moved)

    info = reviewserve.read_info(moved)
    assert (info["port"], info["secret"]) == (held["port"], held["secret"])
    assert is_shown(info, review_id) and is_shown(info, first), info


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="with no entry in the port record nothing says that the service is another project's")
@pytest.mark.parametrize("sources", ["older release", "current Python"])
def test_a_copy_of_a_project_with_no_entry_shows_its_reviews(world, old_compass, sources):  # noqa: F811
    """Adversarial where: the port record lost the entry of the source, and
    nothing else tells the copy that the service is not its own."""
    source = world.reviewed("source")
    _, held = send_with(sources, world, old_compass, source)
    change_ports(world, dict.clear)
    copy = copy_folder(world, source, "copy")

    review_id = world.send(copy)

    info = reviewserve.read_info(copy)
    assert is_shown(info, review_id), (info, held)
