"""`compass deck build` over a page or card file another process holds open.

Windows refuses to move a file over one that is open. Adversarial where: a
build raises at the first refusal of a handle that closes a moment later; a
build waits without end on a handle that never closes, or leaves its scratch
files beside the page when it gives up.
"""

import os
import threading

import pytest

import reviewserve

from .test_deck_build import (
    build,
    load_cards,
    project,  # noqa: F401  (pytest fixture)
    with_second_finding,
)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="only Windows refuses a replace over an open file")


def built_files(project):  # noqa: F811
    source = project.page.with_name(project.page.stem + ".cards.md")
    return {"page": project.page, "card file": source}


@pytest.mark.parametrize("held", ["page", "card file"])
def test_a_build_waits_for_a_reader_to_close_the_file_it_replaces(project, held):  # noqa: F811
    assert build(project, load_cards()).code == 0
    target = built_files(project)[held]
    before = target.read_bytes()
    reader = open(target, "rb")
    closer = threading.Timer(0.4, reader.close)
    closer.start()
    try:
        run = build(project, with_second_finding())
    finally:
        closer.cancel()
        reader.close()
    assert run.code == 0, run.out
    assert target.read_bytes() != before


def test_a_build_gives_up_on_a_page_held_past_the_bound_and_leaves_no_scratch_file(
        project, monkeypatch):  # noqa: F811
    assert build(project, load_cards()).code == 0
    monkeypatch.setattr(reviewserve, "PORTS_BUSY_SECONDS", 0.2)
    before = project.page.read_bytes()
    with open(project.page, "rb"):
        run = build(project, with_second_finding())
    assert run.code == 1, run.out
    assert project.page.read_bytes() == before
    assert not list(project.page.parent.glob("*.tmp"))
