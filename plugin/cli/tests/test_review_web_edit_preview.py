"""Tests for the live preview beside the text box of "Edit here" on the review
bar: the Markdown the human is typing shows as it will read, redrawn shortly
after each keystroke, with nothing from the record ever running.

What they pin (builds on `test_review_web_edit_page.py`, which holds the load
and save behaviour).

    Preview      Each tab holds `.editor-preview` inside `.editor`, after the
                 text area. Opening the editor draws the loaded record in it at
                 once; typing redraws it after a pause of about 150 ms, one
                 redraw per burst of typing; reopening draws the kept text.
    Rendering    Headings, paragraphs, bold, italic, inline code, code blocks,
                 lists, links, blockquotes and callouts, tables; `[[wikilinks]]`
                 stay text; a frontmatter block is a collapsed `details`.
    Safety       Every character of the record that is HTML is escaped; the
                 only tags in the preview are the ones the renderer writes, with
                 the only attributes it writes; a link is `http`, `https`,
                 `mailto` or an in-page anchor, otherwise plain text; an image
                 is text, so the preview never asks the network for anything.
    Size         A record far beyond the limit is cut with a note, and inputs
                 built to make a renderer slow finish quickly.
    Saving       Typing posts nothing; Save posts the text exactly as typed.

Adversarial themes: script tags and event handlers written into the record,
`javascript:` links disguised with case, control characters, entities and
leading spaces, a quote that closes an attribute, a record large enough to
freeze a page, regular expressions that backtrack without end, a preview that
redraws for every key or never, and a preview that shows stale text.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402
from tests.test_review_web_edit import EditProject  # noqa: E402

HARNESS = r"""
const vm = require("vm");
const script = require("fs").readFileSync(process.argv[2], "utf8");
const scenario = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));

function El(attrs) {
  this.attrs = Object.assign({}, attrs);
  this.textContent = "";
  this.innerHTML = "";
  this.disabled = false;
  this.hidden = false;
  this.listeners = {};
  this.children = {};
}
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.hasAttribute = function (k) { return k in this.attrs; };
El.prototype.addEventListener = function (t, f) { this.listeners[t] = f; };
El.prototype.focus = function () {};
El.prototype.querySelector = function (sel) { return this.children[sel] || null; };

const buttons = [];
const done = new El({ "data-action": "done" });
buttons.push(done);
const panel = new El({ "data-document": "0" });
panel.children[".state"] = new El({});
panel.children[".aside"] = new El({});
panel.children["textarea"] = new El({});
const editor = new El({});
editor.hidden = true;
const box = new El({});
let boxValue = "";
Object.defineProperty(box, "value", {
  get() { return boxValue; },
  set(v) { boxValue = String(v).replace(/\r\n?/g, "\n"); },
  configurable: true,
});
const preview = new El({});
const line = new El({});
panel.children[".editor"] = editor;
panel.children[".editor textarea"] = box;
panel.children[".editor-preview"] = preview;
panel.children[".editor-state"] = line;
["approve", "changes", "open", "edit", "save-record", "reload-record", "close-record"].forEach(function (action) {
  const button = new El({ "data-action": action, "data-document": "0" });
  panel.children["[data-action=" + action + "]"] = button;
  buttons.push(button);
});
const tab = new El({ role: "tab", "data-document": "0" });

const document = {
  body: new El({}),
  documentElement: { classList: { add() {} } },
  querySelectorAll(sel) {
    if (sel === "[role=tab]") return [tab];
    if (sel === "[role=tabpanel]") return [panel];
    if (sel === "[data-action]") return buttons;
    return [];
  },
  getElementById() { return panel; },
  querySelector(sel) { return sel === "[data-action=done]" ? done : sel === ".done-note" ? new El({}) : null; },
};

const calls = [];
let reply = null;
function fetch(url, options) {
  const post = options && options.method === "POST";
  calls.push({ method: post ? "POST" : "GET", url, body: post ? JSON.parse(options.body) : null });
  if (reply.network) return Promise.reject(new Error("offline"));
  return Promise.resolve({ status: reply.status, json: () => Promise.resolve(reply.body || {}) });
}

let nextTimer = 1;
const timers = new Map();
function setTimeout(fn, delay) { const id = nextTimer++; timers.set(id, { fn, delay }); return id; }
function clearTimeout(id) { timers.delete(id); }

vm.runInNewContext(script, {
  document, fetch, navigator: { userAgent: "x" }, location: { pathname: "/r/id/token", reload() {} },
  setTimeout, clearTimeout, Promise, JSON, Number, String, Math, RegExp, Array, Object, encodeURIComponent, Date,
});

const tick = () => new Promise((r) => setImmediate(r));
function look() {
  return { preview: preview.innerHTML, pending: Array.from(timers.values()).map((t) => t.delay) };
}
(async function () {
  const log = [];
  for (const step of scenario.steps) {
    reply = step.reply || { status: 200, body: {} };
    const before = calls.length;
    const started = Date.now();
    if (step.input !== undefined) {
      box.value = step.input;
      if (box.listeners.input) box.listeners.input({});
    } else if (step.flush) {
      Array.from(timers.entries()).forEach(function (entry) {
        timers.delete(entry[0]);
        entry[1].fn();
      });
    } else if (step.click) {
      panel.children["[data-action=" + step.click + "]"].listeners.click();
    }
    for (let i = 0; i < 8; i++) await tick();
    log.push({ calls: calls.slice(before), look: look(), ms: Date.now() - started });
  }
  console.log(JSON.stringify(log));
})();
"""

RECORD = {"status": 200, "body": {"type": "record", "document": 0, "text": "# Plan\nbody\n", "hash": "h1"}}

TAG = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)([^<>]*)>")
ATTRIBUTE = re.compile(r'\s([A-Za-z-]+)(?:="([^"]*)")?')
# The tags and attributes the renderer may write; `href` carries a checked address.
TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "strong", "em", "del", "code", "pre", "ul", "ol", "li",
        "a", "blockquote", "div", "span", "table", "thead", "tbody", "tr", "th", "td", "details", "summary", "hr"}
ATTRIBUTES = {"class", "href", "rel", "target"}
SAFE_HREF = re.compile(r"^(https?://[^\s\"'<>]*|mailto:[^\s\"'<>]*|#[^\s\"'<>]*)$", re.IGNORECASE)


def assert_only_what_the_renderer_writes(case, html):
    """Every tag of `html` is one the renderer writes, with only the attributes
    it writes, and every `href` is a checked address; the text between tags
    holds no `<` and no stray `>`."""
    for closing, name, rest in TAG.findall(html):
        case.assertIn(name.lower(), TAGS, f"tag <{name}> in {html[:300]!r}")
        if closing:
            case.assertEqual(rest.strip(), "")
            continue
        for attribute, value in ATTRIBUTE.findall(rest):
            case.assertIn(attribute.lower(), ATTRIBUTES, f"attribute {attribute} in {html[:300]!r}")
            if attribute.lower() == "href":
                case.assertRegex(value, SAFE_HREF)
        remaining = ATTRIBUTE.sub("", rest)
        case.assertEqual(remaining.strip().rstrip("/"), "", f"loose text inside tag <{name}{rest}>")
    outside = TAG.sub("", html)
    case.assertNotIn("<", outside)


class PreviewHarness(WebProject):
    def run_steps(self, steps):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "bar.js"
        harness = self.base / "harness.js"
        scenario = self.base / "scenario.json"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        harness.write_text(HARNESS, encoding="utf-8")
        scenario.write_text(json.dumps({"steps": steps}), encoding="utf-8")
        done = subprocess.run([node, str(harness), str(script), str(scenario)],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def draw_preview(self, markdown):
        """The preview HTML after `markdown` is typed and the pause has passed."""
        log = self.run_steps([{"click": "edit", "reply": RECORD}, {"input": markdown}, {"flush": True}])
        return log[2]["look"]["preview"]


class PreviewTiming(PreviewHarness):
    def test_opening_the_editor_draws_the_loaded_record_before_any_typing(self):
        """Adversarial where: the preview stays empty until the first key."""
        log = self.run_steps([{"click": "edit", "reply": RECORD}])
        self.assertIn("<h1>Plan</h1>", log[0]["look"]["preview"])
        self.assertIn("body", log[0]["look"]["preview"])

    def test_typing_redraws_after_a_pause_of_about_150_ms_and_not_before(self):
        """Adversarial where: the preview redraws on the key itself (every key
        costs a full render), never redraws, or waits so long that it lags."""
        log = self.run_steps([{"click": "edit", "reply": RECORD}, {"input": "# Changed"}, {"flush": True}])
        self.assertIn("Plan", log[1]["look"]["preview"])
        self.assertNotIn("Changed", log[1]["look"]["preview"])
        self.assertEqual(len(log[1]["look"]["pending"]), 1)
        self.assertTrue(100 <= log[1]["look"]["pending"][0] <= 250, log[1]["look"]["pending"])
        self.assertIn("<h1>Changed</h1>", log[2]["look"]["preview"])
        self.assertEqual(log[2]["look"]["pending"], [])

    def test_a_burst_of_typing_leaves_one_pending_redraw_that_shows_the_last_text(self):
        """Adversarial where: each key adds a timer, so the preview is redrawn
        once per key, or an earlier timer draws the older text last."""
        steps = [{"click": "edit", "reply": RECORD}] + [{"input": "# T" + "x" * n} for n in range(1, 30)]
        log = self.run_steps(steps + [{"flush": True}])
        self.assertEqual(len(log[-2]["look"]["pending"]), 1)
        self.assertIn("<h1>T" + "x" * 29 + "</h1>", log[-1]["look"]["preview"])

    def test_reopening_after_close_shows_the_kept_unsaved_text(self):
        """Adversarial where: Close then Edit here draws the record as loaded
        and not the text the human kept."""
        log = self.run_steps([
            {"click": "edit", "reply": RECORD},
            {"input": "# Kept\nwords"}, {"flush": True},
            {"click": "close-record"},
            {"input": "# Kept more\nwords"},
            {"click": "edit", "reply": RECORD},
        ])
        self.assertIn("<h1>Kept more</h1>", log[-1]["look"]["preview"])

    def test_typing_and_drawing_post_and_fetch_nothing_and_save_posts_the_text_as_typed(self):
        """Adversarial where: the preview asks the service or the network for
        anything, or Save posts the preview's HTML or a rewritten text."""
        typed = "# Plan\n![pic](http://example.com/a.png) [site](http://example.com) **bold**\n"
        saved = {"status": 200, "body": {"type": "saved", "document": 0, "hash": "h2"}}
        log = self.run_steps([
            {"click": "edit", "reply": RECORD},
            {"input": typed}, {"flush": True},
            {"click": "save-record", "reply": saved},
        ])
        self.assertEqual(log[1]["calls"], [])
        self.assertEqual(log[2]["calls"], [])
        self.assertEqual(log[3]["calls"][0]["body"], {"document": 0, "text": typed, "base": "h1"})


class PreviewRendering(PreviewHarness):
    def test_headings_lists_quotes_code_and_rules_render_as_their_elements(self):
        """Adversarial where: a block kind is left as raw Markdown or merged
        into the paragraph next to it."""
        html = self.draw_preview(
            "# One\n## Two\n###### Six\n\nA paragraph\nsecond line.\n\n- a\n- b\n  - nested\n\n"
            "1. first\n2. second\n\n> quoted\n\n```\ncode block\n```\n\n---\n")
        for part in ("<h1>One</h1>", "<h2>Two</h2>", "<h6>Six</h6>", "<p>A paragraph<br>second line.</p>",
                     "<ul><li>a</li><li>b<ul><li>nested</li></ul></li></ul>", "<ol><li>first</li><li>second</li></ol>",
                     "<blockquote>", "<pre><code>code block</code></pre>", "<hr>"):
            self.assertIn(part, html)

    def test_a_quote_right_after_a_list_item_is_a_quote_and_not_part_of_the_item(self):
        """Adversarial where: the quote marker is swallowed as text of the list
        item above it."""
        html = self.draw_preview("- item\n> quoted words\n")
        self.assertIn("<blockquote>", html)
        self.assertIn("<li>item</li>", html)

    def test_inline_marks_and_links_render_as_their_elements(self):
        """Adversarial where: marks nest wrongly, a snake_case word turns
        italic, or a link loses its address or its text."""
        html = self.draw_preview("**bold** *it* _also_ `code` ~~gone~~ snake_case_word [site](https://example.com/a?b=1&c=2)")
        for part in ("<strong>bold</strong>", "<em>it</em>", "<em>also</em>", "<code>code</code>", "<del>gone</del>",
                     "snake_case_word", 'href="https://example.com/a?b=1&amp;c=2"', ">site</a>"):
            self.assertIn(part, html)

    def test_code_is_shown_as_typed_not_interpreted(self):
        """Adversarial where: marks inside code are rendered, so the code the
        human is writing changes shape in the preview."""
        html = self.draw_preview("`**not bold**` and\n\n```\n# not a heading\n**no**\n```\n")
        self.assertIn("<code>**not bold**</code>", html)
        self.assertIn("# not a heading\n**no**", html)
        self.assertNotIn("<strong>", html)
        self.assertNotIn("<h1>", html)

    def test_a_table_has_a_head_and_body_and_inline_marks_in_cells(self):
        """Adversarial where: the table stays pipes, the head row is a body row,
        or a short row breaks the shape."""
        html = self.draw_preview("| Name | Value |\n| --- | :-: |\n| a | **b** |\n| short |\n")
        self.assertIn("<table>", html)
        self.assertIn("<thead><tr><th>Name</th><th>Value</th></tr></thead>", html)
        self.assertIn("<td>a</td>", html)
        self.assertIn("<td><strong>b</strong></td>", html)
        self.assertEqual(html.count("<tr>"), 3)
        self.assertEqual(html.count("<td>") + html.count("<th>"), 6)

    def test_a_callout_shows_its_type_and_title_and_its_body(self):
        """Adversarial where: the `[!note]` marker is left as text in a plain
        quote, or the body is lost."""
        html = self.draw_preview("> [!warning] Careful\n> the body text\n")
        self.assertIn("callout", html)
        self.assertIn("warning", html)
        self.assertIn("Careful", html)
        self.assertIn("the body text", html)
        self.assertNotIn("[!warning]", html)

    def test_wikilinks_stay_text_and_are_not_links(self):
        """Adversarial where: a wikilink becomes a link to nowhere, or its
        brackets are eaten as Markdown link syntax."""
        html = self.draw_preview("See [[SPEC-001-x]] and [[note|shown]] and [[a#b]].")
        self.assertIn("[[SPEC-001-x]]", html)
        self.assertIn("[[note|shown]]", html)
        self.assertNotIn("<a", html)

    def test_frontmatter_is_a_collapsed_details_with_its_text_escaped(self):
        """Adversarial where: frontmatter renders as a horizontal rule and a
        heading, is open and floods the preview, or its text is raw HTML."""
        html = self.draw_preview("---\ntitle: <b>x</b>\ntags: [a]\n---\n\n# After\n")
        self.assertIn("<details>", html)
        self.assertNotIn("<details open", html)
        self.assertIn("title: &lt;b&gt;x&lt;/b&gt;", html)
        self.assertNotIn("<hr>", html)
        self.assertIn("<h1>After</h1>", html)

    def test_a_lone_rule_line_at_the_top_that_never_closes_is_a_rule_not_frontmatter(self):
        """Adversarial where: an opening --- with no close swallows the whole
        record into a collapsed block."""
        html = self.draw_preview("---\n\n# After\ntext\n")
        self.assertIn("<h1>After</h1>", html)
        self.assertNotIn("<details", html)

    def test_an_empty_text_draws_an_empty_preview(self):
        """Adversarial where: the empty text shows a placeholder tag or leaves
        the older text."""
        html = self.draw_preview("")
        self.assertEqual(html, "")


class PreviewSafety(PreviewHarness):
    NASTY = [
        "<script>alert(1)</script>",
        "<SCRIPT SRC=//evil></SCRIPT>",
        "<img src=x onerror=alert(1)>",
        "<svg onload=alert(1)>",
        "<iframe src=javascript:alert(1)></iframe>",
        "<a href=\"javascript:alert(1)\">x</a>",
        "<!-- comment --><b>bold</b>",
        "</div></section><script>x</script>",
        "<style>body{display:none}</style>",
        "# <script>h</script>\n> <img src=x onerror=1>\n- <b onclick=1>li</b>\n| <i>a</i> |\n| - |\n| <u>c</u> |",
        "`<script>x</script>`\n\n```\n<script>x</script>\n```",
        "[<script>x</script>](http://a.example/<script>)",
        "---\n<script>fm</script>\n---\n",
        "[[<script>wiki</script>]]",
        "> [!<script>x</script>] <img src=x onerror=1>\n> body",
    ]

    def test_html_written_in_the_record_is_escaped_text_never_markup(self):
        """Adversarial where: any tag the human wrote in the record becomes a
        tag of the preview, so script, event handlers, frames and styles run."""
        for nasty in self.NASTY:
            with self.subTest(nasty=nasty[:40]):
                html = self.draw_preview(nasty)
                assert_only_what_the_renderer_writes(self, html)
                for word in ("<script", "<iframe", "<img", "<svg", "<style", "<!--"):
                    self.assertNotIn(word, html.lower())
                for handler in ("onerror=", "onload="):
                    self.assertNotRegex(html, r"<[^>]*\b" + handler)

    def test_the_preview_never_asks_for_anything_from_the_network(self):
        """Adversarial where: an image or link in the record becomes an element
        the page fetches without a click."""
        html = self.draw_preview("![alt](http://evil.example/p.png) ![](https://evil.example/q.png) "
                               "[![x](http://e/i.png)](http://e/)")
        assert_only_what_the_renderer_writes(self, html)
        for word in ("<img", "<link", "<video", "<audio", "<source", "<object", "<embed", "src="):
            self.assertNotIn(word, html.lower())

    def test_only_http_https_mailto_and_anchor_addresses_become_links(self):
        """Adversarial where: a script scheme is disguised with case, a tab or
        newline inside it, a leading space, an entity or a control character."""
        bad = ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "java\tscript:alert(1)", " javascript:alert(1)",
               "java&#115;cript:alert(1)", "javascript&colon;alert(1)", "data:text/html,<script>x</script>",
               "vbscript:msgbox(1)", "\x01javascript:alert(1)", "jav\x00ascript:alert(1)", "file:///c:/x",
               "//evil.example/x", "/relative/path", "ftp://x", "javascript://%0aalert(1)"]
        for address in bad:
            with self.subTest(address=address):
                html = self.draw_preview(f"[click]({address}) tail")
                assert_only_what_the_renderer_writes(self, html)
                self.assertNotIn("<a", html)
                self.assertIn("click", html)
        for address in ("http://example.com/x", "https://example.com/x", "mailto:me@example.com", "#heading"):
            with self.subTest(address=address):
                html = self.draw_preview(f"[ok]({address})")
                assert_only_what_the_renderer_writes(self, html)
                self.assertIn('href="' + address + '"', html)
                self.assertIn("noopener", html)

    def test_a_quote_in_a_link_address_cannot_close_the_href_and_add_an_attribute(self):
        """Adversarial where: an address with a quote writes a new attribute
        such as an event handler on the link."""
        for address in ('http://x" onmouseover="alert(1)', "http://x' onmouseover='alert(1)",
                        'http://x"><script>alert(1)</script>', "http://x\"onclick=\"1"):
            with self.subTest(address=address):
                html = self.draw_preview(f"[a]({address})")
                assert_only_what_the_renderer_writes(self, html)
                self.assertNotRegex(html, r"<a[^>]*\sonmouseover")
                self.assertNotRegex(html, r"<a[^>]*\sonclick")

    def test_the_text_shown_for_a_link_is_escaped_and_a_link_cannot_hold_a_link(self):
        """Adversarial where: the link text carries markup, or nested link
        syntax writes an anchor inside an anchor."""
        html = self.draw_preview("[a <b>x</b> [inner](http://i.example)](http://o.example)")
        assert_only_what_the_renderer_writes(self, html)
        self.assertNotIn("<b>", html)
        self.assertLessEqual(html.count("<a "), 1)

    def test_no_markup_makes_the_renderer_write_a_tag_or_attribute_outside_its_own_set(self):
        """Adversarial where: an unusual mix (unclosed marks, stray brackets,
        broken tables, mixed fences, quote markers inside code) lets a tag or an
        attribute through that no rule of the renderer writes."""
        mixes = [
            "**bold <b>x** _ <i> `` ` ```\n```\n~~~\n```", "[a](b) ](c [d](e", "[[[[[[ ]]]]]] [[x]](http://q.example)",
            "| a | b |\n|---|---|\n| <script> | `|` \\| x |\n| 1 | 2 | 3 | 4 |", "> > > > > > > > > > > > <b>x</b>",
            "- - - - <i>x</i>\n  - <u>y</u>\n\t- z", "1) <em>one</em>\n10. ten", "# \n## <b>\n#######", "***\n___\n- - -",
            "\\<script\\>\\*x\\*", "`a`b`c", "![a](b)![c](d)", "<<script>script>alert(1)<</script>/script>",
            "\u202e<script>\u202d", "&lt;script&gt; &amp;lt; &#60;script&#62;", "line\r\nline\rline\n\n\n\nline",
        ]
        for mix in mixes:
            with self.subTest(mix=mix[:40]):
                assert_only_what_the_renderer_writes(self, self.draw_preview(mix))

    def test_entities_the_human_typed_show_as_typed(self):
        """Adversarial where: the text is decoded twice, so typed entity text
        becomes the character it names."""
        html = self.draw_preview("&lt;script&gt; &amp; <")
        self.assertIn("&amp;lt;script&amp;gt;", html)
        self.assertNotIn("<script", html)
        self.assertIn("&amp;amp;", html)


class PreviewSize(PreviewHarness):
    def test_a_record_of_many_megabytes_is_cut_with_a_note_and_draws_quickly(self):
        """Adversarial where: the page renders every byte of a huge record and
        freezes, or cuts it silently so the human thinks the rest is missing."""
        text = ("# Heading\n\nSome *emphasis* and `code` and [link](http://x.example) text.\n\n- item\n" * 80000)
        self.assertGreater(len(text), 5_000_000)
        started = time.time()
        log = self.run_steps([{"click": "edit", "reply": RECORD}, {"input": text}, {"flush": True}])
        self.assertLess(log[2]["ms"], 5000, log[2]["ms"])
        shown = log[2]["look"]["preview"]
        self.assertLess(len(shown), 3_000_000)
        self.assertIn("first", shown)
        self.assertIn("<h1>Heading</h1>", shown)
        self.assertLess(time.time() - started, 60)

    def test_a_table_of_empty_rows_under_a_wide_head_does_not_multiply_into_millions_of_cells(self):
        """Adversarial where: each two-character row is drawn as one cell per
        head column, so a small record becomes a document of tens of
        megabytes."""
        text = "|" + "a|" * 1500 + "\n|" + "-|" * 1500 + "\n" + "|\n" * 90000
        log = self.run_steps([{"click": "edit", "reply": RECORD}, {"input": text}, {"flush": True}])
        shown = log[2]["look"]["preview"]
        self.assertLess(len(shown), 4_000_000)
        self.assertLess(log[2]["ms"], 4000)
        self.assertIn("more table rows are not shown", shown)

    def test_inputs_built_to_make_a_renderer_slow_finish_quickly(self):
        """Adversarial where: an unclosed mark, bracket or backtick repeated, a
        long line, a deep quote or a deep list takes quadratic or exponential
        time and freezes the page while the human types."""
        cases = {
            "unclosed bold": "**a " * 40000,
            "unclosed italic": "*a " * 60000,
            "unclosed underscore": "_a " * 60000,
            "open brackets": "[" * 150000,
            "open links": "[a](" * 40000,
            "wikilink openers": "[[a " * 40000,
            "backtick runs": " ".join("`" * n for n in range(1, 400)),
            "one very long line": "word " * 100000,
            "deep quote": ">" * 150000,
            "deep list": "".join("  " * n + "- x\n" for n in range(400)),
            "many list items": "- x\n" * 60000,
            "wide table": "|" + "a|" * 50000 + "\n|" + "-|" * 50000 + "\n|" + "b|" * 50000,
            "dashes": "- " * 100000,
            "spaces then text": " " * 150000 + "x",
            "heading hashes": "# " + "#" * 150000 + " x",
            "tildes": "~~a " * 60000,
            "backslashes": "\\" * 150000,
        }
        steps = [{"click": "edit", "reply": RECORD}]
        for text in cases.values():
            steps += [{"input": text}, {"flush": True}]
        log = self.run_steps(steps)
        for n, name in enumerate(cases):
            with self.subTest(name):
                self.assertLess(log[2 + 2 * n]["ms"], 4000, f"{name}: {log[2 + 2 * n]['ms']} ms")
                assert_only_what_the_renderer_writes(self, log[2 + 2 * n]["look"]["preview"])


class PreviewMarkup(EditProject):
    def test_every_tab_holds_a_preview_after_the_text_area_inside_the_editor(self):
        """Adversarial where: the preview sits outside the editor so it shows
        while the editor is closed, comes before the text, has no name for a
        screen reader, or cannot be scrolled with the keyboard."""
        self.start(self.doc, self.plan)
        text = self.bar()[2]
        editors = re.findall(r'<div class="editor" hidden data-document="(\d+)">(.*?)</div></div></section>', text, re.S)
        self.assertEqual(sorted(i for i, _ in editors), ["0", "1"])
        for _, body in editors:
            self.assertIn('class="editor-preview"', body)
            self.assertLess(body.index("<textarea"), body.index('class="editor-preview"'))
            preview = re.search(r'<[^>]*class="editor-preview"[^>]*>', body).group(0)
            self.assertIn("aria-label=", preview)
            self.assertIn('tabindex="0"', preview)

    def test_the_styles_put_the_preview_beside_the_text_on_wide_screens_and_under_it_on_narrow_ones(self):
        """Adversarial where: the two always stack so wide screens waste room,
        or always sit side by side so a narrow screen crushes both."""
        style = web_module().BAR_STYLE
        self.assertIn(".editor-preview", style)
        media = re.search(r"@media\s*\(min-width:\s*(\d+)px\)\s*\{[^@]*\.editor-panes[^@]*\}", style)
        self.assertIsNotNone(media, "a min-width query puts the panes in a row")
        self.assertRegex(style, r"\.editor-panes\s*\{[^}]*flex-direction:\s*column")

    def test_the_preview_adds_no_external_address_to_the_page(self):
        """Adversarial where: the renderer is a library fetched from the network
        or the page loads a font or script from outside."""
        self.start(self.doc)
        text = self.bar()[2]
        self.assertNotRegex(text, r"<script[^>]*\ssrc=")
        self.assertNotRegex(text, r"<link[^>]*\shref=\"https?:")
        self.assertNotIn("import(", web_module().BAR_SCRIPT)
