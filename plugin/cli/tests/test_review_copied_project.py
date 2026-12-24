"""Which review service is a project's own, when its `serve.json` came with a
copy of another project's folder, and what the commands say of a service of an
older release, which proves its secret with one fixed value.

The rule: a service that `serve.json` names is the project's own unless the
machine's port record gives its port to another project that still exists and
not to this one, and that project does not hold another secret.

Adversarial themes: a send, an address, a stop or a reply of a copy that
reaches the service of its source; one secret for two projects; a moved project
that loses its service; an older service that a command takes for none.
"""

import contextlib
import json
import os
import shutil
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from commands import review  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_review_serve import token_for  # noqa: E402
from tests.test_reviewmachine import (  # noqa: E402,F401
    PAGE_REL,
    RECORD_REL,
    finished_pid,
    is_python,
    is_rust_service,
    world,
)
from tests.test_reviewmachine_older_service import (  # noqa: E402,F401
    old_compass,
    programs,
    shows_review,
    start_older,
)
from tests.test_reviewmachine_replace import SECRET, is_served  # noqa: E402
from tests.test_reviewmachine_replace_post import write_machine  # noqa: E402

BOTH_PROOFS = pytest.mark.parametrize("takes_nonce", [True, False], ids=["current proof", "fixed proof"])


def link_folder(link, folder):
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(folder), str(link))
    else:
        os.symlink(folder, link, target_is_directory=True)


def record_ports(world, entries, escapes=True):  # noqa: F811
    text = json.dumps({str(vault): port for vault, port in entries.items()}, indent=2, ensure_ascii=escapes)
    (world.home / reviewserve.PORTS_NAME).write_text(text, encoding="utf-8")


def copy_project(world, source, name):  # noqa: F811
    folder = world.base / name
    shutil.copytree(source.parent, folder)
    world.folders.append(folder)
    return folder / ".compass"


def make_copy(world, info):  # noqa: F811
    """`(source, copy)`: two projects whose `serve.json` is `info`, the port
    recorded for the source."""
    source = world.project("source")
    reviewserve.write_info(source, info)
    record_ports(world, {source.resolve(): info["port"]})
    return source, copy_project(world, source, "copy")


# -- the rule ------------------------------------------------------------------

def test_a_port_is_another_projects_only_by_an_entry_of_one_that_still_exists(world):  # noqa: F811
    """Adversarial where: a record that says nothing of the service, or an entry
    of this very project, takes its service away; or the entry of the source is
    not seen."""
    port, other = 20000, 20001
    info = {"port": port, "pid": os.getpid(), "secret": SECRET}
    mine, source = world.project("mine").resolve(), world.project("source").resolve()
    gone = world.base / "gone" / ".compass"
    gone_with_its_folder = world.base / "gone" / "deeper" / "project" / ".compass"
    link_folder(world.base / "link", mine.parent)
    linked = world.base / "link" / ".compass"
    same, differs = world.project("same").resolve(), world.project("differs").resolve()
    reviewserve.write_info(same, info)
    reviewserve.write_info(differs, {**info, "secret": "d" * 43})
    kept = {"no record": reviewserve.is_kept_for_another(mine, info)}
    for name, entries in {"no entry": {}, "another port": {source: other}, "another project": {source: port},
                          "a moved project": {gone: port}, "moved with the folder above": {gone_with_its_folder: port},
                          "both": {source: port, mine: port}, "this folder by another path": {linked: port},
                          "moved, and another project": {gone: port, source: port}, "same secret": {same: port},
                          "another secret": {differs: port}, "both secrets": {same: port, differs: port}}.items():
        record_ports(world, entries)
        kept[name] = reviewserve.is_kept_for_another(mine, info)
    (world.home / reviewserve.PORTS_NAME).write_text("{ cut", encoding="utf-8")
    kept["no JSON"] = reviewserve.is_kept_for_another(mine, info)

    assert [name for name, is_kept in kept.items() if is_kept] == [
        "another project", "moved, and another project", "same secret", "both secrets"]


def test_a_project_on_a_network_disk_counts_as_existing_and_is_not_tested(world):  # noqa: F811
    """Adversarial where: the test of a path that does not answer holds up every
    send."""
    away = "//nowhere.invalid/share/source/.compass"
    record_ports(world, {away: 20000})
    with mock.patch.object(os.path, "samefile", side_effect=AssertionError("tested on disk")):
        assert reviewserve.is_kept_for_another(world.project("mine"), {"port": 20000, "secret": SECRET})


# -- a send --------------------------------------------------------------------

@BOTH_PROOFS
def test_a_send_of_a_copy_leaves_the_service_of_its_source(world, programs, takes_nonce):  # noqa: F811
    """Adversarial where: the service of the source proves the secret the copy
    brought, and is taken for the copy's own."""
    program = programs(takes_nonce=takes_nonce)
    source, vault = make_copy(world, program.info)

    info = world.start(vault)

    assert is_rust_service(info["pid"]) and is_served(info), info
    assert info["port"] != program.info["port"] and info["secret"] != SECRET
    assert reviewserve.read_info(source) == program.info and program.posts == []


@BOTH_PROOFS
@pytest.mark.parametrize("held", ["a folder that is gone", "nothing", "a project with another secret"])
def test_a_project_that_is_no_copy_keeps_its_service(world, programs, takes_nonce, held):  # noqa: F811
    """Adversarial where: a moved project, or one whose service wrote no record,
    is taken for a copy and gets a second service. `held` is what the record
    gives the port to."""
    program = programs(takes_nonce=takes_nonce)
    vault = world.project("moved")
    reviewserve.write_info(vault, program.info)
    owner = world.base / "before" / ".compass"
    if held == "a project with another secret":
        owner = world.project("before").resolve()
        reviewserve.write_info(owner, {**program.info, "pid": finished_pid(), "secret": "d" * 43})
    record_ports(world, {} if held == "nothing" else {owner: program.info["port"]})

    assert world.start(vault) == program.info
    assert reviewserve.read_info(vault) == program.info


@pytest.mark.parametrize("kind", ["the machine's service", "a Python service", "a Python service, none selected"])
def test_a_copy_of_a_project_with_no_running_service_gets_a_port_and_a_secret_of_its_own(
        world, monkeypatch, kind):  # noqa: F811
    """Adversarial where: the copy is started with the port and the secret of
    its source, so one secret opens the reviews of both and the source loses its
    address."""
    source = world.project("source")
    first = reviewserve.Service(source, port=world.first_port)
    first.start()
    before = reviewserve.read_info(source)
    first.stop()
    # The process of the test runs on, so the file names one that ended.
    reviewserve.write_info(source, {**before, "pid": finished_pid()})
    vault = copy_project(world, source, "copy")
    if kind == "a Python service":
        monkeypatch.setattr(reviewmachine, "SERVICE_BIN", world.base / "nothing")
    elif kind == "a Python service, none selected":
        monkeypatch.delenv(reviewmachine.SWITCH)

    info = reviewmachine.start_selected(vault)
    world.note(vault)
    again = reviewmachine.start_selected(source)
    world.note(source)

    assert is_python(info["pid"]) == kind.startswith("a Python service") and is_served(info), info
    assert info["port"] != before["port"] and info["secret"] != before["secret"]
    assert (again["port"], again["secret"]) == (before["port"], before["secret"])
    assert is_served(again)


def test_a_serve_json_written_while_a_copied_one_is_removed_stays(world, monkeypatch):  # noqa: F811
    """Adversarial where: two sends of one copy both see the copied file, and
    the later one removes the file the service wrote for the first."""
    _, vault = make_copy(world, {"port": 20000, "pid": os.getpid(), "secret": SECRET})
    newer = {"port": 20001, "pid": os.getpid(), "secret": "n" * 43}
    lock = reviewserve.hold_start_lock

    @contextlib.contextmanager
    def lock_after_another_send(vault):
        reviewserve.write_info(vault, newer)
        with lock(vault):
            yield

    monkeypatch.setattr(reviewserve, "hold_start_lock", lock_after_another_send)
    reviewserve.drop_copied_info(vault)

    assert reviewserve.read_info(vault) == newer


# -- the other commands of a copy ----------------------------------------------

def test_no_command_of_a_copy_reaches_the_service_of_its_source(world, programs, monkeypatch, capsys):  # noqa: F811
    """Adversarial where: the stop of a copy ends the service of its source, a
    reply is written into a review of the source, or an address opens there."""
    program = programs(takes_nonce=True)
    source, vault = make_copy(world, program.info)
    reached = {}
    for name, folder in (("source", source), ("copy", vault)):
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(folder.parent))
        reached[name] = (reviewpost.read_service(), reviewserve.find_running(folder),
                         review.get_address(folder, "one") != "", "answers at" in web.doctor(folder)[1])
    row = web.doctor(vault)[1]
    capsys.readouterr()

    code = reviewserve.stop_running(vault)

    assert reached == {"source": ((program.info["port"], SECRET), program.info, True, True),
                       "copy": (None, None, False, False)}
    assert row.startswith("starts with the first review"), row
    said = capsys.readouterr()
    assert (code, said.out, said.err) == (0, "no review service is running\n", ""), said
    assert program.posts == []


def test_the_stop_of_a_copy_that_waits_for_the_service_leaves_the_one_of_its_source(
        world, programs, monkeypatch, capsys):  # noqa: F811
    """Adversarial where: the machine's service refuses the copy for the service
    of its source, and the stop then takes that one for the copy's."""
    program = programs(takes_nonce=True)
    _, vault = make_copy(world, program.info)
    write_machine(world, os.getpid(), 40000, handover=[[str(vault.resolve()), 20001]])
    monkeypatch.setattr(reviewmachine, "_ask_recorded_service", lambda: ({"port": 40000, "secret": SECRET}, "c" * 32))
    called = []
    monkeypatch.setattr(reviewserve, "post_call", lambda info, name, *args: called.append(name) or (409, b""))

    code = reviewserve.stop_running(vault)

    said = capsys.readouterr().err
    assert (code, called) == (1, ["attach"]) and "still waits for the review service" in said, said


def test_a_reply_waits_for_a_port_record_that_is_being_replaced(world, monkeypatch):  # noqa: F811
    """Adversarial where: a record that is refused for a moment counts as none,
    and the reply of a copy is written into a review of its source."""
    _, vault = make_copy(world, {"port": 20000, "pid": os.getpid(), "secret": SECRET})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(vault.parent))
    refused = []

    def refuse_once(path, *args, **options):
        if os.path.basename(path) == reviewserve.PORTS_NAME and not refused:
            refused.append(path)
            raise PermissionError(13, "open in another program", path)
        return open(path, *args, **options)

    monkeypatch.setattr(reviewpost, "open", refuse_once, raising=False)

    assert reviewpost.read_service() is None and refused


@pytest.mark.parametrize("held", ["a folder that is gone", "a project with another secret"])
def test_a_reply_reaches_the_service_of_a_project_that_is_no_copy(world, monkeypatch, held):  # noqa: F811
    """Adversarial where: a reply judges the service by a rule of its own, and
    does not use one that every other command uses."""
    info = {"port": 20000, "pid": os.getpid(), "secret": SECRET}
    vault, owner = world.project("alpha"), world.base / "before" / ".compass"
    reviewserve.write_info(vault, info)
    if held == "a project with another secret":
        owner = world.project("before").resolve()
        reviewserve.write_info(owner, {**info, "secret": "d" * 43})
    record_ports(world, {owner: 20000})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(vault.parent))

    assert reviewpost.read_service() == (20000, SECRET)


@pytest.mark.parametrize("escapes", [True, False], ids=["written by Python", "written by the machine's service"])
def test_a_reply_reaches_the_service_of_a_project_recorded_beside_another(world, monkeypatch, escapes):  # noqa: F811
    """Adversarial where: an entry of the project itself, among others or last
    in the record, is not seen, so no reply uses the running service."""
    vault, port = world.project("caf\u00e9 one"), 20000
    reviewserve.write_info(vault, {"port": port, "pid": os.getpid(), "secret": SECRET})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(vault.parent))
    other = world.project("other").resolve()
    found = []
    for entries in ({}, {other: 120000}, {other: port, vault.resolve(): port}, {vault.resolve(): port, other: 20001}):
        record_ports(world, entries, escapes)
        found.append(reviewpost.read_service())

    assert found == [(port, SECRET)] * 4


# -- what is said of an older release's service --------------------------------

def test_the_commands_name_the_address_of_an_older_releases_service(world, old_compass):  # noqa: F811
    """Adversarial where: a review that the older service shows is given no
    address, and the doctor and the review's state say that no service answers."""
    world.start(world.project("other"))
    vault = world.reviewed("alpha")
    older = start_older(world, old_compass, vault)

    asked = world.run(vault, str(vault / RECORD_REL), str(vault / PAGE_REL), "--read-only")
    listed = world.run(vault, "--status")

    assert reviewserve.read_info(vault) == older
    review_id = asked.stdout.split()[1]
    address = f"http://127.0.0.1:{older['port']}/r/{review_id}/{token_for(older['secret'], review_id)}"
    assert asked.stdout.split()[-1] == address and shows_review(older, review_id), (asked.stdout, asked.stderr)
    assert address in listed.stdout.split(), listed.stdout
    assert f"the review service answers at http://127.0.0.1:{older['port']}" in web.doctor(vault)[1]
    assert review._live_parts({"live": {"tab": "closed"}}, vault, review_id)[2] == {"running": True, "answered": False}


def test_a_stop_names_the_process_of_a_live_service_with_a_fixed_proof_and_sends_it_nothing(
        world, programs, capsys):  # noqa: F811
    """Adversarial where: the stop sends the secret to a program that repeats a
    fixed proof, or says that no service runs."""
    program = programs()
    vault = world.project("alpha")
    reviewserve.write_info(vault, program.info)

    code = reviewserve.stop_running(vault)

    said = capsys.readouterr()
    assert (code, said.out) == (1, "") and str(program.info["pid"]) in said.err, said
    assert program.posts == [] and SECRET not in said.err
