"""What a person sees, and what a page is told, while the folder of a project is
slow: how long a request waits for it, the page that loads itself again, and the
stream that is opened again.

The service runs as a process of the `fault-injection` build, whose routes the
docstring of `test_service_ground.py` describes. Its `fault-part` is on the lane
of what a person looks at. When a held page of `fault-held` has left, its check
adds a line to `<tmp>/fault-left`.

Adversarial themes: a wait of 10 s that holds up another project or the other
reads of its own; a page that is refused in words no browser loads again; waits
that never grow; a route whose slow read nobody times; a hold that no one keeps
and no one ends.
"""

import json
import os
import re
import select
import shutil
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402
from tests.test_review_machine_faults import (  # noqa: E402
    block,  # noqa: F401  (fixture)
    fault_build,  # noqa: F401  (fixture)
    make_request,
    open_events,
    request_path,
    start_faulty,  # noqa: F401  (fixture)
)
from tests.test_review_serve import post_call  # noqa: E402
from tests.test_review_serve_projects import (  # noqa: E402
    WINDOWS_ONLY,
    proves,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)
from tests.test_service_ground import NO_WINDOW, ask, find_refusal_fault, part_path, receive, send  # noqa: E402

NODE = shutil.which("node")
NAVIGATION = [("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Dest", "iframe")]
PAGE_SECONDS = 10


def copy_assets(home):
    """Puts the committed asset folder in the Compass home `home`."""
    record = (reviewmachine.SERVICE_ASSETS / "assets.json").read_bytes()
    folder = home / "service" / "assets" / json.loads(record)["digest"]
    shutil.copytree(reviewmachine.SERVICE_ASSETS, folder, dirs_exist_ok=True)
    (home / "service" / "assets.json").write_bytes(record)


def find_wait(answer):
    """The seconds after which the page of `answer` loads its address again."""
    found = re.search(rb'<meta http-equiv="refresh" content="(\d+)">', answer.body)
    assert found, answer
    return int(found.group(1))


@WINDOWS_ONLY
def test_a_page_waits_10_s_for_its_own_read_and_holds_up_nothing_else(world, start_faulty, block):  # noqa: F811
    """Adversarial where: the wait for a page is given to every read, or taken
    from another project; the refusal is JSON, or a page without words or without
    a next load; the next load comes as soon each time; or a file that no person
    navigates to is answered with a page."""
    project, other = world.project(), world.project()
    start_faulty(project)
    world.attach(other)
    copy_assets(world.home)
    blocked = block(project.vault / "tmp" / "fault-page.html", b"<p>the page</p>")
    path = part_path(project, "fault-page.html")
    began = time.monotonic()
    first = send(project.port, "GET", path, seconds=30, headers=NAVIGATION)
    time.sleep(0.3)
    behind = send(project.port, "GET", path, seconds=30)
    assert open_events(world, project, seconds=5) == 503, "another read of the project waited too"
    assert time.monotonic() - began < 3
    while time.monotonic() - began < PAGE_SECONDS - 1.5:
        asked = time.monotonic()
        assert open_events(world, other, seconds=5) == 200 and proves(project.port, project.secret)
        assert time.monotonic() - asked < 1, "the other project was held up"
        assert not select.select([first, behind], [], [], 0.5)[0], "refused before its time"
    page = receive(first)
    took = time.monotonic() - began
    assert page.status == 503 and page.headers["content-type"].startswith("text/html"), page
    assert PAGE_SECONDS - 0.5 < took < PAGE_SECONDS + 2.5, took
    body = page.body.decode("utf-8")
    assert web.UNREACHABLE_WORDS["title"] in body and web.UNREACHABLE_WORDS["text"] in body, body
    assert find_refusal_fault(receive(behind), 503) is None

    second = receive(send(project.port, "GET", path, seconds=30, headers=NAVIGATION))
    assert find_wait(second) > find_wait(page), "the next load comes as soon each time"
    third = send(project.port, "GET", path, seconds=30, headers=NAVIGATION)
    time.sleep(0.5)
    blocked.release()
    assert receive(third).body == b"<p>the page</p>", "the page did not come once the folder answered"
    assert wait_until(lambda: open_events(world, project, seconds=10) == 200, 10), "the project stayed marked"


@WINDOWS_ONLY
def test_a_page_with_no_words_to_show_loads_again_later_each_time(world, start_faulty, block):  # noqa: F811
    """Adversarial where: the asset folder is torn or missing, and the person gets
    JSON, no answer or a closed connection; or the waits start over because each
    slow read did end, though after its page was refused."""
    project = world.project()
    start_faulty(project)
    (world.home / "service").mkdir(exist_ok=True)
    (world.home / "service" / "assets.json").write_bytes(b"{")
    path = part_path(project, "fault-page.html")
    waits = []
    for _ in range(2):
        blocked = block(project.vault / "tmp" / "fault-page.html", b"x")
        page = receive(send(project.port, "GET", path, seconds=30, headers=NAVIGATION))
        assert page.status == 503, page
        waits.append(find_wait(page))
        blocked.release()
        assert wait_until(lambda: open_events(world, project, seconds=10) == 200, 10), "the project stayed marked"
    assert 0 < waits[0] < waits[1], waits


@WINDOWS_ONLY
def test_tabs_refused_one_after_the_other_wait_as_one(world, start_faulty, block):  # noqa: F811
    """Adversarial where: each of six tabs that were open on the slow folder makes
    the next one wait longer, so the last is shown only 30 s later."""
    project = world.project()
    start_faulty(project)
    copy_assets(world.home)
    block(project.vault / "tmp" / "fault-page.html", b"x")
    path = part_path(project, "fault-page.html")
    tabs = []
    for _ in range(6):
        tabs.append(send(project.port, "GET", path, seconds=30, headers=NAVIGATION))
        time.sleep(0.3)
    waits = [find_wait(receive(tab)) for tab in tabs]
    assert len(set(waits)) == 1, waits


@WINDOWS_ONLY
@pytest.mark.parametrize("words", ["at hand", "that do not come"])
def test_a_page_that_waits_as_its_project_stops_is_told_to_load_again(world, start_faulty, block, words):  # noqa: F811
    """Adversarial where: the person who waits for a page is shown JSON because
    the project was stopped, or nothing because it was the last one and the
    process ended while the words of the page were read."""
    project = world.project()
    process = start_faulty(project)
    copy_assets(world.home)
    if words == "that do not come":
        block(world.home / "service" / "assets.json", b"{}")
    block(project.vault / "tmp" / "fault-page.html", b"x")
    path = part_path(project, "fault-page.html")
    tab = send(project.port, "GET", path, seconds=30, headers=NAVIGATION)
    picture = send(project.port, "GET", path, seconds=30)
    time.sleep(0.5)
    assert world.stop(project) == 200
    page = receive(tab)
    assert page.status == 503 and find_wait(page) > 0
    assert find_refusal_fault(receive(picture), 503) is None
    assert wait_until(lambda: process.poll() is not None, 10), "the process stayed after its last project"


@WINDOWS_ONLY
def test_a_page_that_waits_as_the_service_hands_over_is_told_to_load_again(world, start_faulty, block):  # noqa: F811
    """Adversarial where: the page holds the handover up to its limit and is then
    closed with no answer, so the person is left with an error of the browser."""
    project = world.project()
    process = start_faulty(project)
    record = world.read_record()
    block(project.vault / "tmp" / "fault-page.html", b"x")
    waiting = send(project.port, "GET", part_path(project, "fault-page.html"), seconds=30, headers=NAVIGATION)
    time.sleep(0.5)
    began = time.monotonic()
    assert post_call(record["port"], record["secret"], "handover", {})[0] == 200
    page = receive(waiting)
    assert page.status == 503 and find_wait(page) > 0
    assert time.monotonic() - began < 3, "the page held the handover up"
    assert wait_until(lambda: process.poll() is not None, 10), "the process stayed after its handover"


@WINDOWS_ONLY
def test_a_hold_whose_request_was_refused_meanwhile_leaves(world, start_faulty, block):  # noqa: F811
    """Adversarial where: the route of a held page is slow, its client is told so
    after 1 s, and the hold it gives later is dropped without a word, so what the
    route counted for the page is counted for good."""
    project = world.project()
    start_faulty(project)
    left = project.vault / "tmp" / "fault-left"
    blocked = block(request_path(project, project.rid), make_request(project, project.rid))
    answer = ask(project.port, "GET", project.page("/fault-held"), seconds=10)
    assert find_refusal_fault(answer, 503) is None, answer
    assert not left.exists()
    blocked.release()
    assert wait_until(left.exists, 10), "the hold that no one keeps did not leave"
    assert left.read_bytes() == b"left\n"


CLOCK = r"""
const timers = [];
const setClock = (work, ms) => timers.push({ work, ms });
const stopClock = (number) => { if (number) timers[number - 1].stopped = true; };
"""
STREAMS = CLOCK + PAGE_IN_BAR.replace(
    "EventSource, fetch: options.fetch,",
    "EventSource, fetch: options.fetch, setTimeout: setClock, clearTimeout: stopClock,") + r"""
(async () => {
  const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: { finished: false },
    fetch: () => new Promise(() => {}) });
  await settle();
  const newest = (list) => list[list.length - 1];
  const refuse = async () => {
    const source = newest(page.sources);
    source.readyState = 2;
    source.onerror({ type: "error" });
    source.onerror({ type: "error" });
    await settle();
  };
  const wait = async () => { newest(timers).work(); await settle(); };
  for (let round = 0; round < 8; round++) { await refuse(); await wait(); }
  const waits = timers.map((timer) => timer.ms);
  const opened = page.sources.length;
  newest(page.sources).onopen();
  await settle();
  const told = page.delivered.filter((message) => message.type === "connection").map((message) => message.state);
  await refuse();
  const next = newest(timers).ms;
  page.toBar.length = 0;
  newest(page.sources).onmessage({ data: JSON.stringify({ type: "finished" }) });
  console.log(JSON.stringify({ waits, opened, told, next, stopped: !!newest(timers).stopped,
    addresses: new Set(page.sources.map((source) => source.url)).size }));
})();
"""


@pytest.mark.skipif(NODE is None, reason="node is needed to run the relay script")
def test_a_refused_stream_is_opened_again_later_each_time_until_its_page_ends():
    """Adversarial where: the bar asks a folder that is slow again and again
    without a rest, opens two streams for one refusal, stays at the longest wait
    once it was connected, never tells the page that it is connected again, or
    goes on asking for a page that has ended."""
    assert "setTimeout: setClock" in STREAMS, "the bar's context was not given a clock"
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT)
    done = subprocess.run([NODE, "-e", STREAMS], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env,
                          creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr[-1500:]
    found = json.loads(done.stdout)
    assert found["waits"] == [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]
    assert (found["opened"], found["addresses"], found["next"]) == (9, 1, 1000)
    assert found["told"] == ["reconnecting", *["reconnecting"] * (len(found["told"]) - 2), "connected"], found["told"]
    assert found["stopped"], "a page that has ended is asked for again"


GIVEN_UP = STREAMS[:STREAMS.rindex("(async")] + r"""
(async () => {
  const status = Number(process.env.STATUS);
  const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: { finished: false },
    fetch: async (url, asked) => {
      const answered = asked.method === "POST" ? 503 : status;
      return { ok: false, status: answered, json: async () => ({}) };
    } });
  await settle();
  if (process.env.WRITES) page.layer.post({ type: "notes", rev: 1, notes: [] });
  await settle();
  const [source] = page.sources;
  source.readyState = 2;
  source.onerror({ type: "error" });
  await settle();
  timers.slice().forEach((timer) => { if (!timer.stopped) timer.work(); });
  await settle();
  console.log(page.sources.length, page.box() !== null);
})();
"""


@pytest.mark.skipif(NODE is None, reason="node is needed to run the relay script")
@pytest.mark.parametrize("writes", ["", "yes"], ids=["read", "written on"])
@pytest.mark.parametrize("status, opened", [(403, 1), (404, 1), (410, 1), (503, 2), (500, 2)])
def test_a_stream_is_asked_for_again_only_where_it_can_still_open(status, opened, writes):
    """Adversarial where: a tab left open on a review that is over, or on an
    address that opens nothing, asks for its stream for as long as it is open, or
    says that what the person wrote is not saved when nothing was written; a
    folder that is slow is taken for one of these; or the words on notes that were
    not stored go away with the stream."""
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT, STATUS=str(status),
               WRITES=writes)
    box = "true" if writes or opened > 1 else "false"
    done = subprocess.run([NODE, "-e", GIVEN_UP], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env,
                          creationflags=NO_WINDOW)
    assert (done.returncode, done.stdout.strip()) == (0, f"{opened} {box}"), done.stderr[-1500:]
