"""Adversarial tests for the two conventions rows of `compass doctor`.

The rows read the store folder, its generated index and the hook entries of
each effective host. Themes: doctor writing anything, an index that differs
from the sync-written bytes only in shape (line endings, order, duplicates,
odd summary text), entry files that cannot be parsed or read, hook files of
the wrong shape, and fix text that names a command that does not exist.
"""

import hashlib
import json
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hostlib  # noqa: E402
import maincli  # noqa: E402
from commands import doctor, sync  # noqa: E402
from test_doctor import (  # noqa: E402
    build_complete_install, make_project, run_doctor, with_project_env,
)

ALL_TOOLS = "Read|Edit|Write|MultiEdit"
HOOK_COMMAND = (
    '[ -d "$CLAUDE_PROJECT_DIR/.compass/conventions" ] || exit 0; '
    'python "$CLAUDE_PROJECT_DIR/.claude/cli/compass" conventions --hook'
)
PLUGIN_SKILLS = Path(__file__).resolve().parents[2] / "skills"


def hash_tree(root):
    """Map every file under `root` (bytecode caches aside) to the hash of its bytes."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(Path(root).rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


class ConventionsDoctorBase(unittest.TestCase):
    def setUp(self):
        self.project = make_project(self)
        with_project_env(self, self.project)
        build_complete_install(self.project)
        self.vault = self.project / ".compass"
        self.store = self.vault / "conventions"
        self.settings = self.project / ".claude" / "settings.json"

    def set_hook_groups(self, groups, path=None):
        path = path or self.settings
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        data.setdefault("hooks", {})["PostToolUse"] = groups
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def make_group(self, matcher=ALL_TOOLS, command=HOOK_COMMAND):
        return {"matcher": matcher, "hooks": [{"type": "command", "command": command}]}

    def register_hook(self):
        self.set_hook_groups([self.make_group()])

    def write_entry(self, conv_id, summary="Shell scripts quote every expansion",
                    status="active", tier="mechanical", raw=None):
        self.store.mkdir(parents=True, exist_ok=True)
        path = self.store / f"{conv_id}-rule.md"
        if raw is not None:
            path.write_bytes(raw)
            return path
        path.write_text(
            f"---\ntitle: Rule {conv_id}\ntype: convention\nid: {conv_id}\n"
            f"status: {status}\ntier: {tier}\npaths: [plugin/cli/**]\n"
            f"area: cli\ntags: [naming]\nsummary: {summary}\n"
            f"created: 2026-12-05\nupdated: 2026-12-05\n---\n\nRule body.\n",
            encoding="utf-8")
        return path

    def sync_index(self):
        sync._sync_conventions_index(self.vault)
        return self.store / "index.md"

    def read_rows(self):
        code, out = run_doctor(["--json"])
        payload = json.loads(out)
        self.assertNotIn("internal error", out)
        self.assertEqual([c for c in payload["checks"] if c["check"] == "doctor"], [], out)
        found = [c for c in payload["checks"] if "convention" in c["check"].lower()]
        return code, found

    def read_store_row(self):
        _, found = self.read_rows()
        row = [r for r in found if r["check"] == "conventions store"]
        self.assertEqual(len(row), 1, found)
        return row[0]

    def read_hook_row(self):
        _, found = self.read_rows()
        row = [r for r in found if r["check"] == "conventions automatic step"]
        self.assertEqual(len(row), 1, found)
        return row[0]


class DoctorReadOnlyTests(ConventionsDoctorBase):
    def test_doctor_changes_no_byte_of_the_project_in_any_store_state(self):
        """Adversarial where: doctor repairs what it reports, creating the
        folder, regenerating a stale index, rewriting a malformed entry or
        stamping a temp file beside the index. Rows: a healthy store, a stale
        index, an absent folder, a malformed entry, a conventions path that
        is a file; text and JSON runs, the whole project tree hashed."""
        self.register_hook()
        # The first run materializes the capture config; that write is not
        # a conventions write, so it lands before the snapshots.
        run_doctor([])

        def write_healthy_store():
            self.write_entry("CONV-001", summary="First rule")
            self.sync_index()

        def write_stale_index():
            self.write_entry("CONV-002", summary="Second rule")

        def write_malformed_entry():
            self.write_entry("CONV-003", raw=b"---\nid: CONV-003\n")

        def remove_store():
            import shutil
            shutil.rmtree(self.store)

        def replace_store_with_file():
            self.store.write_text("not a folder", encoding="utf-8")

        for name, mutate in [("healthy", write_healthy_store), ("stale", write_stale_index),
                             ("malformed", write_malformed_entry), ("absent", remove_store),
                             ("path is file", replace_store_with_file)]:
            with self.subTest(state=name):
                mutate()
                before = hash_tree(self.project)
                run_doctor([])
                _, json_out = run_doctor(["--json"])
                self.assertEqual(hash_tree(self.project), before)
                names = {c["check"] for c in json.loads(json_out)["checks"]}
                self.assertLessEqual(
                    {"conventions store", "conventions automatic step"}, names, json_out)


class IndexComparisonTests(ConventionsDoctorBase):
    def setUp(self):
        super().setUp()
        self.register_hook()
        self.write_entry("CONV-001", summary="First rule")
        self.write_entry("CONV-002", summary="Second rule", tier="judgment")
        self.index = self.sync_index()
        self.assertEqual(self.read_store_row()["status"], "OK", "fixture is not clean")

    def edit_index(self, fn):
        text = self.index.read_text(encoding="utf-8")
        self.index.write_bytes(fn(text).encode("utf-8"))

    def test_an_index_with_crlf_line_endings_and_the_same_lines_reads_ok(self):
        """Adversarial where: the line compare keeps the carriage return, so
        a Windows editor that saved the index with CRLF turns every line
        into an extra plus a missing one and doctor cries FAIL over bytes
        that carry the same rules."""
        self.edit_index(lambda t: t.replace("\n", "\r\n"))
        self.assertEqual(self.read_store_row()["status"], "OK")

    def test_a_duplicated_identity_line_fails(self):
        """Adversarial where: the compare collapses lines into a set, so a
        line that appears twice (a bad merge) reads as clean."""
        self.edit_index(lambda t: t + "- CONV-001 mechanical - First rule\n")
        row = self.read_store_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("compass sync", row["fix"])

    def test_a_reordered_index_never_raises_and_names_no_phantom_id(self):
        """Adversarial where: an index whose lines are in another order
        crashes the compare or reports an id that is on both sides as
        missing."""
        def swap(text):
            lines = text.splitlines()
            bullets = [i for i, ln in enumerate(lines) if ln.startswith("- ")]
            a, b = bullets[0], bullets[1]
            lines[a], lines[b] = lines[b], lines[a]
            return "\n".join(lines) + "\n"

        self.edit_index(swap)
        row = self.read_store_row()
        if row["status"] == "FAIL":
            self.assertIn("compass sync", row["fix"])
        else:
            self.assertEqual(row["status"], "OK")

    def test_a_line_with_trailing_spaces_is_reported_not_crashed_on(self):
        """Adversarial where: a trailing space on one identity line makes
        the row raise, or hides a changed summary behind whitespace
        normalizing. The row ends FAIL naming `compass sync`, or OK, never
        a traceback row."""
        self.edit_index(lambda t: t.replace("First rule\n", "First rule  \n"))
        row = self.read_store_row()
        self.assertIn(row["status"], ("OK", "FAIL"))
        if row["status"] == "FAIL":
            self.assertIn("compass sync", row["fix"])

    def test_a_draft_entry_line_in_the_index_fails_naming_the_id(self):
        """Adversarial where: the compare takes every entry file as expected,
        so a draft's line (which sync never writes) reads as correct."""
        self.write_entry("CONV-004", summary="Draft rule", status="draft")
        self.edit_index(lambda t: t + "- CONV-004 mechanical - Draft rule\n")
        row = self.read_store_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("CONV-004", row["detail"])

    def test_an_index_that_is_a_folder_or_binary_fails_on_one_row(self):
        """Adversarial where: an index path that is a directory or holds
        bytes that are not UTF-8 raises out of the row, so the whole run
        ends in an internal-error row. Rows: invalid UTF-8 bytes, a
        directory in place of the file."""
        self.index.write_bytes(b"\xff\xfe\x00bad\x80")
        row = self.read_store_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertNotIn("\n", row["detail"])
        self.index.unlink()
        self.index.mkdir()
        row = self.read_store_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("compass sync", row["fix"])


class SyncAndDoctorAgreeTests(ConventionsDoctorBase):
    ODD_SUMMARIES = {
        "pipe": '"Use a | pipe, not a ; semicolon"',
        "colon": '"Rule: names end with a colon: always"',
        "single quotes": '"Prefer the it\'s-fine form"',
        "non-ascii": '"Nomes em portugu\u00eas, caf\u00e9 e \u65e5\u672c\u8a9e"',
        "leading dash text": '"- starts with a dash"',
        "hash": '"Use # for comments"',
        "trailing spaces": '"ends with spaces   "',
    }

    def test_the_line_sync_writes_matches_the_line_doctor_expects(self):
        """Adversarial where: sync renders a summary and doctor splits the
        written file into lines in another way, so a summary holding a pipe,
        colon, quote, non-ASCII text or trailing spaces reads as
        stale right after `compass sync` ran. Every summary is synced, then
        doctor must read OK."""
        self.register_hook()
        for name, summary in self.ODD_SUMMARIES.items():
            with self.subTest(summary=name):
                for p in self.store.glob("*") if self.store.is_dir() else []:
                    p.unlink()
                self.write_entry("CONV-001", summary=summary)
                self.sync_index()
                row = self.read_store_row()
                self.assertEqual(row["status"], "OK", row)

    def test_a_synced_store_with_many_entries_reads_ok_in_any_id_order(self):
        """Adversarial where: ids that sort differently as text and as
        numbers (CONV-002 against CONV-010) make doctor compare positions
        and call a correct index stale."""
        self.register_hook()
        for n in (10, 2, 1, 100, 9):
            self.write_entry(f"CONV-{n:03d}", summary=f"Rule number {n}")
        self.sync_index()
        row = self.read_store_row()
        self.assertEqual(row["status"], "OK", row)
        self.assertIn("5 active", row["detail"])


class UndecodableIndexTests(ConventionsDoctorBase):
    def test_the_sync_doctor_names_repairs_an_index_that_is_not_utf8(self):
        """Adversarial where: doctor reports an index holding bytes that are
        not UTF-8 and names `compass sync` as the fix, and sync then stops
        on the same bytes, so the fix doctor prints cannot be carried out."""
        self.register_hook()
        self.write_entry("CONV-001")
        self.sync_index()
        (self.store / "index.md").write_bytes(b"\xff\xfe not utf-8 \x80\n")
        row = self.read_store_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("compass sync", row.get("fix", ""))
        self.sync_index()
        row = self.read_store_row()
        self.assertEqual(row["status"], "OK", row)
        self.assertIn("1 active", row["detail"])


class UnreadableEntryTests(ConventionsDoctorBase):
    def setUp(self):
        super().setUp()
        self.register_hook()
        self.write_entry("CONV-001", summary="First rule")
        self.sync_index()

    def test_a_broken_entry_file_is_one_failing_row_naming_the_file(self):
        """Adversarial where: an entry that cannot be parsed or read
        escapes as a traceback, drops silently so the index reads OK, or
        makes doctor print one row per defect. Rows: no frontmatter close,
        invalid UTF-8, an empty file, a folder named like an entry, a
        status outside the set."""
        cases = {
            "unclosed frontmatter": lambda: self.write_entry(
                "CONV-002", raw=b"---\nid: CONV-002\ntype: convention\n"),
            "invalid utf-8": lambda: self.write_entry("CONV-002", raw=b"\xff\xfe\x00\x80"),
            "empty file": lambda: self.write_entry("CONV-002", raw=b""),
            "folder named like an entry": lambda: (self.store / "CONV-002-rule.md").mkdir(),
            "unknown status": lambda: self.write_entry("CONV-002", status="bogus"),
        }
        for name, make in cases.items():
            with self.subTest(case=name):
                for p in self.store.glob("CONV-002*"):
                    if p.is_dir():
                        p.rmdir()
                    else:
                        p.unlink()
                make()
                code, found = self.read_rows()
                store = [r for r in found if r["check"] == "conventions store"]
                self.assertEqual(len(store), 1, found)
                self.assertEqual(store[0]["status"], "FAIL", store)
                self.assertIn("CONV-002", store[0]["detail"])
                self.assertNotIn("\n", store[0]["detail"])
                self.assertIn("compass sync", store[0]["fix"] + " /compass:setup")
                self.assertEqual(code, 1)

    def test_two_files_with_one_id_fail_naming_the_id(self):
        """Adversarial where: the active count counts both files, or the
        index compare passes because both render the same line."""
        self.store.joinpath("CONV-001-copy.md").write_bytes(
            (self.store / "CONV-001-rule.md").read_bytes())
        row = self.read_store_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("CONV-001", row["detail"])

    def test_a_conventions_path_that_is_a_file_fails_with_the_hook_and_warns_without(self):
        """Adversarial where: a file where the folder belongs reads as a
        present store (listing it raises NotADirectoryError) or is treated
        differently from an absent folder."""
        import shutil
        shutil.rmtree(self.store)
        self.store.write_text("a file", encoding="utf-8")
        self.assertEqual(self.read_store_row()["status"], "FAIL")
        self.set_hook_groups([])
        self.assertEqual(self.read_store_row()["status"], "WARN")


class HookFileShapeTests(ConventionsDoctorBase):
    def setUp(self):
        super().setUp()
        self.store.mkdir()
        self.sync_index()

    def test_a_settings_file_that_is_missing_empty_or_not_json_fails_the_hook_row(self):
        """Adversarial where: an absent, empty or unparseable settings file
        reads as no host to check (OK), or raises. With the store folder
        present, each ends in one FAIL row that names the update fix."""
        cases = {
            "missing": None,
            "empty": b"",
            "whitespace": b"  \n",
            "not json": b"{not json",
            "array": b"[]",
            "null": b"null",
            "bom only": b"\xef\xbb\xbf",
        }
        for name, content in cases.items():
            with self.subTest(settings=name):
                if content is None:
                    self.settings.unlink()
                else:
                    self.settings.write_bytes(content)
                row = self.read_hook_row()
                self.assertEqual(row["status"], "FAIL", row)
                self.assertIn("/compass:update", row["fix"])
                self.assertNotIn("\n", row["detail"])

    def test_wrong_shaped_hook_entries_fail_without_a_traceback(self):
        """Adversarial where: a hooks tree of the wrong type (a string where
        a list belongs, a null matcher, a command that is a number, a
        group that is a list) raises inside the row walker."""
        shapes = {
            "hooks is a list": {"hooks": []},
            "post tool use is a string": {"hooks": {"PostToolUse": "x"}},
            "group is a list": {"hooks": {"PostToolUse": [[1, 2]]}},
            "entries is a dict": {"hooks": {"PostToolUse": [{"matcher": "Read", "hooks": {}}]}},
            "command is a number": {"hooks": {"PostToolUse": [
                {"matcher": ALL_TOOLS, "hooks": [{"type": "command", "command": 7}]}]}},
            "matcher is null": {"hooks": {"PostToolUse": [
                {"matcher": None, "hooks": [{"type": "command", "command": HOOK_COMMAND}]}]}},
            "matcher is a list": {"hooks": {"PostToolUse": [
                {"matcher": ["Read"], "hooks": [{"type": "command", "command": HOOK_COMMAND}]}]}},
            "matcher is a broken regex": {"hooks": {"PostToolUse": [
                {"matcher": "Read|(", "hooks": [{"type": "command", "command": HOOK_COMMAND}]}]}},
        }
        for name, data in shapes.items():
            with self.subTest(shape=name):
                self.settings.write_text(json.dumps(data), encoding="utf-8")
                row = self.read_hook_row()
                self.assertEqual(row["status"], "FAIL", row)

    def test_the_hook_on_only_some_of_the_four_tools_names_each_missing_tool(self):
        """Adversarial where: any one covered tool turns the row green, or
        the detail lists the covered tools instead of the missing ones.
        Rows: each single tool dropped in turn."""
        tools = ["Read", "Edit", "Write", "MultiEdit"]
        for dropped in tools:
            with self.subTest(dropped=dropped):
                matcher = "|".join(t for t in tools if t != dropped)
                self.set_hook_groups([self.make_group(matcher)])
                row = self.read_hook_row()
                self.assertEqual(row["status"], "FAIL", row)
                self.assertIn(dropped, row["detail"])
                for kept in tools:
                    if kept != dropped:
                        self.assertNotRegex(
                            row["detail"], rf"for [^;]*\b{kept}\b", row)

    def test_the_four_tools_split_across_two_matcher_entries_read_ok(self):
        """Adversarial where: the row demands all four tools in one matcher,
        so a manifest that lists Read and Edit in one group and Write and
        MultiEdit in another is called broken though every tool is
        covered."""
        self.set_hook_groups([self.make_group("Read|Edit"), self.make_group("Write|MultiEdit")])
        self.assertEqual(self.read_hook_row()["status"], "OK")

    def test_a_matcher_that_only_resembles_a_tool_does_not_cover_it(self):
        """Adversarial where: the matcher check uses a substring or search
        test, so `NotebookEdit` or `MultiEditor` stands in for `Edit` and
        `MultiEdit`."""
        self.set_hook_groups([self.make_group("Read|Write|NotebookEdit|MultiEditor")])
        row = self.read_hook_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("Edit", row["detail"])

    def test_a_conventions_command_under_another_event_does_not_register_the_hook(self):
        """Adversarial where: the walker reads every event, so a
        conventions command on PreToolUse or Stop satisfies the row."""
        data = {"hooks": {
            "PreToolUse": [self.make_group()],
            "Stop": [self.make_group()],
            "PostToolUse": [self.make_group(ALL_TOOLS, "echo unrelated")],
        }}
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        row = self.read_hook_row()
        self.assertEqual(row["status"], "FAIL", row)


class HostSelectionTests(ConventionsDoctorBase):
    def setUp(self):
        super().setUp()
        self.store.mkdir()
        self.sync_index()
        self.register_hook()
        self.dsh_file = self.project / ".dsh" / "hooks.json"

    def pin_dsh(self, present):
        self.addCleanup(setattr, hostlib, "dsh_available", hostlib.dsh_available)
        hostlib.dsh_available = lambda: present

    def write_roster(self, hosts):
        path = self.vault / "meta" / "plugin.yaml"
        path.write_text(
            "plugin:\n  name: compass\n  version: 0.4.0\n"
            f"  hosts: [{', '.join(hosts)}]\n", encoding="utf-8")

    def test_a_dsh_host_with_no_hooks_file_fails_naming_dsh_and_the_update_fix(self):
        """Adversarial where: a missing `.dsh/hooks.json` reads as a clean
        host (a missing file is a normal state for other settings files), so
        dsh work loads no conventions and doctor stays green."""
        self.pin_dsh(True)
        row = self.read_hook_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("dsh", row["detail"])
        self.assertIn("/compass:update", row["fix"])

    def test_a_dsh_hooks_file_with_the_entry_reads_ok_for_both_hosts(self):
        """Adversarial where: the dsh check demands lowercase tool names
        (dsh's own catalog is lowercase) or a path the generated file never
        carries, so the file `materialize_dsh_hooks` writes reads as
        broken."""
        self.pin_dsh(True)
        manifest = Path(__file__).resolve().parents[2] / "hooks" / "hooks.json"
        hostlib.materialize_dsh_hooks(self.project, manifest)
        row = self.read_hook_row()
        self.assertEqual(row["status"], "OK", row)
        self.assertIn("dsh", row["detail"])

    def test_a_host_outside_the_effective_set_is_never_checked(self):
        """Adversarial where: the row walks every known host file, so a dsh
        file that exists but is broken fails a machine that has no dsh, and
        a roster that omits claude-code still fails on its settings file.
        Rows: dsh absent from the machine with a broken `.dsh/hooks.json`,
        and a roster of codex only with a settings file lacking the hook."""
        self.pin_dsh(False)
        self.dsh_file.parent.mkdir(parents=True)
        self.dsh_file.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.read_hook_row()["status"], "OK")
        self.write_roster(["codex"])
        self.settings.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        row = self.read_hook_row()
        self.assertEqual(row["status"], "OK", row)

    def test_one_host_failing_among_two_still_fails_and_names_only_that_host(self):
        """Adversarial where: the row passes when any host is covered, or
        names both hosts when only one is broken."""
        self.pin_dsh(True)
        self.dsh_file.parent.mkdir(parents=True)
        self.dsh_file.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        row = self.read_hook_row()
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("dsh", row["detail"])
        self.assertNotIn("claude-code", row["detail"])


class FixTextNamesRealCommandsTests(ConventionsDoctorBase):
    def collect_fixes(self):
        """The fix text of every failing or warning conventions row across
        one scenario per defect."""
        fixes = []

        def record_failing_rows():
            _, found = self.read_rows()
            for r in found:
                if r["status"] != "OK":
                    fixes.append((r["check"], r["status"], r.get("fix", "")))

        import shutil
        # absent folder, hook registered and not
        self.register_hook()
        record_failing_rows()
        self.set_hook_groups([])
        record_failing_rows()
        # present folder, hook missing
        self.store.mkdir()
        record_failing_rows()
        # stale and missing index, malformed entry
        self.register_hook()
        self.write_entry("CONV-001", summary="First rule")
        record_failing_rows()
        self.sync_index()
        self.write_entry("CONV-002", summary="Second rule")
        record_failing_rows()
        self.write_entry("CONV-003", raw=b"---\n")
        record_failing_rows()
        shutil.rmtree(self.store)
        self.store.write_text("file", encoding="utf-8")
        record_failing_rows()
        return fixes

    def test_every_fix_names_a_command_or_skill_that_exists(self):
        """Adversarial where: a fix tells the human to run a command that is
        not registered (`compass resync`, `/compass:install`), so the
        advice cannot be followed. Each backticked `compass X` must be a
        registered CLI command and each `/compass:X` a shipped skill."""
        fixes = self.collect_fixes()
        self.assertTrue(fixes)
        commands = {name for name, _ in maincli.COMMAND_SPECS}
        for check, status, fix in fixes:
            with self.subTest(check=check, status=status):
                self.assertTrue(fix.strip(), f"{check} {status} printed no fix")
                named = re.findall(r"compass ([a-z][a-z-]*)", fix) \
                    + re.findall(r"/compass:([a-z][a-z-]*)", fix)
                self.assertTrue(named, fix)
                for cmd in re.findall(r"`compass ([a-z][a-z-]*)", fix):
                    self.assertIn(cmd, commands, fix)
                for skill in re.findall(r"/compass:([a-z][a-z-]*)", fix):
                    self.assertTrue((PLUGIN_SKILLS / skill / "SKILL.md").is_file(), fix)


if __name__ == "__main__":
    unittest.main()
