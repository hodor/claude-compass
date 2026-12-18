"""Post-build tests for reviews that open in the browser: the parts only the
implementation reveals (the `file_root` context key, `answer_document`'s file
shapes against the Obsidian add-on's, its lock, the editor launcher's real
command line, the bar's escaping, the project a started service serves, and the
doctor row's output).

Adversarial themes: a request `file` that changes for an editor that never asked
for it, an answer file the Obsidian add-on would never write so the waiter prints
different lines, a lock timeout reported as "already answered", a path with a
space, an ampersand or non-ASCII letters broken into two arguments, a title that
reaches the page as markup, a service started for the wrong project, and a
secret in a doctor row.
"""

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
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import review_surfaces  # noqa: E402
from tests.test_review_serve import (  # noqa: E402
    free_start_port,
    http_request,
    kill_pid,
    token_for,
)
from tests.test_review_web import (  # noqa: E402
    NOTE,
    TITLE,
    WebProject,
    serve_module,
    web_module,
)

HERE = Path(__file__).resolve().parent
ODD_NAME = "SPEC-9 ünï & #1 100% ^ !.md"


def normalised(out, rid):
    """A waiter's output with the review id, the timestamps and the printed
    verdict JSON taken out: the lines a person or an agent reads around it."""
    lines, inside = [], False
    for line in out.replace(rid, "<id>").splitlines():
        if line == "{":
            inside = True
        if not inside and not line.startswith("requested "):
            lines.append(line)
        if line == "}":
            inside = False
    return "\n".join(lines)


class FileRoot(WebProject):
    def test_other_editors_keep_a_request_file_relative_to_their_root(self):
        """Adversarial where: the new `file_root` key leaks into the request
        of an editor whose context never gives one, so a vscode or cursor
        review names `specs/...` and resolves outside the project, or the
        Obsidian request changes; the web request names the vault-relative file
        and resolves to the document through `reviewlib.locate`."""
        rows = {}
        for name in ("vscode", "cursor"):
            surface = review_surfaces.named(name)
            with self.subTest(name):
                self.setting(f"review_editor: {name}\n")
                with mock.patch.object(reviewlib, "choose", lambda doc, s=surface: (s, {"root": self.tmp}, None)), \
                        mock.patch.object(surface, "deliver", lambda *a, **k: None):
                    request = self.send(str(self.doc))
                self.assertEqual(request["file"], ".compass/specs/SPEC-001-x.md")
                located = reviewlib.locate(self.vault, request)
                self.assertEqual(located[1][0][1], self.doc.resolve())
                rows[name] = request["file"]
        with self.subTest("obsidian"):
            self.setting("review_editor: obsidian\n")
            request = self.send(str(self.doc))
            self.assertEqual((request["surface"], request["file"]), ("obsidian", "specs/SPEC-001-x.md"))
        with self.subTest("web"):
            self.setting("review_editor: web\n")
            request = self.start(self.doc)
            self.assertEqual(request["file"], "specs/SPEC-001-x.md")
            located = reviewlib.locate(self.vault, request)
            self.assertEqual(located[1][0][1], self.doc.resolve())
            self.assertEqual(located[2], self.vault.resolve())

    def test_a_project_root_document_is_never_resolved_to_another_file_by_web(self):
        """Adversarial where: a document in the project root (outside
        `.compass`) is accepted by the browser with a `file` that resolves to
        another path, or a review that lists it fails halfway instead of being
        refused with a reason."""
        readme = self.tmp / "README.md"
        readme.write_text("# readme\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "readme")
        surface, context, reason = reviewlib.choose(readme)
        if surface is not None and surface.NAME == "web":
            self.stand_ins()
            self.serve()
            request = self.send(str(readme), "--title", TITLE)
            self.assertEqual(reviewlib.locate(self.vault, request)[1][0][1], readme.resolve())
        else:
            self.assertTrue(reason, "a refusal names its reason")
        code, out, _ = self.review(str(self.doc), str(readme), "--no-wait")
        if code != 0:
            self.assertIn("not configured", out)


class AnswerShapes(WebProject):
    def capture(self, docs, web_steps, obsidian_steps):
        """`(lines, answers)` after the answer the bar writes and after the
        answer the Obsidian add-on writes, each in a review of its own over
        `docs`: the lines `compass review --wait` prints around the verdict,
        and the answer files by name."""
        outputs = []
        for writer in (web_steps, obsidian_steps):
            self.start(*docs)
            rid = self.rid
            writer(rid)
            code, out, _ = self.wait_for(rid)
            self.assertEqual(code, 0, out)
            answers = {p.name.replace(rid, "<id>"): self.read(p.name[len(rid) + 1:], rid)
                       for p in reviewlib.review_dir(self.vault).glob(f"{rid}.*")
                       if re.search(r"\.(verdict|revision)[.0-9]*json$", p.name)}
            outputs.append((normalised(out, rid), answers))
            self.review("--close", rid)
        return outputs

    def put(self, rid, name, body):
        body = {"id": rid, **body, "at": "2026-01-01T00:00:00+00:00"}
        (reviewlib.review_dir(self.vault) / f"{rid}.{name}").write_text(json.dumps(body, indent=2), encoding="utf-8")

    def test_the_wait_prints_the_same_for_a_bar_answer_as_for_an_obsidian_answer(self):
        """Adversarial where: the verdict, partial verdict or revision the bar
        writes differs in keys, note layout or file entries from the one the
        add-on writes, so `compass review --wait` prints other lines for the
        same click."""
        plan, spec2 = self.rel(self.plan), self.rel(self.spec2)

        def entry(file, index, verdict, note=None):
            body = {"file": file, "read": True, "verdict": verdict, "index": index}
            if note:
                body["note"] = note
            return body

        rows = {
            "one document approved": (
                [self.plan],
                lambda rid: self.assertEqual(self.verdict(0, "approved"), 200),
                lambda rid: self.put(rid, "verdict.json", {
                    "file": plan, "verdict": "approved", "notes": "", "comments": [], "edited": []}),
            ),
            "one document needs changes": (
                [self.plan],
                lambda rid: self.assertEqual(self.verdict(0, "changes", NOTE), 200),
                lambda rid: self.put(rid, "verdict.json", {
                    "file": plan, "verdict": "changes", "notes": NOTE, "comments": [], "edited": []}),
            ),
            "the second of two documents needs changes": (
                [self.plan, self.spec2],
                lambda rid: self.assertEqual(self.verdict(1, "changes", "tighten it"), 200),
                lambda rid: self.put(rid, "verdict.1.json", {
                    "file": spec2, "verdict": "changes", "notes": "SPEC-002-y.md: tighten it", "comments": [],
                    "edited": [], "files": [entry(spec2, 1, "changes", "tighten it")]}),
            ),
            "approved, then changed to needs changes": (
                [self.plan],
                lambda rid: (self.assertEqual(self.verdict(0, "approved"), 200),
                             self.assertEqual(self.verdict(0, "changes", "no, rework"), 200)),
                lambda rid: (self.put(rid, "verdict.json", {
                    "file": plan, "verdict": "approved", "notes": "", "comments": [], "edited": []}),
                    self.put(rid, "revision.0.1.json", {
                        "file": plan, "verdict": "changes", "notes": "no, rework", "comments": [], "edited": [],
                        "files": [entry(plan, 0, "changes", "no, rework")], "revision": 1})),
            ),
        }
        for name, (docs, web_steps, obsidian_steps) in rows.items():
            with self.subTest(name):
                (web_lines, web_answers), (obsidian_lines, obsidian_answers) = self.capture(
                    docs, web_steps, obsidian_steps)
                self.assertEqual(web_lines, obsidian_lines)
                self.assertEqual(sorted(web_answers), sorted(obsidian_answers))
                for file, written in web_answers.items():
                    expected = obsidian_answers[file]
                    self.assertEqual(written["notes"], expected["notes"], file)
                    for key in ("comments", "edited"):
                        self.assertEqual(written.get(key), expected[key], f"{file}: {key}")

    def test_an_answer_for_a_document_a_newer_review_holds_is_refused_as_settled(self):
        """Adversarial where: a document moved to a newer review is still
        answered in the older one (two verdicts for one document), or the other
        document of the old review stops taking its answer."""
        self.start(self.plan, self.spec2)
        old = self.rid
        self.start(self.plan)
        newer = self.rid
        self.assertNotEqual(old, newer)
        before = self.snapshot()
        self.assertEqual(self.route("verdict", {"document": 0, "verdict": "approved"}, rid=old)[0], 409)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.route("verdict", {"document": 1, "verdict": "approved"}, rid=old)[0], 200)
        self.assertEqual(self.route("verdict", {"document": 0, "verdict": "approved"}, rid=newer)[0], 200)

    def test_a_pair_answered_half_by_another_surface_takes_the_rest_as_answer_and_revision(self):
        """Adversarial where: a record and page pair whose page already holds
        an answer written by the add-on makes the bar write nothing, overwrite
        the page's verdict, or leave the two halves at different verdicts."""
        self.start(self.doc, self.page)
        request_path = reviewlib.review_dir(self.vault) / f"{self.rid}.request.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        self.put(self.rid, "verdict.1.json", {
            "file": request["files"][1]["file"], "verdict": "approved", "notes": "", "comments": [], "edited": [],
            "files": [{"file": request["files"][1]["file"], "read": True, "verdict": "approved", "index": 1}]})
        self.assertEqual(self.verdict(0, "changes", "rework"), 200)
        self.assertEqual(reviewlib.current_verdicts(request_path, request), {0: "changes", 1: "changes"})
        self.assertEqual(self.review_files(), [f"{self.rid}.revision.1.1.json", f"{self.rid}.verdict.0.json",
                                               f"{self.rid}.verdict.1.json"])


class AnswerLock(WebProject):
    def test_one_lock_per_review_answers_for_one_review_never_wait_on_another(self):
        """Adversarial where: the lock is shared by every review (one slow
        answer stalls all), is left behind after an answer, or two answers at
        once for two documents of one review lose one of them."""
        self.start(self.plan)
        first = self.rid
        self.start(self.spec2)
        second = self.rid
        directory = reviewlib.review_dir(self.vault)
        held = directory / f"{first}.answer.lock"
        held.write_bytes(b"")
        began = time.monotonic()
        self.assertEqual(self.route("verdict", {"document": 0, "verdict": "approved"}, rid=second)[0], 200)
        self.assertLess(time.monotonic() - began, 5)
        self.assertTrue(held.exists(), "the other review's lock was taken")
        held.unlink()
        self.assertEqual([p.name for p in directory.glob("*.answer.lock")], [])
        self.start(self.plan, self.doc, self.spec2)
        trio = self.rid
        statuses = {}

        def answer(position):
            statuses[position] = self.route("verdict", {"document": position, "verdict": "approved"}, rid=trio)[0]

        threads = [threading.Thread(target=answer, args=(i,)) for i in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(statuses, {1: 200, 2: 200})
        self.assertEqual(self.review_files(trio), [f"{trio}.verdict.1.json", f"{trio}.verdict.2.json"])

    def test_an_answer_that_cannot_take_the_lock_is_not_reported_as_already_answered(self):
        """Adversarial where: a lock held past its timeout is reported 409, the
        status the page words as "Already answered this way.", so a person is
        told a document holds a verdict when nothing was written."""
        self.start(self.plan)
        directory = reviewlib.review_dir(self.vault)
        lock = directory / f"{self.rid}.answer.lock"
        lock.write_bytes(b"")
        stop = threading.Event()

        def keep_fresh():
            while not stop.is_set():
                os.utime(lock, None)
                time.sleep(0.05)

        keeper = threading.Thread(target=keep_fresh, daemon=True)
        keeper.start()
        self.addCleanup(keeper.join, 5)
        self.addCleanup(stop.set)
        before = {p.name for p in directory.iterdir()}
        with mock.patch.object(reviewlib, "LOCK_SECONDS", 0.4):
            status = self.verdict(0, "approved")
        stop.set()
        self.assertGreaterEqual(status, 400)
        self.assertNotEqual(status, 409)
        self.assertEqual({p.name for p in directory.iterdir()}, before)


class OpeningARecord(WebProject):
    def test_open_refuses_a_document_that_is_no_markdown_record(self):
        """Adversarial where: a listed `.txt` file, or a page with no `.md`
        beside it, is handed to the editor or the system's opener (any file
        type runs from the page), or the bar fails to draw for such a review."""
        notes = self.vault / "specs" / "notes.txt"
        notes.write_text("plain\n", encoding="utf-8")
        lonely = self.vault / "specs" / "LONELY.html"
        lonely.write_bytes(self.page.read_bytes())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "text and a page")
        self.start(notes, lonely)
        self.assertEqual(self.bar()[0], 200)
        for position in (0, 1):
            with self.subTest(position):
                self.assertEqual(self.open_document({"document": position}), 404)
        self.assertEqual(self.launched, [])

    def test_open_hands_the_launcher_the_exact_record_path_whatever_characters_it_holds(self):
        """Adversarial where: a record whose name holds spaces, non-ASCII
        letters, `&`, `#` or `%` reaches the launcher changed (the Obsidian
        address splits at `&` or `#`, the command line splits at a space)."""
        odd = self.vault / "specs" / ODD_NAME
        odd.write_text("---\ntitle: Odd\n---\n\n# odd\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "odd name")
        self.start(odd)
        shutil.rmtree(self.vault / ".obsidian", ignore_errors=True)
        shim = shutil.which
        for name, (obsidian, code, kind) in {
            "obsidian": (True, True, "uri"),
            "vscode": (False, True, "command"),
            "system": (False, False, "system"),
        }.items():
            with self.subTest(name):
                self.launched.clear()
                if obsidian:
                    self.configure()
                else:
                    shutil.rmtree(self.vault / ".obsidian", ignore_errors=True)
                fake = os.path.join(os.sep, "fake-bin", "code")
                with mock.patch.object(shutil, "which", lambda c, *a, **k: fake if code and Path(c).stem == "code"
                                       else (None if Path(str(c)).stem == "code" else shim(c, *a, **k))):
                    self.assertEqual(self.open_document({"document": 0}), 200)
                (got, target), = self.launched
                self.assertEqual(got, kind)
                if kind == "uri":
                    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query, keep_blank_values=True))
                    if "path" in query:
                        self.assertEqual(Path(query["path"]).resolve(), odd.resolve())
                    else:
                        self.assertEqual(query["file"].removesuffix(".md"),
                                         odd.relative_to(self.vault).as_posix().removesuffix(".md"))
                elif kind == "command":
                    self.assertEqual(Path(target[-1]).resolve(), odd.resolve())
                else:
                    self.assertEqual(Path(target).resolve(), odd.resolve())

    def test_launch_editor_starts_a_command_with_the_record_path_as_one_argument(self):
        """Adversarial where: the command line `launch_editor` builds through
        `vscode._command_line` splits a path with spaces, an ampersand, a percent
        sign, a caret or non-ASCII letters into several arguments, or a command
        that does not exist raises something other than OSError."""
        serve = serve_module()
        folder = self.base / "my editor ü" / "rec & ords"
        folder.mkdir(parents=True)
        record = folder / ODD_NAME
        record.write_text("# r\n", encoding="utf-8")
        recorder = self.base / "recorder.py"
        recorder.write_text("import json, sys\nopen(sys.argv[1], 'w', encoding='utf-8').write(json.dumps(sys.argv[2:]))\n",
                            encoding="utf-8")
        out = self.base / "argv.json"
        rows = {"an executable": [sys.executable, str(recorder), str(out), "--reuse-window", str(record)]}
        if sys.platform == "win32":
            shim = folder / "code shim ü.cmd"
            shim.write_text(f'@"{sys.executable}" "{recorder}" "{out}" %*\r\n', encoding="utf-8")
            rows["a .cmd shim in a folder with spaces"] = [str(shim), "--reuse-window", str(record)]
        for name, command in rows.items():
            with self.subTest(name):
                out.unlink(missing_ok=True)
                serve.launch_editor("command", command)
                deadline = time.monotonic() + 15
                while not out.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                time.sleep(0.2)
                self.assertTrue(out.exists(), "the editor command never ran")
                got = json.loads(out.read_text(encoding="utf-8"))
                self.assertEqual(got[-2:] if name == "an executable" else got, ["--reuse-window", str(record)])
        with self.subTest("a command that is not there"):
            with self.assertRaises(OSError):
                serve.launch_editor("command", [str(self.base / "no-such-editor.exe"), str(record)])
        with self.subTest("a kind the service does not know"):
            with self.assertRaises(OSError):
                serve.launch_editor("shell", "rm")
        with self.subTest("uri and system go through the system's opener with the target as given"):
            for kind in ("uri", "system"):
                with mock.patch("review_surfaces.obsidian.open_uri") as opener:
                    serve.launch_editor(kind, f"target-{kind}")
                opener.assert_called_once_with(f"target-{kind}")


class BarMarkup(WebProject):
    def test_titles_notes_and_questions_reach_the_bar_as_text_never_as_markup(self):
        """Adversarial where: a record title, a page `<title>`, or the review's
        own title (the "You decide" question and the page title) holding a
        `<script>` tag, an entity-encoded tag, a quote that closes an attribute
        or an ampersand reaches the bar unescaped, so a title runs script on
        the page that holds the review's tokens."""
        evil = self.vault / "specs" / "SPEC-007-evil.md"
        evil.write_text('---\ntitle: <script>alert(1)</script> & "q"\n---\n\n# e\n', encoding="utf-8")
        page = self.vault / "specs" / "SPEC-008-evil.html"
        page.write_text("<!doctype html><html><head><title>P &lt;img src=x onerror=alert(2)&gt; &quot; onload=&quot;"
                        "alert(3)</title></head><body>x</body></html>", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "evil titles")
        self.start(evil, page, title='Ship <script>alert(4)</script> "now" & <b>soon</b>?')
        status, _, text = self.bar()
        self.assertEqual(status, 200)
        self.assertEqual(text.count("<script"), 1, "only the bar's own script")
        self.assertEqual(text.count("</script>"), 1)
        for markup in ("<img", "<b>soon", 'onload="', "alert(1)</script>", "alert(4)</script>"):
            self.assertNotIn(markup, text)
        for shown in ("&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;q&quot;", "P &lt;img src=x onerror=alert(2)&gt;",
                      "&lt;b&gt;soon&lt;/b&gt;"):
            self.assertIn(shown, text)

    def test_the_question_falls_back_when_the_review_has_no_title_or_a_blank_one(self):
        """Adversarial where: a review sent with no title, an empty title or a
        title of spaces and line breaks leaves the "You decide" line empty or
        prints the word None."""
        for name, title in {"empty": "", "blank": "  \t "}.items():
            with self.subTest(name):
                self.start(self.doc, title=title)
                text = self.bar()[2]
                self.assertIn("You decide", text)
                self.assertNotIn("None", text)
                self.assertIn("Approve this, or ask for changes?", text)
        with self.subTest("a title spread over lines is one line"):
            self.start(self.doc, title="Ship\nthe   quokka\ttier?")
            self.assertIn("Ship the quokka tier?", self.bar()[2])

    def test_a_tab_title_is_cut_at_two_hundred_characters_and_a_blank_title_falls_to_the_name(self):
        """Adversarial where: a title of exactly 200 characters is cut (off by
        one), one of 201 is not, or a record whose title is blank is left with
        an empty tab."""
        exact, over = "a" * 200, "b" * 201
        for name, text in {"SPEC-020-exact": exact, "SPEC-021-over": over, "SPEC-022-blank": ""}.items():
            (self.vault / "specs" / f"{name}.md").write_text(f"---\ntitle: {text}\n---\n\n# t\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "titles")
        self.start(*(self.vault / "specs" / f"{n}.md" for n in ("SPEC-020-exact", "SPEC-021-over", "SPEC-022-blank")))
        tabs = dict(re.findall(r'role="tab"[^>]*data-document="(\d+)">([^<]*)</button>', self.bar()[2]))
        self.assertEqual(tabs["0"], exact)
        self.assertEqual(tabs["1"], over[:200])
        self.assertEqual(tabs["2"], "SPEC-022-blank")

    def test_the_bar_script_is_valid_javascript(self):
        """Adversarial where: the script embedded in the bar (a Python raw
        string with regular expressions and quotes) does not parse, so every
        button on the page is dead while the server's tests stay green."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "bar.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        done = subprocess.run([node, "--check", str(script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)


class TwoProjects(WebProject):
    def test_a_service_started_for_one_project_serves_that_project_whatever_the_environment_says(self):
        """Adversarial where: the detached service takes the project from the
        starter's environment or working folder, so a second project's review
        starts a second service for the first project (or shares its
        `serve.json`), and the second project's review page answers from the
        wrong vault."""
        serve = serve_module()
        other_vault = self.base / "other" / ".compass"
        (other_vault / "specs").mkdir(parents=True)
        record = other_vault / "specs" / "SPEC-050-o.md"
        record.write_text("---\ntitle: The other project\n---\n\n# o\n", encoding="utf-8")
        port = free_start_port(3)

        def stop_all():
            for vault in (self.vault, other_vault):
                info = serve.read_info(vault)
                if info is not None:
                    kill_pid(info["pid"])
            time.sleep(0.3)

        self.addCleanup(stop_all)
        first = serve.start_detached(self.vault, port)
        second = serve.start_detached(other_vault, port)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertNotEqual((first["port"], first["pid"], first["secret"]), (second["port"], second["pid"], second["secret"]))
        self.assertNotEqual(first["port"], second["port"])
        self.assertEqual(serve.read_info(self.vault), first)
        self.assertEqual(serve.read_info(other_vault), second)
        self.assertTrue(serve.probe_service(first) and serve.probe_service(second))
        request, _ = reviewlib.write_request(other_vault, "web", other_vault, record, "Other?", revisable=True)
        rid = request["id"]
        status, _, body = http_request(second["port"], "GET", f"/r/{rid}/{token_for(second['secret'], rid)}")
        self.assertEqual(status, 200)
        self.assertIn("The other project", body.decode("utf-8"))
        status, _, _ = http_request(first["port"], "GET", f"/r/{rid}/{token_for(first['secret'], rid)}")
        self.assertEqual(status, 404)


class DoctorOutput(WebProject):
    def test_the_web_review_row_carries_no_secret_or_token_in_any_state(self):
        """Adversarial where: the row, its detail or its fix repeats the
        secret from `serve.json` or a review's token, in the running state, the
        stale state, or when `serve.json` is garbage (which must not raise)."""
        doctor = importlib.import_module("commands.doctor")
        self.serve()
        secret = self.secret()
        self.start(self.plan)
        review_token = self.token()
        shown = json.dumps([[c.name, c.status, c.detail, c.fix] for c in doctor._review_surface_checks(self.vault)])
        self.assertIn("web review", shown)
        self.assertIn(self.service.address, shown)
        stale = json.loads(self.serve_json.read_text(encoding="utf-8"))
        stale["port"] = free_start_port(1)
        stale["secret"] = "q" * 40
        self.serve_json.write_text(json.dumps(stale), encoding="utf-8")
        stale_shown = json.dumps([[c.name, c.status, c.detail, c.fix] for c in doctor._review_surface_checks(self.vault)])
        self.assertIn("WARN", stale_shown)
        self.serve_json.write_text("{ not json", encoding="utf-8")
        garbage = web_module().doctor(self.vault)
        for text in (shown, stale_shown, json.dumps(garbage)):
            for private in (secret, "q" * 40, review_token, token_for("q" * 40, self.rid)):
                self.assertNotIn(private, text)
        self.assertEqual(garbage[0], "OK")
