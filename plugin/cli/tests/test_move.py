"""Tests for `compass move` - the link-preserving domain move.

Adversarial classes: path-qualified inbound links must be rewritten while
bare stems and code-quoted mentions stay untouched; folder moves must carry
every descendant's link identity; refusals (missing dest, non-domain dest,
collisions, ambiguity, type mismatch, self-nesting) must change nothing;
dry-run must change nothing; and the healed index must not resurrect the
moved artifact's old line.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tmplib  # noqa: E402
import vaultlib  # noqa: E402
from commands import move  # noqa: E402


def spec_body(name, summary):
    return (
        f"---\ntitle: {name}\ntype: spec\nstatus: approved\narea: w\ntags: [x]\n"
        f'summary: "{summary}"\ncreated: 2026-08-30\nupdated: 2026-08-30\n---\n\nbody\n'
    )


def domain_body(name):
    return (
        f"---\ntitle: {name}\ntype: domain\nstatus: active\ntags: []\n"
        f'summary: "{name} things"\ncreated: 2026-08-30\nupdated: 2026-08-30\n---\n\n'
        f"# {name}\n\n## Scope\n\nClass here: {name} things\n"
    )


class MoveFixture(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(tmplib.remove_tree, tmp)
        self.project = tmp / "project"
        self.root = self.project / ".compass"
        (self.root / "meta").mkdir(parents=True)
        (self.root / "specs").mkdir()
        (self.root / "index.md").write_text("# Index\n\n## Specs\n", encoding="utf-8")
        old = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.project)
        self.addCleanup(
            lambda: os.environ.__setitem__("CLAUDE_PROJECT_DIR", old) if old
            else os.environ.pop("CLAUDE_PROJECT_DIR", None)
        )

    def write(self, rel, body):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        return p

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def run_cmd(self, args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = move.run(args)
        return code, out.getvalue(), err.getvalue()


class FlatMoveTests(MoveFixture):
    def setUp(self):
        super().setUp()
        self.write("specs/net/index.md", domain_body("net"))
        self.write("specs/SPEC-002-cache.md", spec_body("Cache", "cache spec"))
        self.write("plans/PLAN-001-x.md", (
            "---\ntitle: P\ntype: plan\nstatus: active\narea: w\ntags: [x]\n"
            'summary: "p"\ncreated: 2026-08-30\nupdated: 2026-08-30\n---\n\n'
            "Path link [[specs/SPEC-002-cache]] and stem link "
            "[[SPEC-002-cache]] and alias [[specs/SPEC-002-cache|the cache]].\n"
            "Quoted `[[specs/SPEC-002-cache]]` stays.\n"
            "```\n[[specs/SPEC-002-cache]]\n```\n"
        ))

    def test_apply_moves_file_and_rewrites_path_links(self):
        code, out, err = self.run_cmd(
            ["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        self.assertFalse((self.root / "specs" / "SPEC-002-cache.md").exists())
        self.assertTrue(
            (self.root / "specs" / "net" / "SPEC-002-cache.md").is_file())
        plan = self.read("plans/PLAN-001-x.md")
        self.assertIn("[[specs/net/SPEC-002-cache]]", plan)
        self.assertIn("stem link [[SPEC-002-cache]]", plan)
        self.assertIn("[[specs/net/SPEC-002-cache|the cache]]", plan)
        self.assertIn("Quoted `[[specs/SPEC-002-cache]]` stays.", plan)
        self.assertIn("```\n[[specs/SPEC-002-cache]]\n```", plan)

    def test_moved_links_validate_clean(self):
        self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        from commands import validate as validate_cmd
        _, warnings = validate_cmd.check_vault(self.root)
        self.assertFalse(any("broken_wikilink" in w and "SPEC-002-cache" in w
                             for w in warnings))

    def test_dry_run_changes_nothing(self):
        before = self.read("plans/PLAN-001-x.md")
        code, out, _ = self.run_cmd(["SPEC-002-cache", "specs/net"])
        self.assertEqual(code, 0)
        self.assertIn("would move", out)
        self.assertTrue((self.root / "specs" / "SPEC-002-cache.md").is_file())
        self.assertEqual(self.read("plans/PLAN-001-x.md"), before)

    def test_move_back_to_type_dir_root(self):
        self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        code, _, err = self.run_cmd(
            ["specs/net/SPEC-002-cache.md", "specs", "--apply"])
        self.assertEqual(code, 0, err)
        self.assertTrue((self.root / "specs" / "SPEC-002-cache.md").is_file())
        self.assertIn("[[specs/SPEC-002-cache]]", self.read("plans/PLAN-001-x.md"))

    def test_index_does_not_resurrect_old_entry(self):
        (self.root / "index.md").write_text(
            "# Index\n\n## Specs\n\n- [[SPEC-002-cache]] - cache spec\n",
            encoding="utf-8")
        self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        index = self.read("index.md")
        self.assertNotIn("- [[SPEC-002-cache]]", index)
        self.assertIn("[[specs/net/index|net]]", index)


class IndexHealTests(MoveFixture):
    """move owns its root-index residue (issue #23): a moved artifact's
    hand-written description lifts into its summary: so sync's covered-line
    prune can fire, and the outcome is reported."""

    def spec_no_summary(self, name):
        return (
            f"---\ntitle: {name}\ntype: spec\nstatus: approved\narea: w\n"
            f"tags: [x]\ncreated: 2026-08-30\nupdated: 2026-08-30\n---\n\nbody\n"
        )

    def setUp(self):
        super().setUp()
        self.write("specs/net/index.md", domain_body("net"))

    def test_hand_description_lifted_then_line_pruned(self):
        self.write("specs/SPEC-002-cache.md", self.spec_no_summary("Cache"))
        (self.root / "index.md").write_text(
            "# Index\n\n## Specs\n\n- [[SPEC-002-cache]] - hand-written note\n",
            encoding="utf-8")
        code, out, err = self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        data, _ = vaultlib.parse_frontmatter(
            self.root / "specs" / "net" / "SPEC-002-cache.md")
        self.assertEqual(data["summary"], "hand-written note")
        index = self.read("index.md")
        self.assertNotIn("- [[SPEC-002-cache]]", index)
        self.assertIn("pruned", out)

    def test_conflicting_description_preserved_into_body_then_pruned(self):
        """GitHub #28: a description the artifact's summary contradicts used
        to keep its root line forever - re-running sync never cleared it, so
        humans deleted the line by hand, losing the text. The line's text
        now moves into the artifact's own body and the line prunes, per
        ADR-021's rule that a folder's children are never listed at root."""
        self.write("specs/SPEC-002-cache.md", spec_body("Cache", "official summary"))
        (self.root / "index.md").write_text(
            "# Index\n\n## Specs\n\n- [[SPEC-002-cache]] - a different note\n",
            encoding="utf-8")
        code, out, err = self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        moved = self.root / "specs" / "net" / "SPEC-002-cache.md"
        data, _ = vaultlib.parse_frontmatter(moved)
        self.assertEqual(data["summary"], "official summary")
        self.assertIn("a different note", moved.read_text(encoding="utf-8"))
        index = self.read("index.md")
        self.assertNotIn("- [[SPEC-002-cache]]", index)
        self.assertIn("preserved", out)
        self.assertNotIn("kept", out)

    def test_multi_artifact_move_clears_every_root_line(self):
        """GitHub #28's reported shape: three specs moved in one invocation,
        one line pruned, two left behind. Every root line must clear in one
        pass whatever mix of matching, missing, and divergent descriptions
        the index carries."""
        self.write("specs/SPEC-002-cache.md", spec_body("Cache", "official summary"))
        self.write("specs/SPEC-004-warm.md", spec_body("Warm", "warm summary"))
        self.write("specs/SPEC-005-cold.md", self.spec_no_summary("Cold"))
        (self.root / "index.md").write_text(
            "# Index\n\n## Specs\n\n"
            "- [[SPEC-002-cache]] - stale divergent wording\n"
            "- [[SPEC-004-warm]] - warm summary\n"
            "- [[SPEC-005-cold]] - hand-written cold note\n",
            encoding="utf-8")
        code, out, err = self.run_cmd(
            ["SPEC-002-cache", "SPEC-004-warm", "SPEC-005-cold",
             "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        index = self.read("index.md")
        for stem in ("SPEC-002-cache", "SPEC-004-warm", "SPEC-005-cold"):
            self.assertNotIn(f"- [[{stem}]]", index)
        self.assertIn(
            "stale divergent wording",
            (self.root / "specs" / "net" / "SPEC-002-cache.md").read_text(
                encoding="utf-8"))
        cold, _ = vaultlib.parse_frontmatter(
            self.root / "specs" / "net" / "SPEC-005-cold.md")
        self.assertEqual(cold["summary"], "hand-written cold note")


class FolderMoveTests(MoveFixture):
    def setUp(self):
        super().setUp()
        self.write("specs/net/index.md", domain_body("net"))
        self.write("specs/SPEC-003-pack/index.md", spec_body("Pack", "pack spec"))
        self.write("specs/SPEC-003-pack/SPEC-001-inner.md",
                   spec_body("Inner", "inner spec"))
        self.write("research/R-001-notes.md", (
            "---\ntitle: R\ntype: research\nstatus: done\narea: w\ntags: [x]\n"
            'summary: "r"\ncreated: 2026-08-30\nupdated: 2026-08-30\n---\n\n'
            "Folder [[specs/SPEC-003-pack]] and child "
            "[[specs/SPEC-003-pack/SPEC-001-inner]] and index "
            "[[specs/SPEC-003-pack/index|Pack]].\n"
        ))

    def test_folder_move_rewrites_descendant_links(self):
        code, _, err = self.run_cmd(["SPEC-003-pack", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        self.assertTrue(
            (self.root / "specs" / "net" / "SPEC-003-pack" / "index.md").is_file())
        research = self.read("research/R-001-notes.md")
        self.assertIn("[[specs/net/SPEC-003-pack]]", research)
        self.assertIn("[[specs/net/SPEC-003-pack/SPEC-001-inner]]", research)
        self.assertIn("[[specs/net/SPEC-003-pack/index|Pack]]", research)


class GroupingFolderMoveTests(MoveFixture):
    """A folder with no `index.md` of its own is an artifact too: it moves
    whole, its members keep their names under the new parent, and every
    inbound link that spells the folder path follows."""

    def setUp(self):
        super().setUp()
        self.write("research/syncsketch/index.md", domain_body("syncsketch"))
        self.write("research/old-group/R-001-a.md", spec_body("A", "a thing"))
        self.write("research/old-group/sub/R-002-b.md", spec_body("B", "b thing"))
        self.write("research/old-group-extra/R-999-z.md", spec_body("Z", "z thing"))
        self.write("research/R-000-notes.md", (
            "---\ntitle: N\ntype: research\nstatus: done\narea: w\ntags: [x]\n"
            'summary: "n"\ncreated: 2026-08-30\nupdated: 2026-08-30\n---\n\n'
            "Member [[research/old-group/R-001-a]] and nested "
            "[[research/old-group/sub/R-002-b|the b]] and stem "
            "[[R-001-a]].\nLookalike [[research/old-group-extra/R-999-z]] "
            "stays. Quoted `[[research/old-group/R-001-a]]` stays.\n"
        ))

    def test_grouping_folder_moves_with_members_and_rewrites_links(self):
        """Adversarial where: a resolver that only accepts a folder through
        its `index.md` reports `not found`; a move that carries only the
        folder's own files leaves nested children behind; and a prefix
        rewrite without a segment boundary rewrites the lookalike folder."""
        code, out, err = self.run_cmd(
            ["research/old-group", "research/syncsketch", "--apply"])
        self.assertEqual(code, 0, err)
        self.assertFalse((self.root / "research" / "old-group").exists())
        moved = self.root / "research" / "syncsketch" / "old-group"
        self.assertTrue((moved / "R-001-a.md").is_file())
        self.assertTrue((moved / "sub" / "R-002-b.md").is_file())
        self.assertTrue(
            (self.root / "research" / "old-group-extra" / "R-999-z.md").is_file())
        notes = self.read("research/R-000-notes.md")
        self.assertIn("[[research/syncsketch/old-group/R-001-a]]", notes)
        self.assertIn(
            "[[research/syncsketch/old-group/sub/R-002-b|the b]]", notes)
        self.assertIn("stem [[R-001-a]]", notes)
        self.assertIn("Lookalike [[research/old-group-extra/R-999-z]]", notes)
        self.assertIn("Quoted `[[research/old-group/R-001-a]]` stays.", notes)
        self.assertIn("moved 1 artifact(s)", out)

    def test_grouping_folder_dry_run_changes_nothing(self):
        before = self.read("research/R-000-notes.md")
        code, out, _ = self.run_cmd(["research/old-group", "research/syncsketch"])
        self.assertEqual(code, 0)
        self.assertIn("would move 1 artifact(s)", out)
        self.assertTrue((self.root / "research" / "old-group" / "R-001-a.md").is_file())
        self.assertEqual(self.read("research/R-000-notes.md"), before)

    def test_empty_grouping_folder_moves(self):
        """Adversarial where: a folder that git never tracked has no member
        to move one by one, so an operation built only on tracked files
        refuses or leaves the empty folder behind."""
        (self.root / "research" / "empty-group").mkdir()
        code, _, err = self.run_cmd(
            ["research/empty-group", "research/syncsketch", "--apply"])
        self.assertEqual(code, 0, err)
        self.assertFalse((self.root / "research" / "empty-group").exists())
        self.assertTrue(
            (self.root / "research" / "syncsketch" / "empty-group").is_dir())

    def test_tracked_grouping_folder_moves_through_git(self):
        """Adversarial where: a folder the index already knows is moved
        file by file instead of with `git mv`, or the untracked files beside
        the tracked ones are left behind."""
        if not shutil.which("git"):
            self.skipTest("git not available")
        import subprocess
        subprocess.run(["git", "init", "-q"], cwd=str(self.project),
                       check=True, capture_output=True)
        subprocess.run(["git", "add", ".compass/research/old-group"],
                       cwd=str(self.project), check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com",
             "commit", "-q", "-m", "seed"],
            cwd=str(self.project), check=True, capture_output=True)
        code, _, err = self.run_cmd(
            ["research/old-group", "research/syncsketch", "--apply"])
        self.assertEqual(code, 0, err)
        moved = self.root / "research" / "syncsketch" / "old-group"
        self.assertTrue((moved / "R-001-a.md").is_file())
        self.assertTrue((moved / "sub" / "R-002-b.md").is_file())
        self.assertFalse((self.root / "research" / "old-group").exists())
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=str(self.project),
            check=True, capture_output=True, text=True)
        self.assertIn("R  .compass/research/old-group/", status.stdout)


class RefusalTests(MoveFixture):
    def setUp(self):
        super().setUp()
        self.write("specs/net/index.md", domain_body("net"))
        self.write("specs/SPEC-002-cache.md", spec_body("Cache", "cache spec"))

    def test_missing_dest_refuses(self):
        code, _, err = self.run_cmd(["SPEC-002-cache", "specs/nowhere", "--apply"])
        self.assertEqual(code, 1)
        self.assertTrue((self.root / "specs" / "SPEC-002-cache.md").is_file())

    def test_grouping_subfolder_without_index_refuses(self):
        (self.root / "specs" / "loose").mkdir()
        code, _, err = self.run_cmd(["SPEC-002-cache", "specs/loose", "--apply"])
        self.assertEqual(code, 1)
        self.assertIn("index.md", err)

    def test_collision_at_dest_refuses(self):
        self.write("specs/net/SPEC-002-cache.md", spec_body("Other", "other"))
        code, _, err = self.run_cmd(
            ["specs/SPEC-002-cache.md", "specs/net", "--apply"])
        self.assertEqual(code, 1)
        self.assertIn("exists", err)
        self.assertTrue((self.root / "specs" / "SPEC-002-cache.md").is_file())

    def test_cross_type_dir_refuses(self):
        self.write("research/topic/index.md", domain_body("topic"))
        code, _, err = self.run_cmd(["SPEC-002-cache", "research/topic", "--apply"])
        self.assertEqual(code, 1)

    def test_folder_into_its_own_subtree_refuses(self):
        self.write("specs/SPEC-003-pack/index.md", spec_body("Pack", "pack"))
        self.write("specs/SPEC-003-pack/sub/index.md", domain_body("sub"))
        code, _, err = self.run_cmd(
            ["SPEC-003-pack", "specs/SPEC-003-pack/sub", "--apply"])
        self.assertEqual(code, 1)

    def test_ambiguous_artifact_refuses(self):
        self.write("unita/index.md", "---\ntitle: A\ntype: unit\n---\n")
        self.write("unita/specs/SPEC-002-cache.md", spec_body("Cache", "c"))
        code, _, err = self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 1)
        self.assertIn("ambiguous", err)

    def test_already_in_dest_refuses(self):
        code, _, err = self.run_cmd(["SPEC-002-cache", "specs", "--apply"])
        self.assertEqual(code, 1)


class CanvasCardTests(MoveFixture):
    """`.compass/specs.canvas` file cards name vault-relative paths; Obsidian
    leaves a card naming the old path when a note is renamed outside the app,
    so `compass move` rewrites the card paths of the files it moves."""

    def setUp(self):
        super().setUp()
        self.write("specs/net/index.md", domain_body("net"))
        self.write("specs/SPEC-002-cache.md", spec_body("Cache", "cache spec"))
        self.write("specs/SPEC-002-cache-extra.md", spec_body("Extra", "extra spec"))
        self.write("specs/SPEC-003-pack/index.md", spec_body("Pack", "pack spec"))
        self.write("specs/SPEC-003-pack/SPEC-001-inner.md",
                   spec_body("Inner", "inner spec"))
        self.canvas_path = self.root / "specs.canvas"

    def canvas_with(self, nodes, edges=()):
        self.canvas_path.write_text(
            json.dumps({"nodes": nodes, "edges": list(edges)}, indent="\t"),
            encoding="utf-8")

    @staticmethod
    def card(node_id, path, x, y, w, h):
        return {"id": node_id, "type": "file", "file": path,
                "x": x, "y": y, "width": w, "height": h}

    def canvas_data(self):
        return json.loads(self.canvas_path.read_text(encoding="utf-8"))

    def test_apply_rewrites_card_path_and_keeps_geometry_edges_and_other_nodes(self):
        """Adversarial where: a rewrite that regenerates the canvas, drops
        the edge ids, rewrites a lookalike path (`SPEC-002-cache-extra`
        shares the moved file's prefix), or edits a text node that merely
        mentions the old path corrupts the human's arrangement while
        looking correct for the moved card."""
        self.canvas_with(
            [
                self.card("a1", "specs/SPEC-002-cache.md", -321, 4096, 277, 83),
                self.card("b2", "specs/SPEC-002-cache-extra.md", 10, 20, 300, 90),
                {"id": "t3", "type": "text", "x": 5, "y": 6, "width": 200,
                 "height": 60, "text": "see specs/SPEC-002-cache.md"},
            ],
            [{"id": "e1", "fromNode": "a1", "toNode": "b2"}],
        )
        before = self.canvas_data()
        code, _, err = self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        after = self.canvas_data()
        expected = json.loads(json.dumps(before))
        expected["nodes"][0]["file"] = "specs/net/SPEC-002-cache.md"
        self.assertEqual(after, expected)

    def test_folder_move_rewrites_every_descendant_card(self):
        """Adversarial where: a folder move that rewrites only the folder's
        index.md card leaves each child card naming a path that no longer
        exists."""
        self.canvas_with([
            self.card("p", "specs/SPEC-003-pack/index.md", 1, 2, 300, 90),
            self.card("c", "specs/SPEC-003-pack/SPEC-001-inner.md", 3, 4, 300, 90),
            self.card("o", "specs/SPEC-002-cache.md", 5, 6, 300, 90),
        ])
        code, _, err = self.run_cmd(["SPEC-003-pack", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        files = {n["id"]: n["file"] for n in self.canvas_data()["nodes"]}
        self.assertEqual(files, {
            "p": "specs/net/SPEC-003-pack/index.md",
            "c": "specs/net/SPEC-003-pack/SPEC-001-inner.md",
            "o": "specs/SPEC-002-cache.md",
        })

    def test_dry_run_and_refusal_leave_the_canvas_byte_identical(self):
        """Adversarial where: a canvas rewritten before the move is known to
        succeed (dry-run, or a refusal such as a destination collision)
        points cards at paths that never came to exist."""
        self.canvas_with([self.card("a1", "specs/SPEC-002-cache.md", 1, 2, 3, 4)])
        original = self.canvas_path.read_bytes()
        code, _, _ = self.run_cmd(["SPEC-002-cache", "specs/net"])
        self.assertEqual(code, 0)
        self.assertEqual(self.canvas_path.read_bytes(), original,
                         "dry-run should not touch the canvas")
        self.write("specs/net/SPEC-002-cache.md", spec_body("Other", "other"))
        code, _, _ = self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 1)
        self.assertEqual(self.canvas_path.read_bytes(), original,
                         "a refused move should not touch the canvas")

    def test_move_without_a_canvas_creates_none(self):
        """Adversarial where: a move in a vault that never ran
        `compass canvas` writes an empty specs.canvas, or fails because the
        file it expected is absent."""
        code, _, err = self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        self.assertFalse(self.canvas_path.exists())


class CanvasCardEncodingTests(MoveFixture):
    """Card rewriting works on the canvas text, so the way Obsidian and
    Windows tools spell the file decides whether a card is found."""

    def setUp(self):
        super().setUp()
        self.write("specs/net/index.md", domain_body("net"))
        self.canvas_path = self.root / "specs.canvas"

    def test_escaped_unicode_slash_crlf_and_bom_forms_of_a_card_path_are_rewritten(self):
        """Adversarial where: a pattern that matches only the literal bytes
        of the path misses a card whose path a JSON writer spelled with a
        backslash-u escape or an escaped slash, or with spaces around the
        colon; a rewrite that re-serializes the file instead of the field
        drops the BOM and CRLF and every byte of the surrounding text."""
        self.write("specs/SPEC-001-café.md", spec_body("Cafe", "cafe spec"))
        self.write("specs/SPEC-002-x.md", spec_body("X", "x spec"))
        raw = (
            '﻿{"nodes":[\r\n'
            '{"id":"a","type":"file","file":"specs/SPEC-001-caf\\u00e9.md","x":1,"y":2,"width":3,"height":4},'
            '{"id":"b","type":"file","file" : "specs\\/SPEC-002-x.md","x":1,"y":2,"width":3,"height":4,"subpath":"#H"}'
            '],"edges":[]}\r\n'
        )
        self.canvas_path.write_bytes(raw.encode("utf-8"))
        for stem in ("SPEC-001-café", "SPEC-002-x"):
            code, _, err = self.run_cmd([stem, "specs/net", "--apply"])
            self.assertEqual(code, 0, err)
        expected = (
            '﻿{"nodes":[\r\n'
            '{"id":"a","type":"file","file":"specs/net/SPEC-001-café.md","x":1,"y":2,"width":3,"height":4},'
            '{"id":"b","type":"file","file" : "specs/net/SPEC-002-x.md","x":1,"y":2,"width":3,"height":4,"subpath":"#H"}'
            '],"edges":[]}\r\n'
        )
        self.assertEqual(self.canvas_path.read_bytes(), expected.encode("utf-8"))

    def test_workstream_folder_specs_and_a_moved_topic_folder_rewrite_cards(self):
        """Adversarial where: vault-relative paths inside a workstream folder
        carry a `<unit>/specs/` prefix, and a topic folder moved whole carries
        descendants two levels below it; a rename table built from type-dir
        relative paths, or from the folder alone, leaves those cards naming
        paths that no longer exist."""
        (self.root / "cli").mkdir()
        (self.root / "cli" / "index.md").write_text(
            "---\ntitle: U\ntype: unit\nstatus: active\ntags: []\n---\n",
            encoding="utf-8")
        self.write("cli/specs/net/index.md", domain_body("net"))
        self.write("cli/specs/SPEC-002-p/index.md", spec_body("P", "p spec"))
        self.write("cli/specs/SPEC-002-p/SPEC-001-k.md", spec_body("K", "k spec"))
        self.write("specs/a/index.md", domain_body("a"))
        self.write("specs/a/SPEC-001-s.md", spec_body("S", "s spec"))
        cards = [
            {"id": "p", "type": "file", "file": "cli/specs/SPEC-002-p/index.md"},
            {"id": "k", "type": "file", "file": "cli/specs/SPEC-002-p/SPEC-001-k.md"},
            {"id": "s", "type": "file", "file": "specs/a/SPEC-001-s.md"},
        ]
        self.canvas_path.write_text(
            json.dumps({"nodes": cards, "edges": []}), encoding="utf-8")
        code, _, err = self.run_cmd(["cli/specs/SPEC-002-p", "cli/specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cmd(["specs/a", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        files = {n["id"]: n["file"]
                 for n in json.loads(self.canvas_path.read_text(encoding="utf-8"))["nodes"]}
        self.assertEqual(files, {
            "p": "cli/specs/net/SPEC-002-p/index.md",
            "k": "cli/specs/net/SPEC-002-p/SPEC-001-k.md",
            "s": "specs/net/a/SPEC-001-s.md",
        })
        for rel in files.values():
            self.assertTrue((self.root / rel).is_file(), rel)

    def test_undecodable_canvas_is_left_byte_identical_and_the_move_still_lands(self):
        """Adversarial where: a canvas saved as UTF-16 cannot be rewritten
        as text; a sweep that lets the decode error escape aborts the command
        after the files already moved, leaving links unrewritten and the index
        unhealed, and one that writes a lossy decode corrupts the board."""
        self.write("specs/SPEC-002-cache.md", spec_body("Cache", "cache spec"))
        original = '{"nodes": [{"id": "a", "type": "file", "file": "specs/SPEC-002-cache.md"}], "edges": []}'.encode("utf-16")
        self.canvas_path.write_bytes(original)
        code, out, err = self.run_cmd(["SPEC-002-cache", "specs/net", "--apply"])
        self.assertEqual(code, 0, err)
        self.assertTrue((self.root / "specs/net/SPEC-002-cache.md").is_file())
        self.assertEqual(self.canvas_path.read_bytes(), original)
        self.assertIn("specs.canvas", err)


if __name__ == "__main__":
    unittest.main()
