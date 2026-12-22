"""Tests for the project folder name on the review bar.

What they pin (builds on `test_review_web.py`).

    The review bar names the project folder the review came from, at the start
    of its top line and at the start of the browser tab's title, so a human
    with reviews open from several projects sees which project each one
    belongs to. The name is the folder's last name only: the bar never carries
    a local path.

Adversarial themes: a name that is markup and is not escaped, a full path
shown in place of the folder name, a blank name that leaves an empty label, a
bar served by the review service that leaves the name out, and a name taken
from the vault folder (".compass") in place of the project folder.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402

DOCS = [{"title": "Plan", "page": None, "verdict": None}]


def label(page):
    found = re.findall(r'<p class="project"[^>]*>(.*?)</p>', page)
    return found


def tab_title(page):
    return re.search(r"<title>(.*?)</title>", page).group(1)


def test_the_name_opens_the_top_line_and_the_tab_title():
    page = web_module().bar_html("Approve this plan?", DOCS, project="garden-planner")
    assert label(page) == ["garden-planner"]
    top = re.search(r'<header class="top">(.*?)</header>', page, re.DOTALL).group(1)
    assert top.startswith('<p class="project"')
    assert tab_title(page) == "garden-planner - Approve this plan?"


def test_a_name_that_is_markup_is_escaped_in_the_label_and_the_title():
    page = web_module().bar_html("Q", DOCS, project='<b>x</b>"&')
    assert "<b>x</b>" not in page
    assert label(page) == ["&lt;b&gt;x&lt;/b&gt;&quot;&amp;"]
    assert tab_title(page).startswith("&lt;b&gt;x&lt;/b&gt;")


def test_no_name_or_a_blank_name_shows_no_label_and_the_title_is_the_question():
    for project in (None, "", "   "):
        page = web_module().bar_html("Q", DOCS, project=project)
        assert label(page) == []
        assert tab_title(page) == "Q"


def test_a_finished_review_still_names_its_project():
    page = web_module().bar_html("Q", DOCS, finished=True, project="garden-planner")
    assert label(page) == ["garden-planner"]


class ServedBar(WebProject):
    def test_the_served_bar_names_the_project_folder_and_carries_no_local_path(self):
        self.start(self.plan, self.doc, self.page)
        status, _, text = self.bar()
        self.assertEqual(status, 200)
        project = self.vault.resolve().parent
        self.assertEqual(label(text), [project.name])
        self.assertNotEqual(project.name, ".compass")
        self.assertTrue(tab_title(text).startswith(f"(1 waiting) {project.name} - "))
        for local in (str(project), project.as_posix(), str(self.vault), self.vault.as_posix()):
            self.assertNotIn(local, text)
