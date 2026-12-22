"""Tests for the review's title on the bar.

What they pin.

    The review's question is the title of the whole review: an
    `<h1 class="review-title">` that is the first element of `<header
    class="top">`, on its own line above the row that holds the tabs. It is
    never inside the tablist, never the element right after it, and its style
    carries none of the tab look (no border, no background, no pointer), so the
    tabs stay the only tab-like things on the bar.
"""

import re
import sys
import unittest
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parent.parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))
from review_surfaces import web  # noqa: E402

QUESTION = "Does the plan text read right, and may the build start?"


def documents(count):
    docs = [{"title": "Plan", "page": "/p", "verdict": None, "rel": "plans/a.md"},
            {"title": "Plan page", "page": "/p", "verdict": None, "rel": "plans/a.html"}]
    if count == 3:
        docs.append({"title": "Spec", "page": None, "verdict": None, "rel": "specs/s.md"})
    return docs


def rule(selector):
    found = re.search(re.escape(selector) + r" \{([^}]*)\}", web.BAR_STYLE)
    assert found, f"no style rule for {selector}"
    return found.group(1)


class ReviewTitle(unittest.TestCase):

    def header(self, text):
        return re.search(r'<header class="top">(.*?)</header>', text, re.DOTALL).group(1)

    def tablist(self, head):
        return re.search(r'<div role="tablist"[^>]*>(.*?)</div>', head, re.DOTALL)

    def test_the_question_has_its_own_title_element_before_the_tablist(self):
        """Adversarial where: the question stays a plain paragraph placed after
        the tablist, where it reads as one more tab."""
        for count in (2, 3):
            head = self.header(web.bar_html(QUESTION, documents(count)))
            title = re.search(r'<h1 class="review-title"[^>]*>', head)
            self.assertIsNotNone(title, count)
            self.assertEqual(head.index("<h1"), 0, "the title is not the first element of the header")
            self.assertLess(title.start(), head.index('role="tablist"'))

    def test_the_question_is_neither_inside_nor_adjacent_to_the_tablist(self):
        """Adversarial where: the question sits in the tablist's markup or
        directly after its closing tag, the exact position that looked like a
        second tab."""
        head = self.header(web.bar_html(QUESTION, documents(2)))
        inside = self.tablist(head).group(1)
        self.assertNotIn(QUESTION, inside)
        self.assertNotIn("review-title", inside)
        after = head[self.tablist(head).end():]
        self.assertFalse(re.match(r"\s*<(?:h1|p)[^>]*(?:review-title|ask)", after), after[:80])

    def test_only_tabs_live_in_the_tablist(self):
        """Adversarial where: a non-tab element joins the tablist, so a
        stranger stands among the tabs."""
        head = self.header(web.bar_html(QUESTION, documents(3)))
        inside = self.tablist(head).group(1)
        self.assertEqual(re.findall(r"<(\w+)", inside), ["button", "button"])
        self.assertEqual(inside.count('role="tab"'), 2)

    def test_the_title_style_carries_no_tab_look(self):
        """Adversarial where: the title shares the tab selectors or a
        tab-like border, background or pointer."""
        style = rule(".top .review-title")
        for tab_look in ("border: 1px", "cursor: pointer", "border-radius"):
            self.assertNotIn(tab_look, style)
        self.assertIn("border: 0", style)
        self.assertIn("background: none", style)
        self.assertIn("font-weight", style)
        self.assertIn("flex-basis: 100%", style)
        self.assertNotIn("review-title", web.BAR_STYLE.split("[role=tab]")[0].split(".top {")[0])
        for selector in re.findall(r"([^{}]*)\{", web.BAR_STYLE):
            if "[role=tab]" in selector:
                self.assertNotIn("review-title", selector)

    def test_a_long_question_is_cut_with_an_ellipsis_and_kept_whole_in_its_tooltip(self):
        """Adversarial where: a long title wraps the header, or its tooltip
        holds the cut text."""
        question = "Approve " + "the long question " * 20
        text = web.bar_html(question, documents(2))
        self.assertIn(f'title="{" ".join(question.split())}"', self.header(text))
        style = rule(".top .review-title")
        for part in ("white-space: nowrap", "text-overflow: ellipsis", "min-width: 0", "overflow: hidden"):
            self.assertIn(part, style)

    def test_the_title_is_escaped_and_appears_once_with_one_tab_of_three(self):
        """Adversarial where: markup in the question reaches the page raw, or
        the title is drawn once per document."""
        text = web.bar_html('Ship <b>it</b> & "go"?', documents(3))
        self.assertEqual(text.count('class="review-title"'), 1)
        self.assertIn('>Ship &lt;b&gt;it&lt;/b&gt; &amp; &quot;go&quot;?</h1>', text)
        self.assertNotIn("<b>it</b>", text)

    def test_the_other_header_parts_stay_after_the_title(self):
        """Adversarial where: the project label, state, slide controls or
        Finish review are dropped or moved above the title."""
        head = self.header(web.bar_html(QUESTION, documents(2), project="compass"))
        marks = ['class="review-title"', 'class="project"', 'class="review-state"', 'role="tablist"',
                 'class="spacer"', 'class="deck-nav"', 'data-action="done"']
        at = [head.find(m) for m in marks]
        self.assertNotIn(-1, at, dict(zip(marks, at)))
        self.assertEqual(at[0], min(at))
        self.assertEqual(at[3:], sorted(at[3:]))

    def test_a_bar_without_a_pair_keeps_the_spacer_that_pushes_the_controls_right(self):
        """Adversarial where: dropping the title also drops the spacer, so the
        controls crowd against the tabs."""
        text = web.bar_html(QUESTION, [{"title": "Spec", "page": None, "verdict": None, "rel": "s.md"}])
        head = self.header(text)
        self.assertNotIn("review-title", head)
        self.assertIn('class="spacer"', head)
        self.assertIn("flex-wrap: wrap", rule(".top"))


if __name__ == "__main__":
    unittest.main()
