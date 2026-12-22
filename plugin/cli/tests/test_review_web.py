"""Tests for reviews that open in the browser: the `web` review surface, the
review bar the note service serves for a review, the verdict and open routes
behind its buttons, the `markdown_editor` setting, and the doctor row.

The interface these tests hold the builder to (builds on `reviewserve`, see
`test_review_serve.py`).

    review_surfaces.web          the first entry of `review_surfaces.SURFACES`.
        NAME == "web". `label` is a short name a person reads. The whole surface
        interface of `review_surfaces/__init__.py` holds.
        configuration(document): `({"root": <folder holding the .compass vault>},
            None)` when `document` sits below a `.compass` folder (found from the
            document's own path, never from the environment) and
            `find_browser()` finds a browser, whatever `review_editor` says;
            else `(None, <reason>)`: no browser, or a document outside any
            `.compass` vault. The request's `file` is relative to `root`.
            `test_review_web_first.py` holds the rule in full.
        deliver(context, request_path): starts the service as `compass review
            --serve --detach` does when none answers (serve.json names a service
            that proves it holds the secret), then calls
            `review_surfaces.web.open_browser(url)` exactly once with
            `<service address>/r/<id>/<token>` (the bar route below), the token
            being `reviewserve.token_for(secret, id)`.
        open_browser(url): opens `url` in the default browser. Tests replace it.
        has_focus() is False. `install(vault, shipped_root=None)` installs
        nothing and returns a string. `unconfirmed_fix()` names `compass review
        --serve`. `prepare(vault)` (run by `compass review --editor web`) starts
        the service and returns one line. The surface has no `installable` and no
        `pending_step` answer that makes it selectable: with no `review_editor`
        setting it is never chosen.
        doctor(vault): the row "web review": `("OK", <detail naming the service
        address "http://127.0.0.1:<port>">, None)` while the service answers;
        `("OK", "starts with the first review", None)` when there is no
        serve.json; `("WARN", <detail>, <fix naming `compass review --serve`>)`
        when serve.json names a service that does not answer or does not prove it
        holds the secret.

    Routes added to the service, `<token>` being `token_for(secret, <id>)`. Each
    needs the token, a Host of the service's own address, and for a POST an
    Origin of its own origin (403 otherwise, nothing written). `document` is the
    0-based position of a document in the request's `files`, a JSON integer.
      GET  /r/<id>/<token>          200 text/html, the review bar. One tab per
           listed document, a `.md` record and the `.html` page of the same folder
           and name sharing one tab at the record's position (see
           `test_review_web_pair.py`): an element with `role="tab"` and `data-document="<i>"`
           holding the document's title (a `.md` document's frontmatter `title`,
           a page's `<title>`, else the file's stem). A listed `.html` document's
           tab shows its page route `/r/<id>/<i>/<token>` (from the page route of
           `test_review_serve.py`); a document with no page shows the review's
           title (the request's `title`) as its "You decide" question, and no
           page route. Per document the controls carry `data-document="<i>"` and
           `data-action`: `approve`, `changes` (with a note box) and `open`
           ("Open in your Markdown editor"). The HTML holds no local absolute
           path and none of the listed files' paths as an Open target.
      POST /r/<id>/<token>/verdict  body `{"document": <i>, "verdict":
           "approved"|"changes", "note": <text>}`; `note` is required and not
           blank for `changes`. 200 `{"type": "answered", ...}` after the file is
           written. The document's first answer is written as the review files
           of `reviewlib` say: `<id>.verdict.json` when it covers every listed
           document and nothing was answered before, else `<id>.verdict.<n>.json`
           (`n` the lowest index covered, entries carrying `index`); for a
           one-document review `notes` is the note. Answering a document that
           already has an answer with the SAME verdict as its current one is
           refused 409 and writes nothing; with the OTHER verdict it writes
           `<id>.revision.<i>.<k>.json` (`k` from 1, one past the highest). A
           closed review (the file `<id>.closed`, or closed by `reviewlib.is_closed`
           because its newest answer is over REVISE_SECONDS old) answers 410 and
           writes nothing. A `.md` record listed with the `.html` page of the same
           folder and stem is one unit: an answer for either position answers
           both positions, as one answer entry each, and the unit takes no second
           answer. A `verdict` other than the two words, a `changes` with a blank
           note, and a `document` that is not an integer in range answer 400 or
           404, writing nothing.
      POST /r/<id>/<token>/open     body `{"document": <i>}`. Opens the record of
           that position (for a page position, the `.md` beside it) with the
           launcher `reviewserve.launch_editor(kind, target)` and answers 200
           `{"type": "opened"}`. Any body naming a path, a `document` that is not
           an integer in range, or no `document` answers 400 or 404 and calls no
           launcher. The launcher failing with OSError answers 5xx and the
           service goes on.
    The editor is the `markdown_editor` line of `meta/plugin.yaml` (read like
    `review_editor`: quotes, a trailing comment, CRLF) naming `obsidian`,
    `vscode` or `system`; any other name answers 4xx and calls no launcher. Unset:
    `obsidian` when the project is an Obsidian vault
    (`review_surfaces.obsidian.find_obsidian_vault`), else `vscode` when
    `shutil.which("code")` finds the command, else `system`. The launcher's
    arguments: `("uri", "obsidian://open?...")` naming the record (a `path`
    parameter equal to its absolute path, or `vault` and `file` parameters, the
    `file` being its path relative to the vault root, `.md` optional);
    `("command", [<code command>, ..., <absolute record path>, ...])`;
    `("system", <absolute record path>)`.

Adversarial themes: a button that works with the token of another review, an
answer that lands twice when the button is clicked twice, a second answer that
overwrites the first, a revision after the review closed or expired, a note whose
HTML or quotes are changed on the way into the verdict, a path accepted where a
position is promised, a launcher that runs a path the page chose, a surface that
is picked without being asked for, a default editor chosen by the wrong rule,
and a doctor row that reports a stale service as running.
"""

import http.server
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import review_surfaces  # noqa: E402
from tests.test_review_needs_page import allow_records_alone  # noqa: E402
from tests.test_review_notes import COMPASS, NotesProject  # noqa: E402
from tests.test_review_serve import (  # noqa: E402
    DECK_PAGE,
    free_start_port,
    http_request,
    pid_alive,
    kill_pid,
    token_for,
)

TITLE = "Ship the quokka tier?"
RECORD_TITLE = "Quokka plan"
NOTE = "Fix <b>the</b> intro & \"quote\" <script>alert(1)</script>"
PLUGIN_YAML = "plugin:\n  name: compass\n  version: 0.30.0\n"
BAR_ADDRESS = re.compile(r"^http://127\.0\.0\.1:(\d+)/r/([A-Za-z0-9_-]+)/([0-9a-f]{64})$")
FAKE_CODE = os.path.join(os.sep, "fake-bin", "code")


def web_module():
    return importlib.import_module("review_surfaces.web")


def serve_module():
    return importlib.import_module("reviewserve")


class WebProject(NotesProject):
    """A committed project reviewed in `web`: a plan, a record with its page, a
    second record, and an Obsidian vault the vault list knows."""

    def setUp(self):
        super().setUp()
        allow_records_alone(self)
        self.doc.write_text(f"---\ntitle: {RECORD_TITLE}\n---\n\n# X\nspec-one-body\n", encoding="utf-8")
        self.page = self.vault / "specs" / "SPEC-001-x.html"
        self.page.write_bytes(DECK_PAGE.read_bytes())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "record and page")
        self.setting("review_editor: web\n")
        self.browser = []
        self.launched = []
        self.serve_json = reviewlib.review_dir(self.vault) / "serve.json"
        self.addCleanup(self.stop_command_line_service)
        self.service = None

    # -- settings and stand-ins -------------------------------------------

    def setting(self, text, crlf=False):
        path = self.vault / "meta" / "plugin.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        body = PLUGIN_YAML + text
        path.write_bytes((body.replace("\n", "\r\n") if crlf else body).encode("utf-8"))

    def stand_ins(self):
        """Replace the browser lookup, the browser opener and the editor
        launcher with recorders; the lookup finds a browser."""
        for target, name, record in (
            (web_module(), "find_browser", lambda: object()),
            (web_module(), "open_browser", self.browser.append),
            (serve_module(), "launch_editor", lambda kind, target: self.launched.append((kind, target))),
        ):
            patcher = mock.patch.object(target, name, record, create=name == "find_browser")
            patcher.start()
            self.addCleanup(patcher.stop)

    shared_review_service = None

    @pytest.fixture(autouse=True)
    def _use_shared_review_service(self, shared_review_service):
        self.shared_review_service = shared_review_service

    def serve(self, own=False):
        """A service in this process, the stand-ins in place: the run's shared
        one answering for this project, or, for a test of starting or stopping
        the service (`own`), a new one on a free port."""
        self.stand_ins()
        if self.shared_review_service is not None and not own:
            service = self.shared_review_service.attach(self.vault)
            self.addCleanup(self.shared_review_service.release)
        else:
            service = serve_module().Service(self.vault, port=free_start_port(1))
            service.start()
            self.addCleanup(service.stop)
        self.service = service
        return service

    def secret(self):
        return json.loads(self.serve_json.read_text(encoding="utf-8"))["secret"]

    def answer_questions(self, request):
        """Answer every question of the pages `request` lists, so a test of
        approval meets no open question."""
        path = reviewlib.review_dir(self.vault) / f"{request['id']}.request.json"
        located = reviewlib.locate(self.vault, request)
        for index, (rel, page) in enumerate(located[1]):
            if rel.lower().endswith(".html"):
                for answer_id, about in reviewlib.page_answers(page.read_text(encoding="utf-8")):
                    reviewlib.save_answer(path, index, answer_id, "yes", "", about)

    def start(self, *docs, title=TITLE):
        """A web review of `docs` (a service runs first); the request."""
        if self.service is None:
            self.serve()
        request = self.send(*map(str, docs), "--title", title)
        self.rid = request["id"]
        self.assertEqual(request["surface"], "web")
        return request

    # -- routes -----------------------------------------------------------

    def token(self, rid=None):
        return token_for(self.secret(), rid or self.rid)

    def bar(self, rid=None, token=None, **kw):
        rid = rid or self.rid
        status, headers, body = http_request(self.service.port, "GET",
                                             f"/r/{rid}/{self.token(rid) if token is None else token}", **kw)
        return status, headers, self.with_shared_files(body.decode("utf-8", "replace"))

    def with_shared_files(self, page):
        """`page` with the service's own script and style files written into it,
        so an assertion reads everything the browser loads for the bar."""
        def inline(found):
            held = http_request(self.service.port, "GET", found.group(1) or found.group(2))[2].decode("utf-8")
            return f"<style>{held}</style>" if found.group(1) else f"<script>{held}</script>"

        return re.sub(r'<link rel="stylesheet" href="(/static/[^"]+)">|<script src="(/static/[^"]+)"></script>',
                      inline, page)

    def route(self, tail, body, rid=None, token=None, **kw):
        rid = rid or self.rid
        path = f"/r/{rid}/{self.token(rid) if token is None else token}/{tail}"
        status, headers, raw = http_request(self.service.port, "POST", path, body=body, **kw)
        try:
            answer = json.loads(raw)
        except ValueError:
            answer = None
        return status, answer

    def verdict(self, document, word, note=None, **kw):
        body = {"document": document, "verdict": word}
        if note is not None:
            body["note"] = note
        return self.route("verdict", body, **kw)[0]

    def open_document(self, body, **kw):
        return self.route("open", body, **kw)[0]

    # -- files ------------------------------------------------------------

    def review_files(self, rid=None):
        rid = rid or self.rid
        return sorted(p.name for p in reviewlib.review_dir(self.vault).iterdir()
                      if p.name.startswith(rid + ".") and p.suffix == ".json" and ".request." not in p.name
                      and ".notes." not in p.name and ".send." not in p.name)

    def snapshot(self):
        directory = reviewlib.review_dir(self.vault)
        return {p.name: p.read_bytes() for p in sorted(directory.iterdir())
                if p.is_file() and not p.name.startswith("serve.")}

    def read(self, name, rid=None):
        return json.loads((reviewlib.review_dir(self.vault) / f"{rid or self.rid}.{name}").read_text(encoding="utf-8"))

    # -- the command line service -----------------------------------------

    def command(self, *args, timeout=60):
        return subprocess.run([sys.executable, str(COMPASS), "review", *args], cwd=self.tmp, capture_output=True,
                              text=True, encoding="utf-8", timeout=timeout)

    def stop_command_line_service(self):
        if not self.serve_json.exists():
            return
        try:
            pid = json.loads(self.serve_json.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError):
            return
        if isinstance(pid, int) and pid != os.getpid() and pid_alive(pid):
            try:
                self.command("--serve", "--stop", timeout=20)
            except subprocess.TimeoutExpired:
                pass
            time.sleep(0.3)
            kill_pid(pid)


class SurfaceContract(WebProject):
    def test_web_is_the_first_registered_surface_with_the_whole_interface(self):
        """Adversarial where: the surface is registered after the editors (so a
        review of a vault document never reaches the browser first), is not
        reachable by its name, steals focus, or lacks part of the interface."""
        web = web_module()
        self.assertIs(review_surfaces.SURFACES[0], web)
        self.assertIs(review_surfaces.named("web"), web)
        self.assertEqual(web.NAME, "web")
        for attr in ("label", "configuration", "deliver", "has_focus", "resolve", "install", "doctor",
                     "unconfirmed_fix", "prepare"):
            self.assertTrue(hasattr(web, attr), attr)
        self.assertIs(web.has_focus(), False)
        self.assertIn("compass review --serve", web.unconfirmed_fix())
        self.assertIsInstance(web.install(self.vault), str)

    def test_a_document_outside_any_vault_is_not_given_to_the_browser(self):
        """Adversarial where: a document outside any vault is given to the
        browser because a project elsewhere names web and a browser exists."""
        self.stand_ins()
        self.setting("review_editor: web\n")
        outside = self.base / "elsewhere" / "n.md"
        outside.parent.mkdir()
        outside.write_text("# n\n", encoding="utf-8")
        context, reason = web_module().configuration(outside)
        self.assertIsNone(context)
        self.assertTrue(reason)
        surface, context, reason = reviewlib.choose(outside)
        self.assertIsNone(surface)
        self.assertTrue(reason)

    def test_with_no_setting_a_vault_whose_addon_is_not_installed_still_selects_obsidian(self):
        """Adversarial where: with no browser found, the browser surface is
        chosen ahead of an editor the project could still install into, or is
        chosen when no editor can be had at all."""
        self.setting("")
        self.configure(plugin="absent")
        self.assertEqual(reviewlib.selected_surface(self.vault).NAME, "obsidian")
        surface, _, _ = reviewlib.choose(self.doc)
        self.assertEqual(surface.NAME, "obsidian")
        shutil.rmtree(self.vault / ".obsidian")
        chosen = reviewlib.selected_surface(self.vault)
        self.assertNotEqual(getattr(chosen, "NAME", None), "web")
        surface, _, _ = reviewlib.choose(self.doc)
        self.assertNotEqual(getattr(surface, "NAME", None), "web")


class Opening(WebProject):
    def test_a_review_opens_one_address_with_a_valid_token(self):
        """Adversarial where: the browser opens twice, opens the service's root
        with no token, a page route instead of the bar, a token not made from
        the secret and the review's id, or an address the service refuses."""
        self.start(self.doc, self.page)
        self.assertEqual(len(self.browser), 1, self.browser)
        found = BAR_ADDRESS.match(self.browser[0])
        self.assertIsNotNone(found, self.browser[0])
        port, rid, token = int(found.group(1)), found.group(2), found.group(3)
        self.assertEqual((port, rid, token), (self.service.port, self.rid, token_for(self.secret(), self.rid)))
        status, headers, text = self.bar()
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("text/html"), headers)

    def test_a_review_starts_the_service_when_none_answers(self):
        """Adversarial where: delivery opens the browser on an address nothing
        listens on because it never started the service."""
        self.stand_ins()
        self.assertFalse(self.serve_json.exists())
        request = self.send(str(self.plan), "--title", TITLE)
        self.assertEqual(len(self.browser), 1)
        info = serve_module().read_info(self.vault)
        self.assertIsNotNone(info, "no serve.json after the review")
        self.assertTrue(serve_module().probe_service(info), "the service does not answer")
        self.assertEqual(self.browser[0], f"http://127.0.0.1:{info['port']}/r/{request['id']}/"
                         f"{token_for(info['secret'], request['id'])}")

    def test_editor_web_writes_the_setting_and_starts_the_service(self):
        """Adversarial where: the setting is written but nothing starts (the
        first review then opens a dead address), a second run starts a second
        service, or the setting replaces the lines around it."""
        self.stand_ins()
        (self.vault / "meta" / "plugin.yaml").write_text(PLUGIN_YAML + "review_editor: obsidian\n", encoding="utf-8")
        code, out, err = self.review("--editor", "web")
        self.assertEqual(code, 0, (out, err))
        text = (self.vault / "meta" / "plugin.yaml").read_text(encoding="utf-8")
        self.assertEqual(text, PLUGIN_YAML + "review_editor: web\n")
        info = serve_module().read_info(self.vault)
        self.assertIsNotNone(info)
        self.assertTrue(serve_module().probe_service(info))
        code, _, _ = self.review("--editor", "web")
        self.assertEqual(code, 0)
        self.assertEqual(serve_module().read_info(self.vault)["pid"], info["pid"])


class Bar(WebProject):
    def test_the_bar_has_a_tab_and_controls_for_every_record_and_page_unit_and_no_local_path(self):
        """A record and the page beside it share one tab, so the plan, the record
        and its page show as two tabs. Adversarial where: a tab is missing for a
        document of the review, a record with no page is given a page route, a
        control does not say which document it answers, the title or the "You
        decide" question is left out of a document without a page, or the page
        carries a local path."""
        self.start(self.plan, self.doc, self.page)
        status, headers, text = self.bar()
        self.assertEqual(status, 200)
        for header in ("cache-control", "referrer-policy"):
            self.assertIn(header, headers)
        self.assertNotIn("access-control-allow-origin", headers)
        tabs = re.findall(r'<[^>]*role="tab"[^>]*>', text)
        self.assertEqual(sorted(re.search(r'data-document="(\d+)"', t).group(1) for t in tabs), ["0", "1"])
        token = self.token()
        self.assertIn(f"/r/{self.rid}/2/{token}", text)
        for plain in (0, 1):
            self.assertNotIn(f"/r/{self.rid}/{plain}/", text)
        for action in ("approve", "changes", "open"):
            controls = re.findall(rf'<[^>]*data-action="{action}"[^>]*>', text)
            self.assertEqual(sorted(re.search(r'data-document="(\d+)"', c).group(1) for c in controls),
                             ["0", "1"], action)
        self.assertIn(RECORD_TITLE, text)
        self.assertIn("PLAN-001-z", text)
        self.assertIn("You decide", text)
        self.assertIn(TITLE, text)
        for local in (str(self.tmp), self.tmp.as_posix(), str(self.base), self.base.as_posix()):
            self.assertNotIn(local, text)


class Verdicts(WebProject):
    def test_approve_on_a_one_document_review_writes_the_whole_verdict_and_the_wait_prints_approved(self):
        """Adversarial where: the answer lands in a partial file for a
        one-document review, is not a valid verdict for `reviewlib`, or the
        waiter never sees it."""
        request = self.start(self.plan)
        self.assertEqual(self.verdict(0, "approved"), 200)
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])
        body = self.read("verdict.json")
        self.assertEqual((body["id"], body["verdict"]), (self.rid, "approved"))
        self.assertTrue(reviewlib.valid_verdict(body, request))
        code, out, _ = self.wait_for(self.rid)
        self.assertEqual(code, 0, out)
        self.assertIn('"verdict": "approved"', out)

    def test_needs_changes_carries_the_note_whole_and_a_blank_note_is_refused(self):
        """Adversarial where: the note is HTML-escaped, truncated or trimmed into
        the verdict, a blank note is accepted as feedback, or an unknown verdict
        word is written."""
        self.start(self.plan)
        before = self.snapshot()
        for name, (document, word, note) in {
            "no note": (0, "changes", None),
            "blank note": (0, "changes", "  \n\t"),
            "unknown word": (0, "maybe", "x"),
            "empty word": (0, "", "x"),
        }.items():
            with self.subTest(name):
                self.assertIn(self.verdict(document, word, note), (400, 422))
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.verdict(0, "changes", NOTE), 200)
        self.assertEqual(self.read("verdict.json")["notes"], NOTE)
        code, out, _ = self.wait_for(self.rid)
        self.assertIn(f'"notes": {json.dumps(NOTE)}', out)
        self.assertIn('"verdict": "changes"', out)

    def test_answering_one_of_two_documents_leaves_the_other_open_and_takes_no_second_answer(self):
        """Adversarial where: one document's answer closes the whole review,
        names the wrong file index, is written again by a second click, or the
        waiter does not name the document still open."""
        request = self.start(self.plan, self.spec2)
        self.assertEqual(self.verdict(1, "changes", "rework"), 200)
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.1.json"])
        body = self.read("verdict.1.json")
        self.assertEqual([(e["index"], e["verdict"]) for e in body["files"]], [(1, "changes")])
        code, out, _ = self.wait_for(self.rid)
        self.assertEqual(code, 0, out)
        self.assertIn(f"still open {self.rid}: {self.rel(self.plan)}", out)
        before = self.snapshot()
        self.assertEqual(self.verdict(1, "changes", "again"), 409)
        self.assertEqual(self.verdict(1, "changes", "rework"), 409)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.verdict(0, "approved"), 200)
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.0.json", f"{self.rid}.verdict.1.json"])
        self.assertTrue(reviewlib.is_answered(reviewlib.review_dir(self.vault) / f"{self.rid}.request.json", request))

    def test_a_changed_answer_is_a_revision_the_wait_reports_and_a_closed_review_takes_none(self):
        """Adversarial where: a changed answer overwrites the first, is numbered
        wrongly, repeats the current verdict as a revision, or is written after
        the review was closed or after the 24 hours a revisable review stays
        open."""
        self.start(self.plan)
        self.assertEqual(self.verdict(0, "approved"), 200)
        self.assertEqual(self.wait_for(self.rid)[0], 0)
        self.assertEqual(self.verdict(0, "changes", "no, rework"), 200)
        self.assertEqual(self.review_files(), [f"{self.rid}.revision.0.1.json", f"{self.rid}.verdict.json"])
        revision = self.read("revision.0.1.json")
        self.assertEqual((revision["revision"], revision["files"][0]["index"], revision["verdict"]),
                         (1, 0, "changes"))
        self.assertEqual(self.read("verdict.json")["verdict"], "approved")
        code, out, _ = self.wait_for(self.rid)
        self.assertIn(f"revised {self.rel(self.plan)}: approved -> changes", out)
        before = self.snapshot()
        self.assertEqual(self.verdict(0, "changes", "no, rework"), 409)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.verdict(0, "approved", "back to approved"), 200)
        self.assertIn(f"{self.rid}.revision.0.2.json", self.review_files())
        code, out, _ = self.review("--close", self.rid)
        self.assertEqual(code, 0, out)
        before = self.snapshot()
        self.assertEqual(self.verdict(0, "changes", "late"), 410)
        self.assertEqual(self.snapshot(), before)

    def test_a_review_past_its_revision_window_takes_no_revision(self):
        """Adversarial where: the service checks only for the closed marker, so a
        revisable review whose newest answer is over a day old still takes a
        revision `reviewlib.is_closed` says is not written."""
        self.start(self.plan)
        self.assertEqual(self.verdict(0, "approved"), 200)
        path = reviewlib.review_dir(self.vault) / f"{self.rid}.verdict.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["at"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        path.write_text(json.dumps(body), encoding="utf-8")
        reviewlib.marker_of(path).write_bytes(b"")
        before = self.snapshot()
        self.assertEqual(self.verdict(0, "changes", "too late"), 410)
        self.assertEqual(self.snapshot(), before)

    def test_a_record_with_its_page_takes_one_verdict_for_both(self):
        """Adversarial where: answering the record leaves its page open (or the
        reverse), the page answer is written for one position only, or the second
        position takes a second answer."""
        self.answer_questions(self.start(self.doc, self.page))
        self.assertEqual(self.verdict(1, "approved"), 200)
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])
        body = self.read("verdict.json")
        self.assertEqual([(e["file"], e["verdict"]) for e in body["files"]],
                         [(self.rel(self.doc), "approved"), (self.rel(self.page), "approved")])
        code, out, _ = self.wait_for(self.rid)
        self.assertIn(f"file {self.rel(self.doc)} approved", out)
        self.assertIn(f"file {self.rel(self.page)} approved", out)
        before = self.snapshot()
        self.assertEqual(self.verdict(0, "approved"), 409)
        self.assertEqual(self.verdict(1, "approved"), 409)
        self.assertEqual(self.snapshot(), before)

    def test_a_pair_inside_a_larger_review_answers_its_two_positions_and_no_other(self):
        """Adversarial where: the pair's answer covers the plan too, leaves the
        page's position out, or names the lowest index wrongly in the file."""
        self.start(self.plan, self.doc, self.page)
        self.assertEqual(self.verdict(1, "changes", "rework both"), 200)
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.1.json"])
        body = self.read("verdict.1.json")
        self.assertEqual(sorted((e["index"], e["verdict"]) for e in body["files"]),
                         [(1, "changes"), (2, "changes")])
        code, out, _ = self.wait_for(self.rid)
        self.assertIn(f"still open {self.rid}: {self.rel(self.plan)}", out)

    def test_two_clicks_at_once_write_one_answer(self):
        """Adversarial where: a double click on Approve races two writers past
        the already-answered check, so two answers (or an answer and a revision)
        are written for one document."""
        self.start(self.plan)
        gate = threading.Barrier(8)
        statuses = []

        def click():
            gate.wait()
            statuses.append(self.verdict(0, "approved"))

        threads = [threading.Thread(target=click) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(sorted(statuses), [200] + [409] * 7)
        self.assertEqual(self.review_files(), [f"{self.rid}.verdict.json"])

    def test_a_verdict_names_a_position_in_range_or_is_refused(self):
        """Adversarial where: a path, a string, a boolean (an integer to
        Python), a negative or a past-the-end position is taken as a document,
        or an answer for a review nobody holds is written."""
        self.start(self.plan, self.spec2)
        before = self.snapshot()
        for name, document in {"a path": self.rel(self.plan), "a numeral string": "0", "true": True,
                               "negative": -1, "past the end": 2, "a float": 0.0, "null": None}.items():
            with self.subTest(name):
                status, _ = self.route("verdict", {"document": document, "verdict": "approved"})
                self.assertIn(status, (400, 404))
        self.assertIn(self.route("verdict", {"verdict": "approved"})[0], (400, 404))
        status, _ = self.route("verdict", {"document": 0, "verdict": "approved"}, rid="nope", token=token_for(self.secret(), "nope"))
        self.assertEqual(status, 404)
        self.assertEqual(self.snapshot(), before)


class Refusals(WebProject):
    def test_every_new_route_refuses_the_wrong_token_host_and_origin_and_writes_nothing(self):
        """Adversarial where: a button route forgets the token check, takes the
        token of another review, answers a foreign Host or Origin, or takes a
        POST with no Origin, so any page on the machine can approve a review or
        start an editor."""
        self.start(self.plan)
        before = self.snapshot()
        other = token_for(self.secret(), self.rid + "-other")
        verdict = {"document": 0, "verdict": "approved"}
        opening = {"document": 0}
        cases = {
            "bar, wrong token": ("GET", "", None, {}, {"token": "0" * 64}),
            "bar, another review's token": ("GET", "", None, {}, {"token": other}),
            "bar, foreign host": ("GET", "", None, {"host": "evil.example"}, {}),
            "verdict, wrong token": ("POST", "verdict", verdict, {}, {"token": "0" * 64}),
            "verdict, another review's token": ("POST", "verdict", verdict, {}, {"token": other}),
            "verdict, foreign origin": ("POST", "verdict", verdict, {"origin": "http://evil.example"}, {}),
            "verdict, no origin": ("POST", "verdict", verdict, {"origin": None}, {}),
            "verdict, foreign host": ("POST", "verdict", verdict, {"host": "evil.example"}, {}),
            "open, wrong token": ("POST", "open", opening, {}, {"token": "0" * 64}),
            "open, another review's token": ("POST", "open", opening, {}, {"token": other}),
            "open, foreign origin": ("POST", "open", opening, {"origin": "http://evil.example"}, {}),
            "open, no origin": ("POST", "open", opening, {"origin": None}, {}),
        }
        for name, (method, tail, body, headers, options) in cases.items():
            with self.subTest(name):
                token = options.get("token", self.token())
                path = f"/r/{self.rid}/{token}" + (f"/{tail}" if tail else "")
                status, answer_headers, _ = http_request(self.service.port, method, path, body=body, **headers)
                self.assertEqual(status, 403)
                self.assertNotIn("access-control-allow-origin", answer_headers)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.launched, [])


class OpeningTheRecord(WebProject):
    def use_code(self, available):
        """Make `shutil.which("code")` find a command, or hide it."""
        real = shutil.which

        def which(cmd, *args, **kwargs):
            if Path(str(cmd)).stem.lower() == "code":
                return FAKE_CODE if available else None
            return real(cmd, *args, **kwargs)

        patcher = mock.patch.object(shutil, "which", which)
        patcher.start()
        self.addCleanup(patcher.stop)

    def obsidian_vault(self, present):
        if present:
            self.configure()
        else:
            shutil.rmtree(self.vault / ".obsidian", ignore_errors=True)

    def check_obsidian(self, target, record):
        found = urllib.parse.urlsplit(target)
        self.assertEqual((found.scheme, found.netloc), ("obsidian", "open"), target)
        query = dict(urllib.parse.parse_qsl(found.query))
        if "path" in query:
            self.assertEqual(Path(query["path"]).resolve(), record.resolve())
        else:
            wanted = record.relative_to(self.vault).as_posix()
            self.assertIn("vault", query)
            self.assertEqual(re.sub(r"\.md$", "", query["file"]), re.sub(r"\.md$", "", wanted))

    def check_launch(self, kind, record):
        (got_kind, target), = self.launched
        self.assertEqual(got_kind, kind)
        if kind == "uri":
            self.check_obsidian(target, record)
        elif kind == "command":
            self.assertEqual(Path(str(target[0])).stem.lower(), "code")
            self.assertIn(str(record), [str(part) for part in target[1:]])
        else:
            self.assertEqual(Path(target).resolve(), record.resolve())

    def test_open_with_a_position_launches_the_record_in_the_editor_the_rules_pick(self):
        """Adversarial where: the default editor is chosen by the wrong rule
        (VS Code over an Obsidian vault, the system app when `code` exists), the
        setting is read by a rule that misses a legal spelling, a setting does
        not beat the default, or the launcher gets another document than the one
        at the position."""
        self.start(self.doc, self.page)
        rows = {
            "an Obsidian vault with no setting": (True, True, "", False, "uri"),
            "a vault with no Obsidian and the code command": (False, True, "", False, "command"),
            "a vault with no Obsidian and no code command": (False, False, "", False, "system"),
            "obsidian by setting": (True, True, "markdown_editor: obsidian\n", False, "uri"),
            "vscode by setting over an Obsidian vault": (True, True, "markdown_editor: vscode\n", False, "command"),
            "system by setting over an Obsidian vault": (True, True, "markdown_editor: system\n", False, "system"),
            "quoted value with a comment": (True, True, 'markdown_editor: "vscode"   # editor\n', False, "command"),
            "CRLF line ends": (True, True, "markdown_editor: system\n", True, "system"),
            "the setting before another line": (True, True, "markdown_editor: system\nreview_editor: web\n", False,
                                                "system"),
        }
        for name, (obsidian, code, text, crlf, kind) in rows.items():
            with self.subTest(name):
                self.launched.clear()
                self.obsidian_vault(obsidian)
                self.use_code(code)
                self.setting(text if "review_editor" in text else text + "review_editor: web\n", crlf=crlf)
                self.assertEqual(self.open_document({"document": 0}), 200)
                self.check_launch(kind, self.doc)
        with self.subTest("the page's position opens the record beside it"):
            self.launched.clear()
            self.obsidian_vault(False)
            self.use_code(False)
            self.setting("review_editor: web\n")
            self.assertEqual(self.open_document({"document": 1}), 200)
            self.check_launch("system", self.doc)

    def test_open_refuses_a_path_an_unknown_editor_and_a_failing_launcher_without_stopping(self):
        """Adversarial where: the page can choose which file the editor runs (a
        path in the body), a position out of range is run, an editor name the
        service does not know is launched anyway, or a launcher that raises ends
        the service's thread of the request and the next one fails."""
        self.start(self.doc, self.page)
        for name, body in {
            "a path": {"path": str(self.doc)},
            "an absolute path as the document": {"document": str(self.doc)},
            "a relative path as the document": {"document": self.rel(self.doc)},
            "a numeral string": {"document": "0"},
            "true": {"document": True},
            "negative": {"document": -1},
            "past the end": {"document": 2},
            "no document": {},
        }.items():
            with self.subTest(name):
                self.assertIn(self.open_document(body), (400, 404))
        self.setting("markdown_editor: emacs\nreview_editor: web\n")
        self.assertIn(self.open_document({"document": 0}), (400, 404, 409, 422))
        self.assertEqual(self.launched, [])
        self.setting("review_editor: web\n")
        with mock.patch.object(serve_module(), "launch_editor", side_effect=OSError("no editor")):
            self.assertGreaterEqual(self.open_document({"document": 0}), 500)
        self.assertEqual(self.bar()[0], 200)


class DoctorRow(WebProject):
    def test_the_web_review_row_reports_the_service_as_it_is(self):
        """Adversarial where: a stale serve.json or a program that holds the
        port without the secret is reported as a running service, a project with
        no service is warned about, or the row is not among the review rows in
        surface order."""
        web = web_module()
        doctor = importlib.import_module("commands.doctor")
        names = [c.name for c in doctor._review_surface_checks(self.vault)]
        self.assertEqual(names, ["obsidian review", "vscode review", "cursor review", "web review",
                                 "obsidian fountain"])
        status, detail, fix = web.doctor(self.vault)
        self.assertEqual((status, fix), ("OK", None))
        self.assertIn("starts with the first review", detail)
        stale = {"port": free_start_port(1), "pid": 2 ** 22 + 11, "secret": "s" * 40}
        self.serve_json.parent.mkdir(parents=True, exist_ok=True)
        self.serve_json.write_text(json.dumps(stale), encoding="utf-8")
        status, detail, fix = web.doctor(self.vault)
        self.assertEqual(status, "WARN")
        self.assertIn("compass review --serve", fix)

        class Impostor(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                data = json.dumps({"service": "compass-review", "proof": "0" * 64}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        impostor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Impostor)
        threading.Thread(target=impostor.serve_forever, daemon=True).start()
        self.addCleanup(impostor.server_close)
        self.addCleanup(impostor.shutdown)
        self.serve_json.write_text(json.dumps({**stale, "port": impostor.server_address[1]}), encoding="utf-8")
        status, detail, fix = web.doctor(self.vault)
        self.assertEqual(status, "WARN")
        self.assertIn("compass review --serve", fix)
        self.serve_json.unlink()
        service = self.serve()
        status, detail, fix = web.doctor(self.vault)
        self.assertEqual((status, fix), ("OK", None))
        self.assertIn(service.address, detail)
